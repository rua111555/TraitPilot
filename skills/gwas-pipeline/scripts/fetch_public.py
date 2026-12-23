"""Resume an explicitly requested public HTTPS file; publish only after a full digest check."""

import argparse
import hashlib
import os
from pathlib import Path
import re
import time
from urllib.parse import urlsplit

import httpx


def fetch(url, dest, size, checksum, chunk=4 * 1024 * 1024, client=None):
    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.hostname or parts.username or parts.password:
        raise ValueError("只使用明确指定的公开 HTTPS 直链")
    if size <= 0 or chunk <= 0 or not re.fullmatch(r"(?:[0-9a-f]{32}|[0-9a-f]{64})", checksum):
        raise ValueError("需要正的文件长度和发布方提供的 MD5 或 SHA256")

    def verified(path):
        h = hashlib.sha256() if len(checksum) == 64 else hashlib.md5()
        with path.open("rb") as stream:
            for data in iter(lambda: stream.read(1 << 20), b""):
                h.update(data)
        return path.stat().st_size == size and h.hexdigest() == checksum

    dest = Path(dest)
    pending = dest.with_name(dest.name + ".partial")
    if dest.is_symlink() or pending.is_symlink():
        raise ValueError("下载路径不能是符号链接")
    if dest.exists():
        if not verified(dest):
            raise ValueError("已有文件校验失败，保留原件")
        return
    dest.parent.mkdir(parents=True, exist_ok=True)
    if client is None:
        with httpx.Client(timeout=60, follow_redirects=False) as session:
            return fetch(url, dest, size, checksum, chunk, session)
    with pending.open("ab") as out:
        while out.tell() < size:
            start = out.tell()
            end = min(size, start + chunk) - 1
            for attempt in range(4):
                try:
                    with client.stream(
                        "GET", url, headers={"Range": f"bytes={start}-{end}", "Accept-Encoding": "identity"}
                    ) as r:
                        r.raise_for_status()
                        if r.status_code == 206:
                            if r.headers.get("content-range") != f"bytes {start}-{end}/{size}":
                                raise ValueError("响应分段或文件长度变化")
                            expected = end - start + 1
                        elif r.status_code == 200 and start == 0:
                            expected = size
                        else:
                            raise ValueError("服务器不接受断点续传，保留已下载部分")
                        for buf in r.iter_bytes(65536):
                            if out.tell() + len(buf) > start + expected:
                                raise ValueError("服务器返回数据超长")
                            out.write(buf)
                        if out.tell() != start + expected:
                            raise httpx.ReadError("分段被截断")
                    out.flush()
                    os.fsync(out.fileno())
                    break
                except httpx.HTTPError:
                    out.truncate(start)
                    out.seek(start)
                    if attempt == 3:
                        raise
                    time.sleep(2**attempt)
    if not verified(pending):
        raise ValueError("整文件校验不符，未发布。查明来源后换新文件名重试")
    pending.replace(dest)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", required=True)
    parser.add_argument("--dest", required=True, type=Path)
    parser.add_argument("--size", required=True, type=int)
    parser.add_argument("--checksum", required=True)
    args = parser.parse_args()
    fetch(args.url, args.dest, args.size, args.checksum.lower())
    print("已验证", args.dest)
