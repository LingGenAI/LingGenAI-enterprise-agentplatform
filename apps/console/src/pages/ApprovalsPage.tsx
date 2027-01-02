import { useCallback, useEffect, useState } from "react";
import {
  cancelApproval,
  decideApproval,
  defineFlow,
  executeApproval,
  listApprovals,
  type ApprovalItem,
} from "@/lib/api";
import { DataTable, ErrorNote, Field, PageHeader, StatusBadge } from "@/components/common";
import { useAuthError } from "./use-auth-error";

/** 审批中心：待办处理（批准/驳回）、我的申请（执行/取消）、审批流定义。 */
export default function ApprovalsPage() {
  const [box, setBox] = useState<"inbox" | "mine">("inbox");
  const [requests, setRequests] = useState<ApprovalItem[]>([]);
  const [flow, setFlow] = useState({ name: "", trigger: "", approver_role: "org_admin" });
  const { error, run, loading } = useAuthError();

  const reload = useCallback(
    () => run(async () => setRequests((await listApprovals(box)).requests)),
    [box, run],
  );
  useEffect(() => {
    void Promise.resolve().then(reload);
  }, [reload]);

  const act = (action: () => Promise<unknown>) => void run(async () => {
    await action();
    await reload();
  });

  return (
    <div>
      <PageHeader title="审批中心" />
      <ErrorNote message={error} />
      <div className="card">
        <div className="actions">
          <button className={box === "inbox" ? "btn" : "btn secondary"} onClick={() => setBox("inbox")}>
            待我审批
          </button>
          <button className={box === "mine" ? "btn" : "btn secondary"} onClick={() => setBox("mine")}>
            我的申请
          </button>
        </div>
      </div>

      <DataTable loading={loading} empty={error ? "数据加载失败，请重试" : undefined} headers={["申请单", "申请人", "参数（原始，不可替换）", "状态", "截止", "操作"]}>
        {requests.map((request) => {
          const overdue =
            request.status === "pending" &&
            new Date(request.expires_at) <= new Date();
          return (
            <tr key={request.id}>
              <td className="muted">{request.id}</td>
              <td>
                {request.requester_id}
                {request.requester_type === "agent" && (
                  <span
                    className="badge"
                    title={request.requester_agent_id ?? undefined}
                    data-testid="agent-origin-badge"
                  >
                    智能体发起
                  </span>
                )}
              </td>
              <td className="muted" style={{ maxWidth: 320, wordBreak: "break-all" }}>
                {JSON.stringify(request.payload)}
              </td>
              <td>
                <StatusBadge status={request.status} />
              </td>
              <td>
                {overdue ? (
                  <StatusBadge status="已超时" />
                ) : (
                  <span className="muted">{request.expires_at}</span>
                )}
              </td>
              <td>
                <div className="actions">
                  {box === "inbox" && request.status === "pending" && (
                    <>
                      <button className="btn small" onClick={() => act(() => decideApproval(request.id, true))}>
                        批准
                      </button>
                      <button className="btn danger small" onClick={() => act(() => decideApproval(request.id, false))}>
                        驳回
                      </button>
                    </>
                  )}
                  {box === "mine" && request.status === "approved" && (
                    <button className="btn small" onClick={() => act(() => executeApproval(request.id))}>
                      执行
                    </button>
                  )}
                  {box === "mine" && request.status === "pending" && (
                    <button className="btn secondary small" onClick={() => act(() => cancelApproval(request.id))}>
                      取消
                    </button>
                  )}
                </div>
              </td>
            </tr>
          );
        })}
      </DataTable>

      <div className="card" style={{ marginTop: 16 }}>
        <h2>定义审批流</h2>
        <form
          className="form-row"
          onSubmit={(event) => {
            event.preventDefault();
            void run(async () => {
              await defineFlow(flow);
              setFlow({ name: "", trigger: "", approver_role: "org_admin" });
            });
          }}
        >
          <Field label="名称">
            <input className="input" value={flow.name} onChange={(e) => setFlow({ ...flow, name: e.target.value })} required />
          </Field>
            <Field label="触发器">
            <select className="input" value={flow.trigger} onChange={(e) => setFlow({ ...flow, trigger: e.target.value })} required>
              <option value="">选择…</option>
              <option value="agent.action">agent.action（智能体动作需审批）</option>
              <option value="tool.high_risk">tool.high_risk（高危命令）</option>
              <option value="plugin.install">plugin.install（插件安装）</option>
              <option value="credential.issue">credential.issue（凭证签发）</option>
              <option value="quota.overflow">quota.overflow（配额超额）</option>
            </select>
          </Field>
          <Field label="审批角色">
            <select className="input" value={flow.approver_role} onChange={(e) => setFlow({ ...flow, approver_role: e.target.value })}>
              <option value="org_admin">org_admin</option>
              <option value="platform_admin">platform_admin</option>
            </select>
          </Field>
          <button className="btn" type="submit" style={{ alignSelf: "end" }}>
            保存
          </button>
        </form>
      </div>
    </div>
  );
}
