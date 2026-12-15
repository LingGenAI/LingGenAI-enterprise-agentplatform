"""Period quota decisions and daily rollup aggregation (R5.2–R5.4)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from control_plane import Database
from control_plane.quota import check_period_quota, quota_status, upsert_policy
from control_plane.rbac import assign_role, create_organization, create_user
from control_plane.usage import UsageSummary, record_usage


@pytest.fixture
def database(tmp_path: Path) -> Database:
    store = Database(tmp_path / "control-plane.db")
    store.initialize()
    return store


def _summary(input_tokens: int, output_tokens: int) -> UsageSummary:
    return UsageSummary(input_tokens, output_tokens, 0, "provider", False)


def test_daily_rollup_aggregates_atomically_and_idempotently(database: Database) -> None:
    with database.connect() as conn, conn:
        org_id = create_organization(conn, "Acme")
        user_id = create_user(conn, org_id, "alice")
        day = datetime(2026, 12, 14, 10, 0, tzinfo=UTC)

        assert record_usage(
            conn, request_id="r1", org_id=org_id, user_id=user_id, model="gpt",
            summary=_summary(10, 5), ts=day,
        )
        assert record_usage(
            conn, request_id="r2", org_id=org_id, user_id=user_id, model="gpt",
            summary=_summary(5, 5), ts=day,
        )
        # Duplicate retry: neither detail nor rollup moves.
        assert not record_usage(
            conn, request_id="r2", org_id=org_id, user_id=user_id, model="gpt",
            summary=_summary(5, 5), ts=day,
        )
        # Another day gets its own bucket.
        assert record_usage(
            conn, request_id="r3", org_id=org_id, user_id=user_id, model="gpt",
            summary=_summary(1, 1), ts=day + timedelta(days=1),
        )

        rows = conn.execute(
            "SELECT day, input_tokens, output_tokens, requests FROM usage_daily ORDER BY day"
        ).fetchall()
    assert rows == [("2026-12-14", 15, 10, 2), ("2026-12-15", 1, 1, 1)]


def test_strictest_limit_wins_across_org_role_and_user(database: Database) -> None:
    with database.connect() as conn, conn:
        org_id = create_organization(conn, "Acme")
        alice = create_user(conn, org_id, "alice")
        bob = create_user(conn, org_id, "bob")
        now = datetime.now(UTC)

        upsert_policy(conn, scope="org", scope_id=org_id, period="day", token_limit=1000)
        upsert_policy(conn, scope="user", scope_id=alice, period="day", token_limit=50)
        record_usage(
            conn, request_id="r1", org_id=org_id, user_id=alice, model="gpt",
            summary=_summary(40, 20), ts=now,
        )

        decision = check_period_quota(conn, alice, now=now)
        assert decision is not None
        assert (decision.scope, decision.scope_id, decision.limit) == ("user", alice, 50)
        assert decision.action == "block" and decision.current == 60
        # bob is only under the org policy, which is not exceeded.
        assert check_period_quota(conn, bob, now=now) is None

        # A role policy applies to every member and outranks by strictness.
        assign_role(conn, bob, "builtin:user")
        upsert_policy(conn, scope="role", scope_id="builtin:user", period="day", request_limit=1)
        record_usage(
            conn, request_id="r2", org_id=org_id, user_id=bob, model="gpt",
            summary=_summary(1, 1), ts=now,
        )
        role_decision = check_period_quota(conn, bob, now=now)
        assert role_decision is not None
        assert role_decision.scope == "role" and role_decision.limit == 1


def test_month_window_and_block_priority_over_degrade(database: Database) -> None:
    with database.connect() as conn, conn:
        org_id = create_organization(conn, "Acme")
        user_id = create_user(conn, org_id, "alice")
        now = datetime(2026, 12, 14, 12, 0, tzinfo=UTC)
        last_month = now - timedelta(days=20)

        upsert_policy(conn, scope="user", scope_id=user_id, period="month", request_limit=2)
        record_usage(
            conn, request_id="old", org_id=org_id, user_id=user_id, model="gpt",
            summary=_summary(100, 100), ts=last_month,
        )
        assert check_period_quota(conn, user_id, now=now) is None  # old month excluded

        for index in range(2):
            record_usage(
                conn, request_id=f"new-{index}", org_id=org_id, user_id=user_id, model="gpt",
                summary=_summary(1, 1), ts=now,
            )
        decision = check_period_quota(conn, user_id, now=now)
        assert decision is not None
        assert decision.period == "month" and decision.current == 2

        # A looser degrade policy must not soften a violated block policy.
        upsert_policy(
            conn, scope="org", scope_id=org_id, period="day", token_limit=1,
            overflow_action="degrade", degrade_model="gpt-cheap",
        )
        final = check_period_quota(conn, user_id, now=now)
        assert final is not None and final.action == "block"


def test_quota_status_reports_policies_and_personal_counters(database: Database) -> None:
    with database.connect() as conn, conn:
        org_id = create_organization(conn, "Acme")
        user_id = create_user(conn, org_id, "alice")
        now = datetime.now(UTC)
        upsert_policy(conn, scope="user", scope_id=user_id, period="day", token_limit=1000)
        upsert_policy(conn, scope="org", scope_id=org_id, period="concurrent", concurrency_limit=5)
        record_usage(
            conn, request_id="r1", org_id=org_id, user_id=user_id, model="gpt",
            summary=_summary(120, 80), ts=now,
        )
        status = quota_status(conn, user_id, now=now)

    assert status["today"] == {"tokens": 200, "requests": 1}
    assert status["month"]["tokens"] == 200
    day_policy = next(p for p in status["policies"] if p["period"] == "day")
    assert day_policy["current_tokens"] == 200 and day_policy["token_limit"] == 1000
    concurrent = next(p for p in status["policies"] if p["period"] == "concurrent")
    assert concurrent["concurrency_limit"] == 5 and concurrent["current_concurrency"] == 0


def test_degrade_decision_carries_target_model(database: Database) -> None:
    with database.connect() as conn, conn:
        org_id = create_organization(conn, "Acme")
        user_id = create_user(conn, org_id, "alice")
        now = datetime.now(UTC)
        upsert_policy(
            conn, scope="user", scope_id=user_id, period="day", token_limit=10,
            overflow_action="degrade", degrade_model="gpt-cheap",
        )
        record_usage(
            conn, request_id="r1", org_id=org_id, user_id=user_id, model="gpt",
            summary=_summary(10, 10), ts=now,
        )
        decision = check_period_quota(conn, user_id, now=now)
    assert decision is not None
    assert decision.action == "degrade" and decision.degrade_model == "gpt-cheap"
    assert decision.usage_url == "/usage"
