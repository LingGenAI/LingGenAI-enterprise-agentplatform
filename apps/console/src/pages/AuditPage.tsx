import { useCallback, useEffect, useState } from "react";
import { auditIntegrity, exportAuditEvents, searchAudit, type AuditEvent } from "@/lib/api";
import { DataTable, ErrorNote, Field, PageHeader } from "@/components/common";
import { useAuthError } from "./use-auth-error";

/** 审计日志：检索、哈希链完整性校验、NDJSON 导出（V1.2 C5）。 */
export default function AuditPage() {
  const [events, setEvents] = useState<AuditEvent[]>([]);
  const [action, setAction] = useState("");
  const [integrity, setIntegrity] = useState<string>("");
  const { error, run, loading } = useAuthError();

  const reload = useCallback(
    () =>
      run(async () => {
        const params: Record<string, string> = {};
        if (action.trim()) params.action = action.trim();
        setEvents((await searchAudit(params)).events);
      }),
    [action, run],
  );
  useEffect(() => {
    void Promise.resolve().then(reload);
  }, [reload]);

  const exportNdjson = () =>
    run(async () => {
      const params: Record<string, string> = {};
      if (action.trim()) params.action = action.trim();
      const count = await exportAuditEvents(params);
      setIntegrity(`已导出 ${count} 条审计事件（audit-events.ndjson，含哈希链字段）`);
    });

  return (
    <div>
      <PageHeader title="审计日志" />
      <ErrorNote message={error} />
      <div className="card">
        <div className="form-row">
          <Field label="事件类型（如 auth.login / approval.approved）">
            <input className="input" value={action} onChange={(e) => setAction(e.target.value)} />
          </Field>
          <button className="btn" onClick={() => void reload()} style={{ alignSelf: "end" }}>
            检索
          </button>
          <button
            className="btn secondary"
            style={{ alignSelf: "end" }}
            onClick={() =>
              void run(async () => {
                const result = await auditIntegrity();
                setIntegrity(
                  result.ok
                    ? `哈希链完整（${result.checked} 条事件校验通过）`
                    : `校验失败：首个损坏事件 ${result.broken_event_id}`,
                );
              })
            }
          >
            校验哈希链
          </button>
          <button className="btn secondary" style={{ alignSelf: "end" }} onClick={() => void exportNdjson()}>
            导出 NDJSON
          </button>
        </div>
        {integrity && <p className="muted">{integrity}</p>}
      </div>

      <DataTable loading={loading} empty={error ? "数据加载失败，请重试" : undefined} headers={["时间", "操作人", "事件", "目标", "详情"]}>
        {events.map((event) => (
          <tr key={event.id}>
            <td><time dateTime={event.ts}>{new Date(event.ts).toLocaleString("zh-CN", { hour12: false })}</time></td>
            <td>{event.actor_id ?? "—"}</td>
            <td>{event.action}</td>
            <td className="muted">{event.target ?? "—"}</td>
            <td><details><summary>查看详情</summary><pre>{JSON.stringify(event.detail, null, 2)}</pre></details></td>
          </tr>
        ))}
      </DataTable>
    </div>
  );
}
