import { describe, expect, it } from "vitest";
import { AGENT_STATES, filterAgents, nextAgentStates } from "./agent-lifecycle";

describe("nextAgentStates", () => {
  it("mirrors the control-plane transition table", () => {
    expect(nextAgentStates("draft")).toEqual(["registered", "retired"]);
    expect(nextAgentStates("registered")).toEqual(["approved", "retired"]);
    expect(nextAgentStates("approved")).toEqual(["active", "retired"]);
    expect(nextAgentStates("active")).toEqual(["suspended", "retired"]);
    expect(nextAgentStates("suspended")).toEqual(["active", "retired"]);
    expect(nextAgentStates("retired")).toEqual([]);
    expect(nextAgentStates("unknown-state")).toEqual([]);
    // Every state is reachable from the table keys.
    for (const state of AGENT_STATES) {
      expect(Array.isArray(nextAgentStates(state))).toBe(true);
    }
  });
});

describe("filterAgents", () => {
  const agents = [
    {
      id: "a1",
      name: "Ops Bot",
      description: "Deploys nightly",
      lifecycle_state: "active",
      owner_username: "alice",
      cost_center: "ENG-42",
    },
    {
      id: "a2",
      name: "Report Agent",
      description: "Weekly metrics",
      lifecycle_state: "draft",
      owner_username: "bob",
      cost_center: "FIN-1",
    },
  ];

  it("filters by lifecycle state, keeping everything for all/undefined", () => {
    expect(filterAgents(agents, { state: "active" }).map((a) => a.id)).toEqual(["a1"]);
    expect(filterAgents(agents, { state: "all" })).toHaveLength(2);
    expect(filterAgents(agents)).toHaveLength(2);
  });

  it("matches every whitespace token against name, description, owner and cost center", () => {
    expect(filterAgents(agents, { query: "ops" }).map((a) => a.id)).toEqual(["a1"]);
    expect(filterAgents(agents, { query: "FIN-1 weekly" }).map((a) => a.id)).toEqual(["a2"]);
    expect(filterAgents(agents, { query: "bob" }).map((a) => a.id)).toEqual(["a2"]);
    expect(filterAgents(agents, { query: "nothing" })).toEqual([]);
  });

  it("combines state and query filters", () => {
    expect(filterAgents(agents, { state: "active", query: "report" })).toEqual([]);
    expect(filterAgents(agents, { state: "active", query: "ops" }).map((a) => a.id)).toEqual(["a1"]);
  });
});
