#!/usr/bin/env python3
"""飞书开放平台最小客户端（标准库实现）。

用法示例：
    FEISHU_APP_ID=cli_xxx FEISHU_APP_SECRET=xxx python3 feishu_api.py token
    python3 feishu_api.py send-text --type chat_id --receive oc_xxx --text "日报已生成"
    python3 feishu_api.py doc-raw --url https://xxx.feishu.cn/docx/doxcnxxx
    python3 feishu_api.py bitable-records --url "https://xxx.feishu.cn/base/appxxx?table=tblxxx"
    python3 feishu_api.py webhook --hook https://open.feishu.cn/open-apis/bot/v2/hook/xxx --text hi

环境变量：FEISHU_APP_ID / FEISHU_APP_SECRET（必需，webhook 除外）。
令牌缓存：~/.cache/feishu_token.json（按 app_id 分键，过期前 5 分钟自动刷新）。
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import hmac
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

BASE = "https://open.feishu.cn/open-apis"
CACHE = Path.home() / ".cache" / "feishu_token.json"


def _request(url: str, *, method: str = "GET", body=None, token: str | None = None, form: bool = False):
    data = None
    headers = {"Content-Type": "application/json; charset=utf-8"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if body is not None:
        if form:
            data = urllib.parse.urlencode(body).encode()
            headers["Content-Type"] = "application/x-www-form-urlencoded"
        else:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


def get_token(force: bool = False) -> str:
    app_id = os.environ.get("FEISHU_APP_ID", "").strip()
    secret = os.environ.get("FEISHU_APP_SECRET", "").strip()
    if not app_id or not secret:
        sys.exit("缺少环境变量 FEISHU_APP_ID / FEISHU_APP_SECRET")
    cache = {}
    if CACHE.exists():
        try:
            cache = json.loads(CACHE.read_text())
        except (OSError, ValueError):
            cache = {}
    row = cache.get(app_id) or {}
    if not force and row.get("token") and row.get("expires_at", 0) > time.time() + 300:
        return row["token"]
    out = _request(f"{BASE}/auth/v3/tenant_access_token/internal", method="POST",
                   body={"app_id": app_id, "app_secret": secret})
    if out.get("code") != 0:
        sys.exit(f"取 token 失败: code={out.get('code')} msg={out.get('msg')}")
    token = out["tenant_access_token"]
    cache[app_id] = {"token": token, "expires_at": time.time() + int(out.get("expire", 7200))}
    CACHE.parent.mkdir(parents=True, exist_ok=True)
    CACHE.write_text(json.dumps(cache))
    CACHE.chmod(0o600)
    return token


def send_text(receive: str, receive_id_type: str, text: str):
    token = get_token()
    url = f"{BASE}/im/v1/messages?receive_id_type={urllib.parse.quote(receive_id_type)}"
    body = {"receive_id": receive, "msg_type": "text", "content": json.dumps({"text": text}, ensure_ascii=False)}
    return _request(url, method="POST", body=body, token=token)


def list_chats(page_size: int):
    return _request(f"{BASE}/im/v1/chats?page_size={int(page_size)}", token=get_token())


def _doc_id_from_url(value: str) -> tuple[str, str]:
    """Return (docx_document_id, obj_type). wiki links are resolved through the wiki API."""
    m = re.search(r"/(docx|docs|wiki|sheets|base)/([A-Za-z0-9_-]+)", value)
    if not m:
        return value.strip(), "docx"
    kind, token = m.group(1), m.group(2)
    if kind == "docx":
        return token, "docx"
    if kind == "wiki":
        out = _request(f"{BASE}/wiki/v2/spaces/get_node?token={urllib.parse.quote(token)}", token=get_token())
        node = (out.get("data") or {}).get("node") or {}
        obj_type = node.get("obj_type", "")
        obj_token = node.get("obj_token") or ""
        if node.get("obj_type") != "docx":
            sys.exit(f"wiki 节点类型为 {obj_type}，本脚本只处理 docx（obj_token={obj_token}）")
        return obj_token, "docx"
    sys.exit(f"不支持的链接类型 /{kind}/，仅支持 /docx/ 与 /wiki/：{value}")


def doc_raw(url_or_id: str):
    doc_id, _ = _doc_id_from_url(url_or_id)
    return _request(f"{BASE}/docx/v1/documents/{urllib.parse.quote(doc_id)}/raw_content", token=get_token())


def _bitable_from_url(value: str) -> tuple[str, str]:
    m = re.search(r"/base/([A-Za-z0-9_-]+)", value)
    token = m.group(1) if m else value.strip()
    q = urllib.parse.parse_qs(urllib.parse.urlparse(value).query)
    table = (q.get("table") or [""])[0]
    if not table:
        sys.exit("请用完整多维表格链接（需含 ?table=tblxxx）或提供 --table")
    return token, table


def bitable_records(url_or_token: str, table: str = "", page_size: int = 100):
    if "/" in url_or_token or "?" in url_or_token:
        app_token, table_id = _bitable_from_url(url_or_token)
    else:
        app_token, table_id = url_or_token, table
    if not table_id:
        sys.exit("缺少 table_id（链接里的 ?table=tblxxx 或 --table）")
    url = f"{BASE}/bitable/v1/apps/{urllib.parse.quote(app_token)}/tables/{urllib.parse.quote(table_id)}/records?page_size={int(page_size)}"
    return _request(url, token=get_token())


def webhook(hook: str, text: str, secret: str = ""):
    body = {"msg_type": "text", "content": {"text": text}}
    if secret:
        ts = str(int(time.time()))
        key = f"{ts}\n{secret}".encode()
        sign = base64.b64encode(hmac.new(key, b"", hashlib.sha256).digest()).decode()
        body.update({"timestamp": ts, "sign": sign})
    if not hook.startswith("http"):
        hook = f"https://open.feishu.cn/open-apis/bot/v2/hook/{hook}"
    return _request(hook, method="POST", body=body)


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="飞书开放平台最小客户端")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("token", help="取 tenant_access_token（缓存）").add_argument("--force", action="store_true")

    s = sub.add_parser("send-text", help="发送文本消息")
    s.add_argument("--type", default="chat_id", choices=["chat_id", "open_id", "user_id", "union_id", "email"])
    s.add_argument("--receive", required=True)
    s.add_argument("--text", required=True)

    s = sub.add_parser("list-chats", help="群列表")
    s.add_argument("--page-size", type=int, default=20)

    s = sub.add_parser("doc-raw", help="云文档纯文本")
    s.add_argument("--url", required=True)

    s = sub.add_parser("bitable-records", help="多维表格记录")
    s.add_argument("--url", required=True)
    s.add_argument("--table", default="")
    s.add_argument("--page-size", type=int, default=100)

    s = sub.add_parser("webhook", help="群机器人 webhook")
    s.add_argument("--hook", required=True, help="hook 完整地址或 hook_token")
    s.add_argument("--text", required=True)
    s.add_argument("--secret", default="", help="开启签名校验时的机器人 secret")

    a = p.parse_args(argv)
    if a.cmd == "token":
        tok = get_token(force=a.force)
        print(json.dumps({"code": 0, "token_prefix": f"{tok[:4]}…", "cached": str(CACHE)}, ensure_ascii=False))
        return 0
    if a.cmd == "send-text":
        out = send_text(a.receive, a.type, a.text)
    elif a.cmd == "list-chats":
        out = list_chats(a.page_size)
    elif a.cmd == "doc-raw":
        out = doc_raw(a.url)
    elif a.cmd == "bitable-records":
        out = bitable_records(a.url, a.table, a.page_size)
    else:
        out = webhook(a.hook, a.text, a.secret)
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if out.get("code", 0) == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
