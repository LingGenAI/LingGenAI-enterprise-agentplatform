"""Agent registry and context-candidate routes (Track A A0 / Track W W2).

Thin HTTP layer over ``agents`` and ``context_candidates``. Every route works
inside the caller's organization: a foreign agent/candidate is a 404. Read
access to the roster is open to org members; writes need the matching
permission and emit audit events. ``/context/candidates?box=inbox`` requires
``context.review`` and the review decision enforces separation of duties in the
domain layer.
"""

from __future__ import annotations

from dataclasses import asdict

from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel

from .agents import (
    AgentError,
    TRANSITIONS,
    get_agent,
    list_agents,
    list_events,
    register_agent,
    transition_agent,
    update_agent,
)
from .agent_activity import sweep_inactive_agents
from .audit import record_event
from .config import ControlPlaneConfig
from .context_candidates import (
    CandidateError,
    decide_candidate,
    list_candidates,
    submit_candidate,
)
from .database import Database
from .http_common import authenticated_user
from .rbac import has_permission

__all__ = ["register_registry_routes"]


class AgentCreate(BaseModel):
    name: str
    description: str = ""
    owner_id: str | None = None
    sponsor_id: str | None = None
    team_id: str | None = None
    cost_center: str = ""
    risk_tier: str = "medium"
    version: str = "0.1.0"
    blueprint: dict = {}


class AgentUpdate(BaseModel):
    name: str | None = None
    description: str | None = None
    owner_id: str | None = None
    sponsor_id: str | None = None
    team_id: str | None = None
    cost_center: str | None = None
    risk_tier: str | None = None
    version: str | None = None
    blueprint: dict | None = None


class AgentTransition(BaseModel):
    to_state: str
    reason: str = ""


class CandidateCreate(BaseModel):
    title: str
    content: str
    kind: str = "fact"
    scope: str = "team"


class CandidateDecision(BaseModel):
    approved: bool


def _require(conn, user_id: str, permission: str) -> None:
    if not has_permission(conn, user_id, permission):
        raise HTTPException(status_code=403, detail=f"{permission} is required")


def _agent_view(conn, agent) -> dict:
    """Agent row plus the roster's display names (owner/sponsor/team)."""

    view = asdict(agent)
    for field, key, table in (
        ("owner_id", "owner_username", "users"),
        ("sponsor_id", "sponsor_username", "users"),
        ("team_id", "team_name", "teams"),
    ):
        value = getattr(agent, field)
        if value is None:
            view[key] = None
            continue
        column = "username" if table == "users" else "name"
        query = f"SELECT {column} FROM {table} WHERE id = ?"
        row = conn.execute(query, (value,)).fetchone()
        view[key] = row[0] if row else None
    return view


def _agent_error(exc: AgentError | CandidateError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=str(exc))


def register_registry_routes(
    application: FastAPI,
    database: Database,
    settings: ControlPlaneConfig,
) -> None:
    # `settings` is consumed by the inactivity sweep endpoint below.

    @application.get("/agents")
    def list_agents_api(
        state: str | None = None,
        q: str | None = None,
        authorization: str | None = Header(default=None),
    ) -> dict:
        with database.connect() as conn:
            actor = authenticated_user(conn, authorization)
            try:
                agents = list_agents(conn, org_id=actor[5], state=state, query=q)
            except AgentError as exc:
                raise _agent_error(exc) from exc
            return {"agents": [_agent_view(conn, agent) for agent in agents]}

    @application.post("/agents", status_code=201)
    def create_agent_api(
        body: AgentCreate,
        authorization: str | None = Header(default=None),
    ) -> dict:
        with database.connect() as conn, conn:
            actor = authenticated_user(conn, authorization)
            _require(conn, actor[1], "agents.manage")
            try:
                agent = register_agent(
                    conn,
                    org_id=actor[5],
                    name=body.name,
                    owner_id=body.owner_id or actor[1],
                    description=body.description,
                    sponsor_id=body.sponsor_id,
                    team_id=body.team_id,
                    cost_center=body.cost_center,
                    risk_tier=body.risk_tier,
                    version=body.version,
                    blueprint=body.blueprint,
                )
            except AgentError as exc:
                raise _agent_error(exc) from exc
            record_event(
                conn,
                action="agent.registered",
                actor_id=actor[1],
                org_id=actor[5],
                target=agent.id,
                detail={"name": agent.name},
            )
            return _agent_view(conn, agent)

    @application.get("/agents/{agent_id}")
    def get_agent_api(
        agent_id: str,
        authorization: str | None = Header(default=None),
    ) -> dict:
        with database.connect() as conn:
            actor = authenticated_user(conn, authorization)
            try:
                agent = get_agent(conn, agent_id, org_id=actor[5])
            except AgentError as exc:
                raise _agent_error(exc) from exc
            return _agent_view(conn, agent)

    @application.patch("/agents/{agent_id}")
    def patch_agent_api(
        agent_id: str,
        body: AgentUpdate,
        authorization: str | None = Header(default=None),
    ) -> dict:
        with database.connect() as conn, conn:
            actor = authenticated_user(conn, authorization)
            _require(conn, actor[1], "agents.manage")
            changes = body.model_dump(exclude_unset=True)
            try:
                agent = update_agent(conn, agent_id, org_id=actor[5], changes=changes)
            except AgentError as exc:
                raise _agent_error(exc) from exc
            record_event(
                conn,
                action="agent.updated",
                actor_id=actor[1],
                org_id=actor[5],
                target=agent_id,
                detail={"fields": sorted(changes)},
            )
            return _agent_view(conn, agent)

    @application.post("/agents/{agent_id}/transition")
    def transition_agent_api(
        agent_id: str,
        body: AgentTransition,
        authorization: str | None = Header(default=None),
    ) -> dict:
        with database.connect() as conn, conn:
            actor = authenticated_user(conn, authorization)
            _require(conn, actor[1], "agents.approve")
            try:
                agent = transition_agent(
                    conn,
                    agent_id,
                    org_id=actor[5],
                    to_state=body.to_state,
                    actor_id=actor[1],
                    reason=body.reason,
                )
            except AgentError as exc:
                raise _agent_error(exc) from exc
            record_event(
                conn,
                action="agent.transitioned",
                actor_id=actor[1],
                org_id=actor[5],
                target=agent_id,
                detail={"to_state": body.to_state, "reason": body.reason},
            )
            return _agent_view(conn, agent)

    @application.get("/agents/{agent_id}/events")
    def agent_events_api(
        agent_id: str,
        authorization: str | None = Header(default=None),
    ) -> dict:
        with database.connect() as conn:
            actor = authenticated_user(conn, authorization)
            try:
                events = list_events(conn, agent_id, org_id=actor[5])
            except AgentError as exc:
                raise _agent_error(exc) from exc
            return {"events": events}

    @application.get("/context/candidates")
    def list_candidates_api(
        box: str = "mine",
        status: str | None = None,
        authorization: str | None = Header(default=None),
    ) -> dict:
        with database.connect() as conn:
            actor = authenticated_user(conn, authorization)
            if box == "inbox":
                _require(conn, actor[1], "context.review")
                candidates = list_candidates(conn, org_id=actor[5], status=status)
            elif box == "mine":
                candidates = list_candidates(
                    conn, org_id=actor[5], author_id=actor[1], status=status
                )
            else:
                raise HTTPException(status_code=400, detail="box must be mine or inbox")
            return {"candidates": [asdict(candidate) for candidate in candidates]}

    @application.post("/context/candidates", status_code=201)
    def submit_candidate_api(
        body: CandidateCreate,
        authorization: str | None = Header(default=None),
    ) -> dict:
        with database.connect() as conn, conn:
            actor = authenticated_user(conn, authorization)
            try:
                candidate = submit_candidate(
                    conn,
                    org_id=actor[5],
                    author_id=actor[1],
                    title=body.title,
                    content=body.content,
                    kind=body.kind,
                    scope=body.scope,
                )
            except CandidateError as exc:
                raise _agent_error(exc) from exc
            record_event(
                conn,
                action="context.candidate_submitted",
                actor_id=actor[1],
                org_id=actor[5],
                target=candidate.id,
            )
            return asdict(candidate)

    @application.post("/context/candidates/{candidate_id}/decision")
    def decide_candidate_api(
        candidate_id: str,
        body: CandidateDecision,
        authorization: str | None = Header(default=None),
    ) -> dict:
        with database.connect() as conn, conn:
            actor = authenticated_user(conn, authorization)
            _require(conn, actor[1], "context.review")
            try:
                candidate = decide_candidate(
                    conn,
                    candidate_id,
                    org_id=actor[5],
                    reviewer_id=actor[1],
                    approved=body.approved,
                )
            except CandidateError as exc:
                raise _agent_error(exc) from exc
            record_event(
                conn,
                action=(
                    "context.candidate_approved"
                    if body.approved
                    else "context.candidate_rejected"
                ),
                actor_id=actor[1],
                org_id=actor[5],
                target=candidate.id,
            )
            return asdict(candidate)

    @application.post("/agents/sweep-inactive")
    def sweep_inactive_api(
        authorization: str | None = Header(default=None),
    ) -> dict:
        """Manual inactivity pass (A2-2); the background loop runs the same one."""

        with database.connect() as conn, conn:
            actor = authenticated_user(conn, authorization)
            if not has_permission(conn, actor[1], "agents.manage"):
                raise HTTPException(status_code=403, detail="agents.manage is required")
            try:
                result = sweep_inactive_agents(
                    conn,
                    warn_days=settings.agent_inactive_warn_days,
                    suspend_days=settings.agent_inactive_suspend_days,
                    org_id=actor[5],
                )
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            return result
