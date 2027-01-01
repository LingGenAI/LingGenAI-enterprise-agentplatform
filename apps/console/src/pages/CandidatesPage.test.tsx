// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import CandidatesPage from "./CandidatesPage";
import { decideCandidate, listCandidates } from "@/lib/api";

vi.mock("@/lib/api", () => ({
  ApiError: class ApiError extends Error {
    status: number;
    constructor(status: number, message: string) {
      super(message);
      this.status = status;
    }
  },
  listCandidates: vi.fn(),
  decideCandidate: vi.fn(),
}));

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

let container: HTMLDivElement;
let root: Root;

function candidate(id: string, status: string, overrides: Record<string, unknown> = {}) {
  return {
    id,
    org_id: "org-acme",
    author_id: "user-plain",
    title: "Deploy window",
    content: "Cutovers happen on Tuesdays",
    kind: "fact",
    scope: "team",
    status,
    reviewer_id: null,
    created_at: "2026-12-29T00:00:00Z",
    decided_at: null,
    ...overrides,
  };
}

async function render() {
  container = document.createElement("div");
  document.body.append(container);
  root = createRoot(container);
  await act(async () => {
    root.render(<CandidatesPage />);
  });
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 20));
  });
}

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(listCandidates).mockResolvedValue({ candidates: [candidate("cand_1", "pending")] });
  vi.mocked(decideCandidate).mockResolvedValue(candidate("cand_1", "approved"));
});

afterEach(async () => {
  await act(async () => root?.unmount());
  container?.remove();
});

describe("console CandidatesPage", () => {
  it("loads the pending inbox by default", async () => {
    await render();
    expect(listCandidates).toHaveBeenCalledWith("inbox", "pending");
    expect(container.textContent).toContain("Deploy window");
    expect(container.textContent).toContain("待评审");
    expect(container.textContent).not.toContain("暂无候选");
  });

  it("approves and rejects candidates through the decision endpoint", async () => {
    await render();
    const approve = Array.from(container.querySelectorAll("button")).find(
      (node) => node.textContent?.trim() === "通过",
    ) as HTMLButtonElement;
    await act(async () => approve.click());
    expect(decideCandidate).toHaveBeenCalledWith("cand_1", true);

    const reject = Array.from(container.querySelectorAll("button")).find(
      (node) => node.textContent?.trim() === "驳回",
    ) as HTMLButtonElement;
    await act(async () => reject.click());
    expect(decideCandidate).toHaveBeenCalledWith("cand_1", false);
  });

  it("switches to the full inbox listing", async () => {
    await render();
    const all = Array.from(container.querySelectorAll("button")).find(
      (node) => node.textContent?.trim() === "全部",
    ) as HTMLButtonElement;
    await act(async () => all.click());
    expect(listCandidates).toHaveBeenCalledWith("inbox", undefined);
  });

  it("shows an empty state and API errors", async () => {
    vi.mocked(listCandidates).mockResolvedValue({ candidates: [] });
    await render();
    expect(container.textContent).toContain("暂无候选");

    vi.mocked(listCandidates).mockRejectedValue(new Error("context.review is required"));
    await render();
    expect(container.textContent).toContain("context.review is required");
  });
});
