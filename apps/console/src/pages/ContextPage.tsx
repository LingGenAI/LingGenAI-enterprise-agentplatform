import { useCallback, useEffect, useState } from "react";
import {
  addKbDocument,
  createContextSource,
  createMcpServer,
  deleteKbDocument,
  listContextSources,
  importKbDocument,
  importKbDocumentBatch,
  listKbDocuments,
  listMcpServers,
  previewKbDocument,
  reindexContextSource,
  reindexKbDocument,
  setContextSourceStatus,
  setMcpServerStatus,
  type ContextSourceItem,
  type KbDocumentItem,
  type KbDocumentPreview,
  type McpServerItem,
} from "@/lib/api";
import { DataTable, ErrorNote, Field, PageHeader, StatusBadge } from "@/components/common";
import GrantPanel from "@/components/GrantPanel";
import { useAuthError } from "./use-auth-error";

const EMPTY_SOURCE = {
  name: "",
  kind: "http",
  endpoint_url: "",
  secret: "",
  options: "",
  visible_roles: "",
};

const EMPTY_MCP = {
  name: "",
  transport: "stdio",
  endpoint: "",
  description: "",
  visible_roles: "",
  secret: "",
  proxy_mode: "off",
  read_only_tools: "",
};

function splitRoles(raw: string): string[] {
  return raw
    .split(",")
    .map((role) => role.trim())
    .filter(Boolean);
}

function parseOptions(raw: string): Record<string, unknown> | undefined {
  const trimmed = raw.trim();
  if (!trimmed) return undefined;
  const parsed: unknown = JSON.parse(trimmed);
  if (parsed === null || typeof parsed !== "object" || Array.isArray(parsed)) {
    throw new Error("附加参数必须是 JSON 对象");
  }
  return parsed as Record<string, unknown>;
}

/** 上下文服务：企业知识源（RAGFlow / Dify / HTTP 检索 / 内置知识库）与 MCP 工具目录，按角色控制可见性。 */
function readFileAsBase64(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => {
      const value = String(reader.result ?? "");
      resolve(value.includes(",") ? value.slice(value.indexOf(",") + 1) : value);
    };
    reader.onerror = () => reject(new Error("文件读取失败"));
    reader.readAsDataURL(file);
  });
}

export default function ContextPage() {
  const [sources, setSources] = useState<ContextSourceItem[]>([]);
  const [servers, setServers] = useState<McpServerItem[]>([]);
  const [sourceForm, setSourceForm] = useState(EMPTY_SOURCE);
  const [mcpForm, setMcpForm] = useState(EMPTY_MCP);
  const [docSource, setDocSource] = useState<ContextSourceItem | null>(null);
  const [documents, setDocuments] = useState<KbDocumentItem[]>([]);
  const [docForm, setDocForm] = useState({ title: "", text: "" });
  const [preview, setPreview] = useState<KbDocumentPreview | null>(null);
  const [grantTarget, setGrantTarget] = useState<{ type: string; id: string } | null>(null);
  const [notice, setNotice] = useState("");
  const { error, run, loading } = useAuthError();

  const reload = useCallback(
    () =>
      run(async () => {
        const [src, mcp] = await Promise.all([listContextSources(), listMcpServers()]);
        setSources(src.sources);
        setServers(mcp.servers);
      }),
    [run],
  );
  useEffect(() => {
    void Promise.resolve().then(reload);
  }, [reload]);

  const loadPreview = (sourceId: string, documentId: string, offset: number) =>
    run(async () => {
      const result = await previewKbDocument(sourceId, documentId, offset);
      setPreview(result);
    });

  return (
    <div>
      <PageHeader title="上下文服务" />
      <ErrorNote message={error} />
      <p className="muted">
        知识源把外部检索服务（RAGFlow / Dify / 自建 HTTP 检索）或平台内置知识库（正文分块入库 + 本地哈希向量检索，
        无需外部依赖）登记到组织目录，个人 agent 通过{" "}
        <code>GET /api/context/sources</code> 发现可见知识源，并用{" "}
        <code>POST /api/context/sources/{"{id}"}/retrieve</code>{" "}
        经控制面代理检索——上游密钥由服务端注入，调用计入审计。MCP 工具目录列出允许 agent
        连接的 MCP 服务器。
      </p>
      {notice && <p className="muted">{notice}</p>}

      <div className="card">
        <h2>登记知识源</h2>
        <form
          className="form-row"
          onSubmit={(event) => {
            event.preventDefault();
            void run(async () => {
              const roles = splitRoles(sourceForm.visible_roles);
              const builtin = sourceForm.kind === "builtin";
              await createContextSource({
                name: sourceForm.name,
                kind: sourceForm.kind,
                endpoint_url: builtin ? undefined : sourceForm.endpoint_url,
                secret: builtin ? undefined : sourceForm.secret || undefined,
                options: builtin ? undefined : parseOptions(sourceForm.options),
                visible_roles: roles.length ? roles : undefined,
              });
              setSourceForm(EMPTY_SOURCE);
              setNotice("知识源已登记并对本组织启用。");
              await reload();
            });
          }}
        >
          <Field label="名称">
            <input
              className="input"
              value={sourceForm.name}
              placeholder="如 产品文档库"
              onChange={(e) => setSourceForm({ ...sourceForm, name: e.target.value })}
              required
            />
          </Field>
          <Field label="类型">
            <select
              className="input"
              value={sourceForm.kind}
              onChange={(e) => setSourceForm({ ...sourceForm, kind: e.target.value })}
            >
              <option value="http">http（通用 JSON 检索）</option>
              <option value="ragflow">ragflow</option>
              <option value="dify">dify</option>
              <option value="builtin">builtin（内置知识库，本地向量检索）</option>
            </select>
          </Field>
          {sourceForm.kind !== "builtin" && (
            <>
          <Field label="上游检索地址">
            <input
              className="input"
              value={sourceForm.endpoint_url}
              placeholder="https://ragflow.example.com/api/v1/retrieval"
              onChange={(e) => setSourceForm({ ...sourceForm, endpoint_url: e.target.value })}
              required
            />
          </Field>
          <Field label="上游密钥（可选）">
            <input
              className="input"
              type="password"
              autoComplete="off"
              value={sourceForm.secret}
              onChange={(e) => setSourceForm({ ...sourceForm, secret: e.target.value })}
            />
          </Field>
          <Field label="附加参数（JSON，可选）">
            <input
              className="input"
              value={sourceForm.options}
              placeholder='ragflow 需 {"dataset_ids":["ds-1"]}；dify 可带 {"retrieval_model":{...}}'
              onChange={(e) => setSourceForm({ ...sourceForm, options: e.target.value })}
            />
          </Field>
            </>
          )}
          <Field label="可见角色（可选）">
            <input
              className="input"
              value={sourceForm.visible_roles}
              placeholder="留空=全组织可见；如 user, org_admin"
              onChange={(e) => setSourceForm({ ...sourceForm, visible_roles: e.target.value })}
            />
          </Field>
          <button className="btn" type="submit" style={{ alignSelf: "end" }}>
            登记
          </button>
        </form>
      </div>

      <DataTable
        loading={loading}
        empty={error ? "数据加载失败，请重试" : undefined}
        headers={[
          "名称",
          "类型",
          "上游检索地址",
          "密钥",
          "附加参数",
          "可见角色",
          "调用次数",
          "最近使用",
          "状态",
          "操作",
        ]}
      >
        {sources.map((source) => (
          <tr key={source.id}>
            <td>{source.name}</td>
            <td>{source.kind}</td>
            <td className="muted">
              {source.kind === "builtin"
                ? `内置 · ${source.document_count ?? 0} 篇文档`
                : source.endpoint_url}
            </td>
            <td className="muted">{source.has_secret ? `****${source.key_hint}` : "—"}</td>
            <td className="muted">
              {Object.keys(source.options).length ? JSON.stringify(source.options) : "—"}
            </td>
            <td className="muted">
              {source.visible_roles.length ? source.visible_roles.join(", ") : "全组织"}
            </td>
            <td>{source.use_count}</td>
            <td className="muted">{source.last_used_at ?? "—"}</td>
            <td>
              <StatusBadge status={source.status} />
            </td>
            <td>
              {source.kind === "builtin" && (
                <button
                  className="btn secondary small"
                  onClick={() =>
                    void run(async () => {
                      const result = await listKbDocuments(source.id);
                      setDocSource(source);
                      setPreview(null);
                      setDocuments(result.documents);
                    })
                  }
                >
                  文档
                </button>
              )}{" "}
              <button
                className="btn secondary small"
                onClick={() =>
                  void run(async () => {
                    await setContextSourceStatus(
                      source.id,
                      source.status === "active" ? "disabled" : "active",
                    );
                    await reload();
                  })
                }
              >
                {source.status === "active" ? "停用" : "启用"}
              </button>{" "}
              <button
                className="btn secondary small"
                onClick={() => setGrantTarget({ type: "context_source", id: source.id })}
              >
                授权
              </button>
            </td>
          </tr>
        ))}
      </DataTable>

      {docSource && (
        <div className="card">
          <h2>内置知识库文档 · {docSource.name}</h2>
          <p className="muted">
            支持正文入库与文件导入（DOCX / Markdown / TXT，UTF-8 或 GB18030，≤5 MB；DOCX 用纯标准库解析段落与表格）；
            正文按 480 字分块、重叠 60 字，用本地哈希向量（512 维，字符二元组 + 英文单词）入库；
            模型目录若登记了启用的 <code>kind=embedding</code> 模型，同时为每个分块写入语义向量（OpenAI 兼容
            /embeddings，走组织凭证池），检索按「0.65 × 语义 + 0.35 × 词汇」融合排序；未配置 embedding 模型或
            上游失败时自动退回纯词汇检索。同标题再次入库覆盖旧文档，审计 <code>context.retrieve</code>。
          </p>
          <button
            className="btn secondary small"
            onClick={() =>
              void run(async () => {
                const result = await reindexContextSource(docSource.id);
                setNotice(
                  `语义索引已重建：${result.semantic_chunks}/${result.chunks} 个分块，模型 ${result.semantic_model}，${result.semantic_dim} 维。`,
                );
                const refreshed = await listKbDocuments(docSource.id);
                setDocuments(refreshed.documents);
                await reload();
              })
            }
          >
            重建语义索引
          </button>
          <label className="btn secondary small" style={{ marginLeft: 8 }}>
            导入 DOCX / MD / TXT（可多选）
            <input
              type="file"
              accept=".docx,.md,.markdown,.txt"
              multiple
              style={{ display: "none" }}
              onChange={(event) => {
                const files = Array.from(event.target.files ?? []);
                event.target.value = "";
                if (!files.length) return;
                void run(async () => {
                  if (files.length === 1) {
                    const file = files[0];
                    const content_base64 = await readFileAsBase64(file);
                    const result = await importKbDocument(docSource.id, {
                      filename: file.name,
                      content_base64,
                    });
                    const semantic =
                      result.semantic_chunks > 0
                        ? `，语义向量 ${result.semantic_chunks} 条`
                        : result.semantic_error
                          ? `，语义向量缺失：${result.semantic_error}`
                          : "";
                    setNotice(
                      `${result.filename}（${result.format}）已${result.replaced ? "覆盖" : "导入"}为「${result.title}」：${result.char_count} 字 / ${result.chunk_count} 个分块${semantic}。`,
                    );
                  } else {
                    const payload = await Promise.all(
                      files.map(async (file) => ({
                        filename: file.name,
                        content_base64: await readFileAsBase64(file),
                      })),
                    );
                    const result = await importKbDocumentBatch(docSource.id, payload);
                    const failures = result.results.filter((item) => !item.ok);
                    setNotice(
                      `批量导入：成功 ${result.succeeded} / ${result.total}` +
                        (failures.length
                          ? `；失败 ${failures
                              .map((item) => `${item.filename}（${item.error ?? "未知错误"}）`)
                              .join("、")}`
                          : "") +
                        "。",
                    );
                  }
                  const refreshed = await listKbDocuments(docSource.id);
                  setDocuments(refreshed.documents);
                  await reload();
                });
              }}
            />
          </label>
          <form
            className="form-row"
            onSubmit={(event) => {
              event.preventDefault();
              void run(async () => {
                const result = await addKbDocument(docSource.id, {
                  title: docForm.title,
                  text: docForm.text,
                });
                setDocForm({ title: "", text: "" });
                const semantic = result.semantic_chunks > 0
                  ? `，语义向量 ${result.semantic_chunks} 条（${result.semantic_model}，${result.semantic_dim} 维）`
                  : result.semantic_error
                    ? `，语义向量缺失：${result.semantic_error}`
                    : "";
                setNotice(
                  (result.replaced
                    ? `文档已覆盖（${result.chunk_count} 个分块`
                    : `文档已入库（${result.chunk_count} 个分块`) +
                    semantic +
                    "）。",
                );
                const refreshed = await listKbDocuments(docSource.id);
                setDocuments(refreshed.documents);
                await reload();
              });
            }}
          >
            <Field label="文档标题">
              <input
                className="input"
                value={docForm.title}
                placeholder="如 首件检验规程"
                onChange={(e) => setDocForm({ ...docForm, title: e.target.value })}
                required
              />
            </Field>
            <Field label="正文">
              <textarea
                className="input"
                rows={3}
                value={docForm.text}
                placeholder="粘贴文档正文（最多 200000 字）"
                onChange={(e) => setDocForm({ ...docForm, text: e.target.value })}
                required
              />
            </Field>
            <button className="btn" type="submit" style={{ alignSelf: "end" }}>
              入库
            </button>
          </form>
          <DataTable
            loading={loading}
            empty="该知识库暂无文档"
            headers={["标题", "字数", "分块", "语义", "更新时间", "操作"]}
          >
            {documents.map((document) => (
              <tr key={document.id}>
                <td>{document.title}</td>
                <td>{document.char_count}</td>
                <td>{document.chunk_count}</td>
                <td className="muted">
                  {document.semantic_chunks ?? 0}/{document.chunk_count}
                </td>
                <td className="muted">{document.updated_at}</td>
                <td>
                  <button
                    className="btn secondary small"
                    onClick={() => void loadPreview(docSource.id, document.id, 0)}
                  >
                    预览
                  </button>{" "}
                  <button
                    className="btn secondary small"
                    onClick={() =>
                      void run(async () => {
                        const result = await reindexKbDocument(docSource.id, document.id);
                        setNotice(
                          `「${document.title}」语义向量已重建：${result.semantic_chunks}/${result.chunks} 个分块，模型 ${result.semantic_model}，${result.semantic_dim} 维。`,
                        );
                        const refreshed = await listKbDocuments(docSource.id);
                        setDocuments(refreshed.documents);
                      })
                    }
                  >
                    重建语义
                  </button>{" "}
                  <button
                    className="btn secondary small"
                    onClick={() =>
                      void run(async () => {
                        await deleteKbDocument(docSource.id, document.id);
                        setNotice(`已删除文档「${document.title}」。`);
                        const refreshed = await listKbDocuments(docSource.id);
                        setDocuments(refreshed.documents);
                        await reload();
                      })
                    }
                  >
                    删除
                  </button>
                </td>
              </tr>
            ))}
          </DataTable>
          {preview && (
            <div className="card">
              <h3>文档预览 · {preview.title}</h3>
              <p className="muted">
                第 {preview.offset + 1}–{preview.offset + preview.text.length} 字符 / 共{" "}
                {preview.total_chars} 字符（{preview.chunk_count} 个分块，语义 {preview.semantic_chunks}）
              </p>
              <pre
                style={{
                  whiteSpace: "pre-wrap",
                  wordBreak: "break-word",
                  maxHeight: 360,
                  overflow: "auto",
                }}
              >
                {preview.text}
              </pre>
              <button
                className="btn secondary small"
                disabled={preview.offset <= 0}
                onClick={() =>
                  void loadPreview(
                    docSource.id,
                    preview.id,
                    Math.max(0, preview.offset - preview.limit),
                  )
                }
              >
                上一页
              </button>{" "}
              <button
                className="btn secondary small"
                disabled={!preview.has_more}
                onClick={() =>
                  void loadPreview(
                    docSource.id,
                    preview.id,
                    preview.next_offset ?? preview.offset + preview.limit,
                  )
                }
              >
                下一页
              </button>{" "}
              <button className="btn secondary small" onClick={() => setPreview(null)}>
                关闭
              </button>
            </div>
          )}
        </div>
      )}

      <div className="card">
        <h2>登记 MCP 工具</h2>
        <form
          className="form-row"
          onSubmit={(event) => {
            event.preventDefault();
            void run(async () => {
              const roles = splitRoles(mcpForm.visible_roles);
              const allowList = mcpForm.read_only_tools
                .split(",")
                .map((tool) => tool.trim())
                .filter(Boolean);
              await createMcpServer({
                name: mcpForm.name,
                transport: mcpForm.transport,
                endpoint: mcpForm.endpoint,
                description: mcpForm.description || undefined,
                visible_roles: roles.length ? roles : undefined,
                secret: mcpForm.secret || undefined,
                proxy_mode: mcpForm.proxy_mode,
                read_only_tools: allowList.length ? allowList : undefined,
              });
              setMcpForm(EMPTY_MCP);
              setNotice("MCP 工具已登记并对本组织启用。");
              await reload();
            });
          }}
        >
          <Field label="名称">
            <input
              className="input"
              value={mcpForm.name}
              placeholder="如 filesystem"
              onChange={(e) => setMcpForm({ ...mcpForm, name: e.target.value })}
              required
            />
          </Field>
          <Field label="传输">
            <select
              className="input"
              value={mcpForm.transport}
              onChange={(e) => setMcpForm({ ...mcpForm, transport: e.target.value })}
            >
              <option value="stdio">stdio</option>
              <option value="sse">sse</option>
              <option value="http">http</option>
            </select>
          </Field>
          <Field label={mcpForm.transport === "stdio" ? "启动命令" : "服务地址（URL）"}>
            <input
              className="input"
              value={mcpForm.endpoint}
              placeholder={
                mcpForm.transport === "stdio"
                  ? "npx -y @modelcontextprotocol/server-filesystem /data"
                  : "https://mcp.example.com/sse"
              }
              onChange={(e) => setMcpForm({ ...mcpForm, endpoint: e.target.value })}
              required
            />
          </Field>
          <Field label="描述（可选）">
            <input
              className="input"
              value={mcpForm.description}
              placeholder="共享盘文件读写"
              onChange={(e) => setMcpForm({ ...mcpForm, description: e.target.value })}
            />
          </Field>
          <Field label="可见角色（可选）">
            <input
              className="input"
              value={mcpForm.visible_roles}
              placeholder="留空=全组织可见；如 user, org_admin"
              onChange={(e) => setMcpForm({ ...mcpForm, visible_roles: e.target.value })}
            />
          </Field>
          <Field label="控制面代理">
            <select
              className="input"
              value={mcpForm.proxy_mode}
              onChange={(e) => setMcpForm({ ...mcpForm, proxy_mode: e.target.value })}
            >
              <option value="off">关闭（仅目录）</option>
              <option value="read_only">只读转发（仅 http 传输）</option>
            </select>
          </Field>
          <Field label="只读工具白名单（可选）">
            <input
              className="input"
              value={mcpForm.read_only_tools}
              placeholder="逗号分隔；上游未标注 readOnlyHint 的工具需列入"
              onChange={(e) => setMcpForm({ ...mcpForm, read_only_tools: e.target.value })}
            />
          </Field>
          <Field label="上游令牌（可选）">
            <input
              className="input"
              type="password"
              value={mcpForm.secret}
              placeholder="控制面代转发时注入 Bearer 凭据"
              onChange={(e) => setMcpForm({ ...mcpForm, secret: e.target.value })}
            />
          </Field>
          <button className="btn" type="submit" style={{ alignSelf: "end" }}>
            登记
          </button>
        </form>
      </div>

      <DataTable
        loading={loading}
        empty={error ? "数据加载失败，请重试" : undefined}
        headers={["名称", "传输", "端点", "描述", "代理", "调用", "可见角色", "状态", "操作"]}
      >
        {servers.map((server) => (
          <tr key={server.id}>
            <td>{server.name}</td>
            <td>{server.transport}</td>
            <td className="muted">{server.endpoint}</td>
            <td className="muted">{server.description}</td>
            <td className="muted">
              {server.proxy_mode === "read_only" ? "只读转发" : "仅目录"}
              {server.has_secret ? ` · 令牌 …${server.key_hint}` : ""}
            </td>
            <td className="muted">{server.use_count}</td>
            <td className="muted">
              {server.visible_roles.length ? server.visible_roles.join(", ") : "全组织"}
            </td>
            <td>
              <StatusBadge status={server.status} />
            </td>
            <td>
              <button
                className="btn secondary small"
                onClick={() =>
                  void run(async () => {
                    await setMcpServerStatus(
                      server.id,
                      server.status === "active" ? "disabled" : "active",
                    );
                    await reload();
                  })
                }
              >
                {server.status === "active" ? "停用" : "启用"}
              </button>{" "}
              <button
                className="btn secondary small"
                onClick={() => setGrantTarget({ type: "mcp_server", id: server.id })}
              >
                授权
              </button>
            </td>
          </tr>
        ))}
      </DataTable>

      {grantTarget && (
        <GrantPanel
          resourceType={grantTarget.type}
          resourceId={grantTarget.id}
          onClose={() => setGrantTarget(null)}
        />
      )}
    </div>
  );
}
