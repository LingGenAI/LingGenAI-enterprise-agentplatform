#!/usr/bin/env python3
"""企查查开放平台最小客户端（标准库实现）。

用法示例：
    QCC_KEY=xxx QCC_SECRET=xxx python3 qcc_api.py token
    python3 qcc_api.py call GetBaseStockAll --params searchKey=科大讯飞

环境变量：QCC_KEY / QCC_SECRET。
令牌缓存：~/.cache/qcc_token.json。
说明：令牌响应结构与接口参数名以企查查开放平台控制台文档为准；本脚本只做取令牌与
      GET 转发，不猜测业务字段。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

BASE = "https://openapi.qcc.com/dataapi"
CACHE = Path.home() / ".cache" / "qcc_token.json"


def _get(url: str):
    req = urllib.request.Request(url, headers={"Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _find_token(payload) -> tuple[str | None, int]:
    """Locate the token string in the provider's response without assuming one schema."""
    if isinstance(payload, dict):
        for k, v in payload.items():
            if isinstance(k, str) and k.lower() in ("token", "accesstoken", "access_token") and isinstance(v, str):
                return v, 0
            if isinstance(v, dict):
                tok, exp = _find_token(v)
                if tok:
                    if exp == 0:
                        for ek, ev in v.items():
                            if isinstance(ek, str) and "expire" in ek.lower() and isinstance(ev, (int, float)):
                                exp = int(ev)
                    return tok, exp
    return None, 0


def get_token(force: bool = False) -> str:
    key = os.environ.get("QCC_KEY", "").strip()
    secret = os.environ.get("QCC_SECRET", "").strip()
    if not key or not secret:
        sys.exit("缺少环境变量 QCC_KEY / QCC_SECRET")
    cache = {}
    if CACHE.exists():
        try:
            cache = json.loads(CACHE.read_text())
        except (OSError, ValueError):
            cache = {}
    row = cache.get(key) or {}
    if not force and row.get("token") and row.get("expires_at", 0) > time.time() + 300:
        return row["token"]
    out = _get(f"{BASE}/token?key={urllib.parse.quote(key)}&secret={urllib.parse.quote(secret)}")
    token, expires = _find_token(out)
    if not token:
        print(json.dumps(out, ensure_ascii=False, indent=2))
        sys.exit("未在响应中找到 token 字段，请对照开放平台文档确认响应结构")
    ttl = expires if expires > 0 else 7200
    cache[key] = {"token": token, "expires_at": time.time() + min(ttl, 86400)}
    CACHE.parent.mkdir(parents=True, exist_ok=True)
    CACHE.write_text(json.dumps(cache))
    CACHE.chmod(0o600)
    return token


def call(api_name: str, params: list[str]):
    key = os.environ.get("QCC_KEY", "").strip()
    token = get_token()
    query = {"key": key, "token": token}
    for item in params:
        if "=" not in item:
            sys.exit(f"参数需形如 name=value: {item!r}")
        k, v = item.split("=", 1)
        query[k] = v
    url = f"{BASE}/{urllib.parse.quote(api_name)}?{urllib.parse.urlencode(query)}"
    return _get(url)


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="企查查开放平台最小客户端")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("token", help="取令牌（缓存）").add_argument("--force", action="store_true")

    s = sub.add_parser("call", help="调用一个 dataapi 接口")
    s.add_argument("api_name", help="控制台文档里的接口名，如 GetBaseStockAll")
    s.add_argument("--params", nargs="*", default=[], help="k=v 形式的接口参数")

    a = p.parse_args(argv)
    if a.cmd == "token":
        tok = get_token(force=a.force)
        print(json.dumps({"ok": True, "token_prefix": f"{tok[:6]}…", "cached": str(CACHE)}, ensure_ascii=False))
        return 0
    out = call(a.api_name, a.params)
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
