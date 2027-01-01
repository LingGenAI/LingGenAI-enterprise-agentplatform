// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import AuditPage from "./AuditPage";
import { searchAudit } from "@/lib/api";

vi.mock("@/lib/api", () => ({
  ApiError: class ApiError extends Error {
    status: number;
    constructor(status: number, message: string) {
      super(message);
      this.status = status;
    }
  },
  searchAudit: vi.fn(),
  auditIntegrity: vi.fn(),
  baseUrl: () => "http://127.0.0.1:8000",
  getToken: () => "session-token",
}));
(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

let container: HTMLDivElement;
let root: Root;

async function render() {
  container = document.createElement("div");
  document.body.append(container);
  root = createRoot(container);
  await act(async () => {
    root.render(<AuditPage />);
  });
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 20));
  });
}

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(searchAudit).mockResolvedValue({ events: [], count: 0 });
});

afterEach(async () => {
  await act(async () => root?.unmount());
  container?.remove();
});

describe("console AuditPage", () => {
  it("renders the audit view with an export button (W26)", async () => {
    await render();
    expect(container.textContent).toContain("审计日志");
    expect(
      container.querySelector('[data-testid="audit-export"]')?.textContent,
    ).toContain("导出 CSV");
  });

  it("exports CSV carrying the current filters", async () => {
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      blob: () => Promise.resolve(new Blob(["ts,action"], { type: "text/csv" })),
    });
    (globalThis as { fetch?: unknown }).fetch = fetchMock;
    await render();
    await act(async () => {
      (container.querySelector('[data-testid="audit-export"]') as HTMLButtonElement).click();
    });
    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toContain("/audit/search?");
    expect(url).toContain("format=csv");
    expect((init.headers as Record<string, string>).Authorization).toBe(
      "Bearer session-token",
    );
    delete (globalThis as { fetch?: unknown }).fetch;
  });
});
