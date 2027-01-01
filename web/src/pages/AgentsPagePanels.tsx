import { Bot, Plus, RefreshCw } from "lucide-react";
import { Button } from "@nous-research/ui/ui/components/button";
import { Spinner } from "@nous-research/ui/ui/components/spinner";
import { cn } from "@/lib/utils";
import type { AgentView, AgentLifecycleEvent, PolicyDecisionView } from "@/lib/control-plane";
import { AGENT_STATES, nextAgentStates } from "@/lib/agent-lifecycle";

const RISK_TIERS = ["low", "medium", "high"] as const;

/** AgentsPage 的分区组件（W39 拆分）：表单/筛选栏/列表/详情各自独立。 */

export interface RosterCopy {
  title?: string;
  subtitle?: string;
  register?: string;
  createTitle?: string;
  name?: string;
  costCenter?: string;
  riskTier?: string;
  description?: string;
  cancel?: string;
  submitting?: string;
  submit?: string;
  empty?: string;
  filterAll?: string;
  searchPlaceholder?: string;
  selectHint?: string;
  owner?: string;
  blueprintTitle?: string;
  selfApprovalNote?: string;
  readOnlyNote?: string;
  probeTitle?: string;
  probeHint?: string;
  probeAction?: string;
  probeResource?: string;
  probeResourcePlaceholder?: string;
  probing?: string;
  probeSubmit?: string;
  probeFailed?: string;
  probeRuleHit?: string;
  probeNoRule?: string;
  probeEffects?: Record<string, string>;
  eventsTitle?: string;
  states?: Record<string, string>;
  actions?: Record<string, string>;
  risks?: Record<string, string>;
  [key: string]: unknown;
}

export function AgentCreateForm({
  copy,
  form,
  busy,
  onFormChange,
  onSubmit,
  onCancel,
}: {
  copy: RosterCopy;
  form: { name: string; description: string; cost_center: string; risk_tier: string };
  busy: string | null;
  onFormChange: (next: typeof form) => void;
  onSubmit: () => void;
  onCancel: () => void;
}) {
  const riskLabel = (tier: string) => copy.risks?.[tier] ?? tier;
  return (
    <form
      aria-label={copy.createTitle ?? "Register a new agent"}
      data-testid="agent-create-form"
      className="flex flex-col gap-3 rounded-lg border border-current/15 p-4"
      onSubmit={(event) => {
        event.preventDefault();
        onSubmit();
      }}
    >
      <h2 className="text-sm font-semibold text-text-primary">
        {copy.createTitle ?? "Register a new agent"}
      </h2>
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
        <label className="flex flex-col gap-1 text-xs text-text-secondary">
          {copy.name ?? "Name"}
          <input
            required
            aria-label={copy.name ?? "Name"}
            value={form.name}
            onChange={(event) => onFormChange({ ...form, name: event.target.value })}
            className="rounded border border-current/20 bg-transparent px-2 py-1.5 text-sm text-text-primary"
          />
        </label>
        <label className="flex flex-col gap-1 text-xs text-text-secondary">
          {copy.costCenter ?? "Cost center"}
          <input
            aria-label={copy.costCenter ?? "Cost center"}
            value={form.cost_center}
            onChange={(event) => onFormChange({ ...form, cost_center: event.target.value })}
            className="rounded border border-current/20 bg-transparent px-2 py-1.5 text-sm text-text-primary"
          />
        </label>
        <label className="flex flex-col gap-1 text-xs text-text-secondary">
          {copy.riskTier ?? "Risk tier"}
          <select
            aria-label={copy.riskTier ?? "Risk tier"}
            value={form.risk_tier}
            onChange={(event) => onFormChange({ ...form, risk_tier: event.target.value })}
            className="rounded border border-current/20 bg-transparent px-2 py-1.5 text-sm text-text-primary"
          >
            {RISK_TIERS.map((tier) => (
              <option key={tier} value={tier}>
                {riskLabel(tier)}
              </option>
            ))}
          </select>
        </label>
        <label className="flex flex-col gap-1 text-xs text-text-secondary">
          {copy.description ?? "Description"}
          <input
            aria-label={copy.description ?? "Description"}
            value={form.description}
            onChange={(event) => onFormChange({ ...form, description: event.target.value })}
            className="rounded border border-current/20 bg-transparent px-2 py-1.5 text-sm text-text-primary"
          />
        </label>
      </div>
      <div className="flex items-center justify-end gap-2">
        <Button ghost size="sm" type="button" onClick={onCancel}>
          {copy.cancel ?? "Cancel"}
        </Button>
        <Button size="sm" type="submit" disabled={busy === "create" || !form.name.trim()}>
          {busy === "create" ? (copy.submitting ?? "Creating…") : (copy.submit ?? "Create")}
        </Button>
      </div>
    </form>
  );
}

export function StateFilterBar({
  copy,
  stateFilter,
  query,
  onStateFilter,
  onQuery,
}: {
  copy: RosterCopy;
  stateFilter: string;
  query: string;
  onStateFilter: (state: string) => void;
  onQuery: (query: string) => void;
}) {
  const stateLabel = (state: string) => copy.states?.[state] ?? state;
  const chip = (active: boolean) =>
    cn(
      "rounded border px-2.5 py-1 text-xs",
      active
        ? "border-midground/60 text-midground"
        : "border-current/15 text-text-secondary hover:text-midground",
    );
  return (
    <div className="flex flex-wrap items-center gap-2">
      <div role="group" aria-label="Lifecycle filter" className="flex flex-wrap gap-1.5">
        <button
          type="button"
          aria-pressed={stateFilter === "all"}
          onClick={() => onStateFilter("all")}
          className={chip(stateFilter === "all")}
        >
          {copy.filterAll ?? "All"}
        </button>
        {AGENT_STATES.map((state) => (
          <button
            key={state}
            type="button"
            aria-pressed={stateFilter === state}
            onClick={() => onStateFilter(state)}
            className={chip(stateFilter === state)}
          >
            {stateLabel(state)}
          </button>
        ))}
      </div>
      <input
        aria-label={copy.searchPlaceholder ?? "Search agents…"}
        placeholder={copy.searchPlaceholder ?? "Search agents…"}
        value={query}
        onChange={(event) => onQuery(event.target.value)}
        className="ms-auto w-full max-w-xs rounded border border-current/20 bg-transparent px-2 py-1 text-sm text-text-primary"
      />
    </div>
  );
}

export function AgentListPanel({
  copy,
  agents,
  selectedId,
  onSelect,
}: {
  copy: RosterCopy;
  agents: AgentView[];
  selectedId: string | null;
  onSelect: (id: string) => void;
}) {
  const stateLabel = (state: string) => copy.states?.[state] ?? state;
  const riskLabel = (tier: string) => copy.risks?.[tier] ?? tier;
  if (agents.length === 0) {
    return (
      <p className="p-4 text-sm text-text-tertiary">{copy.empty ?? "No agents registered yet."}</p>
    );
  }
  return (
    <ul className="min-h-0 flex-1 overflow-y-auto" data-testid="agents-list">
      {agents.map((agent) => {
        const active = agent.id === selectedId;
        return (
          <li key={agent.id}>
            <button
              type="button"
              aria-pressed={active}
              onClick={() => onSelect(agent.id)}
              className={cn(
                "flex w-full flex-col gap-1 border-b border-current/10 px-3 py-2 text-left",
                active
                  ? "bg-midground/10 text-midground"
                  : "text-text-secondary hover:text-midground",
              )}
            >
              <span className="flex items-center justify-between gap-2">
                <span className="truncate text-sm">{agent.name}</span>
                <span className="shrink-0 text-xs text-text-tertiary">
                  {stateLabel(agent.lifecycle_state)}
                </span>
              </span>
              <span className="flex items-center gap-2 text-xs text-text-tertiary">
                <span>v{agent.version}</span>
                <span>{riskLabel(agent.risk_tier)}</span>
                {agent.cost_center ? <span>{agent.cost_center}</span> : null}
              </span>
            </button>
          </li>
        );
      })}
    </ul>
  );
}

export function PolicyProbePanel({
  copy,
  form,
  busy,
  decision,
  error,
  onFormChange,
  onSubmit,
}: {
  copy: RosterCopy;
  form: { action: string; resource: string };
  busy: boolean;
  decision: PolicyDecisionView | null;
  error: string;
  onFormChange: (next: { action: string; resource: string }) => void;
  onSubmit: () => void;
}) {
  return (
    <div>
      <h3 className="text-xs tracking-[0.08em] text-text-tertiary">
        {copy.probeTitle ?? "Check a policy decision"}
      </h3>
      <p className="mt-0.5 text-xs text-text-tertiary">
        {copy.probeHint ??
          "Read-only: what would the policy say if this agent tried the action?"}
      </p>
      <form
        aria-label={copy.probeTitle ?? "Check a policy decision"}
        data-testid="policy-probe-form"
        className="mt-1.5 flex flex-wrap items-center gap-2"
        onSubmit={(event) => {
          event.preventDefault();
          onSubmit();
        }}
      >
        <input
          required
          aria-label={copy.probeAction ?? "Action"}
          placeholder="tool.write"
          value={form.action}
          onChange={(event) => onFormChange({ ...form, action: event.target.value })}
          className="w-44 rounded border border-current/20 bg-transparent px-2 py-1 text-sm text-text-primary"
        />
        <input
          aria-label={copy.probeResource ?? "Resource"}
          placeholder={copy.probeResourcePlaceholder ?? "resource (optional)"}
          value={form.resource}
          onChange={(event) => onFormChange({ ...form, resource: event.target.value })}
          className="w-44 rounded border border-current/20 bg-transparent px-2 py-1 text-sm text-text-primary"
        />
        <Button size="sm" type="submit" disabled={busy || !form.action.trim()}>
          {busy ? (copy.probing ?? "Checking…") : (copy.probeSubmit ?? "Check")}
        </Button>
      </form>
      {error ? (
        <p role="alert" className="mt-1 text-xs text-red-400" data-testid="policy-probe-error">
          {error}
        </p>
      ) : null}
      {decision ? (
        <div
          className="mt-2 flex flex-wrap items-center gap-2 text-sm"
          data-testid="policy-probe-result"
        >
          <span
            className={cn(
              "rounded border px-2 py-0.5 text-xs font-medium",
              decision.effect === "allow" && "border-emerald-500/40 text-emerald-300",
              decision.effect === "ask" && "border-amber-500/40 text-amber-300",
              decision.effect === "block" && "border-red-500/40 text-red-300",
            )}
          >
            {copy.probeEffects?.[decision.effect] ?? decision.effect}
          </span>
          <span className="text-xs text-text-secondary">
            {decision.rule_name
              ? `${copy.probeRuleHit ?? "Rule"}: ${decision.rule_name}`
              : (copy.probeNoRule ?? "No rule matched — blocked by default")}
          </span>
        </div>
      ) : null}
    </div>
  );
}

export function AgentDetailPanel({
  copy,
  agent,
  events,
  currentUserId,
  canApprove,
  busy,
  onTransition,
  children,
}: {
  copy: RosterCopy;
  agent: AgentView;
  events: AgentLifecycleEvent[];
  currentUserId: string;
  canApprove: boolean;
  busy: string | null;
  onTransition: (agentId: string, toState: string) => void;
  children?: React.ReactNode;
}) {
  const stateLabel = (state: string) => copy.states?.[state] ?? state;
  const actionLabel = (state: string) => copy.actions?.[state] ?? state;
  const riskLabel = (tier: string) => copy.risks?.[tier] ?? tier;
  const transitions = nextAgentStates(agent.lifecycle_state);
  return (
    <>
      <div className="flex flex-wrap items-center gap-2">
        <h2 className="text-base font-semibold text-text-primary">{agent.name}</h2>
        <span className="rounded border border-current/20 px-1.5 py-0.5 text-xs text-midground">
          {stateLabel(agent.lifecycle_state)}
        </span>
        <span className="rounded border border-current/20 px-1.5 py-0.5 text-xs text-text-secondary">
          {riskLabel(agent.risk_tier)}
        </span>
        <span className="text-xs text-text-tertiary">v{agent.version}</span>
      </div>
      {agent.description ? (
        <p className="text-sm text-text-secondary">{agent.description}</p>
      ) : null}
      <dl className="grid grid-cols-2 gap-1 text-xs text-text-tertiary">
        <dt>{copy.owner ?? "Owner"}</dt>
        <dd className="text-text-secondary">{agent.owner_username ?? agent.owner_id}</dd>
        <dt>{copy.costCenter ?? "Cost center"}</dt>
        <dd className="text-text-secondary">{agent.cost_center || "—"}</dd>
      </dl>

      <div>
        <h3 className="text-xs tracking-[0.08em] text-text-tertiary">
          {copy.blueprintTitle ?? "Blueprint"}
        </h3>
        <pre
          data-testid="agent-blueprint"
          className="mt-1 overflow-x-auto rounded border border-current/10 p-2 font-mono-ui text-xs text-text-secondary"
        >
          {JSON.stringify(agent.blueprint, null, 2)}
        </pre>
      </div>

      {transitions.length > 0 ? (
        <div className="flex flex-wrap items-center gap-2">
          {transitions.map((toState) => {
            const selfApproval = toState === "approved" && agent.owner_id === currentUserId;
            const disabled = !canApprove || selfApproval || busy === `transition:${toState}`;
            return (
              <Button
                key={toState}
                size="sm"
                ghost={toState === "retired"}
                disabled={disabled}
                title={selfApproval ? (copy.selfApprovalNote ?? "") : undefined}
                onClick={() => onTransition(agent.id, toState)}
              >
                {actionLabel(toState)}
              </Button>
            );
          })}
          {!canApprove ? (
            <span className="text-xs text-text-tertiary">
              {copy.readOnlyNote ?? "Only approvers can change lifecycle state."}
            </span>
          ) : null}
        </div>
      ) : null}
      {children}
      <LifecycleEventsPanel copy={copy} events={events} />
    </>
  );
}

export function LifecycleEventsPanel({
  copy,
  events,
}: {
  copy: RosterCopy;
  events: AgentLifecycleEvent[];
}) {
  return (
    <div>
      <h3 className="text-xs tracking-[0.08em] text-text-tertiary">
        {copy.eventsTitle ?? "Lifecycle history"}
      </h3>
      <ul className="mt-1 flex flex-col gap-1" data-testid="agent-events">
        {events.map((event) => (
          <li key={event.id} className="text-xs text-text-secondary">
            {event.from_state ?? "—"} → {event.to_state} · {event.actor_id}
            {event.reason ? ` · ${event.reason}` : ""}
          </li>
        ))}
      </ul>
    </div>
  );
}

export function RosterHeader({
  copy,
  refreshLabel,
  loading,
  canManage,
  onRefresh,
  onToggleCreate,
}: {
  copy: RosterCopy;
  refreshLabel: string;
  loading: boolean;
  canManage: boolean;
  onRefresh: () => void;
  onToggleCreate: () => void;
}) {
  return (
    <header className="flex items-start justify-between gap-3">
      <div>
        <h1 className="flex items-center gap-2 text-xl font-semibold text-text-primary">
          <Bot className="h-5 w-5" aria-hidden />
          {copy.title ?? "Agent roster"}
        </h1>
        <p className="mt-1 text-sm text-text-secondary">
          {copy.subtitle ?? "Register, review and retire the organization's agents."}
        </p>
      </div>
      <div className="flex shrink-0 items-center gap-2">
        <Button ghost size="sm" onClick={onRefresh} disabled={loading}>
          <RefreshCw className="mr-1.5 h-3.5 w-3.5" aria-hidden />
          {refreshLabel}
        </Button>
        {canManage ? (
          <Button size="sm" onClick={onToggleCreate}>
            <Plus className="mr-1.5 h-3.5 w-3.5" aria-hidden />
            {copy.register ?? "Register agent"}
          </Button>
        ) : null}
      </div>
    </header>
  );
}

export function LoadingRow() {
  return (
    <div className="flex items-center gap-2 text-sm text-text-secondary">
      <Spinner />
    </div>
  );
}
