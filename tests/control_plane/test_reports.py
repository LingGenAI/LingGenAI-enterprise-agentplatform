"""Usage/billing reports, CSV export, and report API authorization (R5.5)."""

from __future__ import annotations

from datetime import UTC, datetime, time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from control_plane import ControlPlaneConfig, Database, create_app
from control_plane.agents import register_agent
from control_plane.rbac import assign_role, create_organization, create_team, create_user
from control_plane.reports import report_csv, set_model_rate, usage_report
from control_plane.sessions import issue_session
from control_plane.usage import UsageSummary, record_usage

_DAY = datetime(2026, 12, 14).date()


@pytest.fixture
def database(tmp_path: Path) -> Database:
    store = Database(tmp_path / "control-plane.db")
    store.initialize()
    return store


def _record(conn, request_id, org_id, user_id, model, tokens, day=_DAY, estimated=False):
    summary = UsageSummary(
        tokens[0], tokens[1], 0, "estimated" if estimated else "provider", estimated
    )
    record_usage(
        conn,
        request_id=request_id,
        org_id=org_id,
        user_id=user_id,
        model=model,
        summary=summary,
        ts=datetime.combine(day, time(), tzinfo=UTC),
    )


def _seed(database: Database) -> dict[str, str]:
    with database.connect() as conn, conn:
        acme = create_organization(conn, "Acme", org_id="org-acme")
        beta = create_organization(conn, "Beta", org_id="org-beta")
        eng = create_team(conn, acme, "Engineering", team_id="team-eng")
        alice = create_user(conn, acme, "alice", team_id=eng, user_id="user-alice")
        bob = create_user(conn, acme, "bob", team_id=eng, user_id="user-bob")
        carol = create_user(conn, acme, "carol", user_id="user-carol")
        dave = create_user(conn, beta, "dave", user_id="user-dave")

        _record(conn, "a1", acme, alice, "gpt", (1000, 500))
        _record(conn, "a2", acme, alice, "gpt-cheap", (200, 100))
        _record(conn, "b1", acme, bob, "gpt", (1000, 500))
        _record(conn, "c1", acme, carol, "gpt", (600, 300))
        _record(conn, "d1", beta, dave, "gpt", (9999, 9999))
        _record(conn, "a3", acme, alice, "gpt", (50, 50), day=_DAY.replace(day=13))
        _record(conn, "a4", acme, alice, "gpt", (10, 10), estimated=True)
        set_model_rate(conn, model="gpt", input_price_per_1k=0.01, output_price_per_1k=0.03)
    return {
        "acme": acme,
        "beta": beta,
        "eng": eng,
        "alice": alice,
        "bob": bob,
        "carol": carol,
        "dave": dave,
    }


def test_report_dimensions_and_tenant_isolation(database: Database) -> None:
    ids = _seed(database)
    with database.connect() as conn:
        by_user = usage_report(conn, scope="user", start="2026-12-14", end="2026-12-14", org_id=ids["acme"])
        labels = {row.label: row for row in by_user.rows}
        assert set(labels) == {"alice", "bob", "carol"}
        assert labels["alice"].input_tokens == 1210  # 1000 + 200 + estimated 10
        assert labels["bob"].requests == 1

        by_team = usage_report(conn, scope="team", start="2026-12-14", end="2026-12-14", org_id=ids["acme"])
        team_labels = {row.label: row for row in by_team.rows}
        assert team_labels["Engineering"].requests == 4
        assert team_labels["(未分配部门)"].input_tokens == 600

        by_model = usage_report(conn, scope="model", start="2026-12-14", end="2026-12-14", org_id=ids["acme"])
        assert {row.key for row in by_model.rows} == {"gpt", "gpt-cheap"}

        by_org = usage_report(conn, scope="org", start="2026-12-14", end="2026-12-14")
        org_totals = {row.label: row.requests for row in by_org.rows}
        assert org_totals == {"Acme": 5, "Beta": 1}

        # A range covering both days picks up the previous day's record too.
        two_days = usage_report(conn, scope="user", start="2026-12-13", end="2026-12-14", org_id=ids["acme"])
        alice_row = next(row for row in two_days.rows if row.label == "alice")
        assert alice_row.requests == 4


def test_billing_costs_rates_and_estimated_meta(database: Database) -> None:
    ids = _seed(database)
    with database.connect() as conn:
        report = usage_report(conn, scope="model", start="2026-12-14", end="2026-12-14", org_id=ids["acme"])
        rows = {row.key: row for row in report.rows}
        # gpt: inputs 1000+1000+600+10=2610, outputs 500+500+300+10=1310
        assert rows["gpt"].cost == round(2610 * 0.01 / 1000 + 1310 * 0.03 / 1000, 4)
        assert rows["gpt-cheap"].cost is None
        assert report.unrated_models == ["gpt-cheap"]
        assert report.estimated_tokens == 20 and report.estimated_requests == 1

        csv_text = report_csv(report)
    lines = csv_text.strip().splitlines()
    assert lines[0].startswith("scope,key,label,input_tokens")
    assert any("gpt-cheap" in line and line.endswith(",,") for line in lines)
    assert "estimated_tokens,20" in lines
    assert "unrated_models,gpt-cheap" in lines


def _api_token(database: Database, user_id: str) -> str:
    with database.connect() as conn, conn:
        return issue_session(conn, user_id, idp="local", ttl_seconds=3600).token


def test_report_api_permissions_and_csv(tmp_path: Path) -> None:
    config = ControlPlaneConfig(database_path=tmp_path / "cp.db")
    database = Database(config.database_path)
    database.initialize()
    ids = _seed(database)
    with database.connect() as conn, conn:
        assign_role(conn, ids["alice"], "builtin:org_admin")
        assign_role(conn, ids["carol"], "builtin:platform_admin")
    admin_token = _api_token(database, ids["alice"])
    user_token = _api_token(database, ids["bob"])
    platform_token = _api_token(database, ids["carol"])

    with TestClient(create_app(config)) as client:
        assert client.get("/usage/report").status_code == 401
        forbidden = client.get(
            "/usage/report", headers={"Authorization": f"Bearer {user_token}"}
        )
        assert forbidden.status_code == 403

        ok = client.get(
            "/usage/report",
            params={"scope": "user", "start": "2026-12-14", "end": "2026-12-14"},
            headers={"Authorization": f"Bearer {admin_token}"},
        )
        assert ok.status_code == 200
        assert {row["label"] for row in ok.json()["rows"]} == {"alice", "bob", "carol"}

        cross = client.get(
            "/usage/report",
            params={"org_id": ids["beta"]},
            headers={"Authorization": f"Bearer {admin_token}"},
        )
        assert cross.status_code == 403
        platform = client.get(
            "/usage/report",
            params={"org_id": ids["beta"], "start": "2026-12-14", "end": "2026-12-14"},
            headers={"Authorization": f"Bearer {platform_token}"},
        )
        assert platform.status_code == 200
        assert platform.json()["rows"][0]["label"] == "dave"

        csv_response = client.get(
            "/usage/report",
            params={"format": "csv", "start": "2026-12-14", "end": "2026-12-14"},
            headers={"Authorization": f"Bearer {admin_token}"},
        )
        assert csv_response.status_code == 200
        assert csv_response.headers["content-type"].startswith("text/csv")
        assert "alice" in csv_response.text

        mine = client.get(
            "/usage/me",
            params={"start": "2026-12-14", "end": "2026-12-14"},
            headers={"Authorization": f"Bearer {user_token}"},
        )
        assert mine.status_code == 200
        assert [row["label"] for row in mine.json()["rows"]] == ["bob"]


def test_agent_and_cost_center_dimensions(database: Database) -> None:
    """A2-3/A2-4: agent-side billing over detail rows joined to the registry."""

    ids = _seed(database)
    with database.connect() as conn, conn:
        register_agent(
            conn, org_id=ids["acme"], name="Ops Bot",
            owner_id=ids["alice"], cost_center="ENG-42",
        )
        register_agent(
            conn, org_id=ids["acme"], name="Report Bot",
            owner_id=ids["bob"], cost_center="FIN-1",
        )
        ops = conn.execute("SELECT id FROM agents WHERE name = 'Ops Bot'").fetchone()[0]
        report = conn.execute("SELECT id FROM agents WHERE name = 'Report Bot'").fetchone()[0]

        # Agent-side traffic: human-session rows keep agent_id NULL.
        _record(conn, "ag1", ids["acme"], ids["alice"], "gpt", (1000, 500))
        _record(conn, "ag2", ids["acme"], ids["bob"], "gpt", (3000, 1000))
        _record(conn, "ag3", ids["acme"], ids["alice"], "gpt-cheap", (200, 400))
        conn.execute("UPDATE usage_records SET agent_id = ? WHERE request_id = 'ag1'", (ops,))
        conn.execute("UPDATE usage_records SET agent_id = ? WHERE request_id = 'ag2'", (report,))
        conn.execute("UPDATE usage_records SET agent_id = ? WHERE request_id = 'ag3'", (ops,))

    with database.connect() as conn:
        by_agent = usage_report(
            conn, scope="agent", start="2026-12-01", end="2026-12-31",
            org_id=ids["acme"],
        )
        rows = {row.label: row for row in by_agent.rows}
        assert set(rows) == {"Ops Bot", "Report Bot"}
        assert rows["Ops Bot"].input_tokens == 1200
        assert rows["Report Bot"].input_tokens == 3000
        # gpt is rated; gpt-cheap is not -> the Ops group cost stays None.
        assert rows["Ops Bot"].cost is None
        assert rows["Report Bot"].cost == round((3000 * 0.01 + 1000 * 0.03) / 1000, 4)
        assert by_agent.unrated_models == ["gpt-cheap"]

        by_center = usage_report(
            conn, scope="cost_center", start="2026-12-01", end="2026-12-31",
            org_id=ids["acme"],
        )
        centers = {row.key: row for row in by_center.rows}
        assert set(centers) == {"ENG-42", "FIN-1"}
        assert centers["ENG-42"].input_tokens == 1200
        assert centers["FIN-1"].cost == round((3000 * 0.01 + 1000 * 0.03) / 1000, 4)

        # Tenant isolation: Beta sees none of Acme's agent traffic.
        beta_view = usage_report(
            conn, scope="agent", start="2026-12-01", end="2026-12-31",
            org_id=ids["beta"],
        )
        assert beta_view.rows == []

        # CSV keeps the new dimensions honest (scope,key,label columns).
        text = report_csv(by_agent)
        assert ",Ops Bot," in text and "unrated_models,gpt-cheap" in text
