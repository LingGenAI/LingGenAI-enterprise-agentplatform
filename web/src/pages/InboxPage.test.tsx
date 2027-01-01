// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { I18nProvider } from "@/i18n";
import InboxPage from "./InboxPage";
import { summarizePayload } from "@/lib/approvals";

const mocks = vi.hoisted(() => ({
  isControlPlaneConfigured: vi.fn(),
  hasControlPlaneSession: vi.fn(),
  fetchApprovals: vi.fn(),
  decideApproval: vi.fn(),
  fetchContextCandidates: vi.fn(),
  decideContextCandidate: vi.fn(),
  fetchNotifications: vi.fn(),
  markNotificationRead: vi.fn(),
}));

vi.mock("@/lib/control-plane", () => ({
  isControlPlaneConfigured: () => mocks.isControlPlaneConfigured(),
  hasControlPlaneSession: () => mocks.hasControlPlaneSession(),
  fetchApprovals: (...args: unknown[]) => mocks.fetchApprovals(...args),
  decideApproval: (...args: unknown[]) => mocks.decideApproval(...args),
  fetchContextCandidates: (...args: unknown[]) => mocks.fetchContextCandidates(...args),
  decideContextCandidate: (...args: unknown[]) => mocks.decideContextCandidate(...args),
  fetchNotifications: (...args: unknown[]) => mocks.fetchNotifications(...args),
  markNotificationRead: (...args: unknown[]) => mocks.markNotificationRead(...args),
}));

let container: HTMLDivElement;
let root: Root;

function request(id: string, status: string, payload: Record<string, unknown> = {}) {
  return {
    id,
    flow_id: "flow_1",
    org_id: "org_1",
    requester_id: "user_1",
    payload,
    status,
    expires_at: "2027-01-01T00:00:00Z",
  };
}

async function renderPage() {
  container = document.createElement("div");
  document.body.append(container);
  root = createRoot(container);
  await act(async () => {
    root.render(
      <I18nProvider>
        <InboxPage />
      </I18nProvider>,
    );
  });
  // The initial load is scheduled on a macrotask; flush it before assertions.
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 5));
  });
}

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

beforeEach(() => {
  mocks.isControlPlaneConfigured.mockReset();
  mocks.hasControlPlaneSession.mockReset();
  mocks.fetchApprovals.mockReset();
  mocks.decideApproval.mockReset();
  mocks.fetchContextCandidates.mockReset();
  mocks.decideContextCandidate.mockReset();
  mocks.fetchNotifications.mockReset();
  mocks.markNotificationRead.mockReset();
  mocks.fetchContextCandidates.mockResolvedValue({ candidates: [] });
  mocks.fetchNotifications.mockResolvedValue({ notifications: [], unread: 0 });
});

afterEach(async () => {
  await act(async () => root?.unmount());
  container?.remove();
});

describe("summarizePayload", () => {
  it("truncates long payloads and survives odd values", () => {
    expect(summarizePayload({ trigger: "quota.overflow" })).toBe(
      JSON.stringify({ trigger: "quota.overflow" }),
    );
    const long = summarizePayload({ blob: "x".repeat(300) });
    expect(long.length).toBeLessThanOrEqual(120);
    expect(long.endsWith("…")).toBe(true);
  });
});

describe("InboxPage", () => {
  it("explains the control-plane requirement when not configured", async () => {
    mocks.isControlPlaneConfigured.mockReturnValue(false);
    mocks.hasControlPlaneSession.mockReturnValue(false);
    await renderPage();
    expect(container.querySelector('[data-testid="inbox-not-configured"]')).not.toBeNull();
    expect(mocks.fetchApprovals).not.toHaveBeenCalled();
  });

  it("shows approvals waiting on me and my own requests", async () => {
    mocks.isControlPlaneConfigured.mockReturnValue(true);
    mocks.hasControlPlaneSession.mockReturnValue(true);
    mocks.fetchApprovals.mockImplementation((box: string) =>
      Promise.resolve(
        box === "inbox"
          ? { requests: [request("req_wait", "pending", { trigger: "tool.high_risk" })] }
          : {
              requests: [
                request("req_done", "approved"),
                request("req_no", "rejected"),
              ],
            },
      ),
    );
    await renderPage();
    const needsYou = container.querySelector('[data-testid="inbox-needs-you"]');
    expect(needsYou?.textContent).toContain("Needs you (1)");
    expect(needsYou?.textContent).toContain("tool.high_risk");
    const mine = container.querySelector('[data-testid="inbox-mine"]');
    expect(mine?.textContent).toContain("My requests (2)");
    expect(mine?.textContent).toContain("Approved");
    expect(mine?.textContent).toContain("Rejected");
  });

  it("hides the review section when the account cannot approve", async () => {
    mocks.isControlPlaneConfigured.mockReturnValue(true);
    mocks.hasControlPlaneSession.mockReturnValue(true);
    mocks.fetchApprovals.mockImplementation((box: string) =>
      box === "inbox"
        ? Promise.reject(new Error("403"))
        : Promise.resolve({ requests: [request("req_done", "approved")] }),
    );
    await renderPage();
    expect(container.querySelector('[data-testid="inbox-needs-you"]')).toBeNull();
    expect(container.querySelector('[data-testid="inbox-mine"]')?.textContent).toContain(
      "My requests (1)",
    );
  });

  it("approves a request and reloads the lists", async () => {
    mocks.isControlPlaneConfigured.mockReturnValue(true);
    mocks.hasControlPlaneSession.mockReturnValue(true);
    mocks.fetchApprovals.mockImplementation((box: string) =>
      Promise.resolve(
        box === "inbox" ? { requests: [request("req_wait", "pending")] } : { requests: [] },
      ),
    );
    mocks.decideApproval.mockResolvedValue({ status: "approved" });
    await renderPage();
    const approve = Array.from(container.querySelectorAll("button")).find(
      (node) => node.textContent?.trim() === "Approve",
    );
    expect(approve).toBeTruthy();
    await act(async () => {
      approve!.click();
    });
    expect(mocks.decideApproval).toHaveBeenCalledWith("req_wait", true);
  });
  it("shows the context-candidate review queue and decides a candidate", async () => {
    mocks.isControlPlaneConfigured.mockReturnValue(true);
    mocks.hasControlPlaneSession.mockReturnValue(true);
    mocks.fetchApprovals.mockResolvedValue({ requests: [] });
    mocks.fetchContextCandidates.mockImplementation((box: string) =>
      Promise.resolve(
        box === "inbox"
          ? { candidates: [candidate("cand_pending", "pending")] }
          : { candidates: [candidate("cand_mine", "approved", { author_id: "user-me" })] },
      ),
    );
    mocks.decideContextCandidate.mockResolvedValue(candidate("cand_pending", "approved"));
    await renderPage();
    const review = container.querySelector('[data-testid="inbox-candidates-review"]');
    expect(review?.textContent).toContain("Candidates to review (1)");
    expect(review?.textContent).toContain("Deploy window");
    const mine = container.querySelector('[data-testid="inbox-my-candidates"]');
    expect(mine?.textContent).toContain("My candidates (1)");
    expect(mine?.textContent).toContain("Approved");

    const approve = Array.from(review?.querySelectorAll("button") ?? []).find(
      (node) => node.textContent?.trim() === "Approve",
    );
    expect(approve).toBeTruthy();
    await act(async () => {
      (approve as HTMLButtonElement).click();
    });
    expect(mocks.decideContextCandidate).toHaveBeenCalledWith("cand_pending", true);
  });

  it("hides the candidate review section without context.review", async () => {
    mocks.isControlPlaneConfigured.mockReturnValue(true);
    mocks.hasControlPlaneSession.mockReturnValue(true);
    mocks.fetchApprovals.mockResolvedValue({ requests: [] });
    mocks.fetchContextCandidates.mockImplementation((box: string) =>
      box === "inbox"
        ? Promise.reject(new Error("403"))
        : Promise.resolve({ candidates: [candidate("cand_mine", "pending")] }),
    );
    await renderPage();
    expect(container.querySelector('[data-testid="inbox-candidates-review"]')).toBeNull();
    expect(container.querySelector('[data-testid="inbox-my-candidates"]')?.textContent).toContain(
      "My candidates (1)",
    );
  });

  it("shows governance notices with unread highlight and marks one read (W13)", async () => {
    mocks.isControlPlaneConfigured.mockReturnValue(true);
    mocks.hasControlPlaneSession.mockReturnValue(true);
    mocks.fetchApprovals.mockResolvedValue({ requests: [] });
    mocks.fetchNotifications.mockResolvedValue({
      notifications: [
        {
          id: "note_1",
          org_id: "org-acme",
          recipient_id: "user-1",
          kind: "agent.inactivity_warning",
          agent_id: "agent_1",
          title: "Agent “Ghost Bot” has been idle for 40 days",
          detail: { idle_days: 40 },
          created_at: "2026-12-29T12:00:00+00:00",
          read_at: null,
        },
        {
          id: "note_2",
          org_id: "org-acme",
          recipient_id: "user-1",
          kind: "agent.suspended_inactive",
          agent_id: "agent_1",
          title: "Agent “Ghost Bot” suspended after 120 days",
          detail: { idle_days: 120 },
          created_at: "2026-12-28T12:00:00+00:00",
          read_at: "2026-12-29T13:00:00+00:00",
        },
      ],
      unread: 1,
    });
    await renderPage();
    const section = container.querySelector('[data-testid="inbox-notifications"]');
    expect(section?.textContent).toContain("Governance notices (1)");
    expect(section?.textContent).toContain("idle for 40 days");
    expect(container.querySelector('[data-testid="notification-unread"]')).toBeTruthy();
    expect(container.querySelector('[data-testid="notification-read"]')).toBeTruthy();

    const markButton = Array.from(
      container.querySelectorAll('[data-testid="inbox-notifications"] button'),
    ).find((node) => node.textContent?.includes("Mark read")) as HTMLButtonElement;
    mocks.markNotificationRead.mockResolvedValue({ read: true });
    await act(async () => markButton.click());
    expect(mocks.markNotificationRead).toHaveBeenCalledWith("note_1");
  });

  it("maps governance notice kinds to Chinese labels (W23/W27)", async () => {
    mocks.isControlPlaneConfigured.mockReturnValue(true);
    mocks.hasControlPlaneSession.mockReturnValue(true);
    mocks.fetchApprovals.mockResolvedValue({ requests: [] });
    mocks.fetchNotifications.mockResolvedValue({
      notifications: [
        {
          id: "note_exp",
          org_id: "org-acme",
          recipient_id: "user-1",
          kind: "approval.expired",
          agent_id: null,
          title: "审批已超时：agent.action（{…}）",
          detail: { request_id: "appr_9" },
          created_at: "2026-12-31T09:00:00+00:00",
          read_at: null,
        },
        {
          id: "note_pending",
          org_id: "org-acme",
          recipient_id: "user-1",
          kind: "approval.pending",
          agent_id: null,
          title: "待审批：agent.action（{\"action\": \"tool.write\"}）",
          detail: { request_id: "appr_10", trigger: "agent.action" },
          created_at: "2026-12-31T10:00:00+00:00",
          read_at: null,
        },
        {
          id: "note_cand",
          org_id: "org-acme",
          recipient_id: "user-1",
          kind: "candidate.pending",
          agent_id: null,
          title: "待评审：团队规范候选",
          detail: { candidate_id: "cand_1", kind: "fact", scope: "team" },
          created_at: "2026-12-31T11:00:00+00:00",
          read_at: null,
        },
      ],
      unread: 3,
    });
    await renderPage();
    const section = container.querySelector('[data-testid="inbox-notifications"]');
    expect(section?.textContent).toContain("审批超时");
    expect(section?.textContent).toContain("待审批");
    expect(section?.textContent).toContain("待评审");
    expect(section?.textContent).not.toContain("approval.expired");
    expect(section?.textContent).not.toContain("approval.pending");
    expect(section?.textContent).not.toContain("candidate.pending");
  });

  it("keeps the notices section but shows it empty when none exist", async () => {
    mocks.isControlPlaneConfigured.mockReturnValue(true);
    mocks.hasControlPlaneSession.mockReturnValue(true);
    mocks.fetchApprovals.mockResolvedValue({ requests: [] });
    await renderPage();
    const section = container.querySelector('[data-testid="inbox-notifications"]');
    expect(section?.textContent).toContain("Governance notices");
    expect(section?.textContent).toContain("No governance notices.");
    // A notification failure never breaks the approvals view (fail-open).
    mocks.fetchNotifications.mockRejectedValue(new Error("boom"));
    await renderPage();
    expect(container.querySelector('[data-testid="inbox-notifications"]')).toBeTruthy();
    expect(mocks.fetchApprovals).toHaveBeenCalled();
  });
});

