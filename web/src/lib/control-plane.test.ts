// @vitest-environment jsdom
import { beforeEach, describe, expect, it, vi } from "vitest";
import {
  ControlPlaneError,
  adoptEnterpriseSession,
  clearControlPlaneSession,
  controlPlaneToken,
  controlPlaneUrl,
  dashboardLocalLogin,
  fetchMyQuota,
  fetchMyUsage,
  isControlPlaneConfigured,
  localLogin,
  logout,
  setControlPlaneSession,
} from "./control-plane";

function jsonResponse(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

describe("control-plane client", () => {
  beforeEach(() => {
    // 与运行环境（Node 26 实验性 localStorage / jsdom）解耦的内存实现。
    const store = new Map<string, string>();
    vi.stubGlobal("localStorage", {
      getItem: (key: string) => store.get(key) ?? null,
      setItem: (key: string, value: string) => void store.set(key, String(value)),
      removeItem: (key: string) => void store.delete(key),
      clear: () => store.clear(),
    });
    localStorage.setItem("eap-control-plane-url", "https://cp.example.com/");
  });

  it("resolves the configured base URL and reports configuration", () => {
    expect(controlPlaneUrl()).toBe("https://cp.example.com");
    expect(isControlPlaneConfigured()).toBe(true);
    localStorage.clear();
    expect(isControlPlaneConfigured()).toBe(false);
  });

  it("prefers the server-injected control-plane URL", () => {
    window.__LINGGEN_CONTROL_PLANE_URL__ = "http://127.0.0.1:8000/";
    expect(controlPlaneUrl()).toBe("http://127.0.0.1:8000");
    delete window.__LINGGEN_CONTROL_PLANE_URL__;
  });

  it("stores and clears the session token", () => {
    expect(controlPlaneToken()).toBe("");
    setControlPlaneSession("tok-1");
    expect(controlPlaneToken()).toBe("tok-1");
    clearControlPlaneSession();
    expect(controlPlaneToken()).toBe("");
  });

  it("keeps the enterprise session probe local when the dashboard answers 401", async () => {
    const assign = vi.fn();
    vi.stubGlobal("location", { assign });
    vi.stubGlobal(
      "fetch",
      vi.fn(async () =>
        jsonResponse(401, { error: "unauthenticated", login_url: "/login?next=%2F" }),
      ),
    );
    await expect(adoptEnterpriseSession()).resolves.toBe(false);
    expect(assign).not.toHaveBeenCalled();
  });

  it("adopts the control-plane token from an eap-local dashboard session", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () =>
        jsonResponse(200, { provider: "eap-local", eap_control_plane_token: "cp-tok" }),
      ),
    );
    await expect(adoptEnterpriseSession()).resolves.toBe(true);
    expect(controlPlaneToken()).toBe("cp-tok");
  });

  it("posts credentials and returns the issued session", async () => {
    const fetchMock = vi.fn(async () =>
      jsonResponse(200, { token: "tok-1", expires_at: "x", user_id: "u1" }),
    );
    const session = await localLogin("Acme", "alice", "s3cret", fetchMock as never);
    expect(session.token).toBe("tok-1");
    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("https://cp.example.com/auth/local/login");
    expect(JSON.parse(init.body as string)).toEqual({
      org: "Acme",
      username: "alice",
      password: "s3cret",
    });
  });

  it("uses the dashboard password bridge for the one-door login", async () => {
    const fetchMock = vi.fn(async () =>
      jsonResponse(200, { ok: true, eap_control_plane_token: "tok-1" }),
    );
    const session = await dashboardLocalLogin("Acme", "alice", "s3cret", fetchMock as never);
    expect(session.eap_control_plane_token).toBe("tok-1");
    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("/auth/password-login");
    expect(init.credentials).toBe("include");
    expect(JSON.parse(init.body as string)).toEqual({
      provider: "eap-local",
      org: "Acme",
      username: "alice",
      password: "s3cret",
      next: "/",
    });
  });

  it("attaches the bearer token and surfaces server detail", async () => {
    setControlPlaneSession("tok-1");
    const fetchMock = vi.fn(async () => jsonResponse(403, { detail: "已禁用" }));
    await expect(fetchMyQuota(fetchMock as never)).rejects.toMatchObject({
      status: 403,
      message: "已禁用",
    });
    const [, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect((init.headers as Record<string, string>).Authorization).toBe("Bearer tok-1");
  });

  it("maps network failure to a friendly ControlPlaneError", async () => {
    const fetchMock = vi.fn(async () => {
      throw new TypeError("fetch failed");
    });
    await expect(logout(fetchMock as never)).rejects.toBeInstanceOf(ControlPlaneError);
    await expect(logout(fetchMock as never)).rejects.toMatchObject({ status: 0 });
  });

  it("passes the usage date range as query params", async () => {
    const fetchMock = vi.fn(async () =>
      jsonResponse(200, { scope: "user", rows: [], start: "2026-12-01", end: "2026-12-14" }),
    );
    await fetchMyUsage("2026-12-01", "2026-12-14", fetchMock as never);
    const [url] = fetchMock.mock.calls[0] as unknown as [string];
    expect(url).toContain("/usage/me?");
    expect(url).toContain("start=2026-12-01");
    expect(url).toContain("end=2026-12-14");
  });
});
