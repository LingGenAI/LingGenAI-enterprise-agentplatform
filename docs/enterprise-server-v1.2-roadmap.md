# LingGen 企业控制面 V1.2 路线图 Backlog

> 基线：LingGen Enterprise Server 0.17.0（`server-v0.17.0`，控制面 56 个模块、174 项测试、console vitest 28 项）
> 上一阶段：`docs/enterprise-server-v1.1-roadmap.md`（B1–B9 已全部交付）
> 主题：**从「管理面齐全」到「知识库好用 + 治理细化 + 客户端消费」**

## 一句话结论

V1.1 补齐了平台级运营物件（模型目录/网关、预设模板、技能包、LDAP/TOTP、客户端版本治理、MCP 代理、对外 OpenAPI/平台 MCP、资源级 RBAC、内置知识库）。V1.2 不再铺新面积，做三件深水区工作：

1. **知识库从可用到好用**：接入语义 embedding 模型并做混合排序（C1）、多格式文档导入与预设挂载 MCP 工具（C2）。
2. **治理细化**：资源级授权的到期时间与资源归属（owner）、按资源的审计过滤、服务账号的管理面作用域令牌（C3、C5）。
3. **客户端消费面**：V1.1 各下发面（`/me/preset`、`/me/skills`、`/v1/models`、`/context/*`、版本策略）已就绪，缺统一入口与桌面端/TUI/CLI 消费（C4）。

## 明确不做（V2 池子）

- Web 对话入口（产品形态差异，V1 定位「Web 管理 + 桌面运行时」）
- MySQL/PG 存储后端、集中定时任务治理、按组织能力开关（图片生成等）

## V1.2 Backlog（按交付顺序）

| # | 项 | 说明 |
|---|---|---|
| C1 | **知识库语义检索** | **已交付（control_plane 0.16.0）**：模型目录 `kind=embedding`（migration v25 `models.kind` + `kb_chunks.semantic_embedding/semantic_dim/semantic_model`）；`embeddings.py`（OpenAI 兼容 `/embeddings`、组织凭证池、批 16、输入截断 8000 字、L2 归一化，固定取按名排序首个启用的 embedding 模型）；入库写语义向量（失败不阻断，`semantic_chunks`/`semantic_dim`/`semantic_model`/`semantic_error`）；检索按 `0.65×语义 + 0.35×词汇` 融合，`hits[]` 附 `lexical_score`/`semantic_score`，`raw.engine=hybrid-hashing+embedding`；`POST /context-sources/{id}/reindex`（先算后写，失败 502 不改旧向量，无模型 400）；embedding 条目不进 `/v1/models`、`/v1/chat/completions`（含降级目标）与平台 MCP `list_models`。控制台：模型目录类型选择/列，上下文服务文档面板「语义」列与「重建语义索引」。测试：`tests/control_plane/test_kb_semantic_search.py`（3 项：kind 与对话网关隔离；语义入库 + 混合检索 + MCP + 查询嵌入失败退化；存量文档 reindex + 入库时上游失败 + pool 空 + 权限/审计）；全量 171 项。**未含**：多向量/维度切换自动重建、rerank 模型、按文档选择是否语义化、混合权重按源可配 |
| C2 | 多格式文档导入 + 预设挂载 MCP 工具 | **已交付（control_plane 0.17.0）**：`POST /context-sources/{id}/documents/import`（base64 JSON，≤5 MB；`.docx` 纯标准库解析段落/表格、`.md`/`.markdown` 纯文本 CRLF 归一、`.txt` UTF-8/GB18030；title 缺省取主文件名，同标题覆盖；`extract_text` 在 `knowledge_base.py`；响应 + `filename`/`format`/`char_count`；审计 `context_source.document.import`）；预设挂载 MCP 服务（migration v26 `agent_presets.mcp_servers`，`mcp_servers` 去重/≤20/本组织校验；`/me/preset` 与平台 MCP `get_my_preset` 返回 `resolved_mcp_servers: [{id,name,transport,endpoint,proxy_mode}]`，按启用 + 可见性/B8 `can_access` 过滤）；控制台：文档面板「导入 DOCX / MD / TXT」、预设页 MCP 输入与列。测试：`tests/control_plane/test_doc_import_and_preset_mcp.py`（3 项：DOCX/MD/TXT 导入 + 表格/编码/覆盖/data-URL/审计；导入校验与权限；预设挂载 MCP 校验/解析/B8/停用/MCP 端点/更新）；全量 174 项。**未含**：PDF/PPTX/XLSX 解析、DOCX 图片/批注/页眉页脚、导入大小可配、批量导入；MCP 服务删除接口、预设侧预校验工具可用性 |
| C3 | 资源级授权增强 | 已交付（control_plane 0.18.0）：`resource_grants.expires_at` 到期自动失效（判定与列表 `expired` 标注）；资源 owner（六类资源 `created_by`，创建者默认可管理/可见）；控制台模型目录/预设模板/上下文服务内嵌「授权」面板并支持到期时间 |
| C4 | 客户端同步包 | **已交付（control_plane 0.19.0）**：`GET /me/bootstrap`（会话/PAT/服务令牌，需 `agent.use`）单次返回 `subject`（id/name/org_id/idp/role_ids）、生效预设与 `resolved_context_sources`/`resolved_mcp_servers`/`resolved_from`（与 `/me/preset` 同解析，无预设时数组恒为 `[]`）、生效技能包（同 `/me/skills`）、可见 `kind=chat` 模型目录（角色可见或 B8 授权，不含 embedding 与 `upstream_url`）、客户端版本策略（`min_supported_version` + serving `stable`/`canary` 发布元数据，草稿不出现）；新增模块 `me_bootstrap_api.py`（控制面 57 个模块），无新 migration/权限，对外 OpenAPI 增 `/me/bootstrap`（12 路径）；测试 `tests/control_plane/test_me_bootstrap.py`（3 项），全量 180 项。**未含**：设备灰度分桶（仍由 `/devices/heartbeat` 评估）、桌面端/TUI/CLI 消费代码、自定义字段扩展 |
| C5 | 服务账号管理面令牌 + 审计导出 | **已交付（control_plane 0.20.0）**：服务令牌作用域细分 `SERVICE_TOKEN_SCOPES=("agent.use","agent.read","console.read")`（签发 `POST /service-accounts/{id}/tokens` 新增可选 `scopes`，缺省 `agent.use`，未知/空 400，多值去重按目录序）；`agent.read` 网关只读面（`GET /v1/models`、`/me/bootstrap`、`/me/preset`、`/me/skills` 含下载、知识源列表与检索，经 `gateway_actor(read=True)`/`GATEWAY_READ_SCOPES`），`/v1/chat/completions` 与 MCP 面 fail closed 401；`console.read` 管理面审计面（新增 `http_common.console_actor`：会话或该 scope 服务令牌，RBAC `audit.view` 照常），挂 `GET /audit/search`、`/audit/integrity`、新路由 `GET /audit/export`——NDJSON 按哈希链插入序逐行（`audit.export_events` 含 `prev_hash`/`hash`，可离线逐行重算复核），过滤参数同 search + `max_rows` 1–10000，响应头 `X-Audit-Export-Count`，导出本身计入审计 `audit.export`（取数后记录）；控制台服务账号签发作用域下拉、审计页「导出 NDJSON」。无新 migration/权限、控制面仍 57 模块；测试 `tests/control_plane/test_scoped_tokens_and_audit_export.py`（2 项），全量 182 项。**未含**：管理面写接口的令牌通道（仍仅会话）、`agent.read` 的 MCP 只读子面、PAT 作用域细分、审计导出流式分页（单次 ≤10000 行） |
| C6 | 文档管理增强 | **已交付（control_plane 0.21.0）**：文档正文持久化（migration v28 `kb_documents.content`，入库写入归一化正文，存量文档按分块去重叠回拼兜底）；`GET /context-sources/{id}/documents/{doc_id}/preview`（`offset`/`limit` 默认 2,000 / 上限 5,000，响应 `offset`/`limit`/`total_chars`/`text`/`has_more`/`next_offset`，越尾返回空文本）；`GET …/documents` 分页（`offset`/`limit`≤500，追加 `total`/`offset`/`limit`）；`POST …/documents/import-batch`（1–20 个文件、合计 ≤10 MB，逐项容错 `ok/error`，同批/跨批同标题覆盖，单文件校验同 import，审计 `context_source.document.import_batch`）；`POST …/documents/{doc_id}/reindex`（仅该文档分块；先算后写、上游失败 502 不改旧向量、无模型 400、未知文档 404；审计 `context_source.document.reindex`）；`knowledge_base.py` 抽出 `_apply_semantic_vectors` 供全源/按文档共用，新增 `preview_document`/`reindex_document`/`_content_from_chunks`；控制台：文档面板「预览」（上一页/下一页/关闭）、行内「重建语义」、导入多选批量并汇总成功/失败。测试：`tests/control_plane/test_document_management.py`（3 项：预览分页/校验/存量回拼/列表分页；批量导入部分成功/上限/权限/审计；按文档重建 + 混合检索 + 失败保留 + 无模型 400）；全量 185 项，console vitest 30 项。**未含**：PDF/PPTX/XLSX 解析、预览章节定位/高亮、批量导入异步任务与流式进度、按文档删除向量、预览权限细分只读角色 |

## 进展备注

- **C1 已交付（0.16.0）、C2 已交付（0.17.0）、C3 已交付（0.18.0）、C4 已交付（0.19.0）、C5 已交付（0.20.0）、C6 已交付（0.21.0）**（V1.2 全部交付完毕）：见上表；当前 0.21.0、控制面 185 项测试 + console vitest 30 项、migration v28。
