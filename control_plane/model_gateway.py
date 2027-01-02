"""Enterprise model gateway: OpenAI-compatible endpoint over the model catalog.

Request path: bearer auth (dashboard session or personal access token) → license
gate → ``agent.use`` permission → org-scoped
catalog resolution (active entries only) → period quota (block, or degrade whose
target must itself be an active catalog entry) → strictest concurrency gate →
credential-pool checkout keyed by the model's provider (the caller's personal key
wins over the shared org pool) → forward to the model's
upstream URL with the upstream model id → meter → settle.

``GET /v1/models`` is the distribution surface: it lists the caller's org active
catalog entries in the OpenAI list format so clients (desktop app, any
OpenAI-compatible SDK) discover exactly what this org may call.

Streaming (``stream: true``) is relayed as SSE. The relay requests
``stream_options.include_usage`` so the provider-reported usage in the final
chunk is metered; a stream that ends without usage is recorded as estimated.
"""

from __future__ import annotations

import json
import logging
import sqlite3
import uuid
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from typing import Protocol
from urllib.request import Request, urlopen

from fastapi import Body, FastAPI, Header, HTTPException
from fastapi.responses import StreamingResponse
from starlette.concurrency import run_in_threadpool

from .config import ControlPlaneConfig
from .credentials import CredentialCipher, PoolEmptyError, acquire_credential
from .resource_grants import has_grant
from .database import Database
from .license import LicenseError, LicenseService
from .model_catalog import (
    ModelEntry,
    is_visible_to,
    list_active_models,
    resolve_active_model,
    user_role_ids,
)
from .quota import begin_request, check_concurrency, check_period_quota, end_request
from .rbac import has_permission
from .service_accounts import GATEWAY_READ_SCOPES
from .tokens import verify_gateway_token
from .usage import UsageSummary, extract_usage, record_usage

SyncTransport = Callable[[str, dict, dict[str, str]], dict]
_UPSTREAM_TIMEOUT_SECONDS = 60
_STREAM_READ_TIMEOUT_SECONDS = 300.0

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


class UpstreamStream(Protocol):
    """One open upstream streaming response (SSE bytes)."""

    status_code: int

    def aiter_bytes(self) -> AsyncIterator[bytes]: ...

    async def read(self) -> bytes: ...

    async def aclose(self) -> None: ...


class StreamOpener(Protocol):
    async def open(
        self, url: str, payload: dict, headers: dict[str, str]
    ) -> UpstreamStream: ...


class _HttpxUpstreamStream:
    def __init__(self, client, response) -> None:
        self._client = client
        self._response = response
        self.status_code = response.status_code

    def aiter_bytes(self) -> AsyncIterator[bytes]:
        return self._response.aiter_bytes()

    async def read(self) -> bytes:
        return await self._response.aread()

    async def aclose(self) -> None:
        try:
            await self._response.aclose()
        finally:
            await self._client.aclose()


class HttpxStreamOpener:
    """Open the upstream SSE stream with httpx (imported lazily)."""

    async def open(
        self, url: str, payload: dict, headers: dict[str, str]
    ) -> UpstreamStream:
        import httpx

        timeout = httpx.Timeout(_UPSTREAM_TIMEOUT_SECONDS, read=_STREAM_READ_TIMEOUT_SECONDS)
        client = httpx.AsyncClient(timeout=timeout)
        try:
            request = client.build_request(
                "POST",
                url,
                json=payload,
                headers={"Content-Type": "application/json", **headers},
            )
            response = await client.send(request, stream=True)
        except Exception:
            await client.aclose()
            raise
        return _HttpxUpstreamStream(client, response)


def _stream_usage(line: str) -> UsageSummary | None:
    """Provider-reported usage carried by an SSE ``data:`` chunk, if any."""

    stripped = line.strip()
    if not stripped.startswith("data:"):
        return None
    data = stripped[len("data:"):].strip()
    if not data or data == "[DONE]":
        return None
    try:
        chunk = json.loads(data)
    except ValueError:
        return None
    usage = chunk.get("usage") if isinstance(chunk, dict) else None
    if isinstance(usage, dict) and "prompt_tokens" in usage and "completion_tokens" in usage:
        return UsageSummary(
            input_tokens=int(usage.get("prompt_tokens") or 0),
            output_tokens=int(usage.get("completion_tokens") or 0),
            tool_calls=0,
            usage_source="provider",
            estimated=False,
        )
    return None


def _estimated_usage() -> UsageSummary:
    return UsageSummary(0, 0, 0, "estimated", True)


@dataclass(frozen=True, slots=True)
class Admission:
    """An admitted gateway call: which identity, which catalog model, which key."""

    request_id: str
    user_id: str
    org_id: str
    model: ModelEntry
    credential_id: str
    secret: str


def _period_refusal(decision) -> HTTPException:
    return HTTPException(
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


def _concurrency_refusal(refusal) -> HTTPException:
    return HTTPException(
        status_code=429,
        detail={
            "error": "concurrency quota exceeded",
            "scope": refusal.scope,
            "limit": refusal.limit,
            "current": refusal.current,
            "usage_url": refusal.usage_url,
        },
    )


class ModelGateway:
    def __init__(
        self,
        database: Database,
        settings: ControlPlaneConfig,
        *,
        license_service: LicenseService | None = None,
        transport: SyncTransport = urllib_transport,
        stream_opener: StreamOpener | None = None,
    ) -> None:
        self._database = database
        self._settings = settings
        self._license = license_service or LicenseService(None)
        self._transport = transport
        self._stream_opener = stream_opener or HttpxStreamOpener()

    # -- distribution -----------------------------------------------------

    def available_models(self, token: str) -> list[ModelEntry]:
        with self._database.connect() as conn, conn:
            row = verify_gateway_token(
                conn, token, require_any=GATEWAY_READ_SCOPES
            )
            if row is None:
                raise HTTPException(status_code=401, detail="unknown or expired session")
            if not has_permission(conn, row[1], "agent.use"):
                raise HTTPException(status_code=403, detail="agent.use is required")
            role_ids = user_role_ids(conn, row[1])
            return [
                entry
                for entry in list_active_models(conn, row[5])
                if entry.kind == "chat"
                and (
                is_visible_to(entry, role_ids)
                or has_grant(
                    conn,
                    org_id=row[5],
                    resource_type="model",
                    resource_id=entry.id,
                    user_id=row[1],
                ))
            ]

    # -- admission --------------------------------------------------------

    def admit(self, *, token: str, payload: dict, request_id: str) -> Admission:
        with self._database.connect() as conn, conn:
            row = verify_gateway_token(conn, token)
            if row is None:
                raise HTTPException(status_code=401, detail="unknown or expired session")
            try:
                self._license.enforce_login(conn)
            except LicenseError as exc:
                raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
            user_id, org_id = row[1], row[5]
            if not has_permission(conn, user_id, "agent.use"):
                raise HTTPException(status_code=403, detail="agent.use is required")
            requested = payload.get("model")
            if not isinstance(requested, str) or not requested:
                raise HTTPException(status_code=400, detail="model is required")
            role_ids = user_role_ids(conn, user_id)
            entry = resolve_active_model(conn, org_id, requested)
            if entry is None or entry.kind != "chat" or not (
                is_visible_to(entry, role_ids)
                or has_grant(
                    conn,
                    org_id=org_id,
                    resource_type="model",
                    resource_id=entry.id,
                    user_id=user_id,
                )
            ):
                raise HTTPException(
                    status_code=404,
                    detail=f"model is not available in this organization: {requested}",
                )
            decision = check_period_quota(conn, user_id)
            if decision is not None:
                if decision.action == "block":
                    raise _period_refusal(decision)
                if not decision.degrade_model:
                    raise HTTPException(
                        status_code=500, detail="degrade policy is missing a target model"
                    )
                target = resolve_active_model(conn, org_id, decision.degrade_model)
                if target is None or target.kind != "chat":
                    raise HTTPException(
                        status_code=500,
                        detail="degrade policy is missing a target model",
                    )
                if not (
                    is_visible_to(target, role_ids)
                    or has_grant(
                        conn,
                        org_id=org_id,
                        resource_type="model",
                        resource_id=target.id,
                        user_id=user_id,
                    )
                ):
                    raise HTTPException(
                        status_code=500,
                        detail="degrade policy target model is not visible to this user",
                    )
                entry = target
            refusal = check_concurrency(conn, user_id)
            if refusal is not None:
                raise _concurrency_refusal(refusal)
            try:
                cipher = CredentialCipher.from_config(
                    self._settings.credential_encryption_key
                )
            except ValueError as exc:
                raise HTTPException(status_code=503, detail=str(exc)) from exc
            try:
                credential = acquire_credential(
                    conn,
                    cipher,
                    org_id=org_id,
                    provider=entry.provider,
                    user_id=user_id,
                )
            except PoolEmptyError as exc:
                raise HTTPException(status_code=503, detail=str(exc)) from exc
            begin_request(
                conn,
                request_id=request_id,
                org_id=org_id,
                user_id=user_id,
                model=entry.name,
                credential_id=credential.credential_id,
            )
            return Admission(
                request_id=request_id,
                user_id=user_id,
                org_id=org_id,
                model=entry,
                credential_id=credential.credential_id,
                secret=credential.secret,
            )

    # -- forwarding -------------------------------------------------------

    def complete(self, admission: Admission, payload: dict) -> dict:
        forward = {**payload, "model": admission.model.upstream_model}
        headers = {"Authorization": f"Bearer {admission.secret}"}
        try:
            response = self._transport(admission.model.upstream_url, forward, headers)
        except (OSError, ValueError) as exc:
            self._settle(admission, None)
            raise HTTPException(status_code=502, detail="upstream model endpoint failed") from exc
        self._settle(admission, extract_usage(response))
        return response

    async def stream(self, admission: Admission, payload: dict) -> StreamingResponse:
        forward = {**payload, "model": admission.model.upstream_model}
        options = dict(forward.get("stream_options") or {})
        options.setdefault("include_usage", True)
        forward["stream_options"] = options
        headers = {
            "Authorization": f"Bearer {admission.secret}",
            "Accept": "text/event-stream",
        }
        try:
            upstream = await self._stream_opener.open(
                admission.model.upstream_url, forward, headers
            )
        except Exception:  # opener failure happens before any byte -> a plain 502
            self._settle(admission, None)
            raise HTTPException(status_code=502, detail="upstream model endpoint failed") from None
        if upstream.status_code >= 400:
            await upstream.read()
            await upstream.aclose()
            self._settle(admission, None)
            raise HTTPException(
                status_code=502,
                detail=f"upstream model endpoint failed (status {upstream.status_code})",
            )
        return StreamingResponse(
            self._relay(admission, upstream),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache"},
        )

    async def _relay(
        self, admission: Admission, upstream: UpstreamStream
    ) -> AsyncIterator[bytes]:
        usage: UsageSummary | None = None
        buffer = ""
        try:
            async for chunk in upstream.aiter_bytes():
                buffer += chunk.decode("utf-8", errors="replace")
                while "\n" in buffer:
                    line, buffer = buffer.split("\n", 1)
                    parsed = _stream_usage(line)
                    if parsed is not None:
                        usage = parsed
                yield chunk
        finally:
            try:
                await upstream.aclose()
            except Exception:
                logger.exception("failed to close upstream stream for request %s", admission.request_id)
            self._settle(admission, usage if usage is not None else _estimated_usage())

    def _settle(self, admission: Admission, summary: UsageSummary | None) -> None:
        """Always release the slot; meter when a summary was produced (fail-open)."""

        try:
            with self._database.connect() as conn, conn:
                if summary is not None:
                    try:
                        record_usage(
                            conn,
                            request_id=admission.request_id,
                            org_id=admission.org_id,
                            user_id=admission.user_id,
                            model=admission.model.name,
                            summary=summary,
                            credential_id=admission.credential_id,
                        )
                    except sqlite3.Error:
                        logger.exception(
                            "metering failed for request %s (credential %s); "
                            "usage gap must be reconciled with the provider",
                            admission.request_id,
                            admission.credential_id,
                        )
                end_request(conn, admission.request_id)
        except sqlite3.Error:
            logger.exception(
                "failed to release in-flight slot for request %s", admission.request_id
            )


def _bearer(authorization: str | None) -> str:
    token = (authorization or "").removeprefix("Bearer ").strip()
    if not token:
        raise HTTPException(status_code=401, detail="missing bearer token")
    return token


def register_gateway_routes(
    application: FastAPI,
    database: Database,
    settings: ControlPlaneConfig,
    *,
    license_service: LicenseService | None = None,
    transport: SyncTransport | None = None,
    stream_opener: StreamOpener | None = None,
) -> ModelGateway:
    gateway = ModelGateway(
        database,
        settings,
        license_service=license_service,
        transport=transport or urllib_transport,
        stream_opener=stream_opener,
    )
    application.state.model_gateway = gateway

    @application.get("/v1/models")
    def gateway_models(authorization: str | None = Header(default=None)) -> dict:
        entries = gateway.available_models(_bearer(authorization))
        return {
            "object": "list",
            "data": [
                {
                    "id": entry.name,
                    "object": "model",
                    "owned_by": entry.provider,
                    "display_name": entry.display_name,
                }
                for entry in entries
            ],
        }

    @application.post("/v1/chat/completions", response_model=None)
    async def gateway_chat_completions(
        payload: dict = Body(...),
        authorization: str | None = Header(default=None),
        x_request_id: str | None = Header(default=None),
    ):
        token = _bearer(authorization)
        request_id = x_request_id or f"req_{uuid.uuid4().hex}"
        admission = await run_in_threadpool(
            gateway.admit, token=token, payload=payload, request_id=request_id
        )
        if payload.get("stream"):
            return await gateway.stream(admission, payload)
        return await run_in_threadpool(gateway.complete, admission, payload)

    return gateway


__all__ = [
    "Admission",
    "HttpxStreamOpener",
    "ModelGateway",
    "StreamOpener",
    "SyncTransport",
    "UpstreamStream",
    "register_gateway_routes",
    "urllib_transport",
]
