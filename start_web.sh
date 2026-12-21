#!/usr/bin/env bash
# TraitPilot Web 一键启动/停止
#
#   ./start_web.sh                 启动（后台，日志 web.log）→ http://127.0.0.1:8787
#   ./start_web.sh 9000            指定端口
#   ./start_web.sh 0.0.0.0:8787    指定主机:端口（局域网可访问，慎用）
#   ./start_web.sh restart         重启（改过 config.json / 代码后用它重载）
#   ./start_web.sh stop [主机:端口] 停止
set -u
cd "$(dirname "$0")"

ACTION=start
HOST=127.0.0.1
PORT=8787
if [ "${1:-}" = "stop" ]; then ACTION=stop; shift
elif [ "${1:-}" = "restart" ]; then ACTION=restart; shift
fi
case "${1:-}" in
  "" ) ;;
  *:* ) HOST="${1%%:*}"; PORT="${1##*:}" ;;
  *)   if [ -n "${2:-}" ]; then HOST="$1"; PORT="$2"; else PORT="$1"; fi ;;
esac
PORT="${PORT:-8787}"
HOST="${HOST:-127.0.0.1}"

pat="run_web.py --host $HOST --port $PORT"

# 解释器：优先 Agent 环境（harness 本体依赖装在这里），其次当前 python3
PY="python3"
for d in "${CONDA_PREFIX:-}" "$HOME/anaconda3" "$HOME/miniconda3" "$HOME/mambaforge" /opt/conda; do
  if [ -n "$d" ] && [ -x "$d/envs/Agent/bin/python" ]; then
    PY="$d/envs/Agent/bin/python"; break
  fi
done
command -v "$PY" >/dev/null 2>&1 || PY=python3

if [ "$ACTION" = "stop" ] || [ "$ACTION" = "restart" ]; then
  pkill -f "$pat" 2>/dev/null && echo "已停止  http://$HOST:$PORT" || echo "（无运行中的 http://$HOST:$PORT）"
  [ "$ACTION" = "stop" ] && exit 0
  sleep 1
fi

if pgrep -f "$pat" >/dev/null 2>&1; then
  echo "已在运行：http://$HOST:$PORT  （日志：web.log）"
  echo "⚠️  若改过 config.json / 代码，旧进程不会自动重载；改用：./start_web.sh restart"
  exit 0
fi

nohup "$PY" run_web.py --host "$HOST" --port "$PORT" > web.log 2>&1 &
web_pid=$!

# 探活只访问本机 Flask，不使用代理，也不访问上游模型接口。
CHECK_HOST="$HOST"
if [ "$HOST" = "0.0.0.0" ]; then CHECK_HOST=127.0.0.1; fi
for ((attempt = 0; attempt < 20; attempt++)); do
  kill -0 "$web_pid" 2>/dev/null || break
  if curl --noproxy '*' -fsS -o /dev/null -m 1 "http://$CHECK_HOST:$PORT/healthz" 2>/dev/null; then
    echo "✅ 已启动  http://$HOST:$PORT   （解释器 $PY / 日志 web.log / 停止 ./start_web.sh stop）"
    exit 0
  fi
  sleep 0.5
done

echo "⚠️ 本机 Web 服务未通过探活，看 web.log：" >&2
tail -5 web.log >&2
exit 1
