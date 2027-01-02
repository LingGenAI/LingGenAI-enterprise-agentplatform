import { useEffect, useState } from "react";
import { baseUrl, getPublicOpenApi, type OpenApiDocument } from "@/lib/api";
import { DataTable, ErrorNote, PageHeader } from "@/components/common";
import { useAuthError } from "./use-auth-error";

interface EndpointRow {
  method: string;
  path: string;
  summary: string;
  tags: string;
  deviceOnly: boolean;
}

/** 对外 API：渲染控制面公开的 OpenAPI 3.1 契约（网关面 + 平台 MCP 端点）。 */
export default function DeveloperPage() {
  const [doc, setDoc] = useState<OpenApiDocument | null>(null);
  const { error, run, loading } = useAuthError();

  useEffect(() => {
    void Promise.resolve().then(() =>
      run(async () => {
        setDoc(await getPublicOpenApi());
      }),
    );
  }, [run]);

  const base = baseUrl();
  const endpoints: EndpointRow[] = doc
    ? Object.entries(doc.paths).flatMap(([path, operations]) =>
        Object.entries(operations).map(([method, operation]) => ({
          method: method.toUpperCase(),
          path,
          summary: operation.summary ?? "",
          tags: (operation.tags ?? []).join("、"),
          deviceOnly: (operation.security ?? []).some((scheme) => "deviceToken" in scheme),
        })),
      )
    : [];

  return (
    <div>
      <PageHeader title="对外 API" />
      <ErrorNote message={error} />
      <p className="muted">
        面向系统集成的稳定 API 契约（OpenAPI 3.1）：模型网关、上下文服务、预设与技能、设备心跳与平台 MCP 端点。
        认证用控制台会话、个人访问令牌（<code>eap_pat_…</code>）或服务账号令牌（<code>eap_svc_…</code>），
        调用方需具备 <code>agent.use</code> 权限；设备面接口使用设备令牌。管理面接口不在本清单内。
      </p>
      <p className="muted">
        契约文件：<a href={`${base}/public-api/openapi.json`} download="openapi.json">openapi.json</a>
        {doc && (
          <>
            {" "}· {doc.info.title} · 版本 {doc.info.version} · 共 {endpoints.length} 个端点
          </>
        )}
      </p>

      <DataTable loading={loading} headers={["方法", "路径", "说明", "标签"]}>
        {endpoints.map((endpoint) => (
          <tr key={`${endpoint.method} ${endpoint.path}`}>
            <td>
              <code>{endpoint.method}</code>
            </td>
            <td className="muted">
              <code>{endpoint.path}</code>
              {endpoint.deviceOnly ? "（设备令牌）" : ""}
            </td>
            <td>{endpoint.summary}</td>
            <td className="muted">{endpoint.tags}</td>
          </tr>
        ))}
      </DataTable>

      <div className="card">
        <h2>调用示例</h2>
        <p className="muted">服务端基地址已包含 <code>/api</code> 前缀。</p>
        <pre style={{ whiteSpace: "pre-wrap", wordBreak: "break-all" }}>
          {`# 模型目录\ncurl -sS ${base}/v1/models -H "Authorization: Bearer <令牌>"\n\n# 平台 MCP 端点（无状态 JSON-RPC）\ncurl -sS -X POST ${base}/mcp -H "Authorization: Bearer <令牌>" -H "Content-Type: application/json" \\\n  -d '{"jsonrpc":"2.0","id":1,"method":"tools/list"}'\n\n# 上下文检索（控制面代理）\ncurl -sS -X POST ${base}/context/sources/<source_id>/retrieve -H "Authorization: Bearer <令牌>" \\\n  -H "Content-Type: application/json" -d '{"query":"首件检验流程","top_k":5}'`}
        </pre>
      </div>
    </div>
  );
}
