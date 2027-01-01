// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { NEEDS_YOU_POLL_MS, useNeedsYou } from "./useNeedsYou";

const mocks = vi.hoisted(() => ({
  isControlPlaneConfigured: vi.fn(),
  hasControlPlaneSession: vi.fn(),
  fetchApprovals: vi.fn(),
  fetchContextCandidates: vi.fn(),
}));

vi.mock("@/lib/control-plane", () => ({
  isControlPlaneConfigured: () => mocks.isControlPlaneConfigured(),
  hasControlPlaneSession: () => mocks.hasControlPlaneSession(),
  fetchApprovals: (...args: unknown[]) => mocks.fetchApprovals(...args),
  fetchContextCandidates: (...args: unknown[]) => mocks.fetchContextCandidates(...args),
}));

let container: HTMLDivElement;
let root: Root;

function Probe() {
  const { configured, count } = useNeedsYou();
  return <div data-testid="probe">{`${configured}:${count}`}</div>;
}

function probeText(): string {
  return container.querySelector('[data-testid="probe"]')?.textContent ?? "";
}

beforeEach(() => {
  for (const mock of Object.values(mocks)) mock.mockReset();
  mocks.isControlPlaneConfigured.mockReturnValue(true);
  mocks.hasControlPlaneSession.mockReturnValue(true);
  mocks.fetchApprovals.mockResolvedValue({ requests: [] });
  mocks.fetchContextCandidates.mockResolvedValue({ candidates: [] });
  vi.useFakeTimers();
});

afterEach(async () => {
  await act(async () => root?.unmount());
  container?.remove();
  vi.useRealTimers();
});

async function render() {
  container = document.createElement("div");
  document.body.append(container);
  root = createRoot(container);
  await act(async () => {
    root.render(<Probe />);
  });
}

describe("useNeedsYou", () => {
  it("polls every 5 seconds by default", () => {
    expect(NEEDS_YOU_POLL_MS).toBe(5_000);
  });

  it("counts approvals waiting on me, my approved requests and pending candidates", async () => {
    mocks.fetchApprovals.mockImplementation((box: string) =>
      Promise.resolve(
        box === "inbox"
          ? { requests: [{ id: "req_1", status: "pending" }, { id: "req_2", status: "rejected" }] }
          : { requests: [{ id: "req_3", status: "approved" }, { id: "req_4", status: "pending" }] },
      ),
    );
    mocks.fetchContextCandidates.mockImplementation((box: string) =>
      Promise.resolve(
        box === "inbox"
          ? { candidates: [{ id: "c1", status: "pending" }, { id: "c2", status: "pending" }, { id: "c3", status: "approved" }] }
          : { candidates: [] },
      ),
    );
    await render();
    await act(async () => {
      await vi.advanceTimersByTimeAsync(0);
    });
    expect(probeText()).toBe("true:4");

    // New items land on the next 5s tick (approval arrives within 5 seconds).
    mocks.fetchApprovals.mockImplementation((box: string) =>
      Promise.resolve(box === "inbox" ? { requests: [] } : { requests: [] }),
    );
    mocks.fetchContextCandidates.mockResolvedValue({ candidates: [] });
    await act(async () => {
      await vi.advanceTimersByTimeAsync(NEEDS_YOU_POLL_MS);
    });
    expect(probeText()).toBe("true:0");
  });

  it("fails open when the control plane refuses or is unreachable", async () => {
    mocks.fetchApprovals.mockRejectedValue(new Error("403"));
    mocks.fetchContextCandidates.mockRejectedValue(new Error("down"));
    await render();
    await act(async () => {
      await vi.advanceTimersByTimeAsync(0);
    });
    expect(probeText()).toBe("true:0");
  });

  it("does not poll without a configured control plane session", async () => {
    mocks.hasControlPlaneSession.mockReturnValue(false);
    await render();
    await act(async () => {
      await vi.advanceTimersByTimeAsync(NEEDS_YOU_POLL_MS * 2);
    });
    expect(probeText()).toBe("false:0");
    expect(mocks.fetchApprovals).not.toHaveBeenCalled();
    expect(mocks.fetchContextCandidates).not.toHaveBeenCalled();
  });
});
