// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { MemoryRouter } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import UsagePage from "./UsagePage";

const mocks = vi.hoisted(() => ({
  isControlPlaneConfigured: vi.fn(),
  controlPlaneToken: vi.fn(),
  fetchMyQuota: vi.fn(),
  fetchMyUsage: vi.fn(),
  fetchMe: vi.fn(),
  requestQuotaRaise: vi.fn(),
  changePassword: vi.fn(),
  listMySessions: vi.fn(),
  revokeMySession: vi.fn(),
}));

vi.mock("@/lib/control-plane", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/control-plane")>();
  return {
    ...actual,
    isControlPlaneConfigured: () => mocks.isControlPlaneConfigured(),
    controlPlaneToken: () => mocks.controlPlaneToken(),
    fetchMyQuota: (...args: unknown[]) => mocks.fetchMyQuota(...args),
    fetchMyUsage: (...args: unknown[]) => mocks.fetchMyUsage(...args),
    fetchMe: (...args: unknown[]) => mocks.fetchMe(...args),
    requestQuotaRaise: (...args: unknown[]) => mocks.requestQuotaRaise(...args),
    changePassword: (...args: unknown[]) => mocks.changePassword(...args),
    listMySessions: (...args: unknown[]) => mocks.listMySessions(...args),
    revokeMySession: (...args: unknown[]) => mocks.revokeMySession(...args),
  };
});

const setNativeValue = (element: HTMLInputElement, value: string) => {
  const setter = Object.getOwnPropertyDescriptor(
    window.HTMLInputElement.prototype,
    "value",
  )!.set!;
  setter.call(element, value);
  element.dispatchEvent(new Event("input", { bubbles: true }));
};

let container: HTMLDivElement;
let root: Root;

function policy(overrides: Record<string, unknown> = {}) {
  return {
    scope: "user",
    scope_id: "user_1",
    period: "day",
    token_limit: 1000,
    request_limit: 10,
    concurrency_limit: 2,
    overflow_action: "block",
    degrade_model: null,
    current_tokens: 950,
    current_requests: 8,
    current_concurrency: 1,
    ...overrides,
  };
}

async function renderPage() {
  container = document.createElement("div");
  document.body.append(container);
  root = createRoot(container);
  await act(async () => {
    root.render(
      <MemoryRouter>
        <UsagePage />
      </MemoryRouter>,
    );
  });
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 5));
  });
}

beforeEach(() => {
  mocks.isControlPlaneConfigured.mockReset().mockReturnValue(true);
  mocks.controlPlaneToken.mockReset().mockReturnValue("session-token");
  mocks.fetchMyQuota.mockReset().mockResolvedValue({
    policies: [policy()],
    today: { tokens: 950, requests: 8 },
    month: { tokens: 950, requests: 8 },
  });
  mocks.fetchMyUsage.mockReset().mockResolvedValue({
    scope: "user",
    start: "2026-12-01",
    end: "2026-12-31",
    rows: [],
    currency: "CNY",
    estimated_tokens: 0,
    estimated_requests: 0,
    unrated_models: [],
  });
  mocks.fetchMe.mockReset().mockResolvedValue({
    user_id: "user_1",
    username: "alice",
    org_id: "org_1",
    idp: "local",
    roles: [],
  });
  mocks.requestQuotaRaise.mockReset().mockResolvedValue({ id: "appr_1", status: "pending" });
  mocks.changePassword.mockReset().mockResolvedValue({ changed: true });
  mocks.listMySessions.mockReset().mockResolvedValue({
    sessions: [
      {
        id: "sess_current_1",
        idp: "local",
        created_at: "2027-01-01T08:00:00+00:00",
        expires_at: "2027-01-01T09:00:00+00:00",
      },
      {
        id: "sess_other_2",
        idp: "local",
        created_at: "2026-12-31T08:00:00+00:00",
        expires_at: "2026-12-31T09:00:00+00:00",
      },
    ],
  });
  mocks.revokeMySession.mockReset().mockResolvedValue({ revoked: true });
});

afterEach(async () => {
  await act(async () => root?.unmount());
  container?.remove();
});

describe("web UsagePage quota raise (W24)", () => {
  it("offers a raise form on own rows and submits the full prefilled payload", async () => {
    await renderPage();
    const button = container.querySelector('[data-testid="raise-button"]') as HTMLButtonElement;
    expect(button).toBeTruthy();
    await act(async () => button.click());

    // The form prefills every field (upsert is full-column; a blank would clear).
    const tokenInput = container.querySelector(
      '[data-testid="raise-token-limit"]',
    ) as HTMLInputElement;
    expect(tokenInput.value).toBe("1000");
    expect(
      (container.querySelector('[data-testid="raise-request-limit"]') as HTMLInputElement).value,
    ).toBe("10");
    expect(
      (container.querySelector('[data-testid="raise-concurrency-limit"]') as HTMLInputElement)
        .value,
    ).toBe("2");

    await act(async () => {
      setNativeValue(tokenInput, "5000");
    });
    const submit = container.querySelector('[data-testid="raise-submit"]') as HTMLButtonElement;
    await act(async () => submit.click());
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 5));
    });

    expect(mocks.requestQuotaRaise).toHaveBeenCalledWith({
      scope: "user",
      scope_id: "user_1",
      period: "day",
      token_limit: 5000,
      request_limit: 10,
      concurrency_limit: 2,
      overflow_action: "block",
      degrade_model: null,
    });
    expect(container.textContent).toContain("已提交审批");
  });

  it("keeps role-scoped rows self-service-free with the admin hint", async () => {
    mocks.fetchMyQuota.mockResolvedValue({
      policies: [policy({ scope: "role", scope_id: "role_org_admin" })],
      today: { tokens: 0, requests: 0 },
      month: { tokens: 0, requests: 0 },
    });
    await renderPage();
    expect(container.querySelector('[data-testid="raise-button"]')).toBeNull();
    expect(container.textContent).toContain("请联系管理员调整");
  });

  it("refuses a degrade raise without a degrade model", async () => {
    await renderPage();
    await act(async () => {
      (container.querySelector('[data-testid="raise-button"]') as HTMLButtonElement).click();
    });
    const actionSelect = container.querySelector(
      '[data-testid="raise-overflow-action"]',
    ) as HTMLSelectElement;
    const selectSetter = Object.getOwnPropertyDescriptor(
      window.HTMLSelectElement.prototype,
      "value",
    )!.set!;
    await act(async () => {
      selectSetter.call(actionSelect, "degrade");
      actionSelect.dispatchEvent(new Event("change", { bubbles: true }));
    });
    await act(async () => {
      (container.querySelector('[data-testid="raise-submit"]') as HTMLButtonElement).click();
    });
    expect(mocks.requestQuotaRaise).not.toHaveBeenCalled();
    expect(container.textContent).toContain("降级动作需要填写降级模型");
  });

  it("changes the local password with the old proof (W31)", async () => {
    await renderPage();
    expect(container.querySelector('[data-testid="password-form"]')).toBeNull();
    const buttons = Array.from(container.querySelectorAll("button"));
    const openButton = buttons.find(
      (node) => node.textContent?.trim() === "修改密码",
    ) as HTMLButtonElement;
    await act(async () => openButton.click());
    const form = container.querySelector('[data-testid="password-form"]');
    expect(form).toBeTruthy();

    await act(async () => {
      setNativeValue(
        container.querySelector('[data-testid="current-password"]') as HTMLInputElement,
        "old-pass-2026",
      );
      setNativeValue(
        container.querySelector('[data-testid="new-password"]') as HTMLInputElement,
        "new-pass-2027",
      );
    });
    await act(async () => {
      (container.querySelector('[data-testid="password-submit"]') as HTMLButtonElement).click();
    });
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 5));
    });
    expect(mocks.changePassword).toHaveBeenCalledWith({
      current_password: "old-pass-2026",
      new_password: "new-pass-2027",
    });
    expect(container.textContent).toContain("密码已修改");
  });

  it("surfaces a wrong current password as an inline error (W31)", async () => {
    mocks.changePassword.mockRejectedValue(new Error("current password is incorrect"));
    await renderPage();
    const buttons = Array.from(container.querySelectorAll("button"));
    const openButton = buttons.find(
      (node) => node.textContent?.trim() === "修改密码",
    ) as HTMLButtonElement;
    await act(async () => openButton.click());
    await act(async () => {
      setNativeValue(
        container.querySelector('[data-testid="current-password"]') as HTMLInputElement,
        "wrong-old",
      );
      setNativeValue(
        container.querySelector('[data-testid="new-password"]') as HTMLInputElement,
        "new-pass-2027",
      );
    });
    await act(async () => {
      (container.querySelector('[data-testid="password-submit"]') as HTMLButtonElement).click();
    });
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 5));
    });
    expect(container.textContent).toContain("current password is incorrect");
  });

  it("lists own sessions, marks the current one, and kicks the other (W33)", async () => {
    await renderPage();
    const table = container.querySelector('[data-testid="session-table"]');
    expect(table).toBeTruthy();
    expect(container.textContent).toContain("当前");
    expect(container.textContent).toContain("local");
    const kickButtons = container.querySelectorAll('[data-testid="session-kick"]');
    expect(kickButtons.length).toBe(2);
    // Kick the OTHER session (row order: current first, other second).
    await act(async () => {
      (kickButtons[1] as HTMLButtonElement).click();
    });
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 5));
    });
    expect(mocks.revokeMySession).toHaveBeenCalledWith("sess_other_2");
    expect(mocks.listMySessions).toHaveBeenCalledTimes(2); // reload after the kick
  });

  it("badges quota columns near and over the limit (W34)", async () => {
    mocks.fetchMyQuota.mockResolvedValue({
      policies: [
        {
          ...policy(),
          current_tokens: 850,   // 85% of 1000 — near
          current_requests: 11,  // over the request limit
          current_concurrency: 1, // calm
        },
      ],
      today: { tokens: 850, requests: 11 },
      month: { tokens: 850, requests: 11 },
    });
    await renderPage();
    expect(
      container.querySelectorAll('[data-testid="quota-near"]').length,
    ).toBe(1);
    expect(
      container.querySelectorAll('[data-testid="quota-over"]').length,
    ).toBe(1);
    expect(container.textContent).toContain("接近上限");
    expect(container.textContent).toContain("已超限");
  });

  it("keeps quota columns calm below 80% (W34)", async () => {
    await renderPage();  // default policy: 950/1000? no — 95% would badge.
    mocks.fetchMyQuota.mockResolvedValue({
      policies: [policy({ current_tokens: 500, current_requests: 5 })],
      today: { tokens: 500, requests: 5 },
      month: { tokens: 500, requests: 5 },
    });
    await renderPage();
    expect(container.querySelector('[data-testid="quota-near"]')).toBeNull();
    expect(container.querySelector('[data-testid="quota-over"]')).toBeNull();
  });
});
