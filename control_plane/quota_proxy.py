"""Standalone quota-proxy between the credential pool and the LLM endpoint (D4).

Request path: authenticate the dashboard session (never client-claimed
identity) → strictest concurrency gate → check out a pool key → forward →
meter. The upstream call is an injectable transport so tests run offline;
streaming responses are refused explicitly rather than half-supported.
"""

from __future__ import annotations

import json
import logging
import sqlite3
import uuid
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Body, FastAPI, Header, HTTPException
from urllib.request import Request, urlopen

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


class QuotaProxy:
    def __init__(
        self,
        database: Database,
        cipher: CredentialCipher,
        *,
        upstream_url: str,
        provider: str,
        transport: Transport,
        license_service: LicenseService | None = None,
    ) -> None:
        self._database = database
        self._cipher = cipher
        self._upstream_url = upstream_url
        self._provider = provider
        self._transport = transport
        self._license = license_service or LicenseService(None)

    def handle(self, *, token: str, payload: dict, request_id: str) -> dict:
        user_id, org_id, model, credential_id, secret = self._admit(token, payload, request_id)
        try:
            response = self._transport(
                self._upstream_url,
                payload,
                {"Authorization": f"Bearer {secret}"},
            )
        except OSError as exc:
            self._settle(request_id, None)
            raise HTTPException(status_code=502, detail="upstream model endpoint failed") from exc
        self._settle(request_id, (user_id, org_id, model, credential_id, response))
        return response

    def _admit(self, token: str, payload: dict, request_id: str) -> tuple[str, str, str, str, str]:
        """Session auth first, then input checks, quota gate and pool checkout."""

        with self._database.connect() as conn, conn:
            row = verify_session(conn, token)
            if row is None:
                raise HTTPException(status_code=401, detail="unknown or expired session")
            try:
                self._license.enforce_login(conn)
            except LicenseError as exc:
                raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
            model = payload.get("model")
            if not isinstance(model, str) or not model:
                raise HTTPException(status_code=400, detail="model is required")
            if payload.get("stream"):
                raise HTTPException(
                    status_code=501,
                    detail="streaming is not supported by this proxy build yet",
                )
            user_id, org_id = row[1], row[5]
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
            return user_id, org_id, model, credential.credential_id, credential.secret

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
                    user_id, org_id, model, credential_id, response = outcome
                    try:
                        record_usage(
                            conn,
                            request_id=request_id,
                            org_id=org_id,
                            user_id=user_id,
                            model=model,
                            summary=extract_usage(response),
                            credential_id=credential_id,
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


def create_proxy_app(
    config: ControlPlaneConfig,
    *,
    upstream_url: str,
    provider: str = "openai",
    transport: Transport = urllib_transport,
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
    ) -> dict:
        token = (authorization or "").removeprefix("Bearer ").strip()
        if not token:
            raise HTTPException(status_code=401, detail="missing bearer token")
        request_id = x_request_id or f"req_{uuid.uuid4().hex}"
        return proxy.handle(token=token, payload=payload, request_id=request_id)

    return application


__all__ = ["QuotaProxy", "Transport", "create_proxy_app", "urllib_transport"]
