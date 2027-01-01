"""Agent-token and policy routes (Track A · A1 / Track W W5).

Thin HTTP layer over ``agent_tokens`` and ``policy``. Token and rule writes
need ``agents.manage`` / ``policy.manage`` and emit audit events; the ledger
never sees a token plaintext. ``POST /policy/evaluate`` accepts two principals:
a dashboard session (may evaluate any agent in its own org) or an agent token
(which may only evaluate the agent it belongs to — evaluating anyone else is a
403, so one agent cannot probe a sibling's policy envelope).
"""

from __future__ import annotations

from dataclasses import asdict
from uuid import uuid4

from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from .agent_tokens import (
    AgentTokenError,
    issue_agent_token,
    list_agent_tokens,
    revoke_agent_token,
    verify_agent_token,
)
from .agents import AgentError, record_heartbeat
from .approvals import ApprovalError, flow_for_trigger, request_approval
from .audit import record_event
from .config import ControlPlaneConfig
from .database import Database
from .delegations import (
    DelegationError,
    grant_delegation,
    list_delegations,
    revoke_delegation,
    verify_delegation,
)
from .http_common import authenticated_user, bearer_token
from .managed import effective_locked_tools, effective_max_runtime_mode
from .rate_limit import allow
from .policy import (
    PolicyDecision,
    PolicyError,
    create_rule,
    delete_rule,
    evaluate_policy,
    list_rules,
    matches,
    set_rule_enabled,
)
from .rbac import has_permission
from .sessions import verify_session
from .usage import UsageSummary, record_usage

__all__ = ["AGENT_ACTION_TRIGGER", "register_policy_routes"]


class TokenIssue(BaseModel):
    ttl_seconds: int = 3600
    device_id: str = ""


class RuleCreate(BaseModel):
    name: str
    action: str
    effect: str
    resource: str = "*"
    description: str = ""
    #: W22: scope the rule to one agent (None/absent = org-level rule).
    agent_id: str | None = None


class RuleToggle(BaseModel):
    enabled: bool


class DelegationGrant(BaseModel):
    to_agent_id: str
    scope: str
    ttl_seconds: int = 3600
    # W21: a chained re-grant names its parent; absent = a root hop.
    parent_delegation_id: str | None = None


class HeartbeatBody(BaseModel):
    """Runtime liveness + capability discovery (A3-1 first slice)."""

    capabilities: dict | None = None


class RuntimeUsageBody(BaseModel):
    """Self-reported usage from a gated runtime (W16, estimated billing)."""

    model: str
    input_tokens: int = 0
    output_tokens: int = 0
    requests: int = 1
    tool_calls: int = 0
    request_id: str | None = None


class PolicyEvaluate(BaseModel):
    action: str
    agent_id: str | None = None
    resource: str | None = None


class PolicyEnforce(PolicyEvaluate):
    """Same shape as evaluate, plus the payload an approval would govern."""

    payload: dict = {}
    #: OBO (A1-2): a `dlgt_` credential presented by the TRUSTEE's agent token.
    delegation_token: str | None = None


#: The approval-flow trigger that governs policy ``ask`` decisions (A1-4).
#: One flow per organization decides who clears agent actions and how fast.
AGENT_ACTION_TRIGGER = "agent.action"

#: Intersection severity for delegated enforcement (D12: 取交集，不放大).
_SEVERITY = {"allow": 0, "ask": 1, "block": 2}


def _strictest(left: PolicyDecision, right: PolicyDecision) -> PolicyDecision:
    """The tighter of two decisions; ties keep the trustee's rule hit."""

    if _SEVERITY[left.effect] >= _SEVERITY[right.effect]:
        return left
    return right


def _require(conn, user_id: str, permission: str) -> None:
    if not has_permission(conn, user_id, permission):
        raise HTTPException(status_code=403, detail=f"{permission} is required")


def _domain_error(exc: AgentTokenError | PolicyError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=str(exc))


def _issue_view(issued) -> dict:
    """Token metadata with the one-time plaintext attached."""

    view = {
        "id": issued.token_id,
        "agent_id": issued.agent_id,
        "org_id": issued.org_id,
        "token": issued.token,
        "expires_at": issued.expires_at.isoformat(),
    }
    return view


def register_policy_routes(
    application: FastAPI,
    database: Database,
    settings: ControlPlaneConfig,
) -> None:
    del settings  # configuration is read through the shared database handle

    def _heartbeat_impl(
        store: Database, body: HeartbeatBody, authorization: str | None, agent_id: str | None
    ) -> dict:
        token = bearer_token(authorization)
        with store.connect() as conn, conn:
            context = verify_agent_token(conn, token)
            if context is None:
                raise HTTPException(
                    status_code=401,
                    detail="unknown or expired agent token",
                )
            if agent_id is None:
                agent_id = context.agent_id  # the /agents/self channel
            elif context.agent_id != agent_id:
                raise HTTPException(
                    status_code=403,
                    detail="an agent token can only heartbeat its own agent",
                )
            try:
                agent = record_heartbeat(
                    conn,
                    agent_id,
                    org_id=context.org_id,
                    capabilities=body.capabilities,
                )
            except AgentError as exc:
                raise HTTPException(
                    status_code=exc.status_code, detail=str(exc)
                ) from exc
            return {
                "agent_id": agent.id,
                "lifecycle_state": agent.lifecycle_state,
                "last_seen_at": agent.last_seen_at,
                "runtime_capabilities": agent.runtime_capabilities,
            }

    @application.post("/agents/{agent_id}/tokens", status_code=201)
    def issue_token_api(
        agent_id: str,
        body: TokenIssue,
        authorization: str | None = Header(default=None),
    ) -> dict:
        with database.connect() as conn, conn:
            actor = authenticated_user(conn, authorization)
            # W36: issuance is quota'd per actor — a hammering script must
            # not pile up live credentials. No audit row: throttling is
            # protection, not governance.
            if not allow(f"issue-token:{actor[1]}"):
                raise HTTPException(
                    status_code=429,
                    detail="too many tokens issued; retry in about a minute",
                )
            _require(conn, actor[1], "agents.manage")
            try:
                issued = issue_agent_token(
                    conn,
                    org_id=actor[5],
                    agent_id=agent_id,
                    issued_by=actor[1],
                    ttl_seconds=body.ttl_seconds,
                    device_id=body.device_id,
                )
            except AgentTokenError as exc:
                raise _domain_error(exc) from exc
            record_event(
                conn,
                action="agent.token.issued",
                actor_id=actor[1],
                org_id=actor[5],
                target=issued.token_id,
                detail={
                    "agent_id": issued.agent_id,
                    "ttl_seconds": body.ttl_seconds,
                    "expires_at": issued.expires_at.isoformat(),
                },
            )
            return _issue_view(issued)

    @application.get("/agents/{agent_id}/tokens")
    def list_tokens_api(
        agent_id: str,
        authorization: str | None = Header(default=None),
    ) -> dict:
        with database.connect() as conn:
            actor = authenticated_user(conn, authorization)
            _require(conn, actor[1], "agents.manage")
            try:
                tokens = list_agent_tokens(conn, org_id=actor[5], agent_id=agent_id)
            except AgentTokenError as exc:
                raise _domain_error(exc) from exc
            return {"tokens": tokens}

    @application.post("/agents/tokens/{token_id}/revoke")
    def revoke_token_api(
        token_id: str,
        authorization: str | None = Header(default=None),
    ) -> dict:
        with database.connect() as conn, conn:
            actor = authenticated_user(conn, authorization)
            _require(conn, actor[1], "agents.manage")
            revoked = revoke_agent_token(conn, org_id=actor[5], token_id=token_id)
            if not revoked:
                raise HTTPException(status_code=404, detail="token not found")
            record_event(
                conn,
                action="agent.token.revoked",
                actor_id=actor[1],
                org_id=actor[5],
                target=token_id,
            )
            return {"revoked": True}

    @application.get("/policy/rules")
    def list_rules_api(
        authorization: str | None = Header(default=None),
    ) -> dict:
        with database.connect() as conn:
            actor = authenticated_user(conn, authorization)
            _require(conn, actor[1], "policy.manage")
            return {"rules": [asdict(rule) for rule in list_rules(conn, org_id=actor[5])]}

    @application.post("/policy/rules", status_code=201)
    def create_rule_api(
        body: RuleCreate,
        authorization: str | None = Header(default=None),
    ) -> dict:
        with database.connect() as conn, conn:
            actor = authenticated_user(conn, authorization)
            _require(conn, actor[1], "policy.manage")
            try:
                rule = create_rule(
                    conn,
                    org_id=actor[5],
                    name=body.name,
                    action=body.action,
                    effect=body.effect,
                    resource=body.resource,
                    description=body.description,
                    created_by=actor[1],
                    agent_id=body.agent_id,
                )
            except PolicyError as exc:
                raise _domain_error(exc) from exc
            record_event(
                conn,
                action="policy.rule.created",
                actor_id=actor[1],
                org_id=actor[5],
                target=rule.id,
                detail={
                    "name": rule.name,
                    "action": rule.action,
                    "effect": rule.effect,
                    **({"agent_id": rule.agent_id} if rule.agent_id else {}),
                },
            )
            return asdict(rule)

    @application.patch("/policy/rules/{rule_id}")
    def toggle_rule_api(
        rule_id: str,
        body: RuleToggle,
        authorization: str | None = Header(default=None),
    ) -> dict:
        with database.connect() as conn, conn:
            actor = authenticated_user(conn, authorization)
            _require(conn, actor[1], "policy.manage")
            try:
                rule = set_rule_enabled(
                    conn, rule_id, org_id=actor[5], enabled=body.enabled
                )
            except PolicyError as exc:
                raise _domain_error(exc) from exc
            record_event(
                conn,
                action="policy.rule.updated",
                actor_id=actor[1],
                org_id=actor[5],
                target=rule.id,
                detail={"enabled": body.enabled},
            )
            return asdict(rule)

    @application.delete("/policy/rules/{rule_id}")
    def delete_rule_api(
        rule_id: str,
        authorization: str | None = Header(default=None),
    ) -> dict:
        with database.connect() as conn, conn:
            actor = authenticated_user(conn, authorization)
            _require(conn, actor[1], "policy.manage")
            if not delete_rule(conn, rule_id, org_id=actor[5]):
                raise HTTPException(status_code=404, detail="rule not found")
            record_event(
                conn,
                action="policy.rule.deleted",
                actor_id=actor[1],
                org_id=actor[5],
                target=rule_id,
            )
            return {"deleted": True}

    def _resolve_principal(conn, token: str, claimed_agent_id: str | None):
        """Shared auth for evaluate/enforce: session first, agent token second.

        Returns ``(org_id, agent_id, initiator_type, initiator_id)``. An agent
        token pins the agent to its own; a session may name any agent in its
        org (404 for a foreign one).
        """

        session = verify_session(conn, token)
        if session is not None:
            org_id = session[5]
            agent_id = claimed_agent_id
            if agent_id:
                row = conn.execute(
                    "SELECT 1 FROM agents WHERE id = ? AND org_id = ?",
                    (agent_id, org_id),
                ).fetchone()
                if row is None:
                    raise HTTPException(status_code=404, detail="agent not found")
            return org_id, agent_id, "user", session[1]
        context = verify_agent_token(conn, token)
        if context is None:
            raise HTTPException(
                status_code=401,
                detail="unknown or expired session or agent token",
            )
        if claimed_agent_id and claimed_agent_id != context.agent_id:
            raise HTTPException(
                status_code=403,
                detail="an agent token can only act for its own agent",
            )
        return context.org_id, context.agent_id, "agent", context.agent_id

    @application.post("/policy/evaluate")
    def evaluate_api(
        body: PolicyEvaluate,
        authorization: str | None = Header(default=None),
    ) -> dict:
        token = bearer_token(authorization)
        with database.connect() as conn, conn:
            org_id, agent_id, _initiator_type, _initiator_id = _resolve_principal(
                conn, token, body.agent_id
            )
            try:
                decision = evaluate_policy(
                    conn,
                    org_id=org_id,
                    action=body.action,
                    resource=body.resource,
                    agent_id=agent_id,
                )
            except PolicyError as exc:
                raise _domain_error(exc) from exc
            response = asdict(decision)
            response["agent_id"] = agent_id
            response["action"] = body.action
            return response

    @application.post("/policy/enforce", status_code=202)
    def enforce_api(
        body: PolicyEnforce,
        authorization: str | None = Header(default=None),
    ) -> dict:
        """The agent action gate (A1-4 + A1-2): one call, three outcomes.

        ``block`` -> 403 with the rule that hit. ``allow`` -> 200. ``ask`` ->
        an approval request whose human requester is the agent's owner; with
        no flow configured the ask FAILS CLOSED (403) — it is never silently
        allowed.

        With ``delegation_token`` the trustee enforces ON BEHALF OF the
        delegator: the verdict is the scope boundary ∩ every chained
        delegator's policy ∩ the trustee's policy — a delegation never widens
        what any agent in the chain could do alone (D12: 交集、不放大) — and
        the audit chain records the whole chain (W21).
        """

        token = bearer_token(authorization)
        with database.connect() as conn, conn:
            org_id, agent_id, initiator_type, initiator_id = _resolve_principal(
                conn, token, body.agent_id
            )
            if agent_id is None:
                raise HTTPException(
                    status_code=400,
                    detail="agent_id is required to enforce an agent action",
                )
            chain = [agent_id]
            on_behalf_of: str | None = None
            delegation_id: str | None = None
            block_reason = "action blocked by policy"
            if body.delegation_token is not None:
                if initiator_type != "agent":
                    raise HTTPException(
                        status_code=400,
                        detail="delegation enforcement requires an agent token",
                    )
                context = verify_delegation(conn, body.delegation_token)
                if context is None:
                    raise HTTPException(
                        status_code=401,
                        detail="unknown or expired delegation token",
                    )
                if context.to_agent_id != agent_id:
                    raise HTTPException(
                        status_code=403,
                        detail="this delegation does not name the presenting agent",
                    )
                # W21: the chain runs root → … → this grant's delegator, and
                # on_behalf_of is the ROOT (the principal the chain serves).
                delegators = (
                    list(context.agent_chain) if context.agent_chain
                    else [context.from_agent_id]
                )
                scopes = (
                    list(context.scopes) if context.scopes else [context.scope]
                )
                on_behalf_of = delegators[0]
                delegation_id = context.delegation_id
                chain = [*delegators, agent_id]
                try:
                    if not all(matches(scope, body.action) for scope in scopes):
                        decision = PolicyDecision(
                            effect="block", rule_id=None, rule_name=None
                        )
                        block_reason = "action is outside the delegated scope"
                    else:
                        decision: PolicyDecision | None = None
                        for chain_agent in (*delegators, agent_id):
                            verdict = evaluate_policy(
                                conn,
                                org_id=org_id,
                                action=body.action,
                                resource=body.resource,
                                agent_id=chain_agent,
                            )
                            decision = (
                                verdict
                                if decision is None
                                else _strictest(decision, verdict)
                            )
                except PolicyError as exc:
                    raise _domain_error(exc) from exc
            else:
                try:
                    decision = evaluate_policy(
                        conn,
                        org_id=org_id,
                        action=body.action,
                        resource=body.resource,
                        agent_id=agent_id,
                    )
                except PolicyError as exc:
                    raise _domain_error(exc) from exc

            def audit_detail(outcome: str | None = None, approval_id: str | None = None) -> dict:
                detail = {
                    "action": body.action,
                    "resource": body.resource,
                    "agent_id": agent_id,
                }
                if on_behalf_of is not None:
                    detail["on_behalf_of"] = on_behalf_of
                if delegation_id is not None:
                    detail["delegation_id"] = delegation_id
                if outcome is not None:
                    detail["outcome"] = outcome
                if approval_id is not None:
                    detail["approval_id"] = approval_id
                return detail

            if decision.effect == "block":
                record_event(
                    conn,
                    action="policy.enforced",
                    actor_id=None,
                    org_id=org_id,
                    target=agent_id,
                    detail=audit_detail(),
                    initiator_type=initiator_type,
                    initiator_id=initiator_id,
                    agent_chain=chain,
                    rule_hit=decision.rule_id,
                )
                raise HTTPException(
                    status_code=403,
                    detail={
                        "error": block_reason,
                        "effect": "block",
                        "rule_id": decision.rule_id,
                        "rule_name": decision.rule_name,
                        "action": body.action,
                    },
                )
            if decision.effect == "allow":
                record_event(
                    conn,
                    action="policy.enforced",
                    actor_id=None,
                    org_id=org_id,
                    target=agent_id,
                    detail=audit_detail(),
                    initiator_type=initiator_type,
                    initiator_id=initiator_id,
                    agent_chain=chain,
                    rule_hit=decision.rule_id,
                )
                response = asdict(decision)
                response["agent_id"] = agent_id
                response["action"] = body.action
                if on_behalf_of is not None:
                    response["on_behalf_of"] = on_behalf_of
                return JSONResponse(status_code=200, content=response)
            # ask: needs a flow; without one the action stays closed.
            if flow_for_trigger(conn, org_id, AGENT_ACTION_TRIGGER) is None:
                record_event(
                    conn,
                    action="policy.enforced",
                    actor_id=None,
                    org_id=org_id,
                    target=agent_id,
                    detail=audit_detail(outcome="closed_without_flow"),
                    initiator_type=initiator_type,
                    initiator_id=initiator_id,
                    agent_chain=chain,
                    rule_hit=decision.rule_id,
                )
                raise HTTPException(
                    status_code=403,
                    detail={
                        "error": (
                            "action requires approval but no flow is configured "
                            f"for trigger {AGENT_ACTION_TRIGGER}"
                        ),
                        "effect": "ask",
                        "rule_id": decision.rule_id,
                        "rule_name": decision.rule_name,
                    },
                )
            # The accountable human for a delegated action is the TRUSTEE's
            # owner (the executing agent); the chain records the delegator.
            owner = conn.execute(
                "SELECT owner_id FROM agents WHERE id = ? AND org_id = ?",
                (agent_id, org_id),
            ).fetchone()
            try:
                request = request_approval(
                    conn,
                    org_id=org_id,
                    trigger=AGENT_ACTION_TRIGGER,
                    requester_id=owner[0],
                    payload={
                        "action": body.action,
                        "resource": body.resource,
                        "payload": body.payload,
                        **(
                            {"on_behalf_of": on_behalf_of, "delegation_id": delegation_id}
                            if on_behalf_of is not None
                            else {}
                        ),
                    },
                    requester_type="agent",
                    requester_agent_id=agent_id,
                )
            except ApprovalError as exc:
                raise HTTPException(
                    status_code=exc.status_code, detail=str(exc)
                ) from exc
            record_event(
                conn,
                action="policy.enforced",
                actor_id=owner[0],
                org_id=org_id,
                target=agent_id,
                detail=audit_detail(
                    outcome="approval_requested", approval_id=request.id
                ),
                initiator_type=initiator_type,
                initiator_id=initiator_id,
                agent_chain=chain,
                rule_hit=decision.rule_id,
            )
            return {
                "effect": "ask",
                "rule_id": decision.rule_id,
                "rule_name": decision.rule_name,
                "agent_id": agent_id,
                "action": body.action,
                "approval_id": request.id,
                "status": request.status,
            }

    @application.post("/agents/self/usage")
    def runtime_usage_api(
        body: RuntimeUsageBody,
        authorization: str | None = Header(default=None),
    ) -> dict:
        """Runtime-reported usage for gated CLI runs (W16, A3-1 closing).

        Estimated billing: tokens are the runtime's own count, the row lands
        on the agent's OWNER, and agent/cost_center reports pick it up. A
        repeated ``request_id`` is a no-op (INSERT OR IGNORE) — retries never
        double-bill. Operational data, so the audit chain stays untouched.
        """

        if body.input_tokens < 0 or body.output_tokens < 0 or body.requests <= 0:
            raise HTTPException(
                status_code=400, detail="token counts must be >= 0 and requests > 0"
            )
        token = bearer_token(authorization)
        with database.connect() as conn, conn:
            context = verify_agent_token(conn, token)
            if context is None:
                raise HTTPException(
                    status_code=401, detail="unknown or expired agent token"
                )
            owner = conn.execute(
                "SELECT owner_id FROM agents WHERE id = ?", (context.agent_id,)
            ).fetchone()
            record_usage(
                conn,
                request_id=body.request_id or f"runtime-{context.token_id}-{uuid4().hex[:12]}",
                org_id=context.org_id,
                user_id=owner[0],
                model=body.model,
                summary=UsageSummary(
                    input_tokens=body.input_tokens,
                    output_tokens=body.output_tokens,
                    tool_calls=body.tool_calls,
                    usage_source="runtime",
                    estimated=True,
                ),
                agent_id=context.agent_id,
            )
            return {"recorded": True, "agent_id": context.agent_id}

    @application.get("/agents/self/locked-tools")
    def locked_tools_self_api(
        authorization: str | None = Header(default=None),
    ) -> dict:
        """The caller's org runtime constraints (W20/W29) for the gate
        pre-check: the locked toolset and the permission-mode ceiling.

        Machine channel like heartbeat: an ``agt_`` token resolves to its own
        org. A session token also resolves — the answer is org-scoped, not
        secret, and the user-side surfaces reuse it.
        """

        token = bearer_token(authorization)
        with database.connect() as conn:
            org_id, _agent_id, _initiator_type, _initiator_id = _resolve_principal(
                conn, token, None
            )
            return {
                "locked_tools": effective_locked_tools(conn, org_id) or [],
                "max_runtime_mode": effective_max_runtime_mode(conn, org_id) or "",
            }

    @application.post("/agents/self/heartbeat")
    def heartbeat_self_api(
        body: HeartbeatBody,
        authorization: str | None = Header(default=None),
    ) -> dict:
        """Same channel for runtimes that do not know their own agent id.

        Registered BEFORE the ``{agent_id}`` route so ``self`` is not
        captured as a path parameter.
        """

        return _heartbeat_impl(database, body, authorization, None)

    @application.post("/agents/{agent_id}/heartbeat")
    def heartbeat_api(
        agent_id: str,
        body: HeartbeatBody,
        authorization: str | None = Header(default=None),
    ) -> dict:
        """Machine-only liveness channel (A3-1): the runtime's own token.

        A session gets a 401 (no session token matches an agent credential) —
        this is not a dashboard surface. A suspended or retired agent fails
        here with 401 because its token was already revoked by the lifecycle
        coupling, which is precisely how a runtime learns to stand down.
        """

        return _heartbeat_impl(database, body, authorization, agent_id)

    @application.post("/agents/{agent_id}/delegations", status_code=201)
    def grant_delegation_api(
        agent_id: str,
        body: DelegationGrant,
        authorization: str | None = Header(default=None),
    ) -> dict:
        """Grant an OBO credential (A1-2). Session needs ``agents.manage``;
        the DELEGATING agent's own token may grant without a session."""

        token = bearer_token(authorization)
        with database.connect() as conn, conn:
            org_id, _principal_agent_id, initiator_type, initiator_id = _resolve_principal(
                conn, token, agent_id
            )
            if initiator_type == "user":
                _require(conn, initiator_id, "agents.manage")
                issued_by = initiator_id
            else:
                # The presenting agent token IS the delegator's own
                # authorization (resolve_principal already pinned it to
                # agent_id); the accountable issuer is still its owner.
                issued_by = conn.execute(
                    "SELECT owner_id FROM agents WHERE id = ? AND org_id = ?",
                    (agent_id, org_id),
                ).fetchone()[0]
            try:
                granted = grant_delegation(
                    conn,
                    org_id=org_id,
                    from_agent_id=agent_id,
                    to_agent_id=body.to_agent_id,
                    scope=body.scope,
                    issued_by=issued_by,
                    ttl_seconds=body.ttl_seconds,
                    parent_delegation_id=body.parent_delegation_id,
                )
            except DelegationError as exc:
                raise HTTPException(
                    status_code=exc.status_code, detail=str(exc)
                ) from exc
            record_event(
                conn,
                action="delegation.granted",
                actor_id=None,
                org_id=org_id,
                target=granted.delegation_id,
                detail={
                    "from_agent_id": granted.from_agent_id,
                    "to_agent_id": granted.to_agent_id,
                    "scope": granted.scope,
                    "ttl_seconds": body.ttl_seconds,
                },
                initiator_type=initiator_type,
                initiator_id=initiator_id,
                agent_chain=[granted.from_agent_id, granted.to_agent_id],
                on_behalf_of=granted.from_agent_id,
            )
            return {
                "id": granted.delegation_id,
                "from_agent_id": granted.from_agent_id,
                "to_agent_id": granted.to_agent_id,
                "org_id": granted.org_id,
                "scope": granted.scope,
                "token": granted.token,
                "expires_at": granted.expires_at.isoformat(),
            }

    @application.get("/agents/{agent_id}/delegations")
    def list_delegations_api(
        agent_id: str,
        authorization: str | None = Header(default=None),
    ) -> dict:
        with database.connect() as conn:
            actor = authenticated_user(conn, authorization)
            _require(conn, actor[1], "agents.manage")
            try:
                delegations = list_delegations(
                    conn, org_id=actor[5], agent_id=agent_id
                )
            except DelegationError as exc:
                raise HTTPException(
                    status_code=exc.status_code, detail=str(exc)
                ) from exc
            return {"delegations": delegations}

    @application.post("/agents/delegations/{delegation_id}/revoke")
    def revoke_delegation_api(
        delegation_id: str,
        authorization: str | None = Header(default=None),
    ) -> dict:
        with database.connect() as conn, conn:
            actor = authenticated_user(conn, authorization)
            _require(conn, actor[1], "agents.manage")
            if not revoke_delegation(conn, org_id=actor[5], delegation_id=delegation_id):
                raise HTTPException(status_code=404, detail="delegation not found")
            record_event(
                conn,
                action="delegation.revoked",
                actor_id=actor[1],
                org_id=actor[5],
                target=delegation_id,
            )
            return {"revoked": True}
