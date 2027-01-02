// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import PolicyPage from "./PolicyPage";
import {
  createRule,
  deleteRule,
  fetchManagedSettings,
  listAgents,
  listRules,
  putManagedSettings,
  toggleRule,
} from "@/lib/api";
import type { AgentItem, PolicyRuleItem, SessionInfo } from "@/lib/api";

vi.mock("@/lib/api", () => ({
  ApiError: class ApiError extends Error {
    status: number;
    constructor(status: number, message: string) {
      super(message);
      this.status = status;
    }
  },
  listRules: vi.fn(),
  createRule: vi.fn(),
  toggleRule: vi.fn(),
  deleteRule: vi.fn(),
  fetchManagedSettings: vi.fn(),
  putManagedSettings: vi.fn(),
  listAgents: vi.fn(),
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

function rule(overrides: Partial<PolicyRuleItem> = {}): PolicyRuleItem {
  return {
    id: "rule_1",
    org_id: "org-acme",
    name: "allow-read",
    description: "",
    action: "tool.read",
    resource: "*",
    effect: "allow",
    enabled: true,
    created_by: "user-admin",
    created_at: "2026-12-29T00:00:00Z",
    updated_at: "2026-12-29T00:00:00Z",
    ...overrides,
  };
}

function agent(overrides: Partial<AgentItem> = {}): AgentItem {
  return {
    id: "agent_1",
    org_id: "org-acme",
    name: "Ops Bot",
    description: "",
    owner_id: "user-admin",
    owner_username: "admin",
    sponsor_id: null,
    sponsor_username: null,
    team_id: null,
    team_name: null,
    cost_center: "cc-default",
    risk_tier: "standard",
    version: "1",
    lifecycle_state: "active",
    blueprint: {},
    created_at: "2026-12-29T00:00:00Z",
    updated_at: "2026-12-29T00:00:00Z",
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
    root.render(<PolicyPage session={session} />);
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
  vi.mocked(listRules).mockResolvedValue({
    rules: [rule(), rule({ id: "rule_2", name: "ask-write", action: "tool.write", effect: "ask" })],
  });
  vi.mocked(createRule).mockResolvedValue(rule({ id: "rule_new", name: "new-rule" }));
  vi.mocked(toggleRule).mockResolvedValue(rule({ enabled: false }));
  vi.mocked(deleteRule).mockResolvedValue({ deleted: true });
  vi.mocked(listAgents).mockResolvedValue({ agents: [agent()] });
  vi.mocked(fetchManagedSettings).mockResolvedValue({
    agent_token_max_ttl: 3600,
    delegation_max_ttl: 3600,
    configured: false,
    defaults: { agent_token_max_ttl: 3600, delegation_max_ttl: 3600 },
  });
  vi.mocked(putManagedSettings).mockResolvedValue({
    agent_token_max_ttl: 600,
    delegation_max_ttl: 300,
    configured: true,
  });
});

afterEach(async () => {
  await act(async () => root?.unmount());
  container?.remove();
});

describe("console PolicyPage", () => {
  it("lists rules with effect and state badges", async () => {
    await render();
    expect(container.textContent).toContain("allow-read");
    expect(container.textContent).toContain("tool.read");
    expect(container.textContent).toContain("ask-write");
    expect(container.textContent).toContain("允许");
    expect(container.textContent).toContain("需审批");
  });

  it("notes the fail-closed default when there are no rules", async () => {
    vi.mocked(listRules).mockResolvedValue({ rules: [] });
    await render();
    expect(container.textContent).toContain("所有智能体动作当前默认禁止");
  });

  it("creates a rule from the form (resource defaults to *)", async () => {
    await render();
    const form = container.querySelector('[data-testid="rule-create-form"]') as HTMLFormElement;
    const inputs = form.querySelectorAll("input");
    const setValue = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value")!.set!;
    await act(async () => {
      setValue.call(inputs[0], "block-exec");
      inputs[0].dispatchEvent(new Event("input", { bubbles: true }));
      setValue.call(inputs[1], "tool.exec");
      inputs[1].dispatchEvent(new Event("input", { bubbles: true }));
      const effect = container.querySelector('select[aria-label="判定"]') as HTMLSelectElement;
      effect.value = "block";
      effect.dispatchEvent(new Event("change", { bubbles: true }));
    });
    await act(async () => {
      form.dispatchEvent(new Event("submit", { bubbles: true, cancelable: true }));
    });
    expect(createRule).toHaveBeenCalledWith({
      name: "block-exec",
      action: "tool.exec",
      effect: "block",
      resource: "*",
      description: "",
    });
  });

  it("toggles and deletes rules for an admin", async () => {
    await render();
    await act(async () => button("停用")!.click());
    expect(toggleRule).toHaveBeenCalledWith("rule_1", false);
    await act(async () => button("删除")!.click());
    expect(deleteRule).toHaveBeenCalledWith("rule_1");
  });

  it("hides write controls for a read-only role", async () => {
    await render({ ...ADMIN, roles: ["user"] });
    expect(container.querySelector('[data-testid="rule-create-form"]')).toBeNull();
    expect(button("停用")).toBeUndefined();
    expect(button("删除")).toBeUndefined();
    expect(container.textContent).toContain("policy.manage");
  });

  it("surfaces API errors", async () => {
    vi.mocked(listRules).mockRejectedValue(new Error("policy.manage is required"));
    await render();
    expect(container.textContent).toContain("policy.manage is required");
  });

  it("shows managed limits and tightens them for an admin (W11)", async () => {
    await render();
    const form = container.querySelector('[data-testid="managed-form"]') as HTMLFormElement;
    expect(form).toBeTruthy();
    const [tokenInput, delegationInput] = Array.from(form.querySelectorAll("input"));
    expect((tokenInput as HTMLInputElement).value).toBe("3600");
    expect(container.textContent).toContain("组织管控");

    const setValue = Object.getOwnPropertyDescriptor(
      window.HTMLInputElement.prototype,
      "value",
    )!.set!;
    await act(async () => {
      setValue.call(tokenInput, "600");
      tokenInput.dispatchEvent(new Event("input", { bubbles: true }));
      setValue.call(delegationInput, "300");
      delegationInput.dispatchEvent(new Event("input", { bubbles: true }));
    });
    await act(async () => {
      form.dispatchEvent(new Event("submit", { bubbles: true, cancelable: true }));
    });
    expect(putManagedSettings).toHaveBeenCalledWith({
      agent_token_max_ttl: 600,
      delegation_max_ttl: 300,
      max_runtime_mode: "",  // W29: the dropdown saves as shown (no ceiling)
    });
    // Updated settings are configured: the "default" note disappears.
    expect(container.textContent).not.toContain("当前为默认值");
  });

  it("hides the managed card for a read-only role", async () => {
    await render({ ...ADMIN, roles: ["user"] });
    expect(container.querySelector('[data-testid="managed-form"]')).toBeNull();
  });

  it("edits the org's locked toolset (W20)", async () => {
    vi.mocked(fetchManagedSettings).mockResolvedValue({
      agent_token_max_ttl: 3600,
      delegation_max_ttl: 3600,
      locked_tools: ["Read", "Grep"],
      configured: true,
      defaults: { agent_token_max_ttl: 3600, delegation_max_ttl: 3600 },
    });
    vi.mocked(putManagedSettings).mockResolvedValue({
      agent_token_max_ttl: 3600,
      delegation_max_ttl: 3600,
      locked_tools: ["Read", "Bash"],
      configured: true,
    });
    await render();
    const form = container.querySelector('[data-testid="managed-form"]') as HTMLFormElement;
    const [, , lockedInput] = Array.from(form.querySelectorAll("input"));
    expect((lockedInput as HTMLInputElement).value).toBe("Read, Grep");
    expect(container.textContent).toContain("锁定工具集");

    const setValue = Object.getOwnPropertyDescriptor(
      window.HTMLInputElement.prototype,
      "value",
    )!.set!;
    await act(async () => {
      setValue.call(lockedInput, "Read, , Bash");
      lockedInput.dispatchEvent(new Event("input", { bubbles: true }));
    });
    await act(async () => {
      form.dispatchEvent(new Event("submit", { bubbles: true, cancelable: true }));
    });
    expect(putManagedSettings).toHaveBeenCalledWith({
      agent_token_max_ttl: 3600,
      delegation_max_ttl: 3600,
      locked_tools: ["Read", "Bash"],  // empty segments dropped
      max_runtime_mode: "",
    });
  });

  it("saves the runtime-mode ceiling from the dropdown (W29)", async () => {
    vi.mocked(fetchManagedSettings).mockResolvedValue({
      agent_token_max_ttl: 3600,
      delegation_max_ttl: 3600,
      max_runtime_mode: "default",
      configured: true,
    });
    vi.mocked(putManagedSettings).mockResolvedValue({
      agent_token_max_ttl: 3600,
      delegation_max_ttl: 3600,
      max_runtime_mode: "acceptEdits",
      configured: true,
    });
    await render();
    const form = container.querySelector('[data-testid="managed-form"]') as HTMLFormElement;
    const modeSelect = container.querySelector(
      'select[aria-label="运行模式上限"]',
    ) as HTMLSelectElement;
    expect(modeSelect).toBeTruthy();
    expect((modeSelect as HTMLSelectElement).value).toBe("default");

    const setSelect = Object.getOwnPropertyDescriptor(
      window.HTMLSelectElement.prototype,
      "value",
    )!.set!;
    await act(async () => {
      setSelect.call(modeSelect, "acceptEdits");
      modeSelect.dispatchEvent(new Event("change", { bubbles: true }));
    });
    await act(async () => {
      form.dispatchEvent(new Event("submit", { bubbles: true, cancelable: true }));
    });
    expect(putManagedSettings).toHaveBeenCalledWith(
      expect.objectContaining({ max_runtime_mode: "acceptEdits" }),
    );
  });

  it("shows each rule's scope and creates an agent-scoped rule (W22)", async () => {
    vi.mocked(listRules).mockResolvedValue({
      rules: [
        rule(),
        rule({ id: "rule_2", name: "ops-exec-block", effect: "block", agent_id: "agent_1" }),
      ],
    });
    await render();
    // The scope column: org-level shows 组织, agent-level shows the name.
    expect(container.textContent).toContain("组织");
    expect(container.textContent).toContain("Ops Bot");

    const form = container.querySelector('[data-testid="rule-create-form"]') as HTMLFormElement;
    const nameInput = form.querySelectorAll("input")[0] as HTMLInputElement;
    const actionInput = form.querySelectorAll("input")[1] as HTMLInputElement;
    const scope = container.querySelector('select[aria-label="适用智能体"]') as HTMLSelectElement;
    expect(scope).toBeTruthy();
    const setSelect = Object.getOwnPropertyDescriptor(
      window.HTMLSelectElement.prototype,
      "value",
    )!.set!;
    const setValue = Object.getOwnPropertyDescriptor(
      window.HTMLInputElement.prototype,
      "value",
    )!.set!;
    await act(async () => {
      setValue.call(nameInput, "scoped-rule");
      nameInput.dispatchEvent(new Event("input", { bubbles: true }));
      setValue.call(actionInput, "tool.exec");
      actionInput.dispatchEvent(new Event("input", { bubbles: true }));
      setSelect.call(scope, "agent_1");
      scope.dispatchEvent(new Event("change", { bubbles: true }));
    });
    await act(async () => {
      form.dispatchEvent(new Event("submit", { bubbles: true, cancelable: true }));
    });
    expect(createRule).toHaveBeenCalledWith(
      expect.objectContaining({ name: "scoped-rule", agent_id: "agent_1" }),
    );
  });

  it("creates an org-level rule when no agent is selected (W22)", async () => {
    await render();
    const form = container.querySelector('[data-testid="rule-create-form"]') as HTMLFormElement;
    const nameInput = form.querySelectorAll("input")[0] as HTMLInputElement;
    const actionInput = form.querySelectorAll("input")[1] as HTMLInputElement;
    const setValue = Object.getOwnPropertyDescriptor(
      window.HTMLInputElement.prototype,
      "value",
    )!.set!;
    await act(async () => {
      setValue.call(nameInput, "org-rule");
      nameInput.dispatchEvent(new Event("input", { bubbles: true }));
      setValue.call(actionInput, "tool.read");
      actionInput.dispatchEvent(new Event("input", { bubbles: true }));
    });
    await act(async () => {
      form.dispatchEvent(new Event("submit", { bubbles: true, cancelable: true }));
    });
    expect(createRule).toHaveBeenCalledWith(
      expect.not.objectContaining({ agent_id: expect.anything() }),
    );
  });
});
