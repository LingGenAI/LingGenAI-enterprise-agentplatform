import { useCallback, useEffect, useState } from "react";
import { RefreshCw } from "lucide-react";
import { Button } from "@nous-research/ui/ui/components/button";
import { Spinner } from "@nous-research/ui/ui/components/spinner";
import { useI18n } from "@/i18n";
import {
  decideApproval,
  decideContextCandidate,
  fetchApprovals,
  fetchContextCandidates,
  fetchNotifications,
  hasControlPlaneSession,
  isControlPlaneConfigured,
  markNotificationRead,
  type ApprovalRequestView,
  type ContextCandidateView,
  type NotificationView,
} from "@/lib/control-plane";
import { summarizePayload } from "@/lib/approvals";



/**
 * Inbox / 待办 page (Track W W2): approvals waiting on this account (the
 * control-plane `box=inbox` view, hidden when the account lacks
 * `approvals.handle`), the user's own requests (`box=mine`), and the context
 * candidate review queue (`/context/candidates`, review section hidden without
 * `context.review`).
 */
import { DecideSection, ListSection, NotificationsSection } from "./InboxSections";

// Resolved copy: every field's fallback merged once (W39) — the render reads
// plain fields, no per-line `??` branches.
function resolvedCopy(copy: Record<string, unknown>): Record<string, string | ((n: number) => string)> {
  return {
  approved: "Approved",
  cancelled: "Cancelled",
  candidatesToReview: "Candidates to review",
  completed: "Completed",
  expired: "Expired",
  loadFailed: "Could not load approvals",
  markRead: "Mark read",
  myCandidates: "My candidates",
  myRequests: "My requests",
  needsYou: "Needs you",
  noNotifications: "No governance notices.",
  notConfigured: "Connect an enterprise control plane to see approvals here.",
  notificationsTitle: "Governance notices",
  pending: "Pending",
  refresh: "Refresh",
  rejected: "Rejected",
  subtitle: "Approvals waiting for you and requests you raised.",
  title: "Inbox",
    ...((copy ?? {}) as Record<string, string>),
  };
}


interface InboxData {
  mine: ApprovalRequestView[];
  inbox: ApprovalRequestView[];
  canApprove: boolean;
  candidateMine: ContextCandidateView[];
  candidateInbox: ContextCandidateView[];
  canReview: boolean;
  notifications: NotificationView[];
  unreadCount: number;
}

async function fetchInboxData(): Promise<InboxData> {
  const [mineResp, inboxResp, candMineResp, candInboxResp, notesResp] = await Promise.all([
    fetchApprovals("mine"),
    fetchApprovals("inbox").catch(() => null),
    fetchContextCandidates("mine"),
    fetchContextCandidates("inbox").catch(() => null),
    fetchNotifications().catch(() => null),
  ]);
  return {
    mine: mineResp.requests,
    inbox: inboxResp?.requests ?? [],
    canApprove: inboxResp !== null,
    candidateMine: candMineResp.candidates,
    candidateInbox: candInboxResp?.candidates ?? [],
    canReview: candInboxResp !== null,
    notifications: notesResp?.notifications ?? [],
    unreadCount: notesResp?.unread ?? 0,
  };
}

export default function InboxPage() {
  const { t } = useI18n();
  const copy = t.inboxPage ?? {};
  const text = resolvedCopy(copy) as Record<string, string>;
  const labels: Record<string, string> = {
    pending: text.pending,
    approved: text.approved,
    rejected: text.rejected,
    expired: text.expired,
    completed: text.completed,
    cancelled: text.cancelled,
  };
  const configured = isControlPlaneConfigured() && hasControlPlaneSession();
  const [mine, setMine] = useState<ApprovalRequestView[]>([]);
  const [inbox, setInbox] = useState<ApprovalRequestView[]>([]);
  const [canApprove, setCanApprove] = useState(false);
  const [candidateMine, setCandidateMine] = useState<ContextCandidateView[]>([]);
  const [candidateInbox, setCandidateInbox] = useState<ContextCandidateView[]>([]);
  const [canReview, setCanReview] = useState(false);
  const [notifications, setNotifications] = useState<NotificationView[]>([]);
  const [unreadCount, setUnreadCount] = useState(0);
  const [loading, setLoading] = useState(configured);
  const [error, setError] = useState("");
  const [busyId, setBusyId] = useState<string | null>(null);

  const load = useCallback(async () => {
    if (!configured) return;
    try {
      const data = await fetchInboxData();
      setMine(data.mine);
      setInbox(data.inbox);
      setCanApprove(data.canApprove);
      setCandidateMine(data.candidateMine);
      setCandidateInbox(data.candidateInbox);
      setCanReview(data.canReview);
      setNotifications(data.notifications);
      setUnreadCount(data.unreadCount);
      setError("");
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : (text.loadFailed));
    } finally {
      setLoading(false);
    }
  }, [configured, copy.loadFailed]);

  useEffect(() => {
    // Defer one macrotask so the first paint shows the loading state instead of
    // cascading a synchronous setState out of the effect body.
    const timer = setTimeout(() => {
      void load();
    }, 0);
    return () => clearTimeout(timer);
  }, [load]);

  const refresh = useCallback(() => {
    setLoading(true);
    void load();
  }, [load]);

  // One busy-guard runner for every row action (W39): decide / decideCandidate
  // / markRead share the busyId + error + reload skeleton.
  const runBusy = useCallback(
    async (id: string, action: () => Promise<unknown>) => {
      setBusyId(id);
      try {
        await action();
        await load();
      } catch (exc) {
        setError(exc instanceof Error ? exc.message : (text.loadFailed));
      } finally {
        setBusyId(null);
      }
    },
    [copy.loadFailed, load],
  );

  const decide = useCallback(
    (requestId: string, approved: boolean) =>
      void runBusy(requestId, () => decideApproval(requestId, approved)),
    [runBusy],
  );
  const decideCandidate = useCallback(
    (candidateId: string, approved: boolean) =>
      void runBusy(candidateId, () => decideContextCandidate(candidateId, approved)),
    [runBusy],
  );
  const markRead = useCallback(
    (notificationId: string) => void runBusy(notificationId, () => markNotificationRead(notificationId)),
    [runBusy],
  );

  const waitingOnMe = inbox.filter((request) => request.status === "pending");
  const pendingCandidates = candidateInbox.filter((candidate) => candidate.status === "pending");

  if (!configured) {
    return (
      <div className="mx-auto w-full max-w-3xl" data-testid="inbox-page">
        <h1 className="text-xl font-semibold text-text-primary">{text.title}</h1>
        <p className="mt-2 text-sm text-text-secondary" data-testid="inbox-not-configured">
          {text.notConfigured}
        </p>
      </div>
    );
  }

  return (
    <div className="mx-auto flex w-full max-w-3xl flex-col gap-5" data-testid="inbox-page">
      <header className="flex items-start justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold text-text-primary">{text.title}</h1>
          <p className="mt-1 text-sm text-text-secondary">
            {text.subtitle}
          </p>
        </div>
        <Button ghost size="sm" onClick={refresh} disabled={loading}>
          <RefreshCw className="mr-1.5 h-3.5 w-3.5" aria-hidden />
          {text.refresh}
        </Button>
      </header>

      {error ? (
        <p role="alert" className="text-sm text-red-400">
          {error}
        </p>
      ) : null}

      {loading ? (
        <div className="flex items-center gap-2 text-sm text-text-secondary">
          <Spinner />
        </div>
      ) : (
        <>
          {canApprove ? (
            <DecideSection
              title={text.needsYou}
              testId="inbox-needs-you"
              items={waitingOnMe}
              busyId={busyId}
              copy={copy}
              onDecide={(id, approved) => void decide(id, approved)}
              renderRow={(request: ApprovalRequestView) => (
                <div className="min-w-0">
                  <div className="truncate font-mono-ui text-xs text-text-tertiary">
                    {request.id}
                  </div>
                  <div className="mt-1 truncate text-sm text-text-primary">
                    {summarizePayload(request.payload)}
                  </div>
                  <div className="mt-1 text-xs text-text-tertiary">
                    {request.requester_id} · {request.expires_at}
                  </div>
                </div>
              )}
            />
          ) : null}

          {canReview ? (
            <DecideSection
              title={text.candidatesToReview}
              testId="inbox-candidates-review"
              items={pendingCandidates}
              busyId={busyId}
              copy={copy}
              onDecide={(id, approved) => void decideCandidate(id, approved)}
              renderRow={(candidate: ContextCandidateView) => (
                <div className="min-w-0">
                  <div className="truncate text-sm text-text-primary">{candidate.title}</div>
                  <div className="mt-1 line-clamp-2 text-xs text-text-secondary">
                    {candidate.content}
                  </div>
                  <div className="mt-1 text-xs text-text-tertiary">
                    {candidate.kind} · {candidate.scope} · {candidate.author_id}
                  </div>
                </div>
              )}
            />
          ) : null}

          <ListSection
            title={text.myRequests}
            testId="inbox-mine"
            items={mine}
            labels={labels}
            copy={copy}
            renderRow={(request: ApprovalRequestView) => (
              <div className="min-w-0">
                <div className="truncate font-mono-ui text-xs text-text-tertiary">
                  {request.id}
                </div>
                <div className="mt-1 truncate text-sm text-text-primary">
                  {summarizePayload(request.payload)}
                </div>
              </div>
            )}
          />

          <ListSection
            title={text.myCandidates}
            testId="inbox-my-candidates"
            items={candidateMine}
            labels={labels}
            copy={copy}
            renderRow={(candidate: ContextCandidateView) => (
              <div className="min-w-0">
                <div className="truncate text-sm text-text-primary">{candidate.title}</div>
                <div className="mt-1 text-xs text-text-tertiary">
                  {candidate.kind} · {candidate.scope}
                </div>
              </div>
            )}
          />

          <NotificationsSection
            title={text.notificationsTitle}
            emptyLabel={text.noNotifications}
            markReadLabel={text.markRead}
            notifications={notifications}
            unreadCount={unreadCount}
            busyId={busyId}
            onMarkRead={(id) => void markRead(id)}
          />
        </>
      )}
    </div>
  );
}
