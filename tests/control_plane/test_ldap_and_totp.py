"""B4: LDAP/AD directory login (bind + search over a loopback fake directory) and TOTP MFA."""

from __future__ import annotations

import base64
import hashlib
import hmac
import socketserver
import struct
import threading
import time
from pathlib import Path

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from control_plane import ControlPlaneConfig, Database, create_app
from control_plane.config import LDAPConfig
from control_plane.rbac import (
    assign_role,
    create_organization,
    create_user,
    has_permission,
)
from control_plane.security import hash_password
from control_plane.tokens import create_token

# --- a minimal LDAPv3 directory responder on loopback ------------------------


def _enc_len(length: int) -> bytes:
    if length < 0x80:
        return bytes([length])
    body = length.to_bytes((length.bit_length() + 7) // 8, "big")
    return bytes([0x80 | len(body)]) + body


def _tlv(tag: int, content: bytes) -> bytes:
    return bytes([tag]) + _enc_len(len(content)) + content


def _int(value: int) -> bytes:
    if value == 0:
        return _tlv(0x02, b"\x00")
    return _tlv(0x02, value.to_bytes(max(1, (value.bit_length() + 8) // 8), "big", signed=True))


def _octet(text: str) -> bytes:
    return _tlv(0x04, text.encode("utf-8"))


def _result(op_tag: int, code: int) -> bytes:
    return _tlv(op_tag, _tlv(0x0A, bytes([code])) + _tlv(0x04, b"") + _tlv(0x04, b""))


def _message(msg_id: int, op: bytes) -> bytes:
    return _tlv(0x30, _int(msg_id) + op)


def _read_tlv(data: bytes, offset: int) -> tuple[int, bytes, int]:
    tag = data[offset]
    first = data[offset + 1]
    offset += 2
    if first & 0x80:
        count = first & 0x7F
        length = int.from_bytes(data[offset : offset + count], "big")
        offset += count
    else:
        length = first
    return tag, data[offset : offset + length], offset + length


def _recv_exact(sock, count: int) -> bytes:
    data = b""
    while len(data) < count:
        chunk = sock.recv(count - len(data))
        if not chunk:
            raise ConnectionError
        data += chunk
    return data


def _recv_tlv(sock) -> tuple[int, bytes]:
    head = _recv_exact(sock, 2)
    tag = head[0]
    first = head[1]
    if first & 0x80:
        count = first & 0x7F
        length = int.from_bytes(_recv_exact(sock, count), "big")
    else:
        length = first
    return tag, _recv_exact(sock, length)


class _Handler(socketserver.BaseRequestHandler):
    def handle(self) -> None:  # noqa: C901 — a tiny protocol switch is clearest inline
        server: FakeLDAPServer = self.server  # type: ignore[assignment]
        while True:
            try:
                tag, content = _recv_tlv(self.request)
            except (ConnectionError, OSError):
                return
            if tag != 0x30:
                return
            _, msg_id_content, offset = _read_tlv(content, 0)
            msg_id = int.from_bytes(msg_id_content, "big")
            op_tag, op_content, _ = _read_tlv(content, offset)
            if op_tag == 0x60:  # BindRequest
                _, _, cursor = _read_tlv(op_content, 0)  # version
                _, dn_content, cursor = _read_tlv(op_content, cursor)
                _, auth_content, _ = _read_tlv(op_content, cursor)  # simple [0]
                dn = dn_content.decode()
                password = auth_content.decode()
                server.bind_attempts.append((dn, password))
                code = 0 if server.accepts(dn, password) else 49
                self.request.sendall(_message(msg_id, _result(0x61, code)))
            elif op_tag == 0x63:  # SearchRequest
                server.search_count += 1
                _, _, cursor = _read_tlv(op_content, 0)  # baseObject
                for _ in range(5):  # scope, derefAliases, sizeLimit, timeLimit, typesOnly
                    _, _, cursor = _read_tlv(op_content, cursor)
                filter_tag, filter_content, cursor = _read_tlv(op_content, cursor)
                _, _, cursor = _read_tlv(op_content, cursor)  # attributes
                attribute = value = None
                if filter_tag == 0xA3:  # equalityMatch
                    _, assertion, _ = _read_tlv(filter_content, 0)
                    _, attr_content, inner = _read_tlv(assertion, 0)
                    _, value_content, _ = _read_tlv(assertion, inner)
                    attribute = attr_content.decode()
                    value = value_content.decode()
                for dn, entry in server.directory.items():
                    lookup = entry["attrs"].get(server.lookup_attribute, [])
                    if attribute != server.lookup_attribute or value not in lookup:
                        continue
                    partials = b"".join(
                        _tlv(
                            0x30,
                            _octet(name)
                            + _tlv(0x31, b"".join(_octet(item) for item in values)),
                        )
                        for name, values in entry["attrs"].items()
                    )
                    self.request.sendall(
                        _message(
                            msg_id, _tlv(0x64, _octet(dn) + _tlv(0x30, partials))
                        )
                    )
                self.request.sendall(_message(msg_id, _result(0x65, 0)))
            elif op_tag == 0x42:  # UnbindRequest
                return
            else:
                return


class FakeLDAPServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(
        self,
        directory: dict[str, dict],
        *,
        service_dn: str = "",
        service_password: str = "",
        lookup_attribute: str = "uid",
    ) -> None:
        super().__init__(("127.0.0.1", 0), _Handler)
        self.directory = directory
        self.service_dn = service_dn
        self.service_password = service_password
        self.lookup_attribute = lookup_attribute
        self.bind_attempts: list[tuple[str, str]] = []
        self.search_count = 0
        self._thread = threading.Thread(target=self.serve_forever, daemon=True)

    @property
    def port(self) -> int:
        return self.server_address[1]

    def start(self) -> FakeLDAPServer:
        self._thread.start()
        return self

    def stop(self) -> None:
        self.shutdown()
        self.server_close()

    def accepts(self, dn: str, password: str) -> bool:
        if self.service_dn and dn == self.service_dn:
            return password == self.service_password
        entry = self.directory.get(dn)
        return bool(entry) and password == entry["password"]


# --- helpers -------------------------------------------------------------------


def _totp_now(secret: str, offset_steps: int = 0) -> str:
    """Independent RFC 6238 implementation (SHA-1, 6 digits, 30 s)."""

    key = base64.b32decode(secret + "=" * (-len(secret) % 8))
    counter = int(time.time() // 30) + offset_steps
    digest = hmac.new(key, counter.to_bytes(8, "big"), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    code = (struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF) % 1_000_000
    return f"{code:06d}"


def _config(tmp_path: Path, ldap: LDAPConfig | None = None, *, encrypt: bool = True) -> ControlPlaneConfig:
    return ControlPlaneConfig(
        database_path=tmp_path / "control-plane.db",
        credential_encryption_key=Fernet.generate_key().decode() if encrypt else None,
        ldap=ldap,
    )


def _seed(database: Database, **extra_users) -> dict:
    with database.connect() as conn, conn:
        org_id = create_organization(conn, "Acme")
        admin = create_user(conn, org_id, "admin1")
        assign_role(conn, admin, "builtin:org_admin")
        users = {"admin": admin, "org_id": org_id}
        for username, kwargs in extra_users.items():
            user_id = create_user(conn, org_id, username, **kwargs)
            assign_role(conn, user_id, "builtin:user")
            users[username] = user_id
    return users


def _bearer(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


LDAP_USERS = {
    "uid=zhang,ou=people,dc=acme,dc=test": {
        "password": "zhang-pw-1",
        "attrs": {
            "uid": ["zhang"],
            "memberOf": ["CN=admins,DC=acme,DC=test", "CN=staff,DC=acme,DC=test"],
        },
    },
    "uid=li,ou=people,dc=acme,dc=test": {
        "password": "li-pw-1",
        "attrs": {"uid": ["li"], "memberOf": ["CN=staff,DC=acme,DC=test"]},
    },
    "uid=localuser,ou=people,dc=acme,dc=test": {
        "password": "localuser-pw-1",
        "attrs": {"uid": ["localuser"]},
    },
    "uid=oidcuser,ou=people,dc=acme,dc=test": {
        "password": "oidcuser-pw-1",
        "attrs": {"uid": ["oidcuser"]},
    },
}


# --- tests ---------------------------------------------------------------------


def test_ldap_search_then_bind_provisions_and_authenticates(tmp_path: Path) -> None:
    server = FakeLDAPServer(
        LDAP_USERS,
        service_dn="cn=svc,dc=acme,dc=test",
        service_password="svc-secret-1",
    ).start()
    try:
        config = _config(
            tmp_path,
            LDAPConfig(
                url=f"ldap://127.0.0.1:{server.port}",
                base_dn="dc=acme,dc=test",
                bind_dn="cn=svc,dc=acme,dc=test",
                bind_password="svc-secret-1",
                role_map={"CN=admins,DC=acme,DC=test": "org_admin"},
                default_role="user",
                default_org="Acme",
            ),
        )
        database = Database(config.database_path)
        database.initialize()
        seeded = _seed(
            database,
            localuser={"password_hash": hash_password("local-pw-123456")},
            oidcuser={"subject": "oidc|sub-42"},
        )

        with TestClient(create_app(config)) as client:
            methods = client.get("/auth/methods")
            assert methods.status_code == 200
            assert methods.json() == {
                "local_login_enabled": True,
                "ldap": True,
                "oidc": False,
                "ldap_default_org": "Acme",
            }

            # empty org falls back to default_org; zhang is JIT-provisioned as org_admin
            first = client.post(
                "/auth/ldap/login", json={"username": "zhang", "password": "zhang-pw-1"}
            )
            assert first.status_code == 200, first.text
            token = first.json()["token"]
            me = client.get("/auth/me", headers=_bearer(token)).json()
            assert me["username"] == "zhang"
            assert me["idp"] == "ldap"
            with database.connect() as conn:
                assert has_permission(conn, me["user_id"], "users.manage")
                subject = conn.execute(
                    "SELECT subject FROM users WHERE id = ?", (me["user_id"],)
                ).fetchone()[0]
            assert subject == "ldap:uid=zhang,ou=people,dc=acme,dc=test"

            # second login reuses the same account (no duplicate provisioning)
            second = client.post(
                "/auth/ldap/login",
                json={"org": "Acme", "username": "zhang", "password": "zhang-pw-1"},
            )
            assert second.status_code == 200
            again = client.get(
                "/auth/me", headers=_bearer(second.json()["token"])
            ).json()
            assert again["user_id"] == me["user_id"]

            # li matches no role_map group → default role "user"
            li = client.post(
                "/auth/ldap/login", json={"username": "li", "password": "li-pw-1"}
            )
            assert li.status_code == 200, li.text
            li_me = client.get("/auth/me", headers=_bearer(li.json()["token"])).json()
            with database.connect() as conn:
                assert has_permission(conn, li_me["user_id"], "agent.use")
                assert not has_permission(conn, li_me["user_id"], "users.manage")

            # wrong password, unknown user and unknown org look identical
            for payload in (
                {"username": "zhang", "password": "wrong-password"},
                {"username": "nobody", "password": "zhang-pw-1"},
                {"org": "NoSuchOrg", "username": "zhang", "password": "zhang-pw-1"},
            ):
                response = client.post("/auth/ldap/login", json=payload)
                assert response.status_code == 401
                assert response.json()["detail"] == "invalid organization, username or password"

            # a local-password account is never taken over by a same-named directory user
            conflict = client.post(
                "/auth/ldap/login", json={"username": "localuser", "password": "localuser-pw-1"}
            )
            assert conflict.status_code == 403
            # an account already linked to another IdP is refused
            other = client.post(
                "/auth/ldap/login", json={"username": "oidcuser", "password": "oidcuser-pw-1"}
            )
            assert other.status_code == 403

            # the local account still signs in with its own password
            local = client.post(
                "/auth/local/login",
                json={"org": "Acme", "username": "localuser", "password": "local-pw-123456"},
            )
            assert local.status_code == 200

        # audit trail: JIT provisioning + ldap logins with the directory DN
        with database.connect() as conn:
            actions = [row[0] for row in conn.execute("SELECT action FROM audit_events ORDER BY rowid")]
            assert actions.count("auth.login") >= 4
            provisions = [
                row[0]
                for row in conn.execute(
                    "SELECT detail_json FROM audit_events WHERE action = 'user.provision' ORDER BY rowid"
                )
            ]
            assert any("ldap-jit" in detail for detail in provisions)
            details = [
                row[0]
                for row in conn.execute(
                    "SELECT detail_json FROM audit_events WHERE action = 'auth.login' ORDER BY rowid"
                )
            ]
            assert any('"idp": "ldap"' in detail or '"idp":"ldap"' in detail for detail in details)

        # wire-level proof: service bind + subtree search + per-user bind really happened
        assert ("cn=svc,dc=acme,dc=test", "svc-secret-1") in server.bind_attempts
        assert ("uid=li,ou=people,dc=acme,dc=test", "li-pw-1") in server.bind_attempts
        assert server.search_count >= 2
        # the control plane never writes directory passwords anywhere
        raw = config.database_path.read_bytes()
        assert b"zhang-pw-1" not in raw and b"li-pw-1" not in raw
        assert seeded["org_id"]
    finally:
        server.stop()


def test_ldap_direct_bind_template_empty_password_and_unreachable(tmp_path: Path) -> None:
    directory = {
        "uid=bob,ou=people,dc=acme,dc=test": {
            "password": "bob-pw-1",
            "attrs": {"uid": ["bob"]},
        }
    }
    server = FakeLDAPServer(directory).start()
    try:
        config = _config(
            tmp_path,
            LDAPConfig(
                url=f"ldap://127.0.0.1:{server.port}",
                base_dn="dc=acme,dc=test",
                user_dn_template="uid={username},ou=people,dc=acme,dc=test",
                default_org="Acme",
            ),
        )
        database = Database(config.database_path)
        database.initialize()
        _seed(database)

        with TestClient(create_app(config)) as client:
            ok = client.post("/auth/ldap/login", json={"username": "bob", "password": "bob-pw-1"})
            assert ok.status_code == 200, ok.text
            me = client.get("/auth/me", headers=_bearer(ok.json()["token"])).json()
            assert me["idp"] == "ldap"
            with database.connect() as conn:
                assert has_permission(conn, me["user_id"], "agent.use")
                assert not has_permission(conn, me["user_id"], "users.manage")

            # template mode: no service bind and no search — only the user's own DN
            assert server.search_count == 0
            assert [dn for dn, _ in server.bind_attempts] == ["uid=bob,ou=people,dc=acme,dc=test"]

            wrong = client.post("/auth/ldap/login", json={"username": "bob", "password": "nope-nope"})
            assert wrong.status_code == 401

            # empty password is refused before touching the directory (RFC 4513)
            attempts_before = len(server.bind_attempts)
            empty = client.post("/auth/ldap/login", json={"username": "bob", "password": ""})
            assert empty.status_code == 401
            assert len(server.bind_attempts) == attempts_before
    finally:
        server.stop()

    # an unreachable directory is a 503, never a credential verdict
    down_dir = tmp_path / "down"
    down_dir.mkdir()
    down_config = _config(
        down_dir,
        LDAPConfig(
            url="ldap://127.0.0.1:9",
            base_dn="dc=acme,dc=test",
            bind_dn="cn=svc,dc=acme,dc=test",
            bind_password="svc-secret-1",
            default_org="Acme",
            timeout_seconds=1.0,
        ),
    )
    with TestClient(create_app(down_config)) as client:
        response = client.post("/auth/ldap/login", json={"username": "bob", "password": "bob-pw-1"})
        assert response.status_code == 503


def test_ldap_lockout_totp_second_factor_and_audit(tmp_path: Path) -> None:
    directory = {
        "uid=alice,ou=people,dc=acme,dc=test": {
            "password": "alice-pw-1",
            "attrs": {"uid": ["alice"]},
        }
    }
    server = FakeLDAPServer(
        directory, service_dn="cn=svc,dc=acme,dc=test", service_password="svc-secret-1"
    ).start()
    try:
        config = _config(
            tmp_path,
            LDAPConfig(
                url=f"ldap://127.0.0.1:{server.port}",
                base_dn="dc=acme,dc=test",
                bind_dn="cn=svc,dc=acme,dc=test",
                bind_password="svc-secret-1",
                default_org="Acme",
            ),
        )
        database = Database(config.database_path)
        database.initialize()
        _seed(
            database,
            carol={"password_hash": hash_password("carol-pw-123456")},
        )

        with TestClient(create_app(config)) as client:
            # first directory login provisions alice (no TOTP yet)
            first = client.post(
                "/auth/ldap/login", json={"username": "alice", "password": "alice-pw-1"}
            )
            assert first.status_code == 200, first.text
            alice_token = first.json()["token"]
            alice_id = client.get("/auth/me", headers=_bearer(alice_token)).json()["user_id"]

            # alice enrolls TOTP from her session
            assert client.get("/me/totp", headers=_bearer(alice_token)).json() == {
                "enabled": False,
                "pending": False,
            }
            enroll = client.post("/me/totp/enroll", headers=_bearer(alice_token))
            assert enroll.status_code == 200, enroll.text
            secret = enroll.json()["secret"]
            uri = enroll.json()["otpauth_uri"]
            assert uri.startswith("otpauth://totp/LingGen%3Aalice?")
            assert f"secret={secret}" in uri and "issuer=LingGen" in uri

            # the database keeps only the ciphertext while pending
            with database.connect() as conn:
                stored = conn.execute(
                    "SELECT secret_ciphertext, status FROM user_totp WHERE user_id = ?",
                    (alice_id,),
                ).fetchone()
            assert stored[0] != secret and secret not in stored[0]
            assert stored[1] == "pending"

            assert (
                client.post(
                    "/me/totp/verify", json={"code": "000000"}, headers=_bearer(alice_token)
                ).status_code
                == 400
            )
            confirmed = client.post(
                "/me/totp/verify", json={"code": _totp_now(secret)}, headers=_bearer(alice_token)
            )
            assert confirmed.status_code == 200, confirmed.text
            assert client.get("/me/totp", headers=_bearer(alice_token)).json() == {
                "enabled": True,
                "pending": False,
            }
            # enrolling again while active is a conflict
            assert (
                client.post("/me/totp/enroll", headers=_bearer(alice_token)).status_code == 409
            )

            # directory login now needs the code (password-only → 401, named reason)
            no_otp = client.post(
                "/auth/ldap/login", json={"username": "alice", "password": "alice-pw-1"}
            )
            assert no_otp.status_code == 401
            assert no_otp.json()["detail"] == "invalid or missing TOTP code"
            wrong_code = client.post(
                "/auth/ldap/login",
                json={"username": "alice", "password": "alice-pw-1", "otp": "000000"},
            )
            assert wrong_code.status_code == 401

            # a code from the next 30-second step is accepted (skew ±1)
            next_code = _totp_now(secret, 1)
            with_otp = client.post(
                "/auth/ldap/login",
                json={"username": "alice", "password": "alice-pw-1", "otp": next_code},
            )
            assert with_otp.status_code == 200, with_otp.text
            # replaying the same code is refused
            replay = client.post(
                "/auth/ldap/login",
                json={"username": "alice", "password": "alice-pw-1", "otp": next_code},
            )
            assert replay.status_code == 401

            # simulate that a window has passed: the current-step code works again
            with database.connect() as conn, conn:
                conn.execute("UPDATE user_totp SET last_used_step = 0 WHERE user_id = ?", (alice_id,))
            current = client.post(
                "/auth/ldap/login",
                json={"username": "alice", "password": "alice-pw-1", "otp": _totp_now(secret)},
            )
            assert current.status_code == 200, current.text

            # disable requires a fresh code; then password-only login works again
            assert (
                client.post(
                    "/me/totp/disable",
                    json={"code": _totp_now(secret, 1)},
                    headers=_bearer(current.json()["token"]),
                ).status_code
                == 200
            )
            assert client.get("/me/totp", headers=_bearer(alice_token)).json() == {
                "enabled": False,
                "pending": False,
            }
            after = client.post(
                "/auth/ldap/login", json={"username": "alice", "password": "alice-pw-1"}
            )
            assert after.status_code == 200

            # local accounts use the same second factor
            local = client.post(
                "/auth/local/login",
                json={"org": "Acme", "username": "carol", "password": "carol-pw-123456"},
            )
            assert local.status_code == 200
            carol_token = local.json()["token"]
            carol_secret = client.post("/me/totp/enroll", headers=_bearer(carol_token)).json()["secret"]
            assert (
                client.post(
                    "/me/totp/verify", json={"code": _totp_now(carol_secret)}, headers=_bearer(carol_token)
                ).status_code
                == 200
            )
            assert (
                client.post(
                    "/auth/local/login",
                    json={"org": "Acme", "username": "carol", "password": "carol-pw-123456"},
                ).status_code
                == 401
            )
            carol_login = client.post(
                "/auth/local/login",
                json={
                    "org": "Acme",
                    "username": "carol",
                    "password": "carol-pw-123456",
                    "otp": _totp_now(carol_secret, 1),
                },
            )
            assert carol_login.status_code == 200, carol_login.text

            # lockout after repeated bad directory passwords
            for _ in range(5):
                client.post("/auth/ldap/login", json={"username": "alice", "password": "bad-password"})
            locked = client.post(
                "/auth/ldap/login", json={"username": "alice", "password": "bad-password"}
            )
            assert locked.status_code == 429

        with database.connect() as conn:
            actions = {row[0] for row in conn.execute("SELECT action FROM audit_events")}
        assert {"totp.enable", "totp.disable", "auth.login"} <= actions
    finally:
        server.stop()


def test_totp_requires_encryption_key_and_pat_cannot_manage(tmp_path: Path) -> None:
    config = _config(tmp_path)
    database = Database(config.database_path)
    database.initialize()
    seeded = _seed(database, alice={"password_hash": hash_password("alice-pw-123456")})

    with TestClient(create_app(config)) as client:
        # no LDAP configured → methods advertise only local login
        assert client.get("/auth/methods").json()["ldap"] is False
        login = client.post(
            "/auth/local/login",
            json={"org": "Acme", "username": "alice", "password": "alice-pw-123456"},
        )
        token = login.json()["token"]
        with database.connect() as conn, conn:
            pat = create_token(conn, user_id=seeded["alice"], org_id=seeded["org_id"], name="cli").token
        # PATs cannot touch the second factor
        assert client.get("/me/totp", headers=_bearer(pat)).status_code == 401
        assert client.post("/me/totp/enroll", headers=_bearer(pat)).status_code == 401
        # unauthenticated access is refused
        assert client.get("/me/totp").status_code == 401

        secret = client.post("/me/totp/enroll", headers=_bearer(token)).json()["secret"]
        assert (
            client.post(
                "/me/totp/verify", json={"code": _totp_now(secret)}, headers=_bearer(token)
            ).status_code
            == 200
        )

    # the same database served without the Fernet key: TOTP cannot be checked or enrolled
    keyless = _config(tmp_path, encrypt=False)
    with TestClient(create_app(keyless)) as client:
        assert client.get("/auth/methods").status_code == 200
        login = client.post(
            "/auth/local/login",
            json={
                "org": "Acme",
                "username": "alice",
                "password": "alice-pw-123456",
                "otp": _totp_now(secret, 1),
            },
        )
        assert login.status_code == 503
        assert "EAP_CREDENTIAL_ENCRYPTION_KEY" in login.json()["detail"]
