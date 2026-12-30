// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { MemoryRouter } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { EnterpriseGate } from "./EnterpriseGate";
import {
  adoptEnterpriseSession,
  controlPlaneToken,
  isControlPlaneConfigured,
} from "@/lib/control-plane";

const navigateCalls: string[] = [];

vi.mock("react-router", async () => {
  const actual = await vi.importActual<typeof import("react-router")>("react-router");
  return {
    ...actual,
    Navigate: ({ to }: { to: string }) => {
      navigateCalls.push(to);
      return null;
    },
  };
});

vi.mock("@/lib/control-plane", () => ({
  isControlPlaneConfigured: vi.fn(() => true),
  controlPlaneToken: vi.fn(() => ""),
  setControlPlaneSession: vi.fn(),
  adoptEnterpriseSession: vi.fn(async () => true),
}));

vi.mock("@/pages/EnterpriseLoginPage", () => ({
  default: () => <div data-testid="enterprise-login-page" />,
}));

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

let container: HTMLDivElement;
let root: Root;
const storage = new Map<string, string>();

vi.stubGlobal("localStorage", {
  getItem: (key: string) => storage.get(key) ?? null,
  setItem: (key: string, value: string) => storage.set(key, value),
  clear: () => storage.clear(),
});

beforeEach(() => {
  container = document.createElement("div");
  document.body.appendChild(container);
  root = createRoot(container);
  navigateCalls.length = 0;
  storage.clear();
  vi.mocked(isControlPlaneConfigured).mockReturnValue(true);
  vi.mocked(controlPlaneToken).mockReturnValue("");
});

afterEach(() => {
  act(() => {
    root.unmount();
  });
  container.remove();
  storage.clear();
});

async function renderGate(path = "/") {
  let result!: void;
  await act(async () => {
    result = root.render(
      <MemoryRouter initialEntries={[path]}>
        <EnterpriseGate>
          <div data-testid="children" />
        </EnterpriseGate>
      </MemoryRouter>,
    );
  });
  return result;
}

describe("EnterpriseGate", () => {
  it("未配置控制面时完全保持上游行为", async () => {
    vi.mocked(isControlPlaneConfigured).mockReturnValue(false);
    await renderGate("/");
    expect(container.querySelector("[data-testid='children']")).not.toBeNull();
    expect(vi.mocked(adoptEnterpriseSession)).not.toHaveBeenCalled();
  });

  it("企业账号已由 dashboard 签入（领受成功）时直接放行", async () => {
    vi.mocked(adoptEnterpriseSession).mockResolvedValue(true);
    await renderGate("/");
    expect(container.querySelector("[data-testid='children']")).not.toBeNull();
    expect(navigateCalls).toEqual([]);
  });

  it("领受成功但停在 /login 时送回主页", async () => {
    vi.mocked(adoptEnterpriseSession).mockResolvedValue(true);
    await renderGate("/login");
    expect(navigateCalls).toEqual(["/"]);
    expect(container.querySelector("[data-testid='children']")).toBeNull();
  });

  it("领受失败且无本地会话时跳转到品牌化登录页", async () => {
    vi.mocked(adoptEnterpriseSession).mockResolvedValue(false);
    await renderGate("/");
    expect(navigateCalls).toEqual(["/login"]);
  });

  it("领受失败但本地已有控制面会话时放行（沿用旧 token）", async () => {
    vi.mocked(adoptEnterpriseSession).mockResolvedValue(false);
    vi.mocked(controlPlaneToken).mockReturnValue("stale-token");
    await renderGate("/");
    expect(container.querySelector("[data-testid='children']")).not.toBeNull();
    expect(navigateCalls).toEqual([]);
  });
});
