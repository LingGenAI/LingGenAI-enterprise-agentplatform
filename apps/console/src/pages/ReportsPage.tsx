import { useCallback, useEffect, useState } from "react";
import { baseUrl, getToken, usageReport, type UsageReport } from "@/lib/api";
import { DataTable, ErrorNote, Field, PageHeader } from "@/components/common";
import { useAuthError } from "./use-auth-error";

function today() {
  return new Date().toISOString().slice(0, 10);
}
function monthStart() {
  return `${today().slice(0, 8)}01`;
}

/** 用量与账单报表：四维聚合 + CSV 导出（不接支付网关）。 */
export default function ReportsPage() {
  const [scope, setScope] = useState("user");
  const [start, setStart] = useState(monthStart());
  const [end, setEnd] = useState(today());
  const [report, setReport] = useState<UsageReport | null>(null);
  const { error, run } = useAuthError();

  const query = useCallback(
    () => run(async () => setReport(await usageReport(scope, start, end))),
    [scope, start, end, run],
  );
  useEffect(() => {
    void Promise.resolve().then(query);
  }, [query]);

  const exportCsv = () => {
    const url = `${baseUrl()}/usage/report?scope=${scope}&start=${start}&end=${end}&format=csv`;
    void fetch(url, { headers: { Authorization: `Bearer ${getToken()}` } })
      .then(async (response) => {
        if (!response.ok) throw new Error("导出失败");
        const blob = await response.blob();
        const link = document.createElement("a");
        link.href = URL.createObjectURL(blob);
        link.download = `usage-${scope}.csv`;
        link.click();
        URL.revokeObjectURL(link.href);
      })
      .catch(() => undefined);
  };

  return (
    <div>
      <PageHeader title="用量与账单报表" actions={<button className="btn secondary" onClick={exportCsv}>导出 CSV</button>} />
      <ErrorNote message={error} />
      <div className="card">
        <div className="form-row">
          <Field label="统计维度">
            <select className="input" value={scope} onChange={(e) => setScope(e.target.value)}>
              <option value="org">组织</option>
              <option value="team">部门</option>
              <option value="user">用户</option>
              <option value="model">模型</option>
              <option value="agent">智能体</option>
              <option value="cost_center">成本中心</option>
            </select>
          </Field>
          <Field label="开始日期">
            <input className="input" type="date" value={start} onChange={(e) => setStart(e.target.value)} />
          </Field>
          <Field label="结束日期">
            <input className="input" type="date" value={end} onChange={(e) => setEnd(e.target.value)} />
          </Field>
          <button className="btn" onClick={() => void query()} style={{ alignSelf: "end" }}>
            查询
          </button>
        </div>
      </div>

      {report && (
        <>
          <DataTable headers={["对象", "输入 Token", "输出 Token", "请求数", "工具调用", `费用（${report.currency}）`]}>
            {report.rows.map((row) => (
              <tr key={row.key}>
                <td>{row.label}</td>
                <td>{row.input_tokens.toLocaleString("zh-CN")}</td>
                <td>{row.output_tokens.toLocaleString("zh-CN")}</td>
                <td>{row.requests}</td>
                <td>{row.tool_calls}</td>
                <td>{row.cost == null ? "未配置费率" : row.cost}</td>
              </tr>
            ))}
          </DataTable>
          <p className="muted">
            估算用量（不计入精确账单）：{report.estimated_tokens} Token / {report.estimated_requests} 次请求
            {report.unrated_models.length > 0 && `；未配置费率模型：${report.unrated_models.join("、")}`}
          </p>
        </>
      )}
    </div>
  );
}
