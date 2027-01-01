// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { MemoryRouter } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import ApiKeysPage from "./ApiKeysPage";

const mocks = vi.hoisted(() => ({
  isControlPlaneConfigured: vi.fn(),
  controlPlaneToken: vi.fn(),
  listUserKeys: vi.fn(),
  issueUserKey: vi.fn(),
  revokeUserKey: vi.fn(),
}));

vi.mock("@/lib/control-plane", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/control-plane")>();
  return {
    ...actual,
    isControlPlaneConfigured: () => mocks.isControlPlaneConfigured(),
    controlPlaneToken: () => mocks.controlPlaneToken(),
    listUserKeys: (...args: unknown[]) => mocks.listUserKeys(...args),
    issueUserKey: (...args: unknown[]) => mocks.issueUserKey(...args),
    revokeUserKey: (...args: unknown[]) => mocks.revokeUserKey(...args),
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

async function renderPage() {
  container = document.createElement("div");
  document.body.append(container);
  root = createRoot(container);
  await act(async () => {
    root.render(
      <MemoryRouter>
        <ApiKeysPage />
      </MemoryRouter>,
    );
  });
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 5));
  });
}

function key(overrides: Record<string, unknown> = {}) {
  return {
    id: "usrk_1",
    name: "nightly-job",
    key_hint: "a9fK",
    created_at: "2026-12-31T04:00:00+00:00",
    expires_at: "2027-01-30T04:00:00+00:00",
    revoked_at: null,
    last_used_at: null,
    use_count: 0,
    ...overrides,
  };
}

beforeEach(() => {
  mocks.isControlPlaneConfigured.mockReset().mockReturnValue(true);
  mocks.controlPlaneToken.mockReset().mockReturnValue("session-token");
  mocks.listUserKeys.mockReset().mockResolvedValue({ keys: [key()] });
  mocks.issueUserKey.mockReset().mockResolvedValue({
    id: "usrk_2",
    name: "fresh",
    token: "usr_fresh-plaintext-value",
    expires_at: "2027-01-30T04:00:00+00:00",
  });
  mocks.revokeUserKey.mockReset().mockResolvedValue({ revoked: true });
});

afterEach(async () => {
  await act(async () => root?.unmount());
  container?.remove();
});

describe("web ApiKeysPage (W25)", () => {
  it("lists keys with hint and expiry, never a plaintext", async () => {
    await renderPage();
    expect(container.textContent).toContain("nightly-job");
    expect(container.textContent).toContain("…a9fK");
    expect(container.textContent).toContain("2027-01-30 04:00:00");
    expect(container.textContent).not.toContain("usr_");
  });

  it("issues a key, shows the plaintext once, and reloads the list", async () => {
    await renderPage();
    const nameInput = container.querySelector(
      '[data-testid="key-name"]',
    ) as HTMLInputElement;
    await act(async () => setNativeValue(nameInput, "ci-runner"));
    await act(async () => {
      (container.querySelector('[data-testid="key-issue"]') as HTMLButtonElement).click();
    });
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 5));
    });
    expect(mocks.issueUserKey).toHaveBeenCalledWith({
      name: "ci-runner",
      ttl_seconds: 30 * 86400,
    });
    const plaintext = container.querySelector('[data-testid="key-plaintext"]');
    expect(plaintext?.textContent).toContain("usr_fresh-plaintext-value");
    expect(mocks.listUserKeys).toHaveBeenCalledTimes(2);
  });

  it("rejects an out-of-range TTL before calling the API", async () => {
    await renderPage();
    const nameInput = container.querySelector(
      '[data-testid="key-name"]',
    ) as HTMLInputElement;
    const ttlInput = container.querySelector(
      '[data-testid="key-ttl"]',
    ) as HTMLInputElement;
    await act(async () => setNativeValue(nameInput, "too-long"));
    await act(async () => setNativeValue(ttlInput, "365"));
    await act(async () => {
      (container.querySelector('[data-testid="key-issue"]') as HTMLButtonElement).click();
    });
    expect(mocks.issueUserKey).not.toHaveBeenCalled();
    expect(container.textContent).toContain("1–90 天");
  });

  it("revokes a live key and hides the button once revoked", async () => {
    await renderPage();
    expect(container.querySelector('[data-testid="key-revoke"]')).toBeTruthy();
    // The post-revoke reload sees the row already revoked.
    mocks.listUserKeys.mockResolvedValue({
      keys: [key({ revoked_at: "2026-12-31T05:00:00+00:00" })],
    });
    await act(async () => {
      (container.querySelector('[data-testid="key-revoke"]') as HTMLButtonElement).click();
    });
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 5));
    });
    expect(mocks.revokeUserKey).toHaveBeenCalledWith("usrk_1");
    expect(container.querySelector('[data-testid="key-revoke"]')).toBeNull();
    expect(container.textContent).toContain("已撤销");
  });
});
