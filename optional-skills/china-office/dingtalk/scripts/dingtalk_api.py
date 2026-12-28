#!/usr/bin/env python3
"""钉钉最小客户端（标准库实现）。

用法示例：
    DINGTALK_APP_KEY=xxx DINGTALK_APP_SECRET=xxx python3 dingtalk_api.py token
    python3 dingtalk_api.py work-notice --users "zhangsan,lisi" --text "日报已生成"
    python3 dingtalk_api.py webhook --token <机器人access_token> --secret <加签secret> --text "报警..."

环境变量：DINGTALK_APP_KEY / DINGTALK_APP_SECRET / DINGTALK_AGENT_ID（webhook 除外）。
令牌缓存：~/.cache/dingtalk_token.json（按 AppKey 分键，过期前 5 分钟自动刷新）。
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import hmac
import json
import os
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

NEW_API = "https://api.dingtalk.com"
OLD_API = "https://oapi.dingtalk.com"
CACHE = Path.home() / ".cache" / "dingtalk_token.json"


def _request(url: str, *, method: str = "GET", body=None, headers: dict | None = None):
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    h = {"Content-Type": "application/json; charset=utf-8"}
    if headers:
        h.update(headers)
    req = urllib.request.Request(url, data=data, headers=h, method=method)
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


def get_token(force: bool = False) -> str:
    app_key = os.environ.get("DINGTALK_APP_KEY", "").strip()
    secret = os.environ.get("DINGTALK_APP_SECRET", "").strip()
    if not app_key or not secret:
        sys.exit("缺少环境变量 DINGTALK_APP_KEY / DINGTALK_APP_SECRET")
    cache = {}
    if CACHE.exists():
        try:
            cache = json.loads(CACHE.read_text())
        except (OSError, ValueError):
            cache = {}
    row = cache.get(app_key) or {}
    if not force and row.get("token") and row.get("expires_at", 0) > time.time() + 300:
        return row["token"]
    out = _request(f"{NEW_API}/v1.0/oauth2/accessToken", method="POST",
                   body={"appKey": app_key, "appSecret": secret})
    token = out.get("accessToken")
    if not token:
        sys.exit(f"取 token 失败: {json.dumps(out, ensure_ascii=False)[:300]}")
    cache[app_key] = {"token": token, "expires_at": time.time() + int(out.get("expireIn", 7200))}
    CACHE.parent.mkdir(parents=True, exist_ok=True)
    CACHE.write_text(json.dumps(cache))
    CACHE.chmod(0o600)
    return token


def work_notice(users: str, text: str, agent_id: str, msgtype: str = "text"):
    token = get_token()
    if msgtype == "markdown":
        msg = {"msgtype": "markdown", "markdown": {"title": "通知", "text": text}}
    else:
        msg = {"msgtype": "text", "text": {"content": text}}
    body = {"agent_id": int(agent_id), "userid_list": users, "msg": msg}
    url = f"{OLD_API}/topapi/message/corpconversation/asyncsend_v2?access_token={urllib.parse.quote(token)}"
    return _request(url, method="POST", body=body)


def webhook(token: str, text: str, secret: str = "", msgtype: str = "text"):
    if token.startswith("http"):
        url = token
    else:
        url = f"{OLD_API}/robot/send?access_token={urllib.parse.quote(token)}"
    if msgtype == "markdown":
        body = {"msgtype": "markdown", "markdown": {"title": "通知", "text": text}}
    else:
        body = {"msgtype": "text", "text": {"content": text}}
    if secret:
        ts = str(int(time.time() * 1000))
        key = f"{ts}\n{secret}".encode()
        sign = base64.b64encode(hmac.new(key, b"", hashlib.sha256).digest()).decode()
        body.update({"timestamp": ts, "sign": sign})
    return _request(url, method="POST", body=body)


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="钉钉最小客户端")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("token", help="取新版 accessToken（缓存）").add_argument("--force", action="store_true")

    s = sub.add_parser("work-notice", help="发送工作通知")
    s.add_argument("--users", required=True, help="userid 逗号分隔")
    s.add_argument("--text", required=True)
    s.add_argument("--agent-id", default=os.environ.get("DINGTALK_AGENT_ID", ""))
    s.add_argument("--markdown", action="store_true")

    s = sub.add_parser("webhook", help="群自定义机器人")
    s.add_argument("--token", required=True, help="机器人 access_token 或完整 webhook 地址")
    s.add_argument("--secret", default="", help="加签 secret（开启加签时）")
    s.add_argument("--text", required=True)
    s.add_argument("--markdown", action="store_true")

    a = p.parse_args(argv)
    if a.cmd == "token":
        tok = get_token(force=a.force)
        print(json.dumps({"code": 0, "token_prefix": f"{tok[:6]}…", "cached": str(CACHE)}, ensure_ascii=False))
        return 0
    if a.cmd == "work-notice":
        if not a.agent_id:
            sys.exit("缺少 --agent-id 或环境变量 DINGTALK_AGENT_ID")
        out = work_notice(a.users, a.text, a.agent_id, "markdown" if a.markdown else "text")
    else:
        out = webhook(a.token, a.text, a.secret, "markdown" if a.markdown else "text")
    print(json.dumps(out, ensure_ascii=False, indent=2))
    ok = out.get("errcode", 0) == 0 and out.get("code", 0) == 0
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
