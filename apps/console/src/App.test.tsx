// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { MemoryRouter } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import App from "./App";
import { fetchMe, getToken } from "@/lib/api";

vi.mock("@/lib/api", () => ({
  ApiError: class ApiError extends Error {
    status: number;
    constructor(status: number, message: string) {
      super(message);
      this.status = status;
    }
  },
  baseUrl: vi.fn(() => "https://cp.example.com"),
  getToken: vi.fn(() => "tok"),
  setToken: vi.fn(),
  clearToken: vi.fn(),
  loginLocal: vi.fn(),
  fetchMe: vi.fn(),
  logout: vi.fn(async () => ({})),
  listOrgs: vi.fn(async () => ({ organizations: [] })),
  createOrg: vi.fn(),
  setOrgStatus: vi.fn(),
  listUsers: vi.fn(async () => ({ users: [] })),
  createUser: vi.fn(),
  setUserStatus: vi.fn(),
  assignRole: vi.fn(),
  listRoles: vi.fn(async () => ({ roles: [] })),
  createRole: vi.fn(),
  listPolicies: vi.fn(async () => ({ policies: [] })),
  savePolicy: vi.fn(),
  usageReport: vi.fn(async () => ({ rows: [], unrated_models: [], estimated_tokens: 0, estimated_requests: 0, currency: "USD" })),
  searchAudit: vi.fn(async () => ({ events: [], count: 0 })),
  auditIntegrity: vi.fn(async () => ({ ok: true, checked: 0, broken_event_id: null })),
  listApprovals: vi.fn(async () => ({ requests: [] })),
  decideApproval: vi.fn(),
  executeApproval: vi.fn(),
  cancelApproval: vi.fn(),
  defineFlow: vi.fn(),
  listCredentials: vi.fn(async () => ({ credentials: [] })),
  createCredential: vi.fn(),
  setCredentialStatus: vi.fn(),
}));

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

let container: HTMLDivElement;
let root: Root;

async function renderAt(path: string) {
  container = document.createElement("div");
  document.body.append(container);
  root = createRoot(container);
  await act(async () => {
    root.render(
      <MemoryRouter initialEntries={[path]}>
        <App />
      </MemoryRouter>,
    );
  });
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 30));
  });
}

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(getToken).mockReturnValue("tok");
});

afterEach(async () => {
  await act(async () => root?.unmount());
  container?.remove();
});

describe("console App authorization", () => {
  it("plain user sees no admin nav and gets a 403 page on /users", async () => {
    vi.mocked(fetchMe).mockResolvedValue({
      user_id: "u1",
      username: "alice",
      org_id: "org-acme",
      idp: "local",
      roles: ["user"],
    });
    await renderAt("/users");

    expect(container.textContent).toContain("无访问权限");
    expect(container.querySelector("nav")?.textContent ?? "").not.toContain("用户与团队");
    expect(container.textContent).toContain("alice");
  });

  it("org_admin sees management nav but not the platform-only License entry", async () => {
    vi.mocked(fetchMe).mockResolvedValue({
      user_id: "u2",
      username: "admin",
      org_id: "org-acme",
      idp: "local",
      roles: ["org_admin"],
    });
    await renderAt("/users");

    const nav = container.querySelector("nav")?.textContent ?? "";
    expect(nav).toContain("用户与团队");
    expect(nav).toContain("配额策略");
    expect(nav).not.toContain("License");
    expect(container.textContent).not.toContain("无访问权限");
  });

  it("auditor visiting /users is refused even though /audit is available", async () => {
    vi.mocked(fetchMe).mockResolvedValue({
      user_id: "u3",
      username: "aud",
      org_id: "org-acme",
      idp: "local",
      roles: ["auditor"],
    });
    await renderAt("/users");
    expect(container.textContent).toContain("无访问权限");
    expect(container.querySelector("nav")?.textContent ?? "").toContain("审计日志");
  });
});
