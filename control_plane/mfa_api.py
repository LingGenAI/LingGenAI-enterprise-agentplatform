"""Self-service TOTP enrollment routes (V1.1 B4): ``/me/totp`` under the dashboard session.

* ``GET /me/totp`` → ``{"enabled": bool, "pending": bool}``
* ``POST /me/totp/enroll`` → new pending secret: ``{"secret", "otpauth_uri", "issuer", "account"}``
  (the secret is shown once at enrollment; the database keeps only its Fernet ciphertext)
* ``POST /me/totp/verify`` ``{"code"}`` → confirms the pending enrollment, activates TOTP
* ``POST /me/totp/disable`` ``{"code"}`` → proves possession with a current code, then removes it

Sessions only (``authenticated_user``): PATs cannot manage a user's second factor.
Once active, every local or LDAP login for that user requires ``otp`` — enforced in
``AuthService._verify_second_factor`` with step-replay rejection.
"""

from __future__ import annotations

from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel

from . import totp
from .audit import record_event
from .auth import AuthError, AuthService
from .database import Database
from .http_common import authenticated_user


class TotpCodeInput(BaseModel):
    code: str


def register_mfa_routes(application: FastAPI, database: Database, auth: AuthService) -> None:
    def _cipher():
        try:
            return auth.totp_cipher()
        except AuthError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

    def _username(conn, user_id: str) -> str:
        row = conn.execute("SELECT username FROM users WHERE id = ?", (user_id,)).fetchone()
        return row[0] if row else user_id

    @application.get("/me/totp")
    def my_totp_status(authorization: str | None = Header(default=None)) -> dict:
        with database.connect() as conn:
            actor = authenticated_user(conn, authorization)
            record = totp.totp_status(conn, actor[1])
            return {
                "enabled": bool(record and record.status == "active"),
                "pending": bool(record and record.status == "pending"),
            }

    @application.post("/me/totp/enroll")
    def my_totp_enroll(authorization: str | None = Header(default=None)) -> dict:
        cipher = _cipher()
        with database.connect() as conn, conn:
            actor = authenticated_user(conn, authorization)
            try:
                secret = totp.begin_enrollment(
                    conn, cipher=cipher, org_id=actor[5], user_id=actor[1]
                )
            except totp.TotpError as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from exc
            account = _username(conn, actor[1])
            return {
                "secret": secret,
                "otpauth_uri": totp.otpauth_uri(secret, account=account),
                "issuer": totp.ISSUER,
                "account": account,
            }

    @application.post("/me/totp/verify")
    def my_totp_verify(
        body: TotpCodeInput, authorization: str | None = Header(default=None)
    ) -> dict:
        cipher = _cipher()
        with database.connect() as conn, conn:
            actor = authenticated_user(conn, authorization)
            if not totp.confirm_enrollment(conn, cipher=cipher, user_id=actor[1], code=body.code):
                raise HTTPException(
                    status_code=400, detail="没有待确认的动态口令密钥，或验证码不正确"
                )
            record_event(
                conn,
                action="totp.enable",
                actor_id=actor[1],
                org_id=actor[5],
                target=actor[1],
                detail={},
            )
            return {"enabled": True}

    @application.post("/me/totp/disable")
    def my_totp_disable(
        body: TotpCodeInput, authorization: str | None = Header(default=None)
    ) -> dict:
        cipher = _cipher()
        with database.connect() as conn, conn:
            actor = authenticated_user(conn, authorization)
            if not totp.disable(conn, cipher=cipher, user_id=actor[1], code=body.code):
                raise HTTPException(status_code=400, detail="动态验证码不正确")
            record_event(
                conn,
                action="totp.disable",
                actor_id=actor[1],
                org_id=actor[5],
                target=actor[1],
                detail={},
            )
            return {"enabled": False}


__all__ = ["register_mfa_routes"]
