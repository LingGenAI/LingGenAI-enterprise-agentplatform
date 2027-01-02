import { beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError, api, baseUrl, clearToken, getToken, setToken } from "./api";

describe("console api client", () => {
  beforeEach(() => {
    const store = new Map<string, string>();
    vi.stubGlobal("localStorage", {
      getItem: (key: string) => store.get(key) ?? null,
      setItem: (key: string, value: string) => void store.set(key, String(value)),
      removeItem: (key: string) => void store.delete(key),
      clear: () => store.clear(),
    });
    localStorage.setItem("eap-control-plane-url", "https://cp.example.com/");
  });

  it("resolves the base URL and manages the token", () => {
    expect(baseUrl()).toBe("https://cp.example.com");
    expect(getToken()).toBe("");
    setToken("tok");
    expect(getToken()).toBe("tok");
    clearToken();
    expect(getToken()).toBe("");
  });

  it("defaults to the same-origin /api proxy without a stored URL", () => {
    localStorage.removeItem("eap-control-plane-url");
    expect(baseUrl()).toBe("/api");
    vi.stubGlobal("localStorage", {
      getItem: () => {
        throw new Error("storage blocked");
      },
    });
    expect(baseUrl()).toBe("/api");
  });

  it("sends bearer auth and JSON bodies", async () => {
    setToken("tok");
    const fetchMock = vi.fn(async () => new Response(JSON.stringify({ ok: true }), { status: 200 }));
    await api("POST", "/orgs", { name: "Acme" }, fetchMock as never);
    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("https://cp.example.com/orgs");
    expect((init.headers as Record<string, string>).Authorization).toBe("Bearer tok");
    expect(JSON.parse(init.body as string)).toEqual({ name: "Acme" });
  });

  it("surfaces status and server detail on errors", async () => {
    const fetchMock = vi.fn(async () => new Response(JSON.stringify({ detail: "quota.manage is required" }), { status: 403 }));
    await expect(api("GET", "/quota/policies", undefined, fetchMock as never)).rejects.toMatchObject({
      status: 403,
      message: "quota.manage is required",
    });
  });

  it("maps network failures to ApiError(0)", async () => {
    const fetchMock = vi.fn(async () => {
      throw new TypeError("down");
    });
    await expect(api("GET", "/orgs", undefined, fetchMock as never)).rejects.toBeInstanceOf(ApiError);
  });
});
