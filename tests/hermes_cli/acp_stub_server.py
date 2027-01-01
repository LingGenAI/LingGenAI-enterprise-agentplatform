"""Stub ACP agent server: one scripted turn with a permission request (W18).

Reads newline-delimited JSON-RPC requests from stdin and answers initialize /
session/new / session/prompt. During session/prompt it FIRST raises a
``session/request_permission`` request (recorded into $PERM_LOG once
answered), then streams one agent_message_chunk, then resolves the prompt.
Env: $PERM_LOG (where the answered optionId lands), $PERM_KIND (the toolCall
kind in the permission request, default "execute").
"""

from __future__ import annotations

import json
import os
import sys


def send(payload: dict) -> None:
    sys.stdout.write(json.dumps(payload) + "\n")
    sys.stdout.flush()


def read() -> dict | None:
    for line in sys.stdin:
        line = line.strip()
        if line:
            try:
                return json.loads(line)
            except json.JSONDecodeError:
                continue
    return None


def main() -> None:
    kind = os.environ.get("PERM_KIND", "execute")
    while True:
        request = read()
        if request is None:
            return
        method = request.get("method")
        request_id = request.get("id")
        if method == "initialize":
            send(
                {
                    "jsonrpc": "2.0",
                    "id": request_id,
                    "result": {
                        "protocolVersion": 1,
                        "agentCapabilities": {},
                        "agentInfo": {"name": "stub", "version": "0"},
                        "authMethods": [],
                    },
                }
            )
        elif method == "session/new":
            send(
                {
                    "jsonrpc": "2.0",
                    "id": request_id,
                    "result": {"sessionId": "sess-1", "modes": []},
                }
            )
        elif method == "session/prompt":
            # 1) Ask for permission mid-run.
            send(
                {
                    "jsonrpc": "2.0",
                    "id": 9001,
                    "method": "session/request_permission",
                    "params": {
                        "sessionId": "sess-1",
                        "toolCall": {
                            "toolCallId": "perm-check-1",
                            "title": "rm -rf build",
                            "kind": kind,
                            "status": "pending",
                            "content": [],
                        },
                        "options": [
                            {"optionId": "allow_once", "kind": "allow_once", "name": "Allow once"},
                            {"optionId": "deny", "kind": "reject_once", "name": "Deny"},
                        ],
                    },
                }
            )
            answer = read()
            chosen = "?"
            if answer is not None:
                outcome = ((answer.get("result") or {}).get("outcome") or {})
                chosen = outcome.get("optionId", "?")
            log = os.environ.get("PERM_LOG")
            if log:
                with open(log, "a", encoding="utf-8") as handle:
                    handle.write(json.dumps({"optionId": chosen}) + "\n")
            # 2) Stream one text chunk, then finish the turn.
            send(
                {
                    "jsonrpc": "2.0",
                    "method": "session/update",
                    "params": {
                        "sessionId": "sess-1",
                        "update": {
                            "session_update": "agent_message_chunk",
                            "content": [{"type": "text", "text": "stub says ok"}],
                        },
                    },
                }
            )
            send(
                {
                    "jsonrpc": "2.0",
                    "id": request_id,
                    "result": {"stopReason": "end_turn"},
                }
            )
        else:
            send(
                {
                    "jsonrpc": "2.0",
                    "id": request_id,
                    "error": {"code": -32601, "message": f"unknown method {method}"},
                }
            )


if __name__ == "__main__":
    main()
