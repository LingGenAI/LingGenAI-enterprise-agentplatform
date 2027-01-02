// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import AgentsPage from "./AgentsPage";
import {
  agentEvents,
  createAgent,
  grantDelegation,
  issueAgentToken,
  listAgents,
  listAgentTokens,
  listDelegations,
  revokeAgentToken,
  revokeDelegation,
  transitionAgent,
} from "@/lib/api";
import type { AgentItem, AgentTokenItem, DelegationItem, SessionInfo } from "@/lib/api";

vi.mock("@/lib/api", () => ({
  ApiError: class ApiError extends Error {
    status: number;
    constructor(status: number, message: string) {
      super(message);
      this.status = status;
    }
  },
  listAgents: vi.fn(),
  createAgent: vi.fn(),
  transitionAgent: vi.fn(),
  agentEvents: vi.fn(),
  listAgentTokens: vi.fn(),
  issueAgentToken: vi.fn(),
  revokeAgentToken: vi.fn(),
  listDelegations: vi.fn(),
  grantDelegation: vi.fn(),
  revokeDelegation: vi.fn(),
}));

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const ADMIN: SessionInfo = {
  user_id: "user-admin",
  username: "admin",
  org_id: "org-acme",
  idp: "local",
  must_change_password: false,
  roles: ["org_admin"],
};

function agent(overrides: Partial<AgentItem> = {}): AgentItem {
  return {
    id: "agent_1",
    org_id: "org-acme",
    name: "Ops Bot",
    description: "Deploys nightly",
    owner_id: "user-owner",
    owner_username: "owner",
    sponsor_id: null,
    sponsor_username: null,
    team_id: null,
    team_name: null,
    cost_center: "ENG-42",
    risk_tier: "medium",
    version: "0.1.0",
    lifecycle_state: "registered",
    blueprint: { model: "gpt-x" },
    created_at: "2026-12-29T00:00:00Z",
    updated_at: "2026-12-29T00:00:00Z",
    last_seen_at: null,
    runtime_capabilities: null,
    ...overrides,
  };
}

let container: HTMLDivElement;
let root: Root;

async function render(session: SessionInfo = ADMIN) {
  container = document.createElement("div");
  document.body.append(container);
  root = createRoot(container);
  await act(async () => {
    root.render(<AgentsPage session={session} />);
  });
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 20));
  });
}

function button(text: string): HTMLButtonElement | undefined {
  return Array.from(container.querySelectorAll("button")).find(
    (node) => node.textContent?.trim() === text,
  ) as HTMLButtonElement | undefined;
}

  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(listAgents).mockResolvedValue({
      agents: [
        agent(),
        agent({ id: "agent_2", name: "Report Agent", lifecycle_state: "active", cost_center: "FIN-1" }),
        agent({ id: "agent_3", name: "Charlie Bot", lifecycle_state: "active" }),
      ],
    });
  vi.mocked(agentEvents).mockResolvedValue({
    events: [
      {
        id: 2,
        agent_id: "agent_1",
        from_state: "draft",
        to_state: "registered",
        actor_id: "user-admin",
        reason: "submitted",
        created_at: "2026-12-29T00:00:00Z",
      },
    ],
  });
  vi.mocked(transitionAgent).mockResolvedValue(agent({ lifecycle_state: "approved" }));
  vi.mocked(createAgent).mockResolvedValue(agent({ id: "agent_new", name: "New Bot", lifecycle_state: "draft" }));
  vi.mocked(listAgentTokens).mockResolvedValue({
    tokens: [
      {
        id: "agt_token1",
        agent_id: "agent_1",
        org_id: "org-acme",
        key_hint: "a9Fz",
        device_id: "",
        issued_by: "user-admin",
        issued_at: "2026-12-29T00:00:00Z",
        expires_at: "2999-01-01T00:00:00Z",
        revoked_at: null,
        last_used_at: null,
        use_count: 0,
      },
    ] satisfies AgentTokenItem[],
  });
  vi.mocked(issueAgentToken).mockResolvedValue({
    id: "agt_token2",
    agent_id: "agent_2",
    org_id: "org-acme",
    token: "agt_fresh-plaintext-value",
    expires_at: "2999-01-01T00:00:00Z",
  });
  vi.mocked(revokeAgentToken).mockResolvedValue({ revoked: true });
  vi.mocked(listDelegations).mockResolvedValue({
    delegations: [
      {
        id: "dlgt_1",
        org_id: "org-acme",
        from_agent_id: "agent_1",
        to_agent_id: "agent_2",
        scope: "tool.read",
        key_hint: "Kq7z",
        issued_by: "user-admin",
        issued_at: "2026-12-29T00:00:00Z",
        expires_at: "2999-01-01T00:00:00Z",
        revoked_at: null,
        last_used_at: null,
        use_count: 0,
      },
    ] satisfies DelegationItem[],
  });
  vi.mocked(grantDelegation).mockResolvedValue({
    id: "dlgt_2",
    from_agent_id: "agent_2",
    to_agent_id: "agent_1",
    org_id: "org-acme",
    scope: "tool.read",
    token: "dlgt_fresh-plaintext",
    expires_at: "2999-01-01T00:00:00Z",
  });
  vi.mocked(revokeDelegation).mockResolvedValue({ revoked: true });
});

afterEach(async () => {
  await act(async () => root?.unmount());
  container?.remove();
});

describe("console AgentsPage", () => {
  it("lists the roster and filters by state", async () => {
    await render();
    expect(container.textContent).toContain("Ops Bot");
    expect(container.textContent).toContain("Report Agent");

    const filter = container.querySelector('select[aria-label="状态筛选"]') as HTMLSelectElement;
    await act(async () => {
      filter.value = "active";
      filter.dispatchEvent(new Event("change", { bubbles: true }));
    });
    expect(container.textContent).toContain("Report Agent");
    expect(container.textContent).not.toContain("Ops Bot");
  });

  it("shows blueprint/events and lets an approver transition the agent", async () => {
    await render();
    await act(async () => button("查看")!.click());
    expect(agentEvents).toHaveBeenCalledWith("agent_1");
    const detail = container.querySelector('[data-testid="agent-detail"]');
    expect(detail?.textContent).toContain("gpt-x");
    expect(container.querySelector('[data-testid="agent-events"]')?.textContent).toContain(
      "draft → registered",
    );
    const approve = button("审批通过");
    expect(approve).toBeTruthy();
    expect(approve!.disabled).toBe(false);
    await act(async () => approve!.click());
    expect(transitionAgent).toHaveBeenCalledWith("agent_1", "approved");
  });

  it("blocks self-approval in the UI", async () => {
    vi.mocked(listAgents).mockResolvedValue({
      agents: [agent({ owner_id: "user-admin", owner_username: "admin" })],
    });
    await render();
    await act(async () => button("查看")!.click());
    const approve = button("审批通过");
    expect(approve).toBeTruthy();
    expect(approve!.disabled).toBe(true);
  });

  it("hides management controls for a read-only role", async () => {
    await render({ ...ADMIN, roles: ["user"] });
    expect(container.querySelector('[data-testid="agent-create-form"]')).toBeNull();
    await act(async () => button("查看")!.click());
    expect(button("审批通过")!.disabled).toBe(true);
  });

  it("registers a new agent through the form", async () => {
    await render();
    const form = container.querySelector('[data-testid="agent-create-form"]') as HTMLFormElement;
    const inputs = form.querySelectorAll("input");
    const setValue = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value")!.set!;
    await act(async () => {
      setValue.call(inputs[0], "New Bot");
      inputs[0].dispatchEvent(new Event("input", { bubbles: true }));
      setValue.call(inputs[2], "OPS-9");
      inputs[2].dispatchEvent(new Event("input", { bubbles: true }));
    });
    await act(async () => {
      form.dispatchEvent(new Event("submit", { bubbles: true, cancelable: true }));
    });
    expect(createAgent).toHaveBeenCalledWith({
      name: "New Bot",
      description: "",
      cost_center: "OPS-9",
      risk_tier: "medium",
    });
  });

  it("surfaces API errors", async () => {
    vi.mocked(listAgents).mockRejectedValue(new Error("agents.manage is required"));
    await render();
    expect(container.textContent).toContain("agents.manage is required");
  });

  it("issues a token for an active agent and shows the plaintext once", async () => {
    await render();
    // 选择运行中的 Report Agent（agent_2, active）。
    const viewButtons = Array.from(container.querySelectorAll("button")).filter(
      (node) => node.textContent?.trim() === "查看",
    );
    await act(async () => viewButtons[1].click());
    expect(listAgentTokens).toHaveBeenCalledWith("agent_2");

    const issue = button("签发凭证");
    expect(issue).toBeTruthy();
    await act(async () => issue!.click());
    expect(issueAgentToken).toHaveBeenCalledWith("agent_2");
    const once = container.querySelector('[data-testid="token-plaintext"]');
    expect(once?.textContent).toBe("agt_fresh-plaintext-value");
    expect(container.textContent).toContain("仅此一次显示");
  });

  it("refuses to issue tokens outside the active state", async () => {
    await render();
    await act(async () => button("查看")!.click()); // agent_1: registered
    expect(button("签发凭证")).toBeUndefined();
    expect(container.textContent).toContain("仅「运行中」状态的智能体可签发凭证");
  });

  it("lists token metadata without any plaintext and revokes on demand", async () => {
    await render();
    const viewButtons = Array.from(container.querySelectorAll("button")).filter(
      (node) => node.textContent?.trim() === "查看",
    );
    await act(async () => viewButtons[1].click()); // active agent_2
    expect(container.textContent).toContain("…a9Fz");
    expect(container.textContent).not.toContain("agt_");
    expect(container.textContent).toContain("有效");
    await act(async () => button("撤销")!.click());
    expect(revokeAgentToken).toHaveBeenCalledWith("agt_token1");
  });

  it("hides token management for a read-only role", async () => {
    await render({ ...ADMIN, roles: ["user"] });
    const viewButtons = Array.from(container.querySelectorAll("button")).filter(
      (node) => node.textContent?.trim() === "查看",
    );
    await act(async () => viewButtons[1].click());
    expect(button("签发凭证")).toBeUndefined();
    expect(button("撤销")).toBeUndefined();
  });

  it("grants a delegation for an active agent and shows the plaintext once", async () => {
    await render();
    const viewButtons = Array.from(container.querySelectorAll("button")).filter(
      (node) => node.textContent?.trim() === "查看",
    );
    await act(async () => viewButtons[1].click()); // agent_2: active
    expect(listDelegations).toHaveBeenCalledWith("agent_2");

    const form = container.querySelector('[data-testid="delegation-form"]') as HTMLFormElement;
    const trustee = container.querySelector(
      'select[aria-label="受托智能体"]',
    ) as HTMLSelectElement;
    const scopeInput = form.querySelector("input") as HTMLInputElement;
    const setValue = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value")!.set!;
    const setSelect = Object.getOwnPropertyDescriptor(
      window.HTMLSelectElement.prototype,
      "value",
    )!.set!;
    await act(async () => {
      setSelect.call(trustee, "agent_3");
      trustee.dispatchEvent(new Event("change", { bubbles: true }));
      setValue.call(scopeInput, "tool.read");
      scopeInput.dispatchEvent(new Event("input", { bubbles: true }));
    });
    await act(async () => {
      form.dispatchEvent(new Event("submit", { bubbles: true, cancelable: true }));
    });
    expect(grantDelegation).toHaveBeenCalledWith("agent_2", {
      to_agent_id: "agent_3",
      scope: "tool.read",
    });
    expect(
      container.querySelector('[data-testid="delegation-plaintext"]')?.textContent,
    ).toBe("dlgt_fresh-plaintext");
  });

  it("lists delegations with direction and revokes on demand", async () => {
    await render();
    await act(async () => button("查看")!.click()); // agent_1: registered
    expect(container.textContent).toContain("授出");
    expect(container.textContent).toContain("tool.read");
    expect(container.textContent).not.toContain("dlgt_");
    // W21: the hop column marks a parent-less grant as the chain root.
    expect(container.textContent).toContain("根");
    // Two revoke buttons: the live agent token row and the delegation row
    // (token table renders first in the detail card).
    const revokeButtons = Array.from(container.querySelectorAll("button")).filter(
      (node) => node.textContent?.trim() === "撤销",
    );
    expect(revokeButtons).toHaveLength(2);
    await act(async () => revokeButtons[1].click());
    expect(revokeDelegation).toHaveBeenCalledWith("dlgt_1");
  });

  it("marks a chained delegation with its hop number (W21)", async () => {
    vi.mocked(listDelegations).mockResolvedValue({
      delegations: [
        {
          id: "dlgt_chain",
          org_id: "org-acme",
          from_agent_id: "agent_1",
          to_agent_id: "agent_2",
          scope: "tool.read",
          key_hint: "Kq7z",
          issued_by: "user-admin",
          issued_at: "2026-12-29T00:00:00Z",
          expires_at: "2999-01-01T00:00:00Z",
          revoked_at: null,
          last_used_at: null,
          use_count: 3,
          parent_delegation_id: "dlgt_root",
          depth: 2,
        } satisfies DelegationItem,
      ],
    });
    await render();
    await act(async () => button("查看")!.click());
    expect(container.textContent).toContain("第 2 跳");
  });

  it("shows heartbeat liveness and reported capabilities (W12)", async () => {
    vi.mocked(listAgents).mockResolvedValue({
      agents: [
        agent({
          last_seen_at: "2026-12-29T12:34:56+00:00",
          runtime_capabilities: { models: ["gpt-x"], version: "1.2.0" },
        }),
      ],
    });
    await render();
    // The roster column renders the trimmed timestamp.
    expect(container.textContent).toContain("2026-12-29 12:34:56");
    await act(async () => button("查看")!.click());
    expect(container.textContent).toContain("最后心跳：2026-12-29 12:34:56");
    expect(
      container.querySelector('[data-testid="agent-capabilities"]')?.textContent,
    ).toContain("模型 gpt-x");
    expect(
      container.querySelector('[data-testid="agent-capabilities"]')?.textContent,
    ).toContain("版本 1.2.0");
  });

  it("marks agents without a heartbeat clearly", async () => {
    await render();
    await act(async () => button("查看")!.click());
    expect(container.textContent).toContain("尚无心跳");
  });
});
