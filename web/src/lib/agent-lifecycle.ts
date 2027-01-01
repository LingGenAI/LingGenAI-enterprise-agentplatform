/**
 * Agent lifecycle + roster filter helpers (Track W W2).
 *
 * Mirrors `control_plane/agents.py::TRANSITIONS`; the control plane stays the
 * authority — these only decide which transition buttons the page offers.
 */

export const AGENT_STATES = [
  "draft",
  "registered",
  "approved",
  "active",
  "suspended",
  "retired",
] as const;

export type AgentState = (typeof AGENT_STATES)[number];

export const AGENT_TRANSITIONS: Record<AgentState, AgentState[]> = {
  draft: ["registered", "retired"],
  registered: ["approved", "retired"],
  approved: ["active", "retired"],
  active: ["suspended", "retired"],
  suspended: ["active", "retired"],
  retired: [],
};

/** Next lifecycle states offered for the given state (unknown → none). */
export function nextAgentStates(state: string): AgentState[] {
  return AGENT_TRANSITIONS[state as AgentState] ?? [];
}

export interface AgentFilterable {
  name: string;
  description: string;
  lifecycle_state: string;
  owner_username?: string | null;
  cost_center?: string;
}

/** Client-side roster filter: exact lifecycle state + token search. */
export function filterAgents<T extends AgentFilterable>(
  agents: T[],
  options: { state?: string; query?: string } = {},
): T[] {
  const { state, query } = options;
  const tokens = (query ?? "").trim().toLowerCase().split(/\s+/).filter(Boolean);
  return agents.filter((agent) => {
    if (state && state !== "all" && agent.lifecycle_state !== state) return false;
    if (tokens.length === 0) return true;
    const haystack = [
      agent.name,
      agent.description,
      agent.owner_username ?? "",
      agent.cost_center ?? "",
    ]
      .join(" ")
      .toLowerCase();
    return tokens.every((token) => haystack.includes(token));
  });
}
