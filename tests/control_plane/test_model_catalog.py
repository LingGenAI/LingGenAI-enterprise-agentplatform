"""Model catalog contracts: org-scoped entries behind the enterprise model gateway (V1.1)."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from control_plane import ControlPlaneConfig, Database, create_app
from control_plane.model_catalog import (
    create_model,
    get_model,
    is_visible_to,
    list_active_models,
    list_models,
    resolve_active_model,
    set_model_pricing,
    set_model_status,
    set_model_visible_roles,
    update_model,
)
from control_plane.rbac import assign_role, create_organization, create_user
from control_plane.reports import set_model_rate, usage_report
from control_plane.sessions import issue_session
from control_plane.usage import UsageSummary, record_usage


@pytest.fixture
def database(tmp_path: Path) -> Database:
    store = Database(tmp_path / "control-plane.db")
    store.initialize()
    return store


def _seed_org(database: Database, name: str = "Acme") -> str:
    with database.connect() as conn, conn:
        return create_organization(conn, name)


def test_create_and_list_models_are_scoped_per_organization(database: Database) -> None:
    org_a = _seed_org(database, "Acme")
    org_b = _seed_org(database, "Globex")

    with database.connect() as conn, conn:
        model_id = create_model(
            conn,
            org_id=org_a,
            name="deepseek-chat",
            provider="deepseek",
            upstream_url="https://llm.example.com/v1/chat/completions",
            display_name="DeepSeek Chat",
        )
        create_model(
            conn,
            org_id=org_b,
            name="deepseek-chat",
            provider="openai",
            upstream_url="https://other.example.com/v1/chat/completions",
            upstream_model="gpt-4o-mini",
        )

    with database.connect() as conn:
        entries = list_models(conn, org_a)
        assert [entry.id for entry in entries] == [model_id]
        entry = entries[0]
        assert entry.name == "deepseek-chat"
        assert entry.display_name == "DeepSeek Chat"
        assert entry.provider == "deepseek"
        assert entry.upstream_model == "deepseek-chat"  # defaults to the gateway name
        assert entry.status == "active"

        resolved = resolve_active_model(conn, org_a, "deepseek-chat")
        assert resolved is not None and resolved.id == model_id
        assert resolve_active_model(conn, org_a, "gpt-4o-mini") is None
        assert get_model(conn, org_a, model_id) is not None
        assert get_model(conn, org_b, model_id) is None  # org scoping


def test_create_model_rejects_duplicates_and_invalid_fields(database: Database) -> None:
    org = _seed_org(database)
    with database.connect() as conn, conn:
        create_model(
            conn,
            org_id=org,
            name="deepseek-chat",
            provider="deepseek",
            upstream_url="https://llm.example.com/v1/chat/completions",
        )
    with database.connect() as conn:
        with pytest.raises(ValueError, match="already exists"):
            create_model(
                conn,
                org_id=org,
                name="deepseek-chat",
                provider="deepseek",
                upstream_url="https://llm.example.com/v1/chat/completions",
            )
        with pytest.raises(ValueError, match="model name"):
            create_model(
                conn,
                org_id=org,
                name="bad name!",
                provider="deepseek",
                upstream_url="https://llm.example.com/v1/chat/completions",
            )
        with pytest.raises(ValueError, match="upstream_url"):
            create_model(
                conn,
                org_id=org,
                name="local-llama",
                provider="local",
                upstream_url="ftp://llm.internal/v1/chat/completions",
            )
        with pytest.raises(ValueError, match="provider"):
            create_model(
                conn,
                org_id=org,
                name="local-llama",
                provider=" ",
                upstream_url="http://llm.internal/v1/chat/completions",
            )


def test_status_transitions_control_what_the_gateway_resolves(database: Database) -> None:
    org = _seed_org(database)
    with database.connect() as conn, conn:
        model_id = create_model(
            conn,
            org_id=org,
            name="deepseek-chat",
            provider="deepseek",
            upstream_url="https://llm.example.com/v1/chat/completions",
        )
        assert set_model_status(conn, org_id=org, model_id=model_id, status="disabled")
        assert resolve_active_model(conn, org, "deepseek-chat") is None
        assert list_active_models(conn, org) == []
        assert [entry.status for entry in list_models(conn, org)] == ["disabled"]
        with pytest.raises(ValueError, match="status"):
            set_model_status(conn, org_id=org, model_id=model_id, status="bogus")
        assert not set_model_status(conn, org_id=org, model_id="model_other", status="active")
        assert set_model_status(conn, org_id=org, model_id=model_id, status="active")
        assert resolve_active_model(conn, org, "deepseek-chat") is not None


def test_update_model_rewires_routing_and_stays_org_scoped(database: Database) -> None:
    org = _seed_org(database)
    other_org = _seed_org(database, "Globex")
    with database.connect() as conn, conn:
        model_id = create_model(
            conn,
            org_id=org,
            name="deepseek-chat",
            provider="deepseek",
            upstream_url="https://llm.example.com/v1/chat/completions",
        )
        assert update_model(
            conn,
            org_id=org,
            model_id=model_id,
            upstream_url="https://llm2.example.com/v1/chat/completions",
            upstream_model="deepseek-v3",
            provider="deepseek-v2",
            display_name="DeepSeek V3",
        )
        assert not update_model(conn, org_id=other_org, model_id=model_id, provider="x")
        updated = get_model(conn, org, model_id)
        assert updated is not None
        assert updated.upstream_url == "https://llm2.example.com/v1/chat/completions"
        assert updated.upstream_model == "deepseek-v3"
        assert updated.provider == "deepseek-v2"
        assert updated.display_name == "DeepSeek V3"
        with pytest.raises(ValueError, match="upstream_url"):
            update_model(conn, org_id=org, model_id=model_id, upstream_url="not-a-url")


def _api(tmp_path: Path):
    config = ControlPlaneConfig(
        database_path=tmp_path / "cp-api.db",
        credential_encryption_key=Fernet.generate_key().decode("ascii"),
    )
    database = Database(config.database_path)
    database.initialize()
    with database.connect() as conn, conn:
        org = create_organization(conn, "Acme")
        admin = create_user(conn, org, "admin")
        plain = create_user(conn, org, "plain")
        assign_role(conn, admin, "builtin:org_admin")
        assign_role(conn, plain, "builtin:user")
        admin_token = issue_session(conn, admin, idp="local", ttl_seconds=3600).token
        plain_token = issue_session(conn, plain, idp="local", ttl_seconds=3600).token
    return config, admin_token, plain_token


def test_models_api_requires_models_manage_and_audits_changes(tmp_path: Path) -> None:
    config, admin_token, plain_token = _api(tmp_path)
    admin_headers = {"Authorization": f"Bearer {admin_token}"}
    plain_headers = {"Authorization": f"Bearer {plain_token}"}

    with TestClient(create_app(config)) as client:
        assert client.get("/models", headers=plain_headers).status_code == 403
        assert (
            client.post(
                "/models",
                headers=plain_headers,
                json={
                    "name": "deepseek-chat",
                    "provider": "deepseek",
                    "upstream_url": "https://llm.example.com/v1/chat/completions",
                },
            ).status_code
            == 403
        )
        assert client.get("/models").status_code == 401

        created = client.post(
            "/models",
            headers=admin_headers,
            json={
                "name": "deepseek-chat",
                "provider": "deepseek",
                "upstream_url": "https://llm.example.com/v1/chat/completions",
                "display_name": "DeepSeek Chat",
            },
        )
        assert created.status_code == 200
        model_id = created.json()["model_id"]

        inventory = client.get("/models", headers=admin_headers).json()["models"]
        assert [item["name"] for item in inventory] == ["deepseek-chat"]
        assert inventory[0]["status"] == "active"
        assert inventory[0]["display_name"] == "DeepSeek Chat"

        bad = client.post(
            "/models",
            headers=admin_headers,
            json={
                "name": "bad name!",
                "provider": "deepseek",
                "upstream_url": "https://llm.example.com/v1/chat/completions",
            },
        )
        assert bad.status_code == 400

        disabled = client.post(
            f"/models/{model_id}/status", headers=admin_headers, json={"status": "disabled"}
        )
        assert disabled.status_code == 200
        assert client.post(
            "/models/model_missing/status", headers=admin_headers, json={"status": "disabled"}
        ).status_code == 404

        updated = client.post(
            f"/models/{model_id}",
            headers=admin_headers,
            json={"upstream_model": "deepseek-v3"},
        )
        assert updated.status_code == 200
        inventory = client.get("/models", headers=admin_headers).json()["models"]
        assert inventory[0]["status"] == "disabled"
        assert inventory[0]["upstream_model"] == "deepseek-v3"

    with Database(config.database_path).connect() as conn:
        actions = [row[0] for row in conn.execute("SELECT action FROM audit_events ORDER BY id")]
    assert "model.create" in actions
    assert "model.status" in actions
    assert "model.update" in actions


def test_visible_roles_narrow_a_model_to_matching_roles(database: Database) -> None:
    org = _seed_org(database)
    other_org = _seed_org(database, "Globex")
    with database.connect() as conn, conn:
        model_id = create_model(
            conn,
            org_id=org,
            name="vip-model",
            provider="deepseek",
            upstream_url="https://llm.example.com/v1/chat/completions",
            visible_roles=["org_admin", "builtin:user"],  # names and ids both resolve
        )
        entry = resolve_active_model(conn, org, "vip-model")
        assert entry is not None
        assert entry.visible_roles == ("builtin:org_admin", "builtin:user")
        assert is_visible_to(entry, {"builtin:user"})
        assert not is_visible_to(entry, {"builtin:auditor"})

        open_id = create_model(
            conn,
            org_id=org,
            name="open-model",
            provider="deepseek",
            upstream_url="https://llm.example.com/v1/chat/completions",
        )
        open_entry = get_model(conn, org, open_id)
        assert open_entry is not None and open_entry.visible_roles == ()
        assert is_visible_to(open_entry, set())

        with pytest.raises(ValueError, match="unknown role"):
            create_model(
                conn,
                org_id=org,
                name="bad-role-model",
                provider="deepseek",
                upstream_url="https://llm.example.com/v1/chat/completions",
                visible_roles=["no_such_role"],
            )

        assert set_model_visible_roles(conn, org_id=org, model_id=model_id, roles=["auditor"])
        assert resolve_active_model(conn, org, "vip-model").visible_roles == ("builtin:auditor",)
        assert [e.name for e in list_models(conn, org)] == ["open-model", "vip-model"]
        assert set_model_visible_roles(conn, org_id=org, model_id=model_id, roles=[])
        assert resolve_active_model(conn, org, "vip-model").visible_roles == ()
        assert not set_model_visible_roles(conn, org_id=other_org, model_id=model_id, roles=[])


def test_catalog_prices_override_model_rates_per_organization(database: Database) -> None:
    org = _seed_org(database)
    other_org = _seed_org(database, "Globex")
    now = datetime.now(timezone.utc)
    day = now.date().isoformat()
    summary = UsageSummary(
        input_tokens=1000, output_tokens=500, tool_calls=0, usage_source="provider", estimated=False
    )
    with database.connect() as conn, conn:
        model_id = create_model(
            conn,
            org_id=org,
            name="priced-model",
            provider="deepseek",
            upstream_url="https://llm.example.com/v1/chat/completions",
            input_price_per_1k=0.002,
            output_price_per_1k=0.008,
        )
        entry = get_model(conn, org, model_id)
        assert entry is not None
        assert (entry.input_price_per_1k, entry.output_price_per_1k) == (0.002, 0.008)

        with pytest.raises(ValueError, match="set together"):
            create_model(
                conn,
                org_id=org,
                name="half-priced",
                provider="deepseek",
                upstream_url="https://llm.example.com/v1/chat/completions",
                input_price_per_1k=0.001,
            )
        with pytest.raises(ValueError, match="non-negative"):
            set_model_pricing(
                conn, org_id=org, model_id=model_id,
                input_price_per_1k=-0.001, output_price_per_1k=0.002,
            )
        with pytest.raises(ValueError, match="set together"):
            set_model_pricing(
                conn, org_id=org, model_id=model_id,
                input_price_per_1k=0.001, output_price_per_1k=None,
            )

        set_model_rate(conn, model="priced-model", input_price_per_1k=9.0, output_price_per_1k=9.0)
        user_a = create_user(conn, org, "alice")
        user_b = create_user(conn, other_org, "bob")
        assert record_usage(
            conn, request_id="req-a", org_id=org, user_id=user_a,
            model="priced-model", summary=summary, ts=now,
        )
        assert record_usage(
            conn, request_id="req-b", org_id=other_org, user_id=user_b,
            model="priced-model", summary=summary, ts=now,
        )

    with database.connect() as conn:
        own = usage_report(conn, scope="model", start=day, end=day, org_id=org)
        assert [row.key for row in own.rows] == ["priced-model"]
        assert own.rows[0].cost == pytest.approx((1000 * 0.002 + 500 * 0.008) / 1000.0)
        assert own.unrated_models == []

        # Another org has no catalog row: the operator rate still applies there.
        fallback = usage_report(conn, scope="model", start=day, end=day, org_id=other_org)
        assert fallback.rows[0].cost == pytest.approx((1000 * 9.0 + 500 * 9.0) / 1000.0)
        assert fallback.unrated_models == []

    with database.connect() as conn, conn:
        assert set_model_pricing(
            conn, org_id=org, model_id=model_id,
            input_price_per_1k=None, output_price_per_1k=None,
        )
    with database.connect() as conn:
        cleared = usage_report(conn, scope="model", start=day, end=day, org_id=org)
        assert cleared.rows[0].cost == pytest.approx((1000 * 9.0 + 500 * 9.0) / 1000.0)


def test_models_api_accepts_visibility_roles_and_prices(tmp_path: Path) -> None:
    config, admin_token, _ = _api(tmp_path)
    headers = {"Authorization": f"Bearer {admin_token}"}
    with TestClient(create_app(config)) as client:
        created = client.post(
            "/models",
            headers=headers,
            json={
                "name": "priced-model",
                "provider": "deepseek",
                "upstream_url": "https://llm.example.com/v1/chat/completions",
                "visible_roles": ["user"],
                "input_price_per_1k": 0.002,
                "output_price_per_1k": 0.008,
            },
        )
        assert created.status_code == 200
        model_id = created.json()["model_id"]
        item = client.get("/models", headers=headers).json()["models"][0]
        assert item["visible_roles"] == ["builtin:user"]
        assert (item["input_price_per_1k"], item["output_price_per_1k"]) == (0.002, 0.008)

        assert client.post(
            f"/models/{model_id}", headers=headers, json={"visible_roles": []}
        ).status_code == 200
        item = client.get("/models", headers=headers).json()["models"][0]
        assert item["visible_roles"] == []
        assert item["input_price_per_1k"] == 0.002  # a roles-only update keeps prices

        assert client.post(
            f"/models/{model_id}",
            headers=headers,
            json={"input_price_per_1k": None, "output_price_per_1k": None},
        ).status_code == 200
        item = client.get("/models", headers=headers).json()["models"][0]
        assert item["input_price_per_1k"] is None and item["output_price_per_1k"] is None

        bad = client.post(
            f"/models/{model_id}", headers=headers, json={"input_price_per_1k": 0.001}
        )
        assert bad.status_code == 400
        assert client.post(
            "/models",
            headers=headers,
            json={
                "name": "bad-role-model",
                "provider": "deepseek",
                "upstream_url": "https://llm.example.com/v1/chat/completions",
                "visible_roles": ["no_such_role"],
            },
        ).status_code == 400
