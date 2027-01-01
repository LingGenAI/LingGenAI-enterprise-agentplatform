"""Policy engine (Track A · A1): rule CRUD and action evaluation.

Rules are org-scoped rows mapping an action (plus an optional resource) to an
effect: ``allow``, ``ask`` (route through approval) or ``block``. An action
pattern is either exact (``tool.exec``) or a trailing-``*`` prefix
(``tool.*``); the resource pattern behaves the same, with ``*`` meaning
"any resource".

Rules come in two scopes (W22): ``agent_id IS NULL`` is the org default;
a named ``agent_id`` scopes the rule to that one agent. Evaluation is
override, not merge: an agent-scoped match wins outright over the org
level, and only an agent with no matching scoped rule falls back to the
org set.

Within one scope, evaluation picks the most specific matching rule (exact
action beats a prefix, an exact resource beats a wildcard beats "no resource
constraint") and falls back to ``block`` when nothing matches — unknown
actions are denied by construction, so a missing or half-written rule set can
only fail closed. Write helpers run on the caller's connection without
committing.
"""

from __future__ import annotations

import sqlite3
import uuid
from dataclasses import dataclass

EFFECTS: tuple[str, ...] = ("allow", "ask", "block")

_RULE_COLUMNS = (
    "id, org_id, name, description, action, resource, effect, enabled, "
    "created_by, created_at, updated_at, agent_id"
)


class PolicyError(Exception):
    """A policy refusal safe to surface to the client."""

    def __init__(self, message: str, *, status_code: int = 400) -> None:
        super().__init__(message)
        self.status_code = status_code


@dataclass(frozen=True, slots=True)
class PolicyRule:
    id: str
    org_id: str
    name: str
    description: str
    action: str
    resource: str
    effect: str
    enabled: bool
    created_by: str
    created_at: str
    updated_at: str
    agent_id: str | None = None


@dataclass(frozen=True, slots=True)
class PolicyDecision:
    effect: str
    rule_id: str | None
    rule_name: str | None


def _validate_effect(effect: str) -> None:
    if effect not in EFFECTS:
        raise PolicyError(f"effect must be one of {', '.join(EFFECTS)}")


def validate_pattern(value: object, field: str, *, allow_star: bool) -> str:
    if not isinstance(value, str) or not value.strip():
        raise PolicyError(f"{field} must be a non-empty string")
    pattern = value.strip()
    if pattern == "*":
        if not allow_star:
            raise PolicyError(f"{field} must not be a bare '*'")
        return pattern
    if "*" in pattern:
        # Only one trailing '*' is a wildcard; a '*' anywhere else would look
        # like a pattern while matching nothing but the literal string.
        prefix = pattern[:-1] if pattern.endswith("*") else ""
        if not prefix or "*" in prefix:
            raise PolicyError(
                f"{field} wildcard must be a trailing '*' on a non-empty prefix"
            )
    return pattern


def _row_to_rule(row: tuple) -> PolicyRule:
    return PolicyRule(
        id=row[0],
        org_id=row[1],
        name=row[2],
        description=row[3],
        action=row[4],
        resource=row[5],
        effect=row[6],
        enabled=bool(row[7]),
        created_by=row[8],
        created_at=row[9],
        updated_at=row[10],
        agent_id=row[11],
    )


def matches(pattern: str, value: str | None) -> bool:
    if pattern == "*":
        return True
    if pattern.endswith("*"):
        return (value or "").startswith(pattern[:-1])
    return pattern == (value or "")


def _specificity(rule: PolicyRule) -> tuple[int, int, int]:
    """Higher is more specific: exact action > prefix; exact resource > wildcard."""

    action_score = 1 if rule.action.endswith("*") else 2
    if rule.resource == "*":
        resource_score = 0
    elif rule.resource.endswith("*"):
        resource_score = 1
    else:
        resource_score = 2
    return (action_score, resource_score, rule.resource != "*")


def create_rule(
    conn: sqlite3.Connection,
    *,
    org_id: str,
    name: str,
    action: str,
    effect: str,
    resource: str = "*",
    description: str = "",
    created_by: str,
    agent_id: str | None = None,
) -> PolicyRule:
    """Insert one rule. ``agent_id=None`` is an org-level rule; a named
    agent scopes it to that agent (which must exist in the same org).
    Names stay unique per org regardless of scope."""

    clean_name = name.strip() if isinstance(name, str) else ""
    if not clean_name:
        raise PolicyError("name must not be empty")
    action_pattern = validate_pattern(action, "action", allow_star=False)
    resource_pattern = validate_pattern(resource, "resource", allow_star=True)
    _validate_effect(effect)
    if agent_id is not None:
        target = conn.execute(
            "SELECT 1 FROM agents WHERE id = ? AND org_id = ?",
            (agent_id, org_id),
        ).fetchone()
        if target is None:
            raise PolicyError("agent not found in this organization", status_code=404)
    duplicate = conn.execute(
        "SELECT 1 FROM policy_rules WHERE org_id = ? AND name = ?",
        (org_id, clean_name),
    ).fetchone()
    if duplicate is not None:
        raise PolicyError("a rule with this name already exists", status_code=409)

    rule_id = f"rule_{uuid.uuid4().hex}"
    conn.execute(
        """
        INSERT INTO policy_rules
            (id, org_id, name, description, action, resource, effect, created_by, agent_id)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            rule_id,
            org_id,
            clean_name,
            description,
            action_pattern,
            resource_pattern,
            effect,
            created_by,
            agent_id,
        ),
    )
    return get_rule(conn, rule_id, org_id=org_id)


def get_rule(conn: sqlite3.Connection, rule_id: str, *, org_id: str) -> PolicyRule:
    row = conn.execute(
        f"SELECT {_RULE_COLUMNS} FROM policy_rules WHERE id = ? AND org_id = ?",
        (rule_id, org_id),
    ).fetchone()
    if row is None:
        raise PolicyError("rule not found", status_code=404)
    return _row_to_rule(row)


def list_rules(conn: sqlite3.Connection, *, org_id: str) -> list[PolicyRule]:
    rows = conn.execute(
        f"SELECT {_RULE_COLUMNS} FROM policy_rules WHERE org_id = ? "
        "ORDER BY created_at DESC, rowid DESC",
        (org_id,),
    ).fetchall()
    return [_row_to_rule(row) for row in rows]


def set_rule_enabled(
    conn: sqlite3.Connection, rule_id: str, *, org_id: str, enabled: bool
) -> PolicyRule:
    """Flip one rule without rewriting its pattern (ops toggle)."""

    get_rule(conn, rule_id, org_id=org_id)  # 404 when the rule is foreign
    conn.execute(
        "UPDATE policy_rules SET enabled = ?, updated_at = CURRENT_TIMESTAMP "
        "WHERE id = ? AND org_id = ?",
        (1 if enabled else 0, rule_id, org_id),
    )
    return get_rule(conn, rule_id, org_id=org_id)


def delete_rule(conn: sqlite3.Connection, rule_id: str, *, org_id: str) -> bool:
    cursor = conn.execute(
        "DELETE FROM policy_rules WHERE id = ? AND org_id = ?",
        (rule_id, org_id),
    )
    return cursor.rowcount > 0


def _best_match(
    conn: sqlite3.Connection,
    *,
    org_id: str,
    action: str,
    resource: str | None,
    agent_id: str | None,
) -> PolicyRule | None:
    """The most specific enabled match within ONE scope level.

    ``agent_id`` selects that agent's own rules; ``None`` selects org-level
    rules (``agent_id IS NULL``). Scanning in rowid order keeps ties on the
    earliest-created rule.
    """

    rows = conn.execute(
        f"SELECT {_RULE_COLUMNS} FROM policy_rules WHERE org_id = ? "
        "AND agent_id IS ? ORDER BY rowid",
        (org_id, agent_id),
    ).fetchall()
    best: PolicyRule | None = None
    for row in rows:
        rule = _row_to_rule(row)
        if not rule.enabled:
            continue
        if not matches(rule.action, action):
            continue
        if not matches(rule.resource, resource):
            continue
        if best is None or _specificity(rule) > _specificity(best):
            best = rule
    return best


def evaluate_policy(
    conn: sqlite3.Connection,
    *,
    org_id: str,
    action: str,
    resource: str | None = None,
    agent_id: str | None = None,
) -> PolicyDecision:
    """Two-scope override evaluation (W22): an agent-scoped match wins
    outright; only when the agent has no matching rule does the org-level
    set apply. Either way, no match at all means ``block`` (fail-closed)."""

    if not isinstance(action, str) or not action.strip():
        raise PolicyError("action must be a non-empty string")
    requested = action.strip()
    best = _best_match(
        conn, org_id=org_id, action=requested, resource=resource, agent_id=agent_id
    )
    if best is None and agent_id is not None:
        best = _best_match(
            conn, org_id=org_id, action=requested, resource=resource, agent_id=None
        )
    if best is None:
        return PolicyDecision(effect="block", rule_id=None, rule_name=None)
    return PolicyDecision(effect=best.effect, rule_id=best.id, rule_name=best.name)


__all__ = [
    "EFFECTS",
    "PolicyDecision",
    "PolicyError",
    "PolicyRule",
    "create_rule",
    "delete_rule",
    "evaluate_policy",
    "get_rule",
    "list_rules",
    "matches",
    "set_rule_enabled",
    "validate_pattern",
]
