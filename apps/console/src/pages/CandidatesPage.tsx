import { useCallback, useEffect, useState } from "react";
import {
  decideCandidate,
  listCandidates,
  type ContextCandidateItem,
} from "@/lib/api";
import { DataTable, ErrorNote, PageHeader, StatusBadge } from "@/components/common";
import { useAuthError } from "./use-auth-error";

const STATUS_LABELS: Record<string, string> = {
  pending: "待评审",
  approved: "已通过",
  rejected: "已驳回",
};

/** 上下文候选评审队列（W2/W3）：控制面 `/context/candidates?box=inbox`。 */
export default function CandidatesPage() {
  const [pendingOnly, setPendingOnly] = useState(true);
  const [candidates, setCandidates] = useState<ContextCandidateItem[]>([]);
  const { error, run } = useAuthError();

  const fetchList = useCallback(
    () =>
      listCandidates("inbox", pendingOnly ? "pending" : undefined).then(
        (response) => response.candidates,
      ),
    [pendingOnly],
  );

  const reload = useCallback(() => run(async () => setCandidates(await fetchList())), [fetchList, run]);
  useEffect(() => {
    void Promise.resolve().then(reload);
  }, [reload]);

  const decide = (id: string, approved: boolean) =>
    run(async () => {
      await decideCandidate(id, approved);
      setCandidates(await fetchList());
    });

  return (
    <div>
      <PageHeader title="上下文候选" />
      <ErrorNote message={error} />

      <div className="card">
        <div className="actions">
          <button
            className={pendingOnly ? "btn" : "btn secondary"}
            onClick={() => setPendingOnly(true)}
          >
            待评审
          </button>
          <button
            className={pendingOnly ? "btn secondary" : "btn"}
            onClick={() => setPendingOnly(false)}
          >
            全部
          </button>
        </div>
      </div>

      <DataTable headers={["标题", "内容", "类型", "范围", "作者", "状态", "操作"]}>
        {candidates.map((candidate) => (
          <tr key={candidate.id}>
            <td>{candidate.title}</td>
            <td className="muted" style={{ maxWidth: 320, wordBreak: "break-all" }}>
              {candidate.content}
            </td>
            <td>{candidate.kind}</td>
            <td>{candidate.scope}</td>
            <td>{candidate.author_id}</td>
            <td>
              <StatusBadge status={STATUS_LABELS[candidate.status] ?? candidate.status} />
            </td>
            <td>
              {candidate.status === "pending" && (
                <div className="actions">
                  <button className="btn small" onClick={() => void decide(candidate.id, true)}>
                    通过
                  </button>
                  <button
                    className="btn danger small"
                    onClick={() => void decide(candidate.id, false)}
                  >
                    驳回
                  </button>
                </div>
              )}
            </td>
          </tr>
        ))}
        {candidates.length === 0 && (
          <tr>
            <td colSpan={7} className="muted">
              暂无候选
            </td>
          </tr>
        )}
      </DataTable>
    </div>
  );
}
