import { Button } from "@nous-research/ui/ui/components/button";
import { cn } from "@/lib/utils";

/** InboxPage 的五个治理分区（W39 拆分）：每区自持空态/列表/操作按钮。 */

export interface ApprovalRow {
  id: string;
  status: string;
  payload: unknown;
  requester_id: string;
  expires_at: string;
}

export interface CandidateRow {
  id: string;
  status: string;
  title: string;
  content: string;
  kind: string;
  scope: string;
  author_id: string;
}

export interface NoticeRow {
  id: string;
  kind: string;
  title: string;
  created_at: string;
  read_at: string | null;
}

function StatusBadge({ status, label }: { status: string; label: string }) {
  const tone =
    status === "pending"
      ? "bg-amber-500/15 text-amber-500"
      : status === "approved" || status === "completed"
        ? "bg-emerald-500/15 text-emerald-500"
        : status === "rejected" || status === "expired" || status === "cancelled"
          ? "bg-red-500/15 text-red-400"
          : "bg-current/10 text-text-secondary";
  return <span className={`rounded px-1.5 py-0.5 text-[11px] ${tone}`}>{label}</span>;
}

export function summarizePayload(payload: unknown): string {
  const text = typeof payload === "string" ? payload : JSON.stringify(payload ?? {});
  return text.length > 80 ? `${text.slice(0, 77)}…` : text;
}

interface Copy {
  approve?: string;
  reject?: string;
  empty?: string;
  [key: string]: unknown;
}

function DecideButtons({
  id,
  busyId,
  copy,
  onDecide,
}: {
  id: string;
  busyId: string | null;
  copy: Copy;
  onDecide: (id: string, approved: boolean) => void;
}) {
  return (
    <div className="flex shrink-0 items-center gap-2">
      <Button size="sm" disabled={busyId === id} onClick={() => onDecide(id, true)}>
        {copy.approve ?? "Approve"}
      </Button>
      <Button size="sm" ghost disabled={busyId === id} onClick={() => onDecide(id, false)}>
        {copy.reject ?? "Reject"}
      </Button>
    </div>
  );
}

export function DecideSection({
  title,
  testId,
  items,
  busyId,
  copy,
  renderRow,
  onDecide,
}: {
  title: string;
  testId: string;
  items: { id: string }[];
  busyId: string | null;
  copy: Copy;
  renderRow: (item: never) => React.ReactNode;
  onDecide: (id: string, approved: boolean) => void;
}) {
  return (
    <section
      aria-label={title}
      data-testid={testId}
      className="rounded-lg border border-current/15 p-4"
    >
      <h2 className="text-sm font-semibold text-text-primary">
        {title} ({items.length})
      </h2>
      {items.length === 0 ? (
        <p className="mt-2 text-sm text-text-tertiary">{copy.empty ?? "Nothing waiting for you."}</p>
      ) : (
        <ul className="mt-3 flex flex-col gap-2">
          {items.map((item) => (
            <li
              key={item.id}
              className="flex flex-col gap-2 rounded border border-current/10 p-3 sm:flex-row sm:items-center sm:justify-between"
            >
              {renderRow(item as never)}
              <DecideButtons id={item.id} busyId={busyId} copy={copy} onDecide={onDecide} />
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

export function ListSection({
  title,
  testId,
  items,
  labels,
  copy,
  renderRow,
}: {
  title: string;
  testId: string;
  items: { id: string; status: string }[];
  labels: Record<string, string>;
  copy: Copy;
  renderRow: (item: never) => React.ReactNode;
}) {
  return (
    <section
      aria-label={title}
      data-testid={testId}
      className="rounded-lg border border-current/15 p-4"
    >
      <h2 className="text-sm font-semibold text-text-primary">
        {title} ({items.length})
      </h2>
      {items.length === 0 ? (
        <p className="mt-2 text-sm text-text-tertiary">{copy.empty ?? "Nothing waiting for you."}</p>
      ) : (
        <ul className="mt-3 flex flex-col gap-2">
          {items.map((item) => (
            <li
              key={item.id}
              className="flex items-center justify-between gap-3 rounded border border-current/10 p-3"
            >
              {renderRow(item as never)}
              <StatusBadge status={item.status} label={labels[item.status] ?? item.status} />
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

export const NOTIFICATION_KIND_LABELS: Record<string, string> = {
  "approval.pending": "待审批",
  "approval.expired": "审批超时",
  announcement: "公告",
  "candidate.pending": "待评审",
  "agent.inactivity_warning": "不活跃提醒",
  "agent.inactivity_suspended": "不活跃挂起",
};

export function notificationKindLabel(kind: string): string {
  return NOTIFICATION_KIND_LABELS[kind] ?? kind;
}

export function NotificationsSection({
  title,
  emptyLabel,
  markReadLabel,
  notifications,
  unreadCount,
  busyId,
  onMarkRead,
}: {
  title: string;
  emptyLabel: string;
  markReadLabel: string;
  notifications: NoticeRow[];
  unreadCount: number;
  busyId: string | null;
  onMarkRead: (id: string) => void;
}) {
  return (
    <section
      aria-label={title}
      data-testid="inbox-notifications"
      className="rounded-lg border border-current/15 p-4"
    >
      <h2 className="text-sm font-semibold text-text-primary">
        {title}
        {unreadCount > 0 ? ` (${unreadCount})` : ""}
      </h2>
      {notifications.length === 0 ? (
        <p className="mt-2 text-sm text-text-tertiary">{emptyLabel}</p>
      ) : (
        <ul className="mt-3 flex flex-col gap-2">
          {notifications.map((note) => (
            <li
              key={note.id}
              data-testid={`notification-${note.read_at ? "read" : "unread"}`}
              className={cn(
                "flex items-center justify-between gap-3 rounded border p-3",
                note.read_at ? "border-current/10" : "border-amber-500/40 bg-amber-500/5",
              )}
            >
              <div className="min-w-0">
                <div
                  className={cn(
                    "truncate text-sm",
                    note.read_at ? "text-text-secondary" : "text-text-primary",
                  )}
                >
                  {note.title}
                </div>
                <div className="mt-1 text-xs text-text-tertiary">
                  {notificationKindLabel(note.kind)} ·{" "}
                  {note.created_at.replace("T", " ").slice(0, 19)}
                </div>
              </div>
              {!note.read_at ? (
                <Button
                  size="sm"
                  ghost
                  disabled={busyId === note.id}
                  onClick={() => onMarkRead(note.id)}
                >
                  {markReadLabel}
                </Button>
              ) : null}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
