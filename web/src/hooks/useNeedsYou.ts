import { useCallback, useEffect, useState } from "react";
import {
  fetchApprovals,
  fetchContextCandidates,
  hasControlPlaneSession,
  isControlPlaneConfigured,
  type ApprovalRequestView,
  type ContextCandidateView,
} from "@/lib/control-plane";

export interface NeedsYouState {
  /** True when a control plane is configured and a token is stored. */
  configured: boolean;
  /** Pending approvals waiting on me + my approved requests + pending context candidates. */
  count: number;
  refresh: () => void;
}

/** W2 acceptance: an approval lands in the sidebar within 5 seconds. */
export const NEEDS_YOU_POLL_MS = 5_000;

async function loadNeedsYou(): Promise<number> {
  const [mine, inbox, candidateInbox] = await Promise.all([
    // Every fetch fails open: a 403 (missing permission) or a gone control
    // plane must only hide items, never surface an error in the sidebar.
    fetchApprovals("mine").catch(() => ({ requests: [] as ApprovalRequestView[] })),
    fetchApprovals("inbox").catch(() => ({ requests: [] as ApprovalRequestView[] })),
    fetchContextCandidates("inbox").catch(() => ({ candidates: [] as ContextCandidateView[] })),
  ]);
  const waitingOnMe = inbox.requests.filter((request) => request.status === "pending");
  const readyForMe = mine.requests.filter((request) => request.status === "approved");
  const candidatesWaiting = candidateInbox.candidates.filter(
    (candidate) => candidate.status === "pending",
  );
  return waitingOnMe.length + readyForMe.length + candidatesWaiting.length;
}

/** Polls the control plane for items that need the signed-in user's attention. */
export function useNeedsYou(pollMs = NEEDS_YOU_POLL_MS): NeedsYouState {
  const configured = isControlPlaneConfigured() && hasControlPlaneSession();
  const [count, setCount] = useState(0);
  const [tick, setTick] = useState(0);
  const refresh = useCallback(() => setTick((value) => value + 1), []);

  useEffect(() => {
    if (!configured) return;
    let cancelled = false;
    const load = () => {
      void loadNeedsYou()
        .then((next) => {
          if (!cancelled) setCount(next);
        })
        .catch(() => {
          /* fail-open: the sidebar badge simply keeps its last value */
        });
    };
    load();
    const id = setInterval(load, pollMs);
    return () => {
      cancelled = true;
      clearInterval(id);
    };
  }, [configured, pollMs, tick]);

  return { configured, count, refresh };
}
