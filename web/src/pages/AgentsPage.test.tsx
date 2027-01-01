// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { I18nProvider } from "@/i18n";
import AgentsPage from "./AgentsPage";

const mocks = vi.hoisted(() => ({
  isControlPlaneConfigured: vi.fn(),
  hasControlPlaneSession: vi.fn(),
  fetchMe: vi.fn(),
  fetchAgents: vi.fn(),
  createAgent: vi.fn(),
  transitionAgent: vi.fn(),
  fetchAgentEvents: vi.fn(),
  evaluatePolicy: vi.fn(),
}));

vi.mock("@/lib/control-plane", () => ({
  isControlPlaneConfigured: () => mocks.isControlPlaneConfigured(),
  hasControlPlaneSession: () => mocks.hasControlPlaneSession(),
  fetchMe: (...args: unknown[]) => mocks.fetchMe(...args),
  fetchAgents: (...args: unknown[]) => mocks.fetchAgents(...args),
  createAgent: (...args: unknown[]) => mocks.createAgent(...args),
  transitionAgent: (...args: unknown[]) => mocks.transitionAgent(...args),
  fetchAgentEvents: (...args: unknown[]) => mocks.fetchAgentEvents(...args),
  evaluatePolicy: (...args: unknown[]) => mocks.evaluatePolicy(...args),
}));

function agent(overrides: Record<string, unknown> = {}) {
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
    ...overrides,
  };
}

let container: HTMLDivElement;
let root: Root;

async function renderPage() {
  container = document.createElement("div");
  document.body.append(container);
  root = createRoot(container);
  await act(async () => {
    root.render(
      <I18nProvider>
        <AgentsPage />
      </I18nProvider>,
    );
  });
  // The initial load runs on a macrotask; flush it before assertions.
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 5));
  });
}

function buttonWithText(label: string): HTMLButtonElement | undefined {
  return Array.from(container.querySelectorAll("button")).find(
    (node) => node.textContent?.trim() === label,
  ) as HTMLButtonElement | undefined;
}

beforeEach(() => {
  for (const mock of Object.values(mocks)) mock.mockReset();
  mocks.isControlPlaneConfigured.mockReturnValue(true);
  mocks.hasControlPlaneSession.mockReturnValue(true);
  mocks.fetchMe.mockResolvedValue({
    user_id: "user-admin",
    username: "admin",
    org_id: "org-acme",
    idp: "local",
    roles: ["org_admin"],
    permissions: ["agents.manage", "agents.approve"],
  });
  mocks.fetchAgents.mockResolvedValue({
    agents: [
      agent(),
      agent({
        id: "agent_2",
        name: "Report Agent",
        lifecycle_state: "active",
        owner_id: "user-admin",
        owner_username: "admin",
        cost_center: "FIN-1",
      }),
    ],
  });
  mocks.fetchAgentEvents.mockResolvedValue({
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
  mocks.createAgent.mockResolvedValue(agent({ id: "agent_new", name: "New Bot", lifecycle_state: "draft" }));
  mocks.transitionAgent.mockResolvedValue(agent({ lifecycle_state: "approved" }));
});

afterEach(async () => {
  await act(async () => root?.unmount());
  container?.remove();
});

describe("AgentsPage", () => {
  it("explains the control-plane requirement when not configured", async () => {
    mocks.isControlPlaneConfigured.mockReturnValue(false);
    mocks.hasControlPlaneSession.mockReturnValue(false);
    await renderPage();
    expect(container.querySelector('[data-testid="agents-not-configured"]')).not.toBeNull();
    expect(mocks.fetchAgents).not.toHaveBeenCalled();
  });

  it("lists the roster and filters by state and query", async () => {
    await renderPage();
    const list = container.querySelector('[data-testid="agents-list"]');
    expect(list?.textContent).toContain("Ops Bot");
    expect(list?.textContent).toContain("Report Agent");
    expect(list?.textContent).toContain("v0.1.0");

    await act(async () => buttonWithText("Active")!.click());
    expect(container.querySelector('[data-testid="agents-list"]')?.textContent).not.toContain(
      "Ops Bot",
    );
    expect(container.querySelector('[data-testid="agents-list"]')?.textContent).toContain(
      "Report Agent",
    );

    await act(async () => buttonWithText("All")!.click());
    const search = container.querySelector(
      'input[aria-label="Search agents…"]',
    ) as HTMLInputElement;
    const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value")!.set!;
    await act(async () => {
      setter.call(search, "FIN-1");
      search.dispatchEvent(new Event("input", { bubbles: true }));
    });
    expect(container.querySelector('[data-testid="agents-list"]')?.textContent).not.toContain(
      "Ops Bot",
    );
    expect(container.querySelector('[data-testid="agents-list"]')?.textContent).toContain(
      "Report Agent",
    );
  });

  it("shows blueprint and lifecycle history for the selected agent and transitions it", async () => {
    await renderPage();
    const row = Array.from(container.querySelectorAll('[data-testid="agents-list"] button')).find(
      (node) => node.textContent?.includes("Ops Bot"),
    ) as HTMLButtonElement;
    await act(async () => row.click());
    expect(mocks.fetchAgentEvents).toHaveBeenCalledWith("agent_1");
    const detail = container.querySelector('[data-testid="agent-detail"]');
    expect(detail?.textContent).toContain("gpt-x");
    expect(container.querySelector('[data-testid="agent-events"]')?.textContent).toContain(
      "draft → registered",
    );

    const approve = buttonWithText("Approve");
    expect(approve).toBeTruthy();
    expect(approve!.disabled).toBe(false);
    await act(async () => approve!.click());
    expect(mocks.transitionAgent).toHaveBeenCalledWith("agent_1", "approved");
  });

  it("prevents the owner from approving their own agent in the UI", async () => {
    mocks.fetchAgents.mockResolvedValue({
      agents: [agent({ owner_id: "user-admin", owner_username: "admin" })],
    });
    await renderPage();
    const row = container.querySelector('[data-testid="agents-list"] button') as HTMLButtonElement;
    await act(async () => row.click());
    const approve = buttonWithText("Approve");
    expect(approve).toBeTruthy();
    expect(approve!.disabled).toBe(true);
  });

  it("hides management controls without agents.manage / agents.approve", async () => {
    mocks.fetchMe.mockResolvedValue({
      user_id: "user-plain",
      username: "plain",
      org_id: "org-acme",
      idp: "local",
      roles: [],
      permissions: ["agent.use"],
    });
    await renderPage();
    expect(buttonWithText("Register agent")).toBeUndefined();
    const row = container.querySelector('[data-testid="agents-list"] button') as HTMLButtonElement;
    await act(async () => row.click());
    const approve = buttonWithText("Approve");
    expect(approve).toBeTruthy();
    expect(approve!.disabled).toBe(true);
  });

  it("registers a new agent through the create form", async () => {
    await renderPage();
    await act(async () => buttonWithText("Register agent")!.click());
    const form = container.querySelector('[data-testid="agent-create-form"]');
    expect(form).not.toBeNull();
    const nameInput = container.querySelector(
      'input[aria-label="Name"]',
    ) as HTMLInputElement;
    const costInput = container.querySelector(
      'input[aria-label="Cost center"]',
    ) as HTMLInputElement;
    const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value")!.set!;
    await act(async () => {
      setter.call(nameInput, "New Bot");
      nameInput.dispatchEvent(new Event("input", { bubbles: true }));
      setter.call(costInput, "OPS-9");
      costInput.dispatchEvent(new Event("input", { bubbles: true }));
    });
    await act(async () => {
      (form as HTMLFormElement).dispatchEvent(
        new Event("submit", { bubbles: true, cancelable: true }),
      );
    });
    expect(mocks.createAgent).toHaveBeenCalledWith({
      name: "New Bot",
      description: "",
      cost_center: "OPS-9",
      risk_tier: "medium",
    });
  });

  it("lets any member run a read-only policy check for the selected agent", async () => {
    // A plain member (no agents.manage/approve) still gets the self-check.
    mocks.fetchMe.mockResolvedValue({
      user_id: "user-admin",
      username: "admin",
      org_id: "org-acme",
      idp: "local",
      roles: ["user"],
      permissions: ["agent.use"],
    });
    await renderPage();
    const row = container.querySelector('[data-testid="agents-list"] button') as HTMLButtonElement;
    await act(async () => row.click());

    const form = container.querySelector('[data-testid="policy-probe-form"]') as HTMLFormElement;
    expect(form).toBeTruthy();
    const [actionInput, resourceInput] = Array.from(form.querySelectorAll("input"));
    const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value")!.set!;
    await act(async () => {
      setter.call(actionInput, "tool.write");
      actionInput.dispatchEvent(new Event("input", { bubbles: true }));
      setter.call(resourceInput, "repo:acme");
      resourceInput.dispatchEvent(new Event("input", { bubbles: true }));
    });
    mocks.evaluatePolicy.mockResolvedValue({
      effect: "ask",
      rule_id: "rule_1",
      rule_name: "ask-write",
      agent_id: "agent_1",
      action: "tool.write",
    });
    await act(async () => {
      form.dispatchEvent(new Event("submit", { bubbles: true, cancelable: true }));
    });
    expect(mocks.evaluatePolicy).toHaveBeenCalledWith({
      agent_id: "agent_1",
      action: "tool.write",
      resource: "repo:acme",
    });
    const result = container.querySelector('[data-testid="policy-probe-result"]');
    expect(result?.textContent).toContain("Needs approval");
    expect(result?.textContent).toContain("ask-write");
  });

  it("shows the fail-closed default when no rule matches", async () => {
    await renderPage();
    const row = container.querySelector('[data-testid="agents-list"] button') as HTMLButtonElement;
    await act(async () => row.click());
    mocks.evaluatePolicy.mockResolvedValue({
      effect: "block",
      rule_id: null,
      rule_name: null,
      agent_id: "agent_1",
      action: "tool.destroy",
    });
    const form = container.querySelector('[data-testid="policy-probe-form"]') as HTMLFormElement;
    const actionInput = form.querySelector("input") as HTMLInputElement;
    const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value")!.set!;
    await act(async () => {
      setter.call(actionInput, "tool.destroy");
      actionInput.dispatchEvent(new Event("input", { bubbles: true }));
    });
    await act(async () => {
      form.dispatchEvent(new Event("submit", { bubbles: true, cancelable: true }));
    });
    const result = container.querySelector('[data-testid="policy-probe-result"]');
    expect(result?.textContent).toContain("Blocked");
    expect(result?.textContent).toContain("blocked by default");
  });

  it("surfaces evaluation failures inline without breaking the roster", async () => {
    await renderPage();
    const row = container.querySelector('[data-testid="agents-list"] button') as HTMLButtonElement;
    await act(async () => row.click());
    mocks.evaluatePolicy.mockRejectedValue(new Error("control plane unreachable"));
    const form = container.querySelector('[data-testid="policy-probe-form"]') as HTMLFormElement;
    const actionInput = form.querySelector("input") as HTMLInputElement;
    const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value")!.set!;
    await act(async () => {
      setter.call(actionInput, "tool.write");
      actionInput.dispatchEvent(new Event("input", { bubbles: true }));
    });
    await act(async () => {
      form.dispatchEvent(new Event("submit", { bubbles: true, cancelable: true }));
    });
    expect(
      container.querySelector('[data-testid="policy-probe-error"]')?.textContent,
    ).toContain("control plane unreachable");
    expect(container.querySelector('[data-testid="policy-probe-result"]')).toBeNull();
  });
});
