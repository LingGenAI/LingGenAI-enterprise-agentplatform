import { useCallback, useEffect, useState } from "react";
import {
  fetchNotifications,
  markNotificationRead,
  sendAnnouncement,
  type NotificationItem,
  type SessionInfo,
} from "@/lib/api";
import { hasPermission } from "@/lib/permissions";
import { DataTable, ErrorNote, Field, PageHeader, StatusBadge } from "@/components/common";
import { useAuthError } from "./use-auth-error";

const KIND_LABELS: Record<string, string> = {
  "agent.inactivity_warning": "不活跃提醒",
  "agent.suspended_inactive": "不活跃挂起",
  "approval.expired": "审批超时",
  "approval.pending": "待审批",
  announcement: "公告",
  "candidate.pending": "待评审",
};

/** 治理通知收件箱（W19）：本人的通知 + 管理员全员公告发布（W32）。 */
export default function NotificationsPage({ session }: { session: SessionInfo }) {
  const [notifications, setNotifications] = useState<NotificationItem[]>([]);
  const [unread, setUnread] = useState(0);
  const [title, setTitle] = useState("");
  const [body, setBody] = useState("");
  const [sentNote, setSentNote] = useState("");
  const { error, run } = useAuthError();
  const canBroadcast = hasPermission(session.roles, "users.manage");

  const reload = useCallback(
    () =>
      run(async () => {
        const resp = await fetchNotifications();
        setNotifications(resp.notifications ?? []);
        setUnread(resp.unread ?? 0);
      }),
    [run],
  );
  useEffect(() => {
    void Promise.resolve().then(reload);
  }, [reload]);

  const markRead = (id: string) =>
    void run(async () => {
      await markNotificationRead(id);
      await reload();
    });

  const publish = () =>
    void run(async () => {
      const resp = await sendAnnouncement({ title: title.trim(), detail: body.trim() || undefined });
      setSentNote(`公告已送达 ${resp.recipients} 位用户`);
      setTitle("");
      setBody("");
      await reload();
    });

  return (
    <div>
      <PageHeader title="治理通知" />
      <ErrorNote message={error} />
      <p className="muted">
        发给你本人（智能体 owner 与 agents.manage 持有者）的治理提醒{unread > 0 ? `——${unread} 条未读` : "。"}
      </p>

      {canBroadcast && (
        <div className="card" style={{ marginBottom: 16 }}>
          <h2>发布全员公告（W32）</h2>
          <form
            className="form-row"
            data-testid="announcement-form"
            onSubmit={(event) => {
              event.preventDefault();
              publish();
            }}
          >
            <Field label="标题（必填，≤200 字）">
              <input
                className="input"
                maxLength={200}
                required
                aria-label="公告标题"
                value={title}
                onChange={(event) => setTitle(event.target.value)}
              />
            </Field>
            <Field label="正文（可选）">
              <input
                className="input"
                style={{ minWidth: 260 }}
                aria-label="公告正文"
                value={body}
                onChange={(event) => setBody(event.target.value)}
              />
            </Field>
            <button className="btn" type="submit" style={{ alignSelf: "end" }}>
              发布
            </button>
          </form>
          {sentNote && (
            <p role="status" className="muted" data-testid="announcement-sent">
              {sentNote}
            </p>
          )}
        </div>
      )}

      <DataTable headers={["类型", "内容", "时间", "状态", "操作"]}>
        {notifications.map((note) => (
          <tr
            key={note.id}
            data-testid={note.read_at ? "notification-read" : "notification-unread"}
            style={note.read_at ? undefined : { background: "rgba(217,119,6,0.06)" }}
          >
            <td>
              <StatusBadge status={KIND_LABELS[note.kind] ?? note.kind} />
            </td>
            <td>{note.title}</td>
            <td className="muted">
              {note.created_at.replace("T", " ").slice(0, 19)}
            </td>
            <td>
              <StatusBadge status={note.read_at ? "已读" : "未读"} />
            </td>
            <td>
              {note.read_at ? null : (
                <button className="btn secondary small" onClick={() => markRead(note.id)}>
                  标记已读
                </button>
              )}
            </td>
          </tr>
        ))}
        {notifications.length === 0 && (
          <tr>
            <td colSpan={5} className="muted">
              暂无治理通知
            </td>
          </tr>
        )}
      </DataTable>
    </div>
  );
}
