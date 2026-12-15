// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { MemoryRouter } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import EnterpriseLoginPage from "./EnterpriseLoginPage";
import UsagePage from "./UsagePage";
import {
  controlPlaneToken,
  fetchMyQuota,
  fetchMyUsage,
  isControlPlaneConfigured,
  localLogin,
  logout,
  setControlPlaneSession,
  ControlPlaneError,
} from "@/lib/control-plane";

const navigate = vi.fn();

vi.mock("react-router", async () => {
  const actual = await vi.importActual<typeof import("react-router")>("react-router");
  return { ...actual, useNavigate: () => navigate, Navigate: () => null };
});

vi.mock("@/lib/control-plane", () => ({
  isControlPlaneConfigured: vi.fn(() => true),
  controlPlaneToken: vi.fn(() => "tok-1"),
  setControlPlaneSession: vi.fn(),
  clearControlPlaneSession: vi.fn(),
  localLogin: vi.fn(),
  oidcLoginUrl: vi.fn(),
  logout: vi.fn(async () => ({ revoked: true })),
  fetchMe: vi.fn(),
  fetchMyUsage: vi.fn(),
  fetchMyQuota: vi.fn(),
  downloadMyUsageCsv: vi.fn(),
  ControlPlaneError: class ControlPlaneError extends Error {
    status: number;
    constructor(status: number, message: string) {
      super(message);
      this.status = status;
    }
  },
}));

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

let container: HTMLDivElement;
let root: Root;

async function renderPage(page: React.ReactElement) {
  container = document.createElement("div");
  document.body.append(container);
  root = createRoot(container);
  await act(async () => {
    root.render(<MemoryRouter>{page}</MemoryRouter>);
  });
}

async function flush() {
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 20));
  });
}

function setInput(label: string, value: string) {
  const input = container.querySelector(`input[placeholder]`);
  void input;
  const target = Array.from(container.querySelectorAll("label")).find((node) =>
    node.textContent?.startsWith(label),
  )?.querySelector("input");
  if (!target) throw new Error(`input not found for ${label}`);
  const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value")?.set;
  setter?.call(target, value);
  target.dispatchEvent(new Event("input", { bubbles: true }));
}

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(isControlPlaneConfigured).mockReturnValue(true);
  vi.mocked(controlPlaneToken).mockReturnValue("tok-1");
});

afterEach(async () => {
  await act(async () => root?.unmount());
  container?.remove();
});

describe("EnterpriseLoginPage", () => {
  it("renders the branded Chinese login form", async () => {
    await renderPage(<EnterpriseLoginPage />);
    expect(container.textContent).toContain("LingGenAI 企业智能体平台");
    expect(container.textContent).toContain("使用企业 SSO 登录");
    expect(container.querySelectorAll("input").length).toBe(3);
  });

  it("submits credentials, stores the token and navigates to usage", async () => {
    vi.mocked(localLogin).mockResolvedValue({ token: "tok-9", expires_at: "x", user_id: "u1" });
    await renderPage(<EnterpriseLoginPage />);
    await act(async () => {
      setInput("组织", "Acme");
      setInput("用户名", "alice");
      setInput("密码", "s3cret");
    });
    await act(async () => {
      container.querySelector("form")?.requestSubmit();
    });
    await flush();

    expect(localLogin).toHaveBeenCalledWith("Acme", "alice", "s3cret");
    expect(setControlPlaneSession).toHaveBeenCalledWith("tok-9");
    expect(navigate).toHaveBeenCalledWith("/usage", { replace: true });
  });

  it("shows the server error and does not navigate on failure", async () => {
    vi.mocked(localLogin).mockRejectedValue(new Error("invalid organization, username or password"));
    await renderPage(<EnterpriseLoginPage />);
    await act(async () => {
      setInput("组织", "Acme");
      setInput("用户名", "alice");
      setInput("密码", "bad");
    });
    await act(async () => {
      container.querySelector("form")?.requestSubmit();
    });
    await flush();

    expect(container.querySelector("[role=alert]")?.textContent).toContain("invalid organization");
    expect(navigate).not.toHaveBeenCalled();
  });

  it("explains when the control plane is not configured", async () => {
    vi.mocked(isControlPlaneConfigured).mockReturnValue(false);
    await renderPage(<EnterpriseLoginPage />);
    expect(container.textContent).toContain("VITE_CONTROL_PLANE_URL");
  });
});

describe("UsagePage", () => {
  const quota = {
    today: { tokens: 120, requests: 3 },
    month: { tokens: 4500, requests: 40 },
    policies: [
      {
        scope: "user",
        scope_id: "u1",
        period: "day",
        token_limit: 1000,
        request_limit: null,
        concurrency_limit: null,
        overflow_action: "block",
        degrade_model: null,
        current_tokens: 120,
      },
    ],
  };
  const usage = {
    scope: "user",
    start: "2026-12-01",
    end: "2026-12-14",
    rows: [
      {
        key: "u1",
        label: "alice",
        input_tokens: 3000,
        output_tokens: 1500,
        requests: 40,
        tool_calls: 5,
        cost: 0.12,
      },
    ],
    unrated_models: [],
    estimated_tokens: 0,
    estimated_requests: 0,
    currency: "USD",
  };

  it("renders quota cards, policy rows and the usage detail", async () => {
    vi.mocked(fetchMyQuota).mockResolvedValue(quota);
    vi.mocked(fetchMyUsage).mockResolvedValue(usage);
    await renderPage(<UsagePage />);
    await flush();

    expect(container.textContent).toContain("我的用量与配额");
    expect(container.textContent).toContain("4,500");
    expect(container.textContent).toContain("用户 · 每日");
    expect(container.textContent).toContain("120 / 1,000");
    expect(container.textContent).toContain("0.12 USD");
  });

  it("redirects to login when the session is rejected", async () => {
    const error = new ControlPlaneError(401, "expired");
    vi.mocked(fetchMyQuota).mockRejectedValue(error);
    vi.mocked(fetchMyUsage).mockRejectedValue(error);
    await renderPage(<UsagePage />);
    await flush();
    expect(navigate).toHaveBeenCalledWith("/login", { replace: true });
  });

  it("redirects to login when no token is present", async () => {
    vi.mocked(controlPlaneToken).mockReturnValue("");
    await renderPage(<UsagePage />);
    await flush();
    expect(navigate).toHaveBeenCalledWith("/login", { replace: true });
    expect(fetchMyQuota).not.toHaveBeenCalled();
  });

  it("logs out through the control plane and returns to login", async () => {
    vi.mocked(fetchMyQuota).mockResolvedValue(quota);
    vi.mocked(fetchMyUsage).mockResolvedValue(usage);
    await renderPage(<UsagePage />);
    await flush();

    const button = Array.from(container.querySelectorAll("button")).find((node) =>
      node.textContent?.includes("退出登录"),
    );
    await act(async () => {
      button?.dispatchEvent(new MouseEvent("click", { bubbles: true, cancelable: true }));
    });
    await flush();
    expect(logout).toHaveBeenCalled();
    expect(navigate).toHaveBeenCalledWith("/login", { replace: true });
  });
});
