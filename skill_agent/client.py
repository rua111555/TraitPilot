"""Anthropic Messages API 客户端（流式与非流式请求均可取消）。

- 复用 ANTHROPIC_BASE_URL / ANTHROPIC_AUTH_TOKEN
- SSE 流式 + 非流式回退
- 限流/过载指数退避重试
- 保留 thinking 块 / tool_use 块，可正确回传多轮
"""
from __future__ import annotations

import asyncio
import json
import os
import random
import ssl
import time
from threading import Event
from typing import Callable

import httpx


class APIError(Exception):
    """API 调用失败。

    ``retryable`` 为 True 时（429/529/5xx）由 ``_attempt`` 做指数退避重试；
    ``retry_after`` 若上游给了 ``Retry-After`` 头则优先按其等待。
    """

    def __init__(self, message: str, *, status: int | None = None,
                 retryable: bool = False, retry_after: float | None = None):
        super().__init__(message)
        self.status = status
        self.retryable = retryable
        self.retry_after = retry_after


class RequestCancelled(Exception):
    """当前轮已取消。取消请求不进入重试或模型降级。"""


class AnthropicClient:
    def __init__(self, base_url: str, api_key: str,
                 model: str, max_tokens: int, verbose: bool = False,
                 prompt_cache: bool = False, fallback_models: list | None = None,
                 max_attempts: int = 4):
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self.max_tokens = max_tokens
        self.verbose = verbose
        # #14：在稳定前缀（system / 工具定义）标注 cache_control（默认关）
        self.prompt_cache = bool(prompt_cache)
        # #12：过载重试耗尽后按列表切换后备模型（默认空 = 不切换）
        self.fallback_models = list(fallback_models or [])
        self.max_attempts = int(max_attempts)
        self.cancel_event: Event | None = None
        # 最近一次请求**真实**的上下文用量（输入 token 总数）。0 = 尚未量到。
        #
        # 为什么要这个：决定「何时压缩上下文」只能靠真实用量，本地按字符估算不可靠
        # （实测同一条会话：真实 221,323 vs 估算 142,908，估**低** 1.55 倍；而合成
        # 大 prompt 上又估**高** 1.45 倍 —— 方向都不稳定，不能用来定阈值）。
        #
        # 为什么取 message_delta 而非 message_start 的 usage：两者实测相差 46%，
        # message_delta 才是这一次请求实际发出去的全文用量。``_note_usage`` 先被
        # message_start 调用、再被 message_delta 覆盖，所以最终留下的是后者。
        #
        # 用属性而非返回值：``create`` 已有 8 处调用点，改 arity 会波及无谓的地方。
        self.last_input_tokens = 0

    # ---------------- 主入口 ----------------
    def create(
        self,
        *,
        system: str,
        tools: list[dict],
        messages: list[dict],
        stream: bool = True,
        on_delta: Callable[[str], None] | None = None,
        on_thinking: Callable[[str], None] | None = None,
    ) -> tuple[list[dict], str, int]:
        """返回 (assistant content blocks, stop_reason, est_output_tokens)。

        #12：对 ``self.model`` 先重试 ``max_attempts`` 次；仍失败则依次尝试
        ``fallback_models``。切换后 ``self.model`` 更新为实际生效的模型。

        ``on_delta`` 收正文增量；``on_thinking`` 收思考（thinking）增量，二者独立。
        """
        models = [self.model] + [m for m in self.fallback_models if m != self.model]
        last_err: Exception | None = None
        for mi, model in enumerate(models):
            self._check_cancelled()
            payload = self._payload(model, system, tools, messages, stream)
            try:
                try:
                    blocks, stop_reason, out_tokens = self._attempt(
                        payload, stream, on_delta, on_thinking)
                except APIError as error:
                    self._check_cancelled()
                    # Some Messages-compatible gateways do not implement prompt caching.
                    message = str(error).lower()
                    if not (self.prompt_cache and error.status in (400, 422)
                            and ("cache_control" in message or "prompt caching" in message)):
                        raise
                    self.prompt_cache = False
                    payload = self._payload(model, system, tools, messages, stream)
                    blocks, stop_reason, out_tokens = self._attempt(
                        payload, stream, on_delta, on_thinking)
                self._check_cancelled()
                if mi > 0:
                    self.model = model        # 记录实际生效模型
                    if self.verbose:
                        print(f"[client] 已降级到后备模型 {model}", file=__import__("sys").stderr)
                return blocks, stop_reason, out_tokens
            except APIError as e:
                last_err = e
                if mi + 1 < len(models):
                    continue                  # 切下一个模型
                raise
        raise last_err or APIError("请求失败")

    def _payload(self, model, system, tools, messages, stream) -> dict:
        payload = {
            "model": model,
            "max_tokens": self.max_tokens,
            "system": system,
            "tools": tools,
            "messages": messages,
            "stream": stream,
        }
        if self.prompt_cache:
            self._apply_cache_control(payload)
        return payload

    def _apply_cache_control(self, payload: dict) -> None:
        """#14：给稳定前缀打 cache_control（system 末块 + 最后一个工具定义）。

        仅改请求体形态，不改消息内容；对不支持缓存的代理是 no-op（多余字段被忽略）。
        """
        sysv = payload.get("system")
        if isinstance(sysv, str) and sysv:
            payload["system"] = [{"type": "text", "text": sysv,
                                  "cache_control": {"type": "ephemeral"}}]
        elif isinstance(sysv, list) and sysv and isinstance(sysv[-1], dict):
            sysv = list(sysv)
            sysv[-1] = {**sysv[-1], "cache_control": {"type": "ephemeral"}}
            payload["system"] = sysv
        tools = payload.get("tools")
        if isinstance(tools, list) and tools and isinstance(tools[-1], dict):
            tools = list(tools)
            tools[-1] = {**tools[-1], "cache_control": {"type": "ephemeral"}}
            payload["tools"] = tools

    def _note_usage(self, usage: dict | None) -> None:
        """记下本次请求的真实上下文用量（输入 token 总数）。

        三个输入桶**互不重叠**，真实上下文长度是它们的和（实测中转返回：
        ``{"input_tokens":34,"cache_creation_input_tokens":0,"cache_read_input_tokens":0}``）：
          在 prompt caching 打开时，命中缓存的前缀只计入 ``cache_read_input_tokens``，
          ``input_tokens`` 会**变小**。只看 ``input_tokens`` 会把上下文用量算低，
          压缩就永远不触发 —— 于是对话照样撞上限。
        """
        if not isinstance(usage, dict):
            return
        total = 0
        for k in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens"):
            v = usage.get(k)
            if isinstance(v, int) and v > 0:
                total += v
        if total > 0:
            self.last_input_tokens = total

    def _attempt(self, payload: dict, stream: bool, on_delta, on_thinking=None):
        """对单个模型做退避重试（连接类异常 + 429/529/5xx 均重试）。"""
        for attempt in range(self.max_attempts):
            self._check_cancelled()
            last = (attempt >= self.max_attempts - 1)
            retry_after: float | None = None
            try:
                if stream:
                    return self._stream(payload, on_delta, on_thinking)
                return self._request(payload, stream=False)
            except APIError as e:
                self._check_cancelled()
                # 仅限流/过载/服务端错误可重试；鉴权、参数错误等立即抛出
                if not e.retryable:
                    raise
                if last:
                    # 重试已经用尽：不能再对用户说"将自动重试"（那是撒谎），
                    # 并把 5xx 的定位方向说清楚 —— 这类错误不在本机 Agent 里。
                    msg = str(e)
                    if "，将自动重试" in msg:
                        msg = msg.replace(
                            "，将自动重试", f"，已重试 {self.max_attempts} 次仍失败")
                    else:
                        # 异常可能来自别处（不是 _error_text 拼的），同样要如实标注
                        msg = f"{msg}（已重试 {self.max_attempts} 次仍失败）"
                    if e.status == 502:
                        msg += ("。502 表示**上游网关/模型服务不可用**（不是本机 Agent 的问题）："
                                "检查中转服务是否在线，或在 config.json 里更换 base_url/模型")
                    elif e.status in (503, 504):
                        msg += "。上游服务暂时不可用，稍后再试或更换 base_url/模型"
                    elif e.status in (429, 529):
                        msg += "。上游持续限流/过载，稍后再试或更换模型"
                    raise APIError(msg, status=e.status, retryable=False) from e
                retry_after = e.retry_after
            except (httpx.HTTPError, ValueError, OSError) as e:
                self._check_cancelled()
                if last:
                    if isinstance(e, httpx.ProxyError):
                        raise APIError(
                            "无法通过代理连接模型 API。请在运行 TraitPilot 的机器上检查代理是否在监听，"
                            "以及 HTTP_PROXY、HTTPS_PROXY、ALL_PROXY 或 NO_PROXY 的设置。"
                            "修正设置后重启 Web 服务。"
                        ) from e
                    raise APIError(f"请求失败：{e}")
            delay = self._retry_delay(attempt, retry_after)
            if self.cancel_event is None:
                time.sleep(delay)
            elif self.cancel_event.wait(delay):
                raise RequestCancelled()
        raise APIError("请求失败（重试耗尽）")

    def _check_cancelled(self) -> None:
        if self.cancel_event is not None and self.cancel_event.is_set():
            raise RequestCancelled()

    def _stream(self, payload: dict, on_delta, on_thinking=None) -> tuple[list[dict], str, int]:
        return asyncio.run(self._exchange_until_cancelled(payload, True, on_delta, on_thinking))

    def _request(self, payload: dict, stream: bool = False) -> tuple[list[dict], str, int]:
        return asyncio.run(self._exchange_until_cancelled(payload, stream))

    async def _exchange_until_cancelled(self, payload, stream, on_delta=None, on_thinking=None):
        if self.cancel_event is None:
            return await self._exchange(payload, stream, on_delta, on_thinking)
        self._check_cancelled()
        request = asyncio.create_task(self._exchange(payload, stream, on_delta, on_thinking))
        try:
            while not request.done():
                self._check_cancelled()
                await asyncio.wait({request}, timeout=0.05)
            self._check_cancelled()
            return request.result()
        finally:
            # 取消仍在等待响应头或正文的 I/O，并等 HTTP 客户端关闭连接。
            request.cancel()
            await asyncio.gather(request, return_exceptions=True)

    @staticmethod
    def _verify_setting() -> bool | ssl.SSLContext:
        # 保留旧部署的自定义 CA 设置，包括 OpenSSL CA 目录。
        bundle = os.environ.get("REQUESTS_CA_BUNDLE") or os.environ.get("CURL_CA_BUNDLE")
        if not bundle:
            return True
        if os.path.isdir(bundle):
            return ssl.create_default_context(capath=bundle)
        return ssl.create_default_context(cafile=bundle)

    def list_models(self) -> list[str]:
        resp = httpx.get(f"{self.base_url}/v1/models",
                         headers={"Authorization": f"Bearer {self.api_key}"},
                         timeout=8, verify=self._verify_setting(), follow_redirects=True)
        if not resp.is_success:
            return []
        return [model["id"] for model in resp.json().get("data", []) if model.get("id")]

    async def _exchange(self, payload, stream, on_delta, on_thinking):
        timeout = httpx.Timeout(900, connect=30, pool=30)
        async with httpx.AsyncClient(timeout=timeout, verify=self._verify_setting(),
                                     follow_redirects=True, max_redirects=30) as client:
            async with client.stream("POST", f"{self.base_url}/v1/messages",
                                     headers=self._headers(), json=payload) as resp:
                resp.encoding = "utf-8"
                if resp.status_code != 200:
                    await resp.aread()
                    raise self._http_error(resp)
                if stream:
                    return await self._consume_stream(resp, on_delta, on_thinking)
                await resp.aread()
                return self._decode_response(resp)

    async def _consume_stream(self, resp, on_delta, on_thinking) -> tuple[list[dict], str, int]:
        blocks: list[dict] = []
        stop_reason = ""
        usage_out = 0

        def cur(index: int) -> dict:
            while len(blocks) <= index:
                blocks.append({})
            return blocks[index]

        async for line in resp.aiter_lines():
            self._check_cancelled()
            if not line or line == "data: [DONE]":
                # 兼容部分代理用 [DONE] 结束
                if line == "data: [DONE]":
                    break
                continue
            if not line.startswith("data:"):
                continue
            try:
                ev = json.loads(line[5:].strip())
            except json.JSONDecodeError:
                continue
            t = ev.get("type", "")
            if t == "error":
                raise APIError(ev.get("error", {}).get("message", "stream error"))
            if t == "message_start":
                self._note_usage(ev.get("message", {}).get("usage"))
                if self.verbose:
                    print(f"[client] model={ev.get('message', {}).get('model', '')}", file=__import__("sys").stderr)
            elif t == "content_block_start":
                idx = ev.get("index", len(blocks))
                block = dict(ev.get("content_block", {}))
                block.setdefault("input", {})
                block.setdefault("_buf", "")
                blocks.insert(idx, block)
            elif t == "content_block_delta":
                idx = ev.get("index", 0)
                blk = cur(idx)
                delta = ev.get("delta", {})
                dt = delta.get("type")
                if dt == "text_delta":
                    txt = delta.get("text", "")
                    blk["text"] = blk.get("text", "") + txt
                    if on_delta:
                        on_delta(txt)
                elif dt == "thinking_delta":
                    tk = delta.get("thinking", "")
                    blk["thinking"] = blk.get("thinking", "") + tk
                    blk["signature"] = delta.get("signature", "") or blk.get("signature", "")
                    if on_thinking:
                        on_thinking(tk)
                elif dt in ("input_json_delta", "input_json"):
                    blk["_buf"] += delta.get("partial_json", "") or delta.get("data", "") or ""
            elif t == "content_block_stop":
                idx = ev.get("index", 0)
                blk = cur(idx)
                if blk.get("type") == "tool_use" and blk.get("_buf"):
                    try:
                        blk["input"] = json.loads(blk["_buf"])
                    except json.JSONDecodeError:
                        # M2：标记解析失败（可能被 max_tokens 截断），交由 StopController 决定修复
                        blk["_parse_error"] = True
                        blk["_raw"] = blk.get("_buf", "")
                blk.pop("_buf", None)
            elif t == "message_delta":
                dr = ev.get("delta", {})
                stop_reason = dr.get("stop_reason", "") or stop_reason
                usage = ev.get("usage", {}) or {}
                usage_out = usage.get("output_tokens") or usage_out
                # 后写覆盖前写：message_delta 的用量反映本次请求实际发出的全文
                self._note_usage(usage)
            elif t == "message_stop":
                break

        blocks = [b for b in blocks if b]
        return blocks, stop_reason, usage_out

    def _decode_response(self, resp: httpx.Response) -> tuple[list[dict], str, int]:
        data = resp.json()
        blocks = data.get("content", [])
        stop_reason = data.get("stop_reason", "")
        usage_out = (data.get("usage") or {}).get("output_tokens", 0)
        self._note_usage(data.get("usage"))
        # 流式被禁用时的模型名
        if self.verbose:
            print(f"[client] model={data.get('model', '')}", file=__import__("sys").stderr)
        return blocks, stop_reason, usage_out

    # ---------------- 辅助 ----------------
    _ERROR_MSG_KEYS = ("message", "error", "detail")

    def _http_error(self, resp: httpx.Response) -> APIError:
        """依据状态码构造 APIError，并标记是否可重试。"""
        retryable = self._retryable_status(resp.status_code)
        ra = self._retry_after_seconds(resp) if retryable else None
        return APIError(self._error_text(resp, retryable),
                        status=resp.status_code, retryable=retryable, retry_after=ra)

    @staticmethod
    def _retryable_status(status: int) -> bool:
        # 429 限流 / 529 过载 / 5xx 服务端错误 → 退避重试
        return status in (429, 529) or status >= 500

    def _error_text(self, resp: httpx.Response, retryable: bool | None = None) -> str:
        status = resp.status_code
        body = ""
        try:
            j = resp.json()
            body = j.get("error", j) if isinstance(j, dict) else str(j)
            if isinstance(body, dict):
                for k in self._ERROR_MSG_KEYS:
                    if body.get(k):
                        body = str(body[k])
                        break
                else:
                    body = json.dumps(body, ensure_ascii=False)[:400]
            body = str(body)
        except Exception:
            body = resp.text[:400]
        # 上游网关常返回整页 HTML（nginx 502 等）：只取 <title>，否则前端会塞满标签
        if "<html" in body.lower() or "<!doctype" in body.lower():
            import re as _re
            m = _re.search(r"<title[^>]*>(.*?)</title>", body, _re.S | _re.I)
            title = _re.sub(r"\s+", " ", m.group(1)).strip() if m else "HTML 错误页"
            body = f"{title}（上游网关返回 HTML 错误页，不是本机 Agent 的报错）"
        if retryable is None:
            retryable = self._retryable_status(status)
        if status in (429, 529):
            hint = "，将自动重试" if retryable else ""
            return f"HTTP {status}(过载/限流{hint})：{body}"
        if status >= 500:
            hint = "，将自动重试" if retryable else ""
            return f"HTTP {status}(上游服务端错误{hint})：{body}"
        return f"HTTP {status}：{body}"

    @staticmethod
    def _retry_after_seconds(resp: httpx.Response) -> float | None:
        """解析 Retry-After 头（秒数或 HTTP 日期），拿不到返回 None。"""
        raw = resp.headers.get("retry-after") or resp.headers.get("Retry-After")
        if not raw:
            return None
        raw = raw.strip()
        try:
            return max(0.0, float(raw))
        except ValueError:
            pass
        try:
            from email.utils import parsedate_to_datetime
            import datetime as _dt
            when = parsedate_to_datetime(raw)
            if when is None:
                return None
            if when.tzinfo is None:
                now = _dt.datetime.now()
            else:
                now = _dt.datetime.now(when.tzinfo)
            return max(0.0, (when - now).total_seconds())
        except Exception:
            return None

    def _retry_delay(self, attempt: int, retry_after: float | None = None) -> float:
        """退避秒数：优先 Retry-After，否则指数退避 + 抖动；上限 60s。"""
        if retry_after is not None and retry_after > 0:
            return min(retry_after, 60.0)
        return min(2 ** attempt * 1.5, 30) + random.uniform(0, 1)

    def _headers(self) -> dict:
        return {
            "x-api-key": self.api_key,
            "authorization": f"Bearer {self.api_key}",
            "anthropic-version": "2023-06-01",
            "content-type": "application/json",
        }
