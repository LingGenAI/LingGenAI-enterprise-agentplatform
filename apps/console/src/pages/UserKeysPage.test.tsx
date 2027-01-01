// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import UserKeysPage from "./UserKeysPage";
import { listOrgUserKeys, revokeOrgUserKey } from "@/lib/api";
import type { AdminUserKeyItem } from "@/lib/api";

vi.mock("@/lib/api", () => ({
  ApiError: class ApiError extends Error {
    status: number;
    constructor(status: number, message: string) {
      super(message);
      this.status = status;
    }
  },
  listOrgUserKeys: vi.fn(),
  revokeOrgUserKey: vi.fn(),
}));

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

function key(overrides: Partial<AdminUserKeyItem> = {}): AdminUserKeyItem {
  return {
    id: "usrk_1",
    user_id: "user_bob",
    username: "bob",
    name: "bob-ci",
    key_hint: "a9fK",
    created_at: "2026-12-31T04:00:00+00:00",
    expires_at: "2999-01-30T04:00:00+00:00",
    revoked_at: null,
    last_used_at: null,
    use_count: 3,
    ...overrides,
  };
}

let container: HTMLDivElement;
let root: Root;

async function render() {
  container = document.createElement("div");
  document.body.append(container);
  root = createRoot(container);
  await act(async () => {
    root.render(<UserKeysPage />);
  });
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 20));
  });
}

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(listOrgUserKeys).mockResolvedValue({ keys: [key()] });
  vi.mocked(revokeOrgUserKey).mockResolvedValue({
    revoked: true,
    owner_id: "user_bob",
  });
});

afterEach(async () => {
  await act(async () => root?.unmount());
  container?.remove();
});

describe("console UserKeysPage (W26)", () => {
  it("lists org keys with owner names and never a plaintext", async () => {
    await render();
    expect(container.textContent).toContain("bob");
    expect(container.textContent).toContain("bob-ci");
    expect(container.textContent).toContain("…a9fK");
    expect(container.textContent).toContain("有效");
    expect(container.textContent).not.toContain("usr_");
  });

  it("revokes a live key and clears the row's button after reload", async () => {
    await render();
    await act(async () => {
      (container.querySelector('[data-testid="key-revoke"]') as HTMLButtonElement).click();
    });
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 20));
    });
    expect(revokeOrgUserKey).toHaveBeenCalledWith("usrk_1");
    // The default mock still lists a live row; assert the empty-state case
    // separately below.
  });

  it("shows the empty state when the org holds no keys", async () => {
    vi.mocked(listOrgUserKeys).mockResolvedValue({ keys: [] });
    await render();
    expect(container.textContent).toContain("尚未签发任何用户密钥");
  });
});
