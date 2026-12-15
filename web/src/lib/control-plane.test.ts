// @vitest-environment jsdom
import { beforeEach, describe, expect, it, vi } from "vitest";
import {
  ControlPlaneError,
  clearControlPlaneSession,
  controlPlaneToken,
  controlPlaneUrl,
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

  it("stores and clears the session token", () => {
    expect(controlPlaneToken()).toBe("");
    setControlPlaneSession("tok-1");
    expect(controlPlaneToken()).toBe("tok-1");
    clearControlPlaneSession();
    expect(controlPlaneToken()).toBe("");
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
