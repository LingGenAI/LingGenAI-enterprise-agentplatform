"""Standalone quota-proxy between the credential pool and the LLM endpoint (D4).

Request path: authenticate the dashboard session (never client-claimed
identity) → strictest concurrency gate → check out a pool key → forward →
meter. The upstream call is an injectable transport so tests run offline.

Streaming is a first-class path: the response body is proxied chunk by chunk
while the in-flight slot stays checked out, and metering happens when the
stream ends (provider usage when the upstream reports it, ``estimated``
otherwise). A client disconnect still releases the slot.
"""

from __future__ import annotations

import json
import logging
import sqlite3
import uuid
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Body, FastAPI, Header, HTTPException
from fastapi.responses import StreamingResponse
from urllib.request import Request, urlopen

from .agent_tokens import verify_agent_token
from .config import PRODUCT_NAME, VERSION, ControlPlaneConfig
from .credentials import CredentialCipher, PoolEmptyError, acquire_credential
from .database import Database
from .license import LicenseError, LicenseService
from .quota import (
    begin_request,
    check_concurrency,
    check_period_quota,
    clear_inflight,
    end_request,
)
from .sessions import verify_session
from .usage import extract_usage, record_usage

Transport = Callable[[str, dict, dict[str, str]], dict]
StreamTransport = Callable[[str, dict, dict[str, str]], Iterator[str]]
_UPSTREAM_TIMEOUT_SECONDS = 60

logger = logging.getLogger(__name__)


def urllib_transport(url: str, payload: dict, headers: dict[str, str]) -> dict:
    request = Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", **headers},
        method="POST",
    )
    with urlopen(request, timeout=_UPSTREAM_TIMEOUT_SECONDS) as response:
        return json.loads(response.read().decode("utf-8"))


def urllib_stream_transport(url: str, payload: dict, headers: dict[str, str]) -> Iterator[str]:
    """Yield the upstream SSE body line by line, exactly as it arrives."""

    request = Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", "Accept": "text/event-stream", **headers},
        method="POST",
    )
    with urlopen(request, timeout=_UPSTREAM_TIMEOUT_SECONDS) as response:
        for raw in response:
            yield raw.decode("utf-8", errors="replace")


class QuotaProxy:
    def __init__(
        self,
        database: Database,
        cipher: CredentialCipher,
        *,
        upstream_url: str,
        provider: str,
        transport: Transport,
        stream_transport: StreamTransport | None = None,
        license_service: LicenseService | None = None,
    ) -> None:
        self._database = database
        self._cipher = cipher
        self._upstream_url = upstream_url
        self._provider = provider
        self._transport = transport
        self._stream_transport = stream_transport or urllib_stream_transport
        self._license = license_service or LicenseService(None)

    def handle(self, *, token: str, payload: dict, request_id: str) -> dict:
        user_id, org_id, model, credential_id, secret, agent_id = self._admit(
            token, payload, request_id
        )
        try:
            response = self._transport(
                self._upstream_url,
                payload,
                {"Authorization": f"Bearer {secret}"},
            )
        except OSError as exc:
            self._settle(request_id, None)
            raise HTTPException(status_code=502, detail="upstream model endpoint failed") from exc
        self._settle(request_id, (user_id, org_id, model, credential_id, agent_id, response))
        return response

    def handle_stream(self, *, token: str, payload: dict, request_id: str) -> Iterator[str]:
        """Admit, then return a generator that proxies and meters one SSE stream."""

        user_id, org_id, model, credential_id, secret, agent_id = self._admit(
            token, payload, request_id
        )
        try:
            chunks = self._stream_transport(
                self._upstream_url,
                payload,
                {"Authorization": f"Bearer {secret}"},
            )
        except OSError as exc:
            self._settle(request_id, None)
            raise HTTPException(status_code=502, detail="upstream model endpoint failed") from exc
        return self._relay_stream(
            chunks, request_id, (user_id, org_id, model, credential_id, agent_id)
        )

    def _relay_stream(
        self, chunks: Iterator[str], request_id: str, identity: tuple[str, str, str, str, str | None]
    ) -> Iterator[str]:
        """Forward chunks verbatim, capture the last reported usage, always settle."""

        user_id, org_id, model, credential_id, agent_id = identity
        usage: dict = {}
        failed = False
        try:
            for chunk in chunks:
                usage = _track_stream_usage(chunk, usage)
                yield chunk
        except OSError:
            failed = True
            self._settle(request_id, None)
            logger.warning("upstream stream failed for request %s", request_id)
            raise
        finally:
            # GeneratorExit on client disconnect lands here too: the slot is
            # released and whatever usage was seen is metered. A failed
            # upstream stream is settled above without metering.
            if not failed:
                self._settle(
                    request_id,
                    (
                        user_id,
                        org_id,
                        model,
                        credential_id,
                        agent_id,
                        {"usage": usage},
                    ),
                )

    def _admit(
        self, token: str, payload: dict, request_id: str
    ) -> tuple[str, str, str, str, str, str | None]:
        """Session or agent-token auth, then input checks, quota gate, checkout.

        An ``agt_`` bearer is a machine credential (A1-1 gateway side): the
        request runs as the agent, quotas are judged against the agent's
        owner, and metering records ``agent_id``. Sessions behave exactly as
        before (``agent_id`` NULL).
        """

        with self._database.connect() as conn, conn:
            if token.startswith("agt_"):
                context = verify_agent_token(conn, token)
                if context is None:
                    raise HTTPException(
                        status_code=401, detail="unknown or expired agent token"
                    )
                agent_id = context.agent_id
                org_id = context.org_id
                # Quotas judge the accountable human (the agent's owner).
                row = conn.execute(
                    "SELECT owner_id FROM agents WHERE id = ?", (agent_id,)
                ).fetchone()
                user_id = row[0]
            else:
                row = verify_session(conn, token)
                if row is None:
                    raise HTTPException(
                        status_code=401,
                        detail="unknown or expired session or agent token",
                    )
                agent_id = None
                user_id, org_id = row[1], row[5]
            try:
                self._license.enforce_login(conn)
            except LicenseError as exc:
                raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
            model = payload.get("model")
            if not isinstance(model, str) or not model:
                raise HTTPException(status_code=400, detail="model is required")
            model = self._apply_period_quota(conn, user_id, payload, model)
            refusal = check_concurrency(conn, user_id)
            if refusal is not None:
                raise HTTPException(
                    status_code=429,
                    detail={
                        "error": "concurrency quota exceeded",
                        "scope": refusal.scope,
                        "limit": refusal.limit,
                        "current": refusal.current,
                        "usage_url": refusal.usage_url,
                    },
                )
            try:
                credential = acquire_credential(
                    conn, self._cipher, org_id=org_id, provider=self._provider
                )
            except PoolEmptyError as exc:
                raise HTTPException(status_code=503, detail=str(exc)) from exc
            begin_request(
                conn,
                request_id=request_id,
                org_id=org_id,
                user_id=user_id,
                model=model,
                credential_id=credential.credential_id,
            )
            return user_id, org_id, model, credential.credential_id, credential.secret, agent_id

    @staticmethod
    def _apply_period_quota(
        conn, user_id: str, payload: dict, model: str
    ) -> str:
        """Block over-quota requests, or rewrite the model for a degrade policy.

        The payload is updated in place so the forwarded body carries the
        degraded model and metering records what actually ran.
        """

        decision = check_period_quota(conn, user_id)
        if decision is None:
            return model
        if decision.action == "block":
            raise HTTPException(
                status_code=429,
                detail={
                    "error": "period quota exceeded",
                    "scope": decision.scope,
                    "period": decision.period,
                    "limit": decision.limit,
                    "current": decision.current,
                    "usage_url": decision.usage_url,
                },
            )
        if not decision.degrade_model:
            raise HTTPException(
                status_code=500,
                detail="degrade policy is missing a target model",
            )
        payload["model"] = decision.degrade_model
        return decision.degrade_model

    def _settle(self, request_id: str, outcome: tuple | None) -> None:
        """Always release the slot; meter completed responses when possible.

        Metering is fail-open with a loud reconciliation trail (R10.6, R5.7):
        a storage error never drops a finished upstream response, but the gap is
        logged and discoverable via ``usage.reconcile_credentials``. Admission
        control itself stays fail-closed — a broken gate never forwards.
        """

        try:
            with self._database.connect() as conn, conn:
                if outcome is not None:
                    user_id, org_id, model, credential_id, agent_id, response = outcome
                    try:
                        record_usage(
                            conn,
                            request_id=request_id,
                            org_id=org_id,
                            user_id=user_id,
                            model=model,
                            summary=extract_usage(response),
                            credential_id=credential_id,
                            agent_id=agent_id,
                        )
                    except sqlite3.Error:
                        logger.exception(
                            "metering failed for request %s (credential %s); "
                            "usage gap must be reconciled with the provider",
                            request_id,
                            credential_id,
                        )
                end_request(conn, request_id)
        except sqlite3.Error:
            logger.exception("failed to release in-flight slot for request %s", request_id)


def _track_stream_usage(chunk: str, usage: dict) -> dict:
    """Keep the newest provider-reported usage object seen on an SSE stream.

    OpenAI-compatible streams send usage either per chunk (``stream_options``)
    or in a final chunk before ``[DONE]``; anything unparseable is ignored, so
    a stream without usage meters as ``estimated`` rather than failing.
    """

    for line in chunk.splitlines():
        line = line.strip()
        if not line.startswith("data:"):
            continue
        data = line[len("data:"):].strip()
        if not data or data == "[DONE]":
            continue
        try:
            event = json.loads(data)
        except ValueError:
            continue
        if isinstance(event, dict) and isinstance(event.get("usage"), dict):
            usage = event["usage"]
    return usage


def create_proxy_app(
    config: ControlPlaneConfig,
    *,
    upstream_url: str,
    provider: str = "openai",
    transport: Transport = urllib_transport,
    stream_transport: StreamTransport | None = None,
    license_service: LicenseService | None = None,
) -> FastAPI:
    """Build the proxy without touching the database until startup."""

    database = Database(config.database_path)
    cipher = CredentialCipher.from_config(config.credential_encryption_key)
    if license_service is None:
        key_path = config.license_public_key_path
        key_pem = (
            Path(key_path).read_bytes()
            if key_path and Path(key_path).is_file()
            else None
        )
        license_service = LicenseService(key_pem)
    proxy = QuotaProxy(
        database,
        cipher,
        upstream_url=upstream_url,
        provider=provider,
        transport=transport,
        stream_transport=stream_transport,
        license_service=license_service,
    )

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        database.initialize()
        with database.connect() as conn, conn:
            clear_inflight(conn)
        yield

    application = FastAPI(
        title=f"{PRODUCT_NAME} quota-proxy",
        version=VERSION,
        lifespan=lifespan,
    )
    application.state.database = database
    application.state.proxy = proxy

    @application.get("/health")
    def health() -> dict[str, str]:
        try:
            database.check()
        except sqlite3.Error:
            raise HTTPException(status_code=503, detail="database unavailable") from None
        return {"status": "ok"}

    @application.post("/v1/chat/completions")
    def chat_completions(
        payload: dict = Body(...),
        authorization: str | None = Header(default=None),
        x_request_id: str | None = Header(default=None),
    ):
        token = (authorization or "").removeprefix("Bearer ").strip()
        if not token:
            raise HTTPException(status_code=401, detail="missing bearer token")
        request_id = x_request_id or f"req_{uuid.uuid4().hex}"
        if payload.get("stream"):
            return StreamingResponse(
                proxy.handle_stream(token=token, payload=payload, request_id=request_id),
                media_type="text/event-stream",
            )
        return proxy.handle(token=token, payload=payload, request_id=request_id)

    return application


__all__ = [
    "QuotaProxy",
    "StreamTransport",
    "Transport",
    "create_proxy_app",
    "urllib_stream_transport",
    "urllib_transport",
]
