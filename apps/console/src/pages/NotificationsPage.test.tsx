// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import NotificationsPage from "./NotificationsPage";
import { fetchNotifications, markNotificationRead, sendAnnouncement } from "@/lib/api";
import type { SessionInfo } from "@/lib/api";

vi.mock("@/lib/api", () => ({
  ApiError: class ApiError extends Error {
    status: number;
    constructor(status: number, message: string) {
      super(message);
      this.status = status;
    }
  },
  fetchNotifications: vi.fn(),
  markNotificationRead: vi.fn(),
  sendAnnouncement: vi.fn(),
}));

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const ADMIN_SESSION = {
  user_id: "user-admin",
  username: "admin",
  org_id: "org-acme",
  idp: "local",
  must_change_password: false,
  roles: ["platform_admin"],
} satisfies SessionInfo;

const PLAIN_SESSION = {
  ...ADMIN_SESSION,
  roles: ["user"],
} satisfies SessionInfo;

function note(overrides: Record<string, unknown> = {}) {
  return {
    id: "note_1",
    org_id: "org-acme",
    recipient_id: "user-admin",
    kind: "agent.inactivity_warning",
    agent_id: "agent_1",
    title: "智能体「Ops Bot」已 40 天无活动",
    detail: { idle_days: 40 },
    created_at: "2026-12-30T12:00:00+00:00",
    read_at: null,
    ...overrides,
  };
}

let container: HTMLDivElement;
let root: Root;

async function render(session: SessionInfo = ADMIN_SESSION) {
  container = document.createElement("div");
  document.body.append(container);
  root = createRoot(container);
  await act(async () => {
    root.render(<NotificationsPage session={session} />);
  });
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 20));
  });
}

function button(text: string): HTMLButtonElement | undefined {
  return Array.from(container.querySelectorAll("button")).find(
    (node) => node.textContent?.trim() === text,
  ) as HTMLButtonElement | undefined;
}

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(sendAnnouncement).mockResolvedValue({ sent: true, recipients: 3 });
  vi.mocked(fetchNotifications).mockResolvedValue({
    notifications: [],
    unread: 0,
  });
  vi.mocked(markNotificationRead).mockResolvedValue({ read: true });
});

afterEach(async () => {
  await act(async () => root?.unmount());
  container?.remove();
});

describe("console NotificationsPage", () => {
  it("shows unread count, kind badge and read/unread states", async () => {
    vi.mocked(fetchNotifications).mockResolvedValue({
      notifications: [
        note(),
        note({ id: "note_2", kind: "agent.suspended_inactive", read_at: "2026-12-30T13:00:00+00:00", title: "智能体「Ops Bot」已因 120 天无活动被挂起" }),
      ],
      unread: 1,
    });
    await render();
    expect(container.textContent).toContain("1 条未读");
    expect(container.textContent).toContain("不活跃提醒");
    expect(container.textContent).toContain("不活跃挂起");
    expect(container.querySelector('[data-testid="notification-unread"]')).toBeTruthy();
    expect(container.querySelector('[data-testid="notification-read"]')).toBeTruthy();
    // The unread row offers a mark-read button; the read row does not.
    expect(button("标记已读")).toBeTruthy();
  });

  it("badges approval kinds in Chinese (W27)", async () => {
    vi.mocked(fetchNotifications).mockResolvedValue({
      notifications: [
        note({
          id: "note_p",
          kind: "approval.pending",
          title: "待审批：agent.action（{\"action\": \"tool.write\"}）",
        }),
        note({
          id: "note_e",
          kind: "approval.expired",
          title: "审批已超时：agent.action（…）",
          read_at: "2026-12-30T13:00:00+00:00",
        }),
      ],
      unread: 1,
    });
    await render();
    expect(container.textContent).toContain("待审批");
    expect(container.textContent).toContain("审批超时");
    expect(container.textContent).not.toContain("approval.pending");
    expect(container.textContent).not.toContain("approval.expired");
  });

  it("marks a notification read and reloads", async () => {
    vi.mocked(fetchNotifications).mockResolvedValue({
      notifications: [note()],
      unread: 1,
    });
    await render();
    await act(async () => button("标记已读")!.click());
    expect(markNotificationRead).toHaveBeenCalledWith("note_1");
    expect(fetchNotifications).toHaveBeenCalledTimes(2);
  });

  it("shows the empty state", async () => {
    await render();
    expect(container.textContent).toContain("暂无治理通知");
  });

  it("surfaces API errors", async () => {
    vi.mocked(fetchNotifications).mockRejectedValue(new Error("401 unauthorized"));
    await render();
    expect(container.textContent).toContain("401 unauthorized");
  });

  it("publishes an org-wide announcement (W32)", async () => {
    await render();
    const form = container.querySelector(
      '[data-testid="announcement-form"]',
    ) as HTMLFormElement;
    expect(form).toBeTruthy();
    const titleInput = form.querySelector(
      'input[aria-label="公告标题"]',
    ) as HTMLInputElement;
    const bodyInput = form.querySelector(
      'input[aria-label="公告正文"]',
    ) as HTMLInputElement;
    const setNativeValue = (element: HTMLInputElement, value: string) => {
      const setter = Object.getOwnPropertyDescriptor(
        window.HTMLInputElement.prototype,
        "value",
      )!.set!;
      setter.call(element, value);
      element.dispatchEvent(new Event("input", { bubbles: true }));
    };
    await act(async () => setNativeValue(titleInput, "维护窗口公告"));
    await act(async () => setNativeValue(bodyInput, "今晚 22:00–23:00 停机升级"));
    await act(async () => {
      form.dispatchEvent(new Event("submit", { bubbles: true, cancelable: true }));
    });
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 5));
    });
    expect(sendAnnouncement).toHaveBeenCalledWith({
      title: "维护窗口公告",
      detail: "今晚 22:00–23:00 停机升级",
    });
    expect(container.textContent).toContain("公告已送达 3 位用户");
  });

  it("hides the broadcast form for a plain user (W32)", async () => {
    await render(PLAIN_SESSION);
    expect(
      container.querySelector('[data-testid="announcement-form"]'),
    ).toBeNull();
  });
});
