"""Credential pool contracts: encryption at rest, rotation, reconciliation."""

from __future__ import annotations

from pathlib import Path

import pytest
from cryptography.fernet import Fernet

from control_plane import Database
from control_plane.credentials import (
    CredentialCipher,
    PoolEmptyError,
    acquire_credential,
    add_credential,
    list_credentials,
    pool_usage,
    set_credential_status,
)
from control_plane.rbac import create_organization


@pytest.fixture
def database(tmp_path: Path) -> Database:
    store = Database(tmp_path / "control-plane.db")
    store.initialize()
    return store


@pytest.fixture
def cipher() -> CredentialCipher:
    return CredentialCipher(Fernet.generate_key())


def test_secrets_are_encrypted_at_rest_and_never_listed(
    database: Database, cipher: CredentialCipher
) -> None:
    with database.connect() as conn, conn:
        org_id = create_organization(conn, "Acme")
        credential_id = add_credential(
            conn, cipher, org_id=org_id, provider="openai", label="primary", secret="sk-live-1234abcd"
        )
        raw = conn.execute(
            "SELECT secret_ciphertext, key_hint FROM credentials WHERE id = ?",
            (credential_id,),
        ).fetchone()
        listed = list_credentials(conn, org_id)

    assert "sk-live-1234abcd" not in raw[0]
    assert raw[1] == "abcd"
    assert listed[0][1:5] == ("primary", "openai", "abcd", "active")
    assert all("sk-live" not in str(column) for row in listed for column in row)
    with database.connect() as conn, conn:
        selected = acquire_credential(conn, cipher, org_id=org_id, provider="openai")
    assert selected.secret == "sk-live-1234abcd"


def test_rotation_is_least_recently_used_and_skips_disabled_keys(
    database: Database, cipher: CredentialCipher
) -> None:
    with database.connect() as conn, conn:
        org_id = create_organization(conn, "Acme")
        first = add_credential(conn, cipher, org_id=org_id, provider="openai", label="a", secret="sk-aaaa")
        second = add_credential(conn, cipher, org_id=org_id, provider="openai", label="b", secret="sk-bbbb")

        order = [
            acquire_credential(conn, cipher, org_id=org_id, provider="openai").credential_id
            for _ in range(4)
        ]
        # Initial tie between never-used keys is broken arbitrarily; the
        # contract is strict alternation across both keys afterwards.
        assert set(order) == {first, second}
        assert order[0] != order[1]
        assert order[2] == order[0] and order[3] == order[1]

        set_credential_status(conn, first, "disabled")
        for _ in range(3):
            selected = acquire_credential(conn, cipher, org_id=org_id, provider="openai")
            assert selected.credential_id == second

        rows = {row[0]: row for row in pool_usage(conn, org_id)}
        assert rows[first][4] == 2
        assert rows[second][4] == 5
        assert rows[second][5] is not None

        set_credential_status(conn, second, "disabled")
        with pytest.raises(PoolEmptyError):
            acquire_credential(conn, cipher, org_id=org_id, provider="openai")
        with pytest.raises(PoolEmptyError):
            acquire_credential(conn, cipher, org_id=org_id, provider="other-provider")


def test_cipher_requires_configuration_and_rejects_wrong_key() -> None:
    with pytest.raises(ValueError, match="credential_encryption_key"):
        CredentialCipher.from_config(None)
    with pytest.raises(ValueError, match="credential_encryption_key"):
        CredentialCipher.from_config("")
    first = CredentialCipher(Fernet.generate_key())
    other = CredentialCipher(Fernet.generate_key())
    with pytest.raises(ValueError, match="cannot be decrypted"):
        other.decrypt(first.encrypt("sk-live-1234abcd"))
