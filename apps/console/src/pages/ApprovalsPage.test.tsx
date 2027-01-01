// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import ApprovalsPage from "./ApprovalsPage";
import { listApprovals } from "@/lib/api";
import type { ApprovalItem } from "@/lib/api";

vi.mock("@/lib/api", () => ({
  ApiError: class ApiError extends Error {
    status: number;
    constructor(status: number, message: string) {
      super(message);
      this.status = status;
    }
  },
  listApprovals: vi.fn(),
  decideApproval: vi.fn(),
  executeApproval: vi.fn(),
  cancelApproval: vi.fn(),
  defineFlow: vi.fn(),
}));

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

function request(overrides: Partial<ApprovalItem> = {}): ApprovalItem {
  return {
    id: "appr_1",
    flow_id: "flow_1",
    org_id: "org-acme",
    requester_id: "user-admin",
    payload: { label: "primary" },
    status: "pending",
    expires_at: "2999-01-01T00:00:00Z",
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
    root.render(<ApprovalsPage />);
  });
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 20));
  });
}

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(listApprovals).mockResolvedValue({ requests: [] });
});

afterEach(async () => {
  await act(async () => root?.unmount());
  container?.remove();
});

describe("console ApprovalsPage", () => {
  it("shows the overdue badge on a pending request past its expiry (W23)", async () => {
    vi.mocked(listApprovals).mockResolvedValue({
      requests: [
        request(),
        request({
          id: "appr_late",
          expires_at: "2000-01-01T00:00:00Z", // long past
        }),
      ],
    });
    await render();
    const rows = Array.from(container.querySelectorAll("tr"));
    const lateRow = rows.find((row) => row.textContent?.includes("appr_late"));
    expect(lateRow).toBeTruthy();
    expect(lateRow?.textContent).toContain("已超时");
    // The still-live request shows its deadline instead.
    const liveRow = rows.find((row) => row.textContent?.includes("appr_1"));
    expect(liveRow?.textContent).toContain("2999-01-01");
    expect(liveRow?.textContent).not.toContain("已超时");
  });

  it("never badges a decided request by age alone (W23)", async () => {
    vi.mocked(listApprovals).mockResolvedValue({
      requests: [request({ id: "appr_done", status: "approved", expires_at: "2000-01-01T00:00:00Z" })],
    });
    await render();
    const row = Array.from(container.querySelectorAll("tr")).find((row) =>
      row.textContent?.includes("appr_done"),
    );
    expect(row?.textContent).not.toContain("已超时");
  });

  it("renders an empty state", async () => {
    await render();
    expect(container.textContent).toContain("审批中心");
  });
});
