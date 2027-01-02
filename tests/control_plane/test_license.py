"""Product-side license activation, trial/grace phases and seat gating (R8)."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from fastapi.testclient import TestClient

from control_plane import ControlPlaneConfig, Database, create_app
from control_plane.auth import AuthError, AuthService
from control_plane.license import LicenseError, LicenseService
from control_plane.rbac import assign_role, create_organization, create_user
from control_plane.security import hash_password
from tools.license_issuer.document import build_document, sign_document


@pytest.fixture
def database(tmp_path: Path) -> Database:
    store = Database(tmp_path / "control-plane.db")
    store.initialize()
    return store


@pytest.fixture
def vendor_key() -> Ed25519PrivateKey:
    return Ed25519PrivateKey.generate()


def _service(vendor_key: Ed25519PrivateKey, **overrides) -> LicenseService:
    pem = vendor_key.public_key().public_bytes(Encoding.PEM, PublicFormat.SubjectPublicKeyInfo)
    return LicenseService(pem, **overrides)


def _signed_license(vendor_key: Ed25519PrivateKey, *, seats: int = 5, expires_on: date | None = None) -> dict:
    if expires_on is None:
        document = build_document(customer="Acme", seats=seats)
    else:
        # 直接给定到期日构造文档（厂商 CLI 的 days 校验不适用于历史许可场景）。
        from tools.license_issuer.document import LicenseDocument, new_serial_no

        document = LicenseDocument(
            serial_no=new_serial_no(),
            customer="Acme",
            seats=seats,
            edition="standard",
            issued_at=(expires_on - timedelta(days=365)).isoformat(),
            expires_at=expires_on.isoformat(),
        )
    return sign_document(document, vendor_key)


def test_activation_verifies_signature_and_records_audit(database: Database, vendor_key) -> None:
    service = _service(vendor_key)
    with database.connect() as conn, conn:
        document = service.activate(conn, _signed_license(vendor_key, seats=50))
        assert document.seats == 50
        state = service.status(conn)
        assert state.phase == "active" and state.seats == 50 and state.customer == "Acme"
        from control_plane.audit import search_events

        assert search_events(conn, action="license.activated")[0]["target"] == document.serial_no


def test_tampered_or_unconfigured_activation_is_refused(database: Database, vendor_key) -> None:
    service = _service(vendor_key)
    payload = _signed_license(vendor_key)
    payload["seats"] = 99999
    with database.connect() as conn, conn:
        with pytest.raises(LicenseError) as tampered:
            service.activate(conn, payload)
        assert tampered.value.status_code == 400

        with pytest.raises(LicenseError) as unconfigured:
            LicenseService(None).activate(conn, _signed_license(vendor_key))
        assert unconfigured.value.status_code == 503


def test_trial_window_and_expiry_block_login(database: Database) -> None:
    service = LicenseService(None, trial_days=30)
    with database.connect() as conn, conn:
        trial = service.status(conn)
        assert trial.phase == "trial" and trial.seats == 5

        installed = date.fromisoformat(trial.expires_at)
        within = service.status(conn, now=installed + timedelta(days=10))
        assert within.phase == "trial"
        beyond = service.status(conn, now=installed + timedelta(days=31))
        assert beyond.phase == "expired"

        # 构造一个已过试用期的服务：enforce_login 使用真实时钟判定。
        expired_service = LicenseService(None, trial_days=-1)
        with pytest.raises(LicenseError, match="许可不可用"):
            expired_service.enforce_login(conn)


def test_grace_window_and_seat_gating(database: Database, vendor_key) -> None:
    service = _service(vendor_key)
    with database.connect() as conn, conn:
        service.activate(conn, _signed_license(vendor_key, seats=1, expires_on=date.today() - timedelta(days=1)))
        grace = service.status(conn)
        assert grace.phase == "grace"
        assert "宽限期" in grace.detail
        service.enforce_login(conn)  # grace still allows login

        service.activate(conn, _signed_license(vendor_key, seats=1, expires_on=date.today() - timedelta(days=30)))
        assert service.status(conn).phase == "expired"
        with pytest.raises(LicenseError):
            service.enforce_login(conn)

        service.activate(conn, _signed_license(vendor_key, seats=1))
        org = create_organization(conn, "Acme")
        create_user(conn, org, "alice")
        # seats=1 and one active user already: new provisioning is refused,
        # while existing users keep logging in (login is not seat-gated).
        service.enforce_login(conn)
        with pytest.raises(LicenseError, match="席位不足"):
            service.enforce_provision(conn)


def test_login_and_console_provisioning_enforce_license(tmp_path: Path, vendor_key) -> None:
    public_pem = tmp_path / "vendor-public.pem"
    public_pem.write_bytes(
        vendor_key.public_key().public_bytes(Encoding.PEM, PublicFormat.SubjectPublicKeyInfo)
    )
    config = ControlPlaneConfig(
        database_path=tmp_path / "cp.db",
        license_public_key_path=str(public_pem),
    )
    database = Database(config.database_path)
    database.initialize()
    with database.connect() as conn, conn:
        org = create_organization(conn, "Acme", org_id="org-acme")
        admin = create_user(conn, org, "admin", password_hash=hash_password("admin123"))
        assign_role(conn, admin, "builtin:platform_admin")
        service = _service(vendor_key)
        # seats=0 impossible to sign; use seats=1 and fill it with admin.
        service.activate(conn, _signed_license(vendor_key, seats=1))

        auth = AuthService(config, license_service=service)
        issued = auth.local_login(conn, org="Acme", username="admin", password="admin123")
        assert issued.token  # existing user still logs in

    with TestClient(create_app(config)) as client:
        login = client.post(
            "/auth/local/login",
            json={"org": "Acme", "username": "admin", "password": "admin123"},
        )
        token = login.json()["token"]
        created = client.post(
            "/users",
            json={"username": "newbie"},
            headers={"Authorization": f"Bearer {token}"},
        )
        assert created.status_code == 403
        assert "席位不足" in created.json()["detail"]

        status = client.get("/license/status", headers={"Authorization": f"Bearer {token}"})
        assert status.status_code == 200
        assert status.json()["phase"] == "active"


def test_auth_me_exposes_license_and_expired_blocks_existing_sessions(tmp_path: Path) -> None:
    config = ControlPlaneConfig(database_path=tmp_path / "cp.db")
    database = Database(config.database_path)
    database.initialize()
    with database.connect() as conn, conn:
        org = create_organization(conn, "Acme")
        admin = create_user(conn, org, "admin", password_hash=hash_password("admin123"))
        assign_role(conn, admin, "builtin:platform_admin")

    with TestClient(create_app(config)) as client:
        login = client.post(
            "/auth/local/login",
            json={"org": "Acme", "username": "admin", "password": "admin123"},
        )
        token = login.json()["token"]
        headers = {"Authorization": f"Bearer {token}"}

        me = client.get("/auth/me", headers=headers)
        assert me.status_code == 200
        license_state = me.json()["license"]
        assert license_state["phase"] == "trial"
        assert license_state["usable"] is True
        assert license_state["valid_until"] == license_state["grace_until"]
        assert "password" not in license_state

        summary = client.get("/license/summary", headers=headers)
        assert summary.status_code == 200
        assert summary.json()["phase"] == "trial"

        # Move the install date past the 30-day trial without touching the session.
        expired_install = (date.today() - timedelta(days=60)).isoformat()
        with database.connect() as conn, conn:
            conn.execute(
                "UPDATE app_state SET value = ? WHERE key = 'installed_at'",
                (expired_install,),
            )

        # Identity still explains why: expired license is visible, not a 401 lockout.
        me = client.get("/auth/me", headers=headers)
        assert me.status_code == 200
        assert me.json()["license"]["phase"] == "expired"
        assert me.json()["license"]["usable"] is False

        # Refresh and business APIs are refused for the still-authenticated session.
        refused_refresh = client.post("/auth/refresh", headers=headers)
        assert refused_refresh.status_code == 403
        assert "许可不可用" in refused_refresh.json()["detail"]
        refused_api = client.get("/quota/me", headers=headers)
        assert refused_api.status_code == 403
        assert "许可不可用" in refused_api.json()["detail"]

        # Platform admins can still read the license to renew it.
        status = client.get("/license/status", headers=headers)
        assert status.status_code == 200
        assert status.json()["phase"] == "expired"
        assert client.get("/health").status_code == 200
