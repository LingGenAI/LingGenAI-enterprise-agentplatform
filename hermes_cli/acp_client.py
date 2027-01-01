"""ACP client session with live policy-gated permission answers (W18).

Talks the Agent Client Protocol to an ACP agent server over stdio:
newline-delimited JSON-RPC 2.0 (ACP v1 framing — one JSON object per line).
Deliberately stdlib-only: the server side uses the optional ``acp`` SDK, but
a gated client must run wherever hermes_cli runs, optional extras included
or not. Protocol facts (option ids, the AllowedOutcome answer shape) come
from this repo's own server implementation (``acp_adapter/permissions.py``).

The one method that makes this worth having is ``session/request_permission``:
the server asks mid-run whether a dangerous tool call may proceed, and the
answer here is NOT a human at an editor — it is the org policy, evaluated
live via ``POST /policy/evaluate``. allow → pick ``allow_once``; ``ask``
(unapproved) / block / unreachable policy → deny. Fail-closed, always.
"""

from __future__ import annotations

import json
import os
import subprocess
import threading
from queue import Empty, Queue

from .control_plane_client import ControlPlaneError
from .policy_client import evaluate

#: JSON-RPC error codes we surface as AcpError with the server's message.
_PROTOCOL_VERSION = 1


class AcpError(Exception):
    """A session-level failure (transport, protocol, or server error)."""


def _allow_option(options: list[dict]) -> str | None:
    """The option id policy-allow would choose, if one exists."""

    for option in options:
        if option.get("optionId") == "allow_once":
            return "allow_once"
    for option in options:
        option_id = option.get("optionId", "")
        if isinstance(option_id, str) and option_id.startswith("allow"):
            return option_id
    return None


def _deny_option(options: list[dict]) -> str | None:
    for option in options:
        if option.get("optionId") == "deny":
            return "deny"
    for option in options:
        option_id = option.get("optionId", "")
        if isinstance(option_id, str) and option_id.startswith("deny"):
            return option_id
    return None


class AcpAgentSession:
    """One gated conversation with an ACP agent server subprocess."""

    def __init__(
        self,
        argv: list[str],
        *,
        control_plane_url: str | None = None,
        agent_token: str | None = None,
        cwd: str | None = None,
    ) -> None:
        self._argv = argv
        self._url = control_plane_url
        self._token = agent_token
        self._cwd = cwd
        self._proc: subprocess.Popen | None = None
        self._inbox: Queue = Queue()
        self._reader: threading.Thread | None = None
        self._next_id = 1
        self.session_id: str | None = None
        self.permission_log: list[dict] = []

    # ── lifecycle ───────────────────────────────────────────────────────

    def __enter__(self) -> AcpAgentSession:
        self.start()
        return self

    def __exit__(self, *_exc) -> None:
        self.close()

    def start(self) -> None:
        try:
            self._proc = subprocess.Popen(
                self._argv,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                encoding="utf-8",
                cwd=self._cwd,
            )
        except OSError as exc:
            raise AcpError(f"cannot start ACP agent: {exc}") from exc
        self._reader = threading.Thread(
            target=self._read_pump, name="acp-client-reader", daemon=True
        )
        self._reader.start()

    def close(self) -> None:
        if self._proc is None:
            return
        if self._proc.poll() is None:
            try:
                if self._proc.stdin is not None:
                    self._proc.stdin.close()
            except OSError:
                pass
            try:
                self._proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self._proc.kill()
                self._proc.wait()
        else:  # already dead: drain the pump
            self._inbox.put(None)
        self._proc = None

    def _read_pump(self) -> None:
        assert self._proc is not None and self._proc.stdout is not None
        # iter(readline, "") not "for line in": the latter block-buffers via
        # readahead and a few short JSON lines would never surface.
        for line in iter(self._proc.stdout.readline, ""):
            line = line.strip()
            if not line:
                continue
            try:
                self._inbox.put(json.loads(line))
            except json.JSONDecodeError:
                continue  # a non-protocol line never kills the session
        self._inbox.put(None)

    # ── JSON-RPC plumbing ───────────────────────────────────────────────

    def _send(self, payload: dict) -> None:
        if self._proc is None or self._proc.stdin is None:
            raise AcpError("session is not running")
        try:
            self._proc.stdin.write(json.dumps(payload) + "\n")
            self._proc.stdin.flush()
        except OSError as exc:
            raise AcpError(f"ACP agent pipe broke: {exc}") from exc

    def _next_request(self, method: str, params: dict) -> tuple[int, dict]:
        request_id = self._next_id
        self._next_id += 1
        self._send({"jsonrpc": "2.0", "id": request_id, "method": method, "params": params})
        return request_id, self._wait_result(request_id)

    def _wait_result(self, request_id: int, timeout_s: float = 600.0) -> dict:
        """Wait for the response with this id, answering server requests on the way."""

        while True:
            try:
                message = self._inbox.get(timeout=timeout_s)
            except Empty as exc:
                raise AcpError(f"timed out waiting for response to request {request_id}") from exc
            if message is None:
                raise AcpError("ACP agent closed the connection")
            if message.get("id") == request_id and (
                "result" in message or "error" in message
            ):
                if "error" in message:
                    error = message["error"]
                    raise AcpError(
                        f"ACP server error {error.get('code')}: {error.get('message')}"
                    )
                return message.get("result") or {}
            # A server→client request (e.g. request_permission) or a
            # notification (session/update): answer or stash it.
            self._handle_inbound(message)

    def _handle_inbound(self, message: dict) -> None:
        if "id" in message and "method" in message:
            self._answer_server_request(message)
        # Notifications (no id) are consumed by _wait_result's caller via
        # drain_updates(); anything else is dropped.

    def _answer_server_request(self, message: dict) -> None:
        method = message.get("method")
        request_id = message["id"]
        if method == "session/request_permission":
            outcome_option = self._policy_answer(message.get("params") or {})
            self._send(
                {
                    "jsonrpc": "2.0",
                    "id": request_id,
                    "result": {
                        "outcome": {"outcome": "selected", "optionId": outcome_option}
                    },
                }
            )
            return
        # Unknown server request: a protocol-level "method not found" error.
        self._send(
            {
                "jsonrpc": "2.0",
                "id": request_id,
                "error": {"code": -32601, "message": f"method not found: {method}"},
            }
        )

    # ── policy gate ──────────────────────────────────────────────────────

    def _policy_answer(self, params: dict) -> str:
        tool_call = params.get("toolCall") or {}
        options = params.get("options") or []
        kind = tool_call.get("kind") or "execute"
        deny = _deny_option(options) or ""
        entry = {"kind": kind, "title": tool_call.get("title"), "outcome": "deny"}
        if self._url and self._token:
            try:
                decision = evaluate(self._url, self._token, f"tool.{kind}")
                if decision.get("effect") == "allow":
                    chosen = _allow_option(options)
                    if chosen:
                        entry["outcome"] = chosen
                        self.permission_log.append(entry)
                        return chosen
                # ask (unapproved) / block / unknown option set: deny.
            except ControlPlaneError:
                pass  # unreachable policy never widens the gate
        self.permission_log.append(entry)
        return deny

    # ── session API ─────────────────────────────────────────────────────

    def initialize(self, client_name: str = "linggen-gate") -> dict:
        _, result = self._next_request(
            "initialize",
            {
                "protocolVersion": _PROTOCOL_VERSION,
                "clientCapabilities": {},
                "clientInfo": {"name": client_name, "version": "0.1"},
            },
        )
        return result

    def new_session(self, prompt: str, cwd: str | None = None) -> str:
        """Open a session; ACP 0.9 REQUIRES ``cwd`` AND ``mcpServers`` in
        session/new params (NewSessionRequest: mcp_servers has no default) —
        the real server rejects the request without them (the W18 stub never
        checked, which is exactly why the real end-to-end matters)."""

        _, result = self._next_request(
            "session/new",
            {
                "cwd": cwd or os.getcwd(),
                "mcpServers": [],
                "prompt": [{"type": "text", "text": prompt}],
            },
        )
        self.session_id = result.get("sessionId") or ""
        return self.session_id

    def send(self, prompt: str, timeout_s: float = 600.0) -> dict:
        """One full turn: prompt the session, gather streamed text, return the tail."""

        if not self.session_id:
            self.new_session(prompt)
        chunks: list[str] = []
        request_id = self._next_id
        self._next_id += 1
        self._send(
            {
                "jsonrpc": "2.0",
                "id": request_id,
                "method": "session/prompt",
                "params": {
                    "sessionId": self.session_id,
                    "prompt": [{"type": "text", "text": prompt}],
                },
            }
        )
        while True:
            try:
                message = self._inbox.get(timeout=timeout_s)
            except Empty as exc:
                raise AcpError("timed out waiting for the turn to finish") from exc
            if message is None:
                raise AcpError("ACP agent closed the connection mid-turn")
            if message.get("id") == request_id and (
                "result" in message or "error" in message
            ):
                if "error" in message:
                    error = message["error"]
                    raise AcpError(
                        f"ACP server error {error.get('code')}: {error.get('message')}"
                    )
                return {
                    "stopReason": (message.get("result") or {}).get("stopReason"),
                    "text": "".join(chunks),
                    "session_id": self.session_id,
                }
            if "method" in message and "id" not in message:
                self._collect_update(message, chunks)
            elif "method" in message:
                self._answer_server_request(message)

    def _collect_update(self, message: dict, chunks: list[str]) -> None:
        update = (message.get("params") or {}).get("update") or {}
        # The real server serializes with camelCase aliases ("sessionUpdate");
        # the W18 stub spoke snake_case. Accept both — the wire is the truth.
        kind = update.get("sessionUpdate") or update.get("session_update")
        if kind != "agent_message_chunk":
            return
        content = update.get("content")
        # The real server sends ONE block per chunk (an object); the protocol
        # schema also allows a list. Accept both shapes.
        blocks = content if isinstance(content, list) else [content] if content else []
        for block in blocks:
            if isinstance(block, dict):
                text = block.get("text")
                if isinstance(text, str):
                    chunks.append(text)
            elif isinstance(block, str):
                chunks.append(block)


__all__ = ["AcpAgentSession", "AcpError"]
