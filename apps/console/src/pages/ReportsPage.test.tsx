// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import ReportsPage from "./ReportsPage";
import { usageReport } from "@/lib/api";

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
  usageReport: vi.fn(async () => ({
    rows: [],
    unrated_models: [],
    estimated_tokens: 0,
    estimated_requests: 0,
    currency: "USD",
  })),
}));

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

let container: HTMLDivElement;
let root: Root;

async function render() {
  container = document.createElement("div");
  document.body.append(container);
  root = createRoot(container);
  await act(async () => {
    root.render(<ReportsPage />);
  });
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 20));
  });
}

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(usageReport).mockResolvedValue({
    rows: [],
    unrated_models: [],
    estimated_tokens: 0,
    estimated_requests: 0,
    currency: "USD",
  });
});

afterEach(async () => {
  await act(async () => root?.unmount());
  container?.remove();
});

describe("console ReportsPage", () => {
  it("offers the agent and cost_center billing dimensions (A2-3/A2-4)", async () => {
    await render();
    const select = container.querySelector("select") as HTMLSelectElement;
    const labels = Array.from(select.querySelectorAll("option")).map((o) => o.textContent);
    expect(labels).toContain("智能体");
    expect(labels).toContain("成本中心");

    const setSelect = Object.getOwnPropertyDescriptor(
      window.HTMLSelectElement.prototype,
      "value",
    )!.set!;
    await act(async () => {
      setSelect.call(select, "agent");
      select.dispatchEvent(new Event("change", { bubbles: true }));
    });
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 20));
    });
    expect(usageReport).toHaveBeenCalledWith("agent", expect.any(String), expect.any(String));
  });
});
