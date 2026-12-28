#!/usr/bin/env python3
"""企业微信最小客户端（标准库实现）。

用法示例：
    WECOM_CORP_ID=ww... WECOM_CORP_SECRET=xxx WECOM_AGENT_ID=1000002 python3 wecom_api.py token
    python3 wecom_api.py send-text --to "zhangsan|lisi" --text "日报已生成"
    python3 wecom_api.py users --department-id 1
    python3 wecom_api.py webhook --key <key或完整地址> --text "报警：..."

环境变量：WECOM_CORP_ID / WECOM_CORP_SECRET / WECOM_AGENT_ID（webhook 除外）。
令牌缓存：~/.cache/wecom_token.json（按 corpid 分键，过期前 5 分钟自动刷新）。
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

BASE = "https://qyapi.weixin.qq.com/cgi-bin"
CACHE = Path.home() / ".cache" / "wecom_token.json"


def _request(url: str, *, method: str = "GET", body=None):
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    headers = {"Content-Type": "application/json; charset=utf-8"}
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


def get_token(force: bool = False) -> str:
    corpid = os.environ.get("WECOM_CORP_ID", "").strip()
    secret = os.environ.get("WECOM_CORP_SECRET", "").strip()
    if not corpid or not secret:
        sys.exit("缺少环境变量 WECOM_CORP_ID / WECOM_CORP_SECRET")
    cache = {}
    if CACHE.exists():
        try:
            cache = json.loads(CACHE.read_text())
        except (OSError, ValueError):
            cache = {}
    row = cache.get(corpid) or {}
    if not force and row.get("token") and row.get("expires_at", 0) > time.time() + 300:
        return row["token"]
    out = _request(f"{BASE}/gettoken?corpid={urllib.parse.quote(corpid)}&corpsecret={urllib.parse.quote(secret)}")
    if out.get("errcode") != 0:
        sys.exit(f"取 token 失败: errcode={out.get('errcode')} errmsg={out.get('errmsg')}")
    token = out["access_token"]
    cache[corpid] = {"token": token, "expires_at": time.time() + int(out.get("expires_in", 7200))}
    CACHE.parent.mkdir(parents=True, exist_ok=True)
    CACHE.write_text(json.dumps(cache))
    CACHE.chmod(0o600)
    return token


def send_text(to: str, text: str, agent_id: str, msgtype: str = "text"):
    token = get_token()
    if msgtype == "markdown":
        payload = {"msgtype": "markdown", "markdown": {"content": text}}
    else:
        payload = {"msgtype": "text", "text": {"content": text}}
    payload.update({"touser": to, "agentid": int(agent_id)})
    return _request(f"{BASE}/message/send?access_token={urllib.parse.quote(token)}", method="POST", body=payload)


def departments():
    return _request(f"{BASE}/department/list?access_token={urllib.parse.quote(get_token())}")


def users(department_id: str):
    url = f"{BASE}/user/list?access_token={urllib.parse.quote(get_token())}&department_id={urllib.parse.quote(str(department_id))}"
    return _request(url)


def webhook(key: str, text: str, markdown: bool = False):
    if key.startswith("http"):
        url = key
    else:
        url = f"{BASE}/webhook/send?key={urllib.parse.quote(key)}"
    if markdown:
        body = {"msgtype": "markdown", "markdown": {"content": text}}
    else:
        body = {"msgtype": "text", "text": {"content": text}}
    return _request(url, method="POST", body=body)


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="企业微信最小客户端")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("token", help="取 access_token（缓存）").add_argument("--force", action="store_true")

    s = sub.add_parser("send-text", help="发应用消息")
    g = s.add_mutually_exclusive_group(required=True)
    g.add_argument("--to", help="UserID，用 | 分隔")
    g.add_argument("--all", action="store_true", help="发给应用可见范围内全员 (@all)")
    s.add_argument("--text", required=True)
    s.add_argument("--agent-id", default=os.environ.get("WECOM_AGENT_ID", ""))
    s.add_argument("--markdown", action="store_true")

    sub.add_parser("departments", help="部门列表")

    s = sub.add_parser("users", help="部门成员列表")
    s.add_argument("--department-id", default="1")

    s = sub.add_parser("webhook", help="群机器人 webhook")
    s.add_argument("--key", required=True, help="webhook 的 key 或完整地址")
    s.add_argument("--text", required=True)
    s.add_argument("--markdown", action="store_true")

    a = p.parse_args(argv)
    if a.cmd == "token":
        tok = get_token(force=a.force)
        print(json.dumps({"errcode": 0, "token_prefix": f"{tok[:6]}…", "cached": str(CACHE)}, ensure_ascii=False))
        return 0
    if a.cmd == "send-text":
        if not a.agent_id:
            sys.exit("缺少 --agent-id 或环境变量 WECOM_AGENT_ID")
        out = send_text("@all" if a.all else a.to, a.text, a.agent_id, "markdown" if a.markdown else "text")
    elif a.cmd == "departments":
        out = departments()
    elif a.cmd == "users":
        out = users(a.department_id)
    else:
        out = webhook(a.key, a.text, a.markdown)
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if out.get("errcode", 0) == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
