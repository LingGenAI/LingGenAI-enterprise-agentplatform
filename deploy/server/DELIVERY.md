# LingGenAI Enterprise Server 交付手册

> 适用版本：server v0.22.0（双线合并：EAP 治理线 + 产品平台线；迁移链 v1–v43；新增智能体治理/策略引擎/审批与委托/用户密钥/会话与通知/离职与不活跃治理等，控制面 VERSION 随镜像 0.22.0）。

> 适用版本：server v0.21.0（控制面 `control_plane` 0.21.0，含 V1.1 企业模型网关、模型目录（chat / embedding 两类）、个人接入（访问令牌 PAT + 个人模型账号 + 服务账号/服务令牌）、上下文服务（知识源目录 + 检索代理、内置向量知识库 + 语义 embedding 混合检索 + **DOCX/Markdown/TXT 文件导入**、MCP 工具目录与只读 MCP 传输代理）、Agent 预设模板（可挂载知识源与 **MCP 服务**）、技能包管理、企业目录（LDAP/AD）登录与两步验证（TOTP）、客户端版本治理、对外 OpenAPI 文档与平台 MCP 端点，以及资源级授权（resource_grants）；0.16.0（V1.2 C1）新增模型目录 `kind=embedding`（migration v25）与内置知识库语义混合检索；0.17.0（V1.2 C2）新增 `POST /api/context-sources/{id}/documents/import` 文件导入（DOCX 用纯标准库解析段落/表格、Markdown、TXT UTF-8/GB18030，≤5 MB，base64 JSON）与预设挂载 MCP 服务 `mcp_servers`（migration v26，`/api/me/preset` 与平台 MCP `get_my_preset` 返回按启用/可见性/B8 授权过滤的 `resolved_mcp_servers`）；0.18.0（V1.2 C3）新增资源级授权**到期时间** `expires_at`（migration v27；到期自动失效、列表标注 `expired`，可用 `POST /api/resource-grants` 的 `expires_at` 设置/清除）与**资源归属** `created_by`（六类资源记录创建者，创建者默认可管理其创建的资源），控制台资源页内嵌「授权」面板并支持到期时间）；0.19.0（V1.2 C4）新增客户端同步包 `GET /api/me/bootstrap`（会话/PAT/服务令牌单次拉齐身份、生效预设与解析出的知识源/MCP 服务、技能包、可见对话模型目录与客户端版本策略，无新 migration）；0.20.0（V1.2 C5）新增服务令牌**作用域细分**（签发时三选一：`agent.use` 网关全量（默认）/ `agent.read` 网关只读（模型列表、bootstrap、预设、技能、检索；不可对话推理与 MCP 工具调用）/ `console.read` 管理面审计）与 `GET /api/audit/export` **NDJSON 审计导出**（按哈希链顺序逐行、含 `prev_hash`/`hash` 字段，支持 `console.read` 令牌与 `audit.view` 角色，无新 migration）；0.21.0（V1.2 C6）新增**文档预览/分页** `GET /api/context-sources/{id}/documents/{document_id}/preview`（默认 2,000 字符窗口、上限 5,000，正文持久化 migration v28 `kb_documents.content`，存量文档按分块回拼）、文档列表分页（`offset`/`limit`/`total`）、**批量导入** `POST /api/context-sources/{id}/documents/import-batch`（1–20 个文件、≤10 MB，逐项容错）与**按文档重建语义向量** `POST /api/context-sources/{id}/documents/{document_id}/reindex`。
> 本手册面向交付工程师与客户运维，覆盖从拿到发行包到验收签字的完整流程。
> 所有步骤均已在 macOS + Docker（Colima）环境实测通过；Linux 服务器同理。

---

## 1. 交付物清单

| 物品 | 获取方式 | 校验方式 |
|---|---|---|
| 发行包 `LingGenAI-Enterprise-Server-<版本>.tar.gz` | GitHub Release（或私有分发渠道） | `shasum -a 256 -c`（对照同名 `.sha256` 文件） |
| 根证书 `caddy-local-root.crt`（仅自签部署） | 部署后从容器导出（见 §6.2） | `openssl verify` |
| 一次性管理员密码 | **不随文档交付**，打印在 control-plane 首启日志 | §5 现场获取 |
| 本手册、README | 发行包内 `deploy/server/` | — |

发行包内容（自包含，客户只需 Docker）：

```
control_plane/            # 控制面源码（FastAPI，57 个模块，非 root uid 10001 运行）
apps/console/dist/        # 管理台静态产物（预构建，无需 Node 环境）
deploy/server/
  docker-compose.yml      # console 发布 80/443；control-plane 仅内部 8000
  Dockerfile.control-plane / Dockerfile.console / *.dockerignore
  Caddyfile.tls / Caddyfile.plain
  backup.py               # SQLite 在线备份（原子快照 + quick_check 校验）
  linggen-backup.service / linggen-backup.timer   # systemd 夜间备份
  .env.example            # 全部环境变量样例（22 个 EAP_ 键）
  README.md / DELIVERY.md
```

**红线**：`.env`（含 `EAP_CREDENTIAL_ENCRYPTION_KEY`）绝不入包、绝不走聊天/邮件；密钥只在客户现场生成（§4.3）。

---

## 2. 客户环境要求

| 项 | 最低要求 | 说明 |
|---|---|---|
| 操作系统 | Linux x86_64/arm64（systemd 可选） | 任何能跑 Docker 的发行版 |
| Docker | 20+，含 docker compose v2 | `docker compose version` 可验证 |
| 端口 | 80、443 入站（或自选高位端口） | 仅 console 对外；control-plane 不映射宿主机 |
| 资源 | 2 vCPU / 2GB RAM / 10GB 磁盘 | 单机 SQLite 架构；容器内含 HEALTHCHECK |
| 网络 | 服务器可达 Docker Hub 或镜像源；客户端可访问服务器 443 | 气隙/受限网络见 §4.1 |
| 域名（可选） | 有公网域名 + 80/443 可达 → 自动 ACME 证书 | 无域名走自签 + 客户端信任（§6.2） |

---

## 3. 架构一句话

```
浏览器 ──HTTPS──> Caddy(console 容器, 80/443)
                    ├─ 静态资源 apps/console/dist
                    └─ /api/* 反代 ──> control-plane:8000 (仅容器网络, healthy 门禁)
                                          └─ SQLite (eap-data 卷 /var/lib/linggen)
```

单机单副本、TLS 单入口、数据库不出容器卷——这是 V1 的明确边界（多副本/PostgreSQL/SSO 属 V2 路线，交付时不要对客户做超出此边界的承诺）。

---

## 4. 安装步骤

### 4.1 受限网络准备（按需）

Docker Hub 直连超时（国内网络常见），先经镜像源拉基础镜像再构建，Dockerfile 引用不变：

```bash
docker pull docker.m.daocloud.io/library/python:3.12-slim \
  && docker tag docker.m.daocloud.io/library/python:3.12-slim python:3.12-slim
docker pull docker.m.daocloud.io/library/caddy:2-alpine \
  && docker tag docker.m.daocloud.io/library/caddy:2-alpine caddy:2-alpine
```

完全气隙环境：在有网的机器上 `docker compose build` 后 `docker save` 两个镜像，随安装介质携带，客户侧 `docker load`。

### 4.2 解压与校验

```bash
tar -xzf LingGenAI-Enterprise-Server-0.21.0.tar.gz
cd LingGenAI-Enterprise-Server-0.21.0/deploy/server
shasum -a 256 -c ../LingGenAI-Enterprise-Server-0.21.0.tar.gz.sha256   # 必须输出 OK
```

### 4.3 生成环境变量（现场一次性动作）

```bash
cp .env.example .env
chmod 600 .env
# 生成凭据加密密钥（必填；丢失=已存凭据不可解，务必备份到客户密钥管理系统）
openssl rand -hex 32   # 填入 EAP_CREDENTIAL_ENCRYPTION_KEY=
```

`.env` 关键项：

| 键 | 必填 | 说明 |
|---|---|---|
| `EAP_CREDENTIAL_ENCRYPTION_KEY` | ✅ | 32 字节十六进制；泄密即全部凭据作废 |
| `HTTP_PORT` / `HTTPS_PORT` | — | 默认 80/443；非 root 或端口冲突时改高位（如 8080/8443） |
| `SITE_ADDRESS` | — | 公网域名→ACME 自动证书；留空 localhost→自签 |
| `EAP_BOOTSTRAP_ADMIN_PASSWORD` | — | **建议不设**，让系统生成一次性密码走 §5 交接 |

### 4.4 构建并启动

```bash
docker compose up -d --build
docker compose ps        # 预期：console Up；control-plane Up (healthy)
```

---

## 5. 首次启动与管理员交接（核心交付动作）

这一步是把"管理权"交给客户指定管理员的正式流程，不要跳过：

1. **取一次性密码**（只存在于首启日志，不落盘）：

   ```bash
   docker compose logs control-plane | grep 一次性密码
   # 输出形如：初始管理员已创建：组织=默认组织 用户名=admin 一次性密码=xxxxxx
   ```

2. 客户管理员在浏览器打开 `https://<主机地址>[:端口]/`，用 **组织=默认组织、用户名=admin、一次性密码** 登录。
3. 登录后整台锁定在 **强制修改初始密码页**：新密码 ≥12 位、不得与当前相同。改密成功自动进入控制台，**一次性密码立即作废**（旧值再登录返回 401）。
4. 在控制台完成：创建客户自己的管理员账号 → 建组织/团队/用户 → 按需新建各业务账号 → 最后可在"用户与团队"停用初始 admin（可选，建议保留一个备份管理员）。

**验收点**：交接完成后，交付工程师当场用一次性密码重试登录，必须失败（401）。

---

## 6. HTTPS 证书

### 6.1 域名部署（推荐，生产形态）

`.env` 设 `SITE_ADDRESS=console.example.com`，Caddy 自动签发/续期 Let's Encrypt 证书（80 端口需公网可达）。无需任何手动证书操作。

### 6.2 内网/localhost 自签部署

Caddy 用内置本地 CA 签发；**根证书持久化在 `caddy-data` 卷**，容器重建不变，客户端只需信任一次：

```bash
# 部署机上导出根证书，分发给客户端
docker compose exec -T console cat /data/caddy/pki/authorities/local/root.crt > caddy-local-root.crt
```

客户端信任（macOS，免 sudo）：

```bash
security add-trusted-cert -r trustRoot -p ssl \
  -k ~/Library/Keychains/login.keychain-db caddy-local-root.crt
```

客户端信任（Linux）：

```bash
sudo cp caddy-local-root.crt /usr/local/share/ca-certificates/ && sudo update-ca-certificates
```

Firefox 使用独立信任库：设置 → 隐私与安全 → 证书 → 导入。浏览器仍报警告时先硬刷新（⌘⇧R / Ctrl+F5）。

---

## 7. 企业模型网关（V1.1 新增）

控制面内置 OpenAI 兼容的企业模型网关：客户端（桌面端 / 任意 OpenAI SDK）用**自己的会话令牌**调用 `/api/v1/models` 与 `/api/v1/chat/completions`，由网关完成 模型目录解析 → 配额/并发 → 凭证池取密钥 → 转发上游 → 计量。

> 网络要求：control-plane 容器需能出网访问你在目录里登记的上游地址（如 `https://api.deepseek.com/v1/chat/completions`）；气隙环境把上游指向内网模型服务即可。

### 7.1 配置步骤（控制台 → 资源管理）

1. **凭证池**：添加 Provider 凭证（如 Provider=`deepseek`、密钥=`sk-...`）——同一 Provider 可放多把 key，网关按 LRU 轮转。
2. **模型目录**：登记模型条目：模型名（网关别名，如 `deepseek-chat`）、Provider（决定用哪组凭证）、上游地址（完整 chat-completions URL）、上游模型 ID（留空=同名）、显示名；可选：
   - **可见角色**：逗号分隔的角色 id 或角色名（如 `user`、`org_admin`）；留空=全组织可见；设置后仅持有这些角色的用户可见/可调用。
   - **目录单价**：输入/输出单价（每 1K tokens，须成对设置；置空清除）。用量报表优先按目录单价计费，未设时回退平台费率。
3. **配额**（可选）：在「配额」页为组织/用户设置日/月 token 上限与超限动作（拦截，或降级到目录中另一模型）。
4. 客户端侧确认：用管理台同一套账号拿会话令牌，即可调用 `/api/v1/models`。

### 7.2 验收命令

```bash
# 1) 模型分发面：应只列出当前组织已启用且当前角色可见的模型
curl -sS https://<地址>/api/v1/models -H "Authorization: Bearer $EAP_TOKEN"

# 2) 对话转发（非流式）：model 用网关别名
curl -sS https://<地址>/api/v1/chat/completions \
  -H "Authorization: Bearer $EAP_TOKEN" -H "Content-Type: application/json" \
  -d '{"model":"deepseek-chat","messages":[{"role":"user","content":"用一句话介绍你自己"}]}'

# 3) 流式（SSE）
curl -sS -N https://<地址>/api/v1/chat/completions \
  -H "Authorization: Bearer $EAP_TOKEN" -H "Content-Type: application/json" \
  -d '{"model":"deepseek-chat","stream":true,"messages":[{"role":"user","content":"hello"}]}'
```

### 7.3 语义要点（向客户解释）

- 停用（`disabled`）或不可见（角色不匹配）的模型：`/v1/models` 不出现，调用返回 **404**，不消耗凭证。
- 模型目录**按组织隔离**：组织 A 的目录对组织 B 不可见、不可调用。
- `stream: true` 以 SSE 透传；网关向厂商请求 `stream_options.include_usage` 并取末包 usage 记账；末包缺 usage 记 estimated（报表单列，不混入精确计费）。
- 上游故障返回 502；凭证池无可用 key 返回 503；配额/并发超限返回 429（detail 含 scope/limit/current）。

### 7.4 个人接入：PAT 与个人模型账号（V1.1 增量）

员工个人 agent 无人值守调用网关时用 **PAT** 代替登录密码；员工要自带模型厂商密钥时登记 **个人模型账号**（都在控制台「工作台 → 个人接入」，路由 `/access`，需 `agent.use` 权限，内置角色 `user` 即可见）。

1. **生成 PAT**：个人接入页 →「访问令牌（PAT）」填名称与有效期（1–365 天，默认 90）→ 生成，令牌形如 `eap_pat_…`，**只显示一次**。也可调 API：`POST /api/pats`（`{"name":"laptop-agent","expires_in_days":90}`，带会话令牌）→ 返回 `token`/`id`/`expires_at`；`GET /api/pats` 看自己的令牌列表（不含明文）；`POST /api/pats/{id}/revoke` 吊销。
2. **个人 agent 使用**：`Authorization: Bearer eap_pat_…` 直接调 `/api/v1/models` 与 `/api/v1/chat/completions`（OpenAI SDK：`base_url=https://<地址>/api/v1`，`api_key=PAT`）。PAT 只对模型网关有效——管理接口一律要交互式会话；到期、吊销、或员工被禁用后立即 401；配额/用量/审计照常记在该员工名下。
3. **个人模型账号**（可选）：个人接入页 →「个人模型账号」填 Provider、标签、密钥（`POST /api/me/credentials`；`POST /api/me/credentials/{id}/status` 启停本人密钥）。网关取密钥顺序：**调用者个人凭证（同 Provider、active、LRU）→ 组织凭证池**；个人凭证禁用/没有时自动回退。密钥同样加密存储，仅显示末四位。

```bash
# 生成 PAT（先用管理员/员工会话令牌登录后）
curl -sS https://<地址>/api/pats -H "Authorization: Bearer $EAP_TOKEN" -H "Content-Type: application/json" \
  -d '{"name":"laptop-agent","expires_in_days":90}'
# 用 PAT 调网关（无需会话/密码）
curl -sS https://<地址>/api/v1/models -H "Authorization: Bearer eap_pat_…"
```

审计事件：`pat.create`、`pat.revoke`、`user_credential.create`、`user_credential.status`。

### 7.5 上下文服务：知识源与 MCP 工具目录（V1.1 增量）

员工个人 agent 可通过控制面检索企业知识源（RAGFlow / Dify / 通用 HTTP 检索）、发现可连接的 MCP 工具，上游密钥由控制面服务端注入，agent 不见密钥。

1. **登记知识源**：控制台「资源管理 → 上下文服务」→「登记知识源」填名称、类型（`http` / `ragflow` / `dify`）、上游检索地址、上游密钥（可选）、附加参数（JSON，可选）、可见角色（留空=全组织）。也可调 API：`POST /api/context-sources`（带管理员会话令牌；需 `context.manage` 权限，组织管理员默认拥有）。
   - `ragflow` 必须带附加参数 `{"dataset_ids":["ds…"]}`；`dify` 可带 `{"retrieval_model":{…}}`；`http` 无附加参数要求。
   - 改名称/地址/类型/密钥/可见角色：`POST /api/context-sources/{id}`；启停：`POST /api/context-sources/{id}/status`（`active` / `disabled`）。
2. **登记 MCP 工具**：同一页「登记 MCP 工具」填名称、传输（`stdio` / `sse` / `http`）、端点（stdio 为启动命令，sse/http 为 URL）、描述、可见角色；API：`GET/POST /api/mcp-servers`、`POST /api/mcp-servers/{id}`、`POST /api/mcp-servers/{id}/status`。（本版为工具目录 + 角色可见性；控制面不代理 MCP 传输，工具侧凭据仍由客户端配置。）
3. **员工 / agent 使用**（会话令牌或 PAT 均可，需 `agent.use`）：
   - `GET /api/context/sources` → 本人角色可见的启用知识源 `[{"id","name","kind"}]`；
   - `POST /api/context/sources/{id}/retrieve`，体 `{"query":"…","top_k":5}` → `{"source_id","source_name","kind","count","hits":[{"text","score","source"}],"raw"}`；
   - `GET /api/context/tools` → 可见 MCP 工具 `[{"id","name","transport","endpoint","description"}]`。

```bash
# 员工视角（PAT；先按 §7.4 生成）
curl -sS https://<地址>/api/context/sources -H "Authorization: Bearer $EAP_PAT"
curl -sS https://<地址>/api/context/sources/<source_id>/retrieve \
  -H "Authorization: Bearer $EAP_PAT" -H "Content-Type: application/json" \
  -d '{"query":"MES 报工流程","top_k":5}'
```

约束：停用或对调用者角色不可见的知识源一律 404（不可见即不存在）；`query` 最长 4000 字，`top_k` 1–20；上游失败返回 502 `context source endpoint failed`；每次检索更新 `use_count`/`last_used_at` 并记审计 `context.retrieve`（只记来源、查询字数、命中数，**不记录查询原文**）。管理操作审计：`context_source.create/update/status`、`mcp_server.create/update/status`。

### 7.6 Agent 预设模板（V1.1 增量）

把系统提示词、默认模型（模型目录中的模型名）、技能、工具与配额策略引用打包成「Agent 预设」，团队级或用户级下发，个人 agent 通过一个接口拿到本人生效预设。

1. **登记预设**：控制台「资源管理 → 预设模板」→「登记预设」填名称、描述、默认模型（可选，必须是本组织模型目录中的模型名）、技能（逗号分隔）、工具（逗号分隔）、配额策略 ID（可选，本组织可见的配额策略）、系统提示词。API：`GET/POST /api/presets`、`POST /api/presets/{id}`（仅改传入字段）、`POST /api/presets/{id}/status`（`active` / `disabled`）；需 `presets.manage` 权限（组织管理员默认拥有）。
2. **指派**：`POST /api/presets/{id}/assignments`，体 `{"target_type":"team"|"user","target_id":"…"}`；同一目标只挂一个预设，重新指派即替换；解绑：`POST /api/presets/{id}/assignments/remove`。目标必须是本组织的团队/用户。
3. **生效规则**（读时解析，无额外下发步骤）：本人绑定（启用中）→ 所属团队 → 逐级上级团队；停用的预设自动跳过；父链成环有深度上限保护。**新建用户加入团队即自动继承该团队预设**。个人 agent / 桌面端用会话令牌或 PAT 调 `GET /api/me/preset`（需 `agent.use`）：

```bash
# 管理面（组织管理员会话令牌）：登记预设并挂到团队
curl -sS https://<地址>/api/presets -H "Authorization: Bearer $EAP_TOKEN" -H "Content-Type: application/json" \
  -d '{"name":"产线助手","system_prompt":"你是产线助手，先查 SOP 再回答。","model":"deepseek-chat","skills":["mes-sop"],"tools":["terminal","files"]}'
curl -sS https://<地址>/api/presets/<preset_id>/assignments -H "Authorization: Bearer $EAP_TOKEN" -H "Content-Type: application/json" \
  -d '{"target_type":"team","target_id":"<team_id>"}'

# 员工视角（PAT，先按 §7.4 生成）：本人生效预设
curl -sS https://<地址>/api/me/preset -H "Authorization: Bearer $EAP_PAT"
# → {"preset":{"id","name","description","system_prompt","model","skills","tools","quota_policy_id"},
#    "resolved_from":{"target_type":"team","target_id":"team_…","target_label":"plant"}}；无预设时两者均为 null
```

约束：同组织预设名唯一；`system_prompt` ≤ 8000 字；`skills` / `tools` 各 ≤ 50 项、每项 ≤ 64 字（自动去重）；`model` 不在模型目录或 `quota_policy_id` 不属于本组织返回 400；管理操作审计 `preset.create/update/status/assign/unassign`。

### 7.7 技能包管理（V1.1 增量）

把 Hermes 技能（根目录或单层目录下的 `SKILL.md` + `scripts/` + `references/` + `templates/`）打成 ZIP 上传到组织技能库，版本化保存并下发到目标员工的个人 agent / 桌面端；桌面端把下载的 ZIP 解压到 `~/.hermes/skills/<name>/` 后，Hermes 技能加载器即把 `SKILL.md` 的 `description` 注入提示词索引。

1. **上传**：控制台「资源管理 → 技能包」选择 ZIP →「上传」；API：`POST /api/skills`（原始 ZIP 作请求体，`Content-Type: application/zip`；可选查询 `?name=&version=&description=` 覆盖 frontmatter）。需 `skills.manage` 权限（组织管理员默认拥有）。同名再传即新增版本并设为当前，同版本重复上传返回 400。
2. **校验**（不过一律 400，超大 413）：ZIP ≤ 2 MiB、≤ 200 个文件、解压后 ≤ 8 MiB；拒绝符号链接、加密条目、绝对路径、`..`、反斜杠；恰好一个 `SKILL.md`（UTF-8，frontmatter 取 `name`/`description`/`version`，缺省版本 `1.0.0`），所有文件必须在同一技能目录内；名称 `^[a-z0-9][a-z0-9_-]{0,63}$`；`__MACOSX/`、`.DS_Store` 自动忽略。控制面规范化重打包并记录 `sha256`（即下载时 `X-Skill-Sha256`）。
3. **版本与状态**：`POST /api/skills/{id}/version` 体 `{"version_id":"…"}` 回滚当前版本；`POST /api/skills/{id}/status`（`active` / `disabled`）。
4. **绑定**：`POST /api/skills/{id}/bindings` 体 `{"target_type":"user"|"preset","target_id":"…"}`；解绑 `POST /api/skills/{id}/bindings/remove`。绑定到预设 = 把技能名追加进该预设的 `skills` 列表（预设模板页同步可见）；绑定到用户记入 `skill_assignments`。`GET /api/skills` 返回每包当前版本、历史版本、绑定（`bindings.presets` / `bindings.users`）与 `pending`（预设引用了但还没上传的技能名）。
5. **员工 / agent 同步**（会话令牌或 PAT 均可，需 `agent.use`）：
   - `GET /api/me/skills` → 本人生效技能 = 生效预设技能名 ∩ 启用技能包 ∪ 直接绑定给本人的启用技能包：`[{"name","description","version","sha256","size_bytes","source":"preset"|"user"}]`；
   - `GET /api/me/skills/{name}/download` → 当前版本 ZIP（`application/zip`），响应头 `X-Skill-Version`、`X-Skill-Sha256`；不可见或已停用 → 404。

```bash
# 管理面（管理员会话令牌）
curl -sS -X POST "https://<地址>/api/skills" -H "Authorization: Bearer $EAP_TOKEN" \
  -H "Content-Type: application/zip" --data-binary @mes-sop-1.0.0.zip
curl -sS -X POST "https://<地址>/api/skills/<skill_id>/bindings" -H "Authorization: Bearer $EAP_TOKEN" \
  -H "Content-Type: application/json" -d '{"target_type":"preset","target_id":"<preset_id>"}'

# 员工视角（PAT）：同步 + 下载 + 校验
curl -sS https://<地址>/api/me/skills -H "Authorization: Bearer $EAP_PAT"
curl -sS -OJ https://<地址>/api/me/skills/mes-sop/download -H "Authorization: Bearer $EAP_PAT"
shasum -a 256 mes-sop-*.zip   # 与列表里的 sha256 一致
```

审计：`skill.upload` / `skill.version` / `skill.status` / `skill.bind` / `skill.unbind`。

### 7.8 企业目录（LDAP/AD）登录与两步验证（TOTP）（V1.1 增量）

**目录登录**：控制面内置最小 LDAPv3 客户端（`control_plane/ldap_client.py`，纯 Python BER，无额外依赖），按 bind 校验企业目录账号，首次登录 JIT 建号（`subject = ldap:<DN>`，落 `EAP_LDAP_DEFAULT_ORG` 组织，首建授 `EAP_LDAP_ROLE_MAP` 映射角色或 `EAP_LDAP_DEFAULT_ROLE`），之后同账号复用。

1. **配置**（`.env`，模板见 `.env.example`）：`EAP_LDAP_URL`（`ldap://` 或 `ldaps://host:636`；ldaps 校验证书，可用 `EAP_LDAP_CA_CERT_PATH` 指定内网 CA）、`EAP_LDAP_BASE_DN`，两种查找模式二选一：
   - **先搜后绑**：`EAP_LDAP_BIND_DN` + `EAP_LDAP_BIND_PASSWORD` 服务账号在 `base_dn` 下按 `EAP_LDAP_USER_ATTRIBUTE`（默认 `uid`；AD 常用 `sAMAccountName`/`userPrincipalName`）做等式搜索（subtree，最多 2 条），必须恰好命中 1 条，再以该 DN + 用户密码 bind；
   - **直接绑定模板**：`EAP_LDAP_USER_DN_TEMPLATE`（如 `uid={username},ou=people,dc=example,dc=com` 或 `{username}@corp.example.com`），跳过服务账号与搜索。
2. **角色映射**：`EAP_LDAP_GROUP_ATTRIBUTE`（默认 `memberOf`）组值与 `EAP_LDAP_ROLE_MAP`（JSON 对象：组值 → 角色名，不区分大小写）匹配即授予对应角色；已链接用户每次登录重放映射（幂等）。
3. **安全语义**：空密码在任何网络请求前拒绝（RFC 4513）；目录不可达或服务账号绑定失败 → 503「企业目录服务暂不可用」；错误密码/未知用户/未知组织统一 401 `invalid organization, username or password` 并计入登录失败锁定（5 次/900 秒 → 429，与本地登录共用）；同名本地密码账号（403）或已绑定其它 IdP 的账号（403）不允许被目录接管；密码与 DN 之外不落库，数据库不出现目录密码明文。
4. **接口**：`GET /api/auth/methods`（pre-auth）→ `{"local_login_enabled","ldap","oidc","ldap_default_org"}`；`POST /api/auth/ldap/login` 体 `{"org":"","username","password","otp":""}`（`org` 留空 → `EAP_LDAP_DEFAULT_ORG`）→ 与本地登录相同的会话负载（`token`、`expires_at`、`must_change_password`）；`GET /api/auth/me` 的 `idp` 为 `ldap`。审计 `user.provision`（`source=ldap-jit`）与 `auth.login`（`idp=ldap` + `ldap_dn`）。
5. **管理台**：登录页在 `ldap` 可用时出现「本地账号 / 企业目录（LDAP/AD）」切换，目录模式组织名称可留空、增加「动态验证码」输入框；错误信息中文化。

**两步验证（TOTP，RFC 6238）**：SHA-1 / 6 位 / 30 秒 / ±1 步容差；表 `user_totp`（密钥 Fernet 密文，键来自 `EAP_CREDENTIAL_ENCRYPTION_KEY`，未配置返回 503）。

- `GET /api/me/totp` → `{"enabled","pending"}`；`POST /api/me/totp/enroll` → 一次性 `{"secret","otpauth_uri","issuer","account"}`（`otpauth://totp/LingGen:<账号>?secret=...&issuer=LingGen`）；`POST /api/me/totp/verify` `{"code"}` → 激活（`totp.enable`）；`POST /api/me/totp/disable` `{"code"}` → 验证后删除（`totp.disable`）；均为会话专属（PAT 401）。
- 启用后本地与 LDAP 登录都要求 `otp`：缺失/错误 401 `invalid or missing TOTP code` 并计入失败锁定；匹配到的 30 秒时间步记入 `last_used_step`，同一步（或更早）的码重放一律拒绝。
- 管理台「个人接入」页新增「两步验证（TOTP）」卡片：生成密钥（显示密钥与 URI，可手输进验证器）、输入动态码确认启用、停用需再输一次动态码。

```bash
# 目录登录（org 留空 → 默认组织）
curl -sS -X POST https://<地址>/api/auth/ldap/login -H "Content-Type: application/json" \
  -d '{"org":"","username":"zhang","password":"<目录密码>"}'
# 启用 TOTP 后再登录：加 "otp":"123456"
curl -sS -X POST https://<地址>/api/auth/local/login -H "Content-Type: application/json" \
  -d '{"org":"默认组织","username":"alice","password":"<密码>","otp":"123456"}'
```

### 7.9 客户端版本治理（V1.1 增量）

**用途**：管理桌面客户端发布版本（登记 → 正式版/灰度 → 回滚），给设备下发目标版本，并用「最低支持版本」门禁拦住过旧客户端。

1. **数据模型**（migration v20）：`devices` 增 `client_version`、`client_version_seen_at`；新表 `client_releases`（`org_id` 内版本唯一、状态 `draft`/`canary`/`active`/`retired`、`canary_percent`、`notes`、`download_url`、`sha256`）与 `client_version_policies`（`org_id` → `min_supported_version`）；新权限 `clients.manage`（自动授 `platform_admin`/`org_admin`）。
2. **管理面**（会话 + `clients.manage`）：
   - `GET /api/client-releases` → `{"releases":[...按版本号数字降序...], "policy":{"min_supported_version"}, "summary":{"devices_total","devices_below_min","by_version":[{"version","count","below_min"}],"unknown_version"?}}`（看板只统计 `status='active'` 的设备，版本按段数字比较：`0.10.0` > `0.9.0`）。
   - `POST /api/client-releases` `{"version","notes","download_url","sha256"}` → 201，登记为 `draft`（不下发）；版本号须为 1–4 段纯数字点分（`^\d+(\.\d+){0,3}$`），重复版本 409，`sha256` 须 64 位十六进制、`notes` ≤ 2000 字；`POST /api/client-releases/{id}` 可改 `notes/download_url/sha256`。
   - `POST /api/client-releases/{id}/status` `{"status","canary_percent"}`：`active`（正式版；原正式版自动 `retired`，`demoted` 返回被退役版本号）＝发布/切换，把旧版本再设为 `active` 即**回滚**；`canary` 需 `1..99` 的 `canary_percent`，原灰度版自动退役；`retired` / `draft` 停止下发。每个 org 同一时刻至多一个 `active` 与一个 `canary`。
   - `POST /api/client-version-policy` `{"min_supported_version"}`（空串关闭门禁），非法版本号 400。
   - 审计：`client_release.create` / `client_release.update` / `client_release.status`（含 `version`、`status`、`canary_percent`、`demoted`）/ `client_release.policy`。
3. **设备面**（设备令牌）：`POST /api/devices/heartbeat` `{"version":"0.3.0"}` → 记录版本并返回
   `{"device_id","current_version","min_supported_version","channel":"stable"|"canary"|null,"target_version","update_available","upgrade_required","blocked","release":{"version","notes","download_url","sha256"}|null}`。
   目标版本解析：`sha256("<org_id>:<device_id>")` 前 8 位十六进制 mod 100 小于灰度比例 → 灰度发布，否则 → 正式版；`update_available` 仅在目标版本**高于**当前版本时为真（回滚不会要求已升级设备降级）。缺设备令牌 401，版本号非法 400。
4. **最低版本门禁**：设备上报版本低于 `min_supported_version` 时心跳标记 `upgrade_required/blocked=true`，且其 `POST /api/devices/tasks/pull` 返回 403（detail 说明当前版本与最低支持版本，含 `upgrade_required`）；设备上报达标版本后自动解除。从未上报过版本的设备不拦截（保证老客户端可用）。
5. **控制台**：资源管理新增「客户端版本」页——最低支持版本设置、登记发布、发布列表（设为正式版 / 灰度百分比 / 退役）与版本看板（在用设备数、低于最低版本数、按版本分布）。

```bash
# 设备心跳（设备令牌）：上报版本并获取目标版本
curl -sS -X POST https://<地址>/api/devices/heartbeat -H "Authorization: Bearer <设备令牌>" \
  -H "Content-Type: application/json" -d '{"version":"0.3.0"}'
# 管理员登记并发布 0.3.1（两步：登记 → 设为正式版）
curl -sS -X POST https://<地址>/api/client-releases -H "Authorization: Bearer <会话令牌>" \
  -H "Content-Type: application/json" -d '{"version":"0.3.1","notes":"缺陷修复"}'
curl -sS -X POST https://<地址>/api/client-releases/<id>/status -H "Authorization: Bearer <会话令牌>" \
  -H "Content-Type: application/json" -d '{"status":"active"}'
```

### 7.10 MCP 只读传输代理（V1.1 增量）

**用途**：把组织登记的 `http` MCP 服务器经控制面代理给个人 agent —— 客户端不必直连工具服务器、不持有上游令牌，且**只转发只读工具**。

1. **数据模型**（migration v21）：`mcp_servers` 追加 `proxy_mode`（默认 `off`，即仅目录、行为不变；`read_only`＝开启只读转发）、`secret_ciphertext`（上游 Bearer 凭据 Fernet 加密）、`key_hint`（仅末四位）、`read_only_tools`（JSON 白名单，≤100 项，名称规则 `[A-Za-z0-9_.-]{1,128}`）、`use_count`、`last_used_at`。无新权限（沿用 `context.manage` 管理、`agent.use` 网关）。
2. **管理面**：`POST /api/mcp-servers` / `POST /api/mcp-servers/{id}` 新增字段 `proxy_mode`、`secret`（写 `null` 或空串清除；任何响应只回 `has_secret`/`key_hint`）、`read_only_tools`；`proxy_mode=read_only` 要求 `transport=http`（否则 400）；`GET /api/mcp-servers` 增 `proxy_mode`/`has_secret`/`key_hint`/`read_only_tools`/`use_count`/`last_used_at`。`GET /api/context/tools` 每项增 `proxy_mode`。
3. **网关面**（会话或 PAT，需 `agent.use`；不可见/停用/跨组织一律 404）：
   - `GET /api/context/mcp/{id}/tools` → `{"server_id","server_name","proxy_mode","read_only_only":true,"count","hidden_tools","tools":[{"name","description","input_schema","read_only"}]}`。只返回「上游 `annotations.readOnlyHint=true` 或列在 `read_only_tools`」的工具；**标 `readOnlyHint=false` 的工具无论是否在白名单都不转发**（fail closed）。`hidden_tools` 为未转发工具数。
   - `POST /api/context/mcp/{id}/call` `{"tool","arguments"}` → 每次调用先重新拉取 `tools/list` 校验（无缓存）：工具不存在 404、非只读 403、`arguments` 非对象或序列化后 > 64 KiB 400；通过后转发 `tools/call` → `{"server_id","server_name","tool","is_error","result"}`（上游 `isError:true` 原样返回 200 + `is_error:true`）。审计 `mcp.tool_call`（详情只记服务器名、工具名、参数字节数、`is_error`，**不记参数值**），成功转发计入 `use_count`/`last_used_at`。
   - `proxy_mode=off` 或 `transport` 为 `stdio`/`sse` → 409（不代理，客户端仍需直连）；上游不可达/JSON-RPC 错误/非法响应 → 502；凭据存在但无法解密 → 503（不发起网络请求）。
4. **协议细节**：JSON-RPC 2.0 POST（`Accept: application/json, text/event-stream`、`MCP-Protocol-Version: 2025-03-26`）；每次网关调用独立完成 `initialize` 握手，响应带 `Mcp-Session-Id` 时补发 `notifications/initialized` 并在后续请求携带该头（无该头按无状态服务器直发 `tools/list`）；响应支持普通 JSON 与 `text/event-stream`（`data:` 行）两种编码；上游转发时注入 `Authorization: Bearer <解密后的 secret>`（未配 secret 则不带）。
5. **控制台**：「上下文服务」页 MCP 表单新增「控制面代理」（关闭 / 只读转发）、「只读工具白名单」、「上游令牌」；列表新增「代理」「调用」列。

```bash
# 管理员：登记 MCP 服务器并开启只读转发（带上游令牌与白名单）
curl -sS -X POST https://<地址>/api/mcp-servers -H "Authorization: Bearer <会话令牌>" \
  -H "Content-Type: application/json" -d '{"name":"ops-db","transport":"http","endpoint":"https://mcp.example.com/mcp","secret":"<上游令牌>","proxy_mode":"read_only","read_only_tools":["legacy_query"]}'
# 员工（PAT）：列出只读工具并调用
curl -sS https://<地址>/api/context/mcp/<server_id>/tools -H "Authorization: Bearer <PAT>"
curl -sS -X POST https://<地址>/api/context/mcp/<server_id>/call -H "Authorization: Bearer <PAT>" \
  -H "Content-Type: application/json" -d '{"tool":"read_table","arguments":{"table":"orders"}}'
```

### 7.11 服务账号 / 对外 OpenAPI 文档 / 平台 MCP 端点（V1.1 增量）

**A. 服务账号与服务令牌**（migration v22：`service_accounts`、`service_account_roles`、`service_tokens`；权限 `service_accounts.manage`，`platform_admin`/`org_admin` 获得）

- 服务账号是组织内的**非人类身份**：不占用户席位、不能登录控制台；通过 `service_account_roles` 指派一个或多个内置/自定义角色，角色决定其网关权限与可见性（模型、知识源、预设、技能与用户同一套规则）。
- **服务令牌** `eap_svc_…`：仅签发时返回一次明文，库里只存 SHA-256 摘要；作用域固定 `agent.use`；有效期 1–365 天（默认 90）。**仅网关面有效**（模型网关、上下文服务、预设、技能、MCP 代理、平台 MCP 端点），管理面接口仍只接受人员会话。令牌吊销、到期或服务账号停用立即 401（fail closed）；每次使用更新令牌与服务账号的 `last_used_at`。
- 管理面（会话 + `service_accounts.manage`，按组织隔离）：
  - `GET /api/service-accounts` → `{"accounts":[{"id","name","description","status","roles":[{"id","name"}],"tokens":[{"id","name","scopes","expires_at","last_used_at","created_at","status"}],"last_used_at","created_at"}]}`（不含摘要）
  - `POST /api/service-accounts` `{"name","description","roles":["…"]}` → 201 `{"service_account_id","status"}`（名称 org 内唯一；未知角色 400）
  - `POST /api/service-accounts/{id}` `{"name","description","roles"}` → 更新（`roles` 整体替换）
  - `POST /api/service-accounts/{id}/status` `{"status":"active"|"disabled"}`
  - `POST /api/service-accounts/{id}/tokens` `{"name","expires_in_days"}` → 201 `{"token_id","token","name","scopes","expires_at"}`（**明文只出现这一次**；停用的服务账号 400）
  - `POST /api/service-accounts/{id}/tokens/{token_id}/revoke` → `{"token_id","status":"revoked"}`
  - 审计：`service_account.create/update/status`、`service_token.create/revoke`，不含令牌明文。
- 控制台新增「服务账号」页（组织与访问分组）：新建、改角色、启停、签发令牌（一次性展示）、吊销、令牌清单。

**B. 对外 OpenAPI 文档**

- `GET /api/public-api/openapi.json`（公开、无需鉴权）返回手工维护的 OpenAPI 3.1 契约，只覆盖网关面与平台 MCP 端点：`/v1/models`、`/v1/chat/completions`、`/context/sources`、`/context/sources/{source_id}/retrieve`、`/context/tools`、`/context/mcp/{server_id}/tools`、`/context/mcp/{server_id}/call`、`/me/preset`、`/me/skills`、`/devices/heartbeat`（设备令牌）、`/mcp`；`servers[0].url` 为 `/api`。
- 控制台新增「对外 API」页（工作台分组，`agent.use` 可见）：渲染端点表（方法/路径/说明/标签）、给出 curl 示例与 `openapi.json` 下载。
- 契约测试保证文档中每个「路径 + 方法」都真实存在于应用路由。

**C. 平台 MCP 端点（把平台能力暴露给 MCP 客户端）**

- `POST /api/mcp`：JSON-RPC 2.0 over HTTP，**无状态**（不发 `Mcp-Session-Id`、不提供 GET SSE 流，`GET /api/mcp` 返回 405）；鉴权为网关 Bearer（会话 / PAT / 服务令牌）+ `agent.use`。
- 方法：`initialize`（返回 `protocolVersion: 2025-03-26`、`capabilities.tools`、`serverInfo{name:"linggen-enterprise",version}`）、`notifications/initialized`（202，空体）、`ping`、`tools/list`、`tools/call`；协议错误：畸形信封 `-32600`、非法 JSON 400 + `-32700`、未知方法 `-32601`、未知工具/参数非对象 `-32602`；工具级失败用结果 `isError: true` 表达（不占 JSON-RPC 错误码）。
- 内置工具（以调用方身份执行，可见性与网关一致）：`list_models`、`list_context_sources`、`retrieve_context` `{source_id, query, top_k?}`（经控制面代理检索，注入上游密钥；审计 `context.retrieve` 带 `via: mcp_endpoint`）、`get_my_preset`、`list_my_skills`。每次 `tools/call` 审计 `mcp_endpoint.call`（工具名 + `is_error`，不记参数值）。

```bash
# 管理员：创建服务账号并签发服务令牌（明文只返回一次）
curl -sS -X POST https://<地址>/api/service-accounts -H "Authorization: Bearer <会话令牌>" \
  -H "Content-Type: application/json" -d '{"name":"ci-bot","description":"CI 集成","roles":["user"]}'
curl -sS -X POST https://<地址>/api/service-accounts/<service_account_id>/tokens \
  -H "Authorization: Bearer <会话令牌>" -H "Content-Type: application/json" -d '{"name":"ci","expires_in_days":90}'
# 系统集成：用服务令牌调用模型网关与平台 MCP 端点
curl -sS https://<地址>/api/v1/models -H "Authorization: Bearer eap_svc_…"
curl -sS -X POST https://<地址>/api/mcp -H "Authorization: Bearer eap_svc_…" \
  -H "Content-Type: application/json" -d '{"jsonrpc":"2.0","id":1,"method":"tools/list"}'
# 对外契约
curl -sS https://<地址>/api/public-api/openapi.json
```

### 7.12 资源级授权（V1.1 增量）

**数据模型**（migration v23：`resource_grants(id, org_id, resource_type, resource_id, principal_type, principal_id, level, granted_by, created_at)`，`UNIQUE(resource_type, resource_id, principal_type, principal_id)`）

- 在模块权限码（`context.manage`、`models.manage`、`presets.manage`、`skills.manage`、`credentials.manage`）之上，把**单个资源**授权给某个主体（`principal_type` = `user` | `team`；用户自动继承所属团队及所有上级团队的授权，循环安全）。
- 两个级别：**`access`**（访问/可用）与 **`manage`**（委托管理）；`manage` 隐含 `access`，`access` 不隐含 `manage`。
- 资源类型：`context_source`、`mcp_server`、`model`、`credential` 支持 `access`+`manage`；`preset`、`skill` 的使用授权由既有指配表（预设指配 / 技能绑定）承担，**仅支持 `manage`**（`level=access` 返回 400）。

**语义**

- `access`：越过 `visible_roles` 角色限制 —— ① 模型：`GET /v1/models`、对话补全、平台 MCP `list_models`；② 知识源：`GET /context/sources`、检索（`/context/sources/{id}/retrieve` 与 MCP `retrieve_context`）；③ MCP 服务器：`GET /context/tools` 与只读代理端点（不可见 404，授权后进入代理校验）；④ 组织凭证：**白名单模式** —— 某条组织凭证一旦存在任何授权记录，只有获授权用户/团队可取用；没有任何授权的凭证仍全组织共享（行为不变）。
- `manage`：无需模块权限即可对该资源执行原模块管理写操作 —— 预设（更新/状态/指配/取消指配）、技能包（切版本/状态/绑定/解绑）、知识源（更新/状态）、MCP 服务器（更新/状态）、模型（更新/状态）、组织凭证（状态）；**列表、新建、上传等模块级操作仍需模块权限**，被授权者不能转授权（不能创建/撤销授权）。
- 授权管理接口需对应资源类型的模块权限（按组织隔离）：

| 接口 | 说明 |
|---|---|
| `GET /api/resource-grants?resource_type=&resource_id=` | 某资源的授权清单（含主体显示名/级别/授权人/时间） |
| `POST /api/resource-grants` | `{"resource_type","resource_id","principal_type","principal_id","level":"access"\|"manage"}`，同一主体重复授权按 `level` 覆盖（upsert）；审计 `resource_grant.create` |
| `POST /api/resource-grants/revoke` | `{"resource_type","resource_id","principal_type","principal_id"}`，不存在返回 404；审计 `resource_grant.revoke` |

- 控制台新增「资源授权」页（组织与访问分组，`users.manage` 可见）：选择资源类型与资源 ID 查询授权清单、为主体（用户/团队）授权、撤销、按资源类型自动锁定级别（预设/技能只能 manage）；后端仍按资源类型独立校验模块权限。

```bash
# 管理员：把受限知识源 src_… 授权给用户 u_alice（access），撤销同理
curl -sS -X POST https://<地址>/api/resource-grants -H "Authorization: Bearer <会话令牌>" \
  -H "Content-Type: application/json" \
  -d '{"resource_type":"context_source","resource_id":"src_…","principal_type":"user","principal_id":"u_alice","level":"access"}'
curl -sS "https://<地址>/api/resource-grants?resource_type=context_source&resource_id=src_…" \
  -H "Authorization: Bearer <会话令牌>"
curl -sS -X POST https://<地址>/api/resource-grants/revoke -H "Authorization: Bearer <会话令牌>" \
  -H "Content-Type: application/json" \
  -d '{"resource_type":"context_source","resource_id":"src_…","principal_type":"user","principal_id":"u_alice"}'
```

### 7.13 内置向量知识库与预设挂载知识源（V1.1 增量）

**内置知识库（知识源 `kind = "builtin"`，migration v24）**

- 新表 `kb_documents(id 'doc_…', org_id, source_id, title, char_count, chunk_count, created_by, created_at, updated_at)`（同一知识源内标题唯一，重复入库同标题即覆盖）与 `kb_chunks(id 'chk_…', org_id, source_id, document_id, chunk_index, text, embedding BLOB, dim)`。
- 无需外部检索服务：管理员上传正文，控制面分块（480 字、重叠 60 字，优先在换行/句末断句）并写入本地向量（512 维哈希向量空间模型：英文单词 + 中文二元组特征，带符号哈希、次线性词频、L2 归一化；纯本地、确定性、无外部依赖，属**词汇级**向量检索而非语义 embedding）；检索按余弦相似度返回 top-k。
- 管理接口（需 `context.manage` 或该知识源的 B8 `manage` 授权）：
  - `GET /api/context-sources/{id}/documents` — 文档清单（标题/字数/分块数/更新时间）
  - `POST /api/context-sources/{id}/documents` — `{"title","text"}`（title ≤ 200 字，text ≤ 200000 字）；同标题覆盖返回 `replaced: true`；非 builtin 源返回 400；审计 `context_source.document.create`（不记正文）
  - `POST /api/context-sources/{id}/documents/{document_id}/delete` — 删除；审计 `context_source.document.delete`
- 网关面：`POST /api/context/sources/{id}/retrieve`（与平台 MCP `retrieve_context`）对 `builtin` 源走本地检索，响应 `{"kind":"builtin","count","hits":[{"text","score","source"}],"raw":{"engine":"builtin-hashing-vector","dim":512,"hits":[…]}}`（`source` 为文档标题）；`visible_roles`、B8 `access` 授权、停用与审计（`context.retrieve` 不记原文、计入 `use_count`）与外部源一致；`GET /api/context-sources` 列表新增 `document_count`。
- 创建 `builtin` 源时不要求 `endpoint_url`（忽略传入值），由 `http` 切到 `builtin` 会清空地址；由 `builtin` 切回外部类型必须同时提供 `endpoint_url`。

**预设挂载知识源**

- `agent_presets.context_sources`（JSON 数组，≤ 20 项、自动去重、写入时校验每个 id 必须是本组织知识源，跨组织/不存在返回 400）；`POST /api/presets`、`POST /api/presets/{id}` 与 `GET /api/presets` 均含 `context_sources`。
- `GET /api/me/preset` 与平台 MCP `get_my_preset` 在 `preset.context_sources` 返回 id 列表的同时，新增 `resolved_context_sources: [{"id","name","kind"}]` —— 仅含调用者可见（`visible_roles` 或 B8 授权）且启用的知识源，停用/不可见的不出现在解析结果中；被授予该预设 `manage` 的资源级管理者可更新挂载列表（仍须引用本组织知识源）。

```bash
# 1) 建内置知识库并入库文档
curl -sS -X POST https://<地址>/api/context-sources -H "Authorization: Bearer <会话令牌>" \
  -H "Content-Type: application/json" -d '{"name":"工艺知识库","kind":"builtin"}'
curl -sS -X POST https://<地址>/api/context-sources/src_…/documents -H "Authorization: Bearer <会话令牌>" \
  -H "Content-Type: application/json" -d '{"title":"首件检验规程","text":"…正文…"}'
# 2) 员工用 PAT 检索（无需任何外部服务）
curl -sS -X POST https://<地址>/api/context/sources/src_…/retrieve -H "Authorization: Bearer <PAT>" \
  -H "Content-Type: application/json" -d '{"query":"首件检验怎么做","top_k":3}'
# 3) 预设挂载知识源
curl -sS -X POST https://<地址>/api/presets -H "Authorization: Bearer <会话令牌>" \
  -H "Content-Type: application/json" -d '{"name":"产线助手","context_sources":["src_…"]}'
curl -sS https://<地址>/api/me/preset -H "Authorization: Bearer <PAT>"
```

### 7.14 知识库语义检索（embedding 模型与混合排序，V1.2 C1）

**模型目录 `kind = "embedding"`（migration v25 给 `models` 加 `kind`，默认 `'chat'`）**

- `POST /api/models` 新增 `kind`（`chat` | `embedding`，默认 `chat`；其他值 400）；`POST /api/models/{id}` 可用 `kind` 更正类型；列表与序列化含 `kind`；审计 `model.create` 记 `kind`。
- 只有 `kind=chat` 的条目出现在 `GET /v1/models`、可被 `POST /v1/chat/completions` 调用（含降级目标）与平台 MCP `list_models`；embedding 条目不进入对话网关。
- embedding 条目的 `upstream_url` 填上游**完整 `/embeddings` 地址**（OpenAI 兼容），`provider` 对应组织凭证池；知识库调用固定取该组织**按名称排序第一个启用的 embedding 模型**，使用组织凭证（不取个人凭证）。

**入库与检索**

- `POST /api/context-sources/{id}/documents` 响应新增 `semantic_chunks`、`semantic_dim`、`semantic_model`、`semantic_error`：有启用 embedding 模型时为每个分块写入 L2 归一化语义向量（`kb_chunks.semantic_embedding` / `semantic_dim` / `semantic_model`，每批 16 条、单条输入截断 8000 字）；无 embedding 模型则 `semantic_chunks=0`、`semantic_model=null`；上游/凭据失败**不阻断入库**（文档照常创建，`semantic_chunks=0` 且 `semantic_error` 给出原因）。
- `GET /api/context-sources/{id}/documents` 每条文档新增 `semantic_chunks`（已有语义向量的分块数）。
- 检索 `POST /api/context/sources/{id}/retrieve` 与平台 MCP `retrieve_context`：`hits[].score = 0.65 × max(语义余弦, 0) + 0.35 × max(词汇余弦, 0)`，并附 `lexical_score` / `semantic_score`（无语义向量或查询未嵌入时 `semantic_score=null`；缺语义向量的分块只保留 0.35 × 词汇分）；`raw.engine = "hybrid-hashing+embedding"`（语义生效时）或 `"builtin-hashing-vector"`，`raw.semantic_model` 为当前 embedding 模型名，`raw.semantic_error` 为查询嵌入失败原因；无 embedding 模型时两者为 `null`。
- `POST /api/context-sources/{id}/reindex`（`context.manage` 或该源 B8 `manage` 授权；仅 builtin 源）：用当前启用的 embedding 模型为整库分块重算语义向量（先算后写，失败 502 且旧向量不变）；无启用 embedding 模型 400；响应 `{"source_id","chunks","semantic_chunks","semantic_dim","semantic_model"}`；审计 `context_source.reindex`。
- 控制台：模型目录页新增「类型」选择与列（chat / embedding（向量））；上下文服务页内置知识库文档面板新增「语义」列（已嵌入/总分块）与「重建语义索引」按钮，入库提示含语义向量条数或缺失原因。

```bash
# 1) 登记 embedding 模型（OpenAI 兼容 /embeddings 完整地址）
curl -sS -X POST https://<地址>/api/models -H "Authorization: Bearer <会话令牌>" \
  -H "Content-Type: application/json" -d '{"name":"emb-small","provider":"localemb","kind":"embedding",
  "upstream_url":"https://emb.example.com/v1/embeddings","upstream_model":"text-embed-3"}'
# 2) 入库文档（自动写入语义向量）或为存量文档重建语义索引
curl -sS -X POST https://<地址>/api/context-sources/src_…/documents -H "Authorization: Bearer <会话令牌>" \
  -H "Content-Type: application/json" -d '{"title":"设备点检规程","text":"…正文…"}'
curl -sS -X POST https://<地址>/api/context-sources/src_…/reindex -H "Authorization: Bearer <会话令牌>"
# 3) 混合检索（响应 raw.engine=hybrid-hashing+embedding，hits 含 semantic_score/lexical_score）
curl -sS -X POST https://<地址>/api/context/sources/src_…/retrieve -H "Authorization: Bearer <PAT>" \
  -H "Content-Type: application/json" -d '{"query":"机器检查","top_k":3}'
```

### 7.15 多格式文档导入与预设挂载 MCP 服务（V1.2 C2）

**多格式文档导入**

- `POST /api/context-sources/{id}/documents/import`（`context.manage` 或该源 B8 `manage` 授权；仅 builtin 源）：JSON `{"filename", "content_base64", "title"?}`——`content_base64` 为标准 base64（也接受 `data:…;base64,` 前缀），解码后 ≤ **5 MB**（超出 413）。
- 支持格式（按扩展名）：`.docx`（纯标准库 zip + WordprocessingML：段落按序拼接、表格行输出为 `单元格 | 单元格`、制表符/换行保留；`word/document.xml` 缺失或非 zip 报 400）；`.md` / `.markdown`（按纯文本入库，CRLF 归一为 LF）；`.txt`（UTF-8 / UTF-8 BOM / GB18030 自动识别）。其他扩展名 400 并列出支持格式。
- `title` 缺省取文件主文件名（≤200 字），路径分隔符被剥除；`filename` 必填 1–255 字；**同标题再次导入覆盖旧文档**（`replaced: true`）。
- 与正文入库共用同一分块 / 哈希向量 / 语义向量（embedding 模型存在时）流程；响应字段 = 正文入库字段 + `filename`、`format`、`char_count`；审计 `context_source.document.import`（记 filename/format/char_count/chunk_count/语义统计，不记正文）。
- 控制台：上下文服务页内置知识库文档面板新增「导入 DOCX / MD / TXT」按钮（浏览器 FileReader base64 上传），导入结果提示文件名/格式/标题/字数/分块/语义状态。

**预设挂载 MCP 服务（migration v26：`agent_presets.mcp_servers`，默认 `[]`）**

- `POST /api/presets` / `POST /api/presets/{id}` 接受 `mcp_servers`（MCP 服务 id 列表：去重、≤20 项、必须为本组织已存在的 MCP 服务，否则 400；与其他字段一样可整体替换为 `[]` 清空）；列表/序列化含 `mcp_servers`。
- `GET /api/me/preset` 与平台 MCP `get_my_preset`：`preset.mcp_servers` 原文 + `resolved_mcp_servers: [{"id","name","transport","endpoint","proxy_mode"}]`——仅返回**启用（status=active）且当前用户可访问**（角色可见性 OR B8 `access`/`manage` 授权）的 MCP 服务；被停用/无权/已删除的服务不出现。
- 控制台：预设模板页新增「挂载 MCP 服务（逗号分隔）」输入与「MCP 服务」列。

```bash
# 导入 DOCX（base64）
B64=$(base64 < 设备点检规程.docx | tr -d '\n')
curl -sS -X POST https://<地址>/api/context-sources/src_…/documents/import -H "Authorization: Bearer <会话令牌>" \
  -H "Content-Type: application/json" -d "{\"filename\":\"设备点检规程.docx\",\"content_base64\":\"$B64\"}"
# 预设挂载 MCP 服务（id 来自 GET /api/mcp-servers）
curl -sS -X POST https://<地址>/api/presets/preset_… -H "Authorization: Bearer <会话令牌>" \
  -H "Content-Type: application/json" -d '{"mcp_servers":["mcp_…"]}'
curl -sS https://<地址>/api/me/preset -H "Authorization: Bearer <PAT>"
```

### 7.16 资源级授权增强：到期时间、资源归属与内嵌授权入口（V1.2 C3）

- **授权到期 `expires_at`（migration v27 给 `resource_grants` 加 `expires_at` 列）**：`POST /api/resource-grants` 新增可选 `expires_at`（ISO-8601 **必须带时区偏移**且晚于当前时间，否则 400），服务端统一归一化为 UTC `YYYY-MM-DDTHH:MM:SSZ` 存储；重新授权（upsert）时 `expires_at` 原样覆盖，不传即清除到期时间（永久有效）。`GET /api/resource-grants` 每条授权返回 `expires_at` 与 `expired`；审计 `resource_grant.create` 的 `detail` 含归一化后的 `expires_at`。
- **到期自动失效**：已过期授权保留在列表中（`expired: true`）供审计，但不再参与任何判定——`access`/`manage` 在 `has_grant`/`can_access`/`can_manage`、网关模型列表、资源检索与 MCP 工具列表上全部失效；组织凭证若其全部授权均已过期，自动退出白名单模式回到组织共享池。无后台清理任务，到期判定每次查询按当前 UTC 时间即时计算。
- **资源归属（migration v27 给 `agent_presets`/`skill_packages`/`context_sources`/`mcp_servers`/`models`/`credentials` 加 `created_by` 列）**：新建资源时记录创建者（经审批流签发的凭证记录申请人）；`can_manage` = 模块权限 OR `manage` 授权 OR 创建者本人，`can_access` = 角色可见性 OR 任意授权 OR 创建者本人——持有模块权限的成员创建的资源，即使之后失去模块权限仍可管理自己的资源；其他成员不受影响。存量资源 `created_by` 为 NULL（无归属），行为不变。
- **控制台内嵌授权入口**：模型目录、预设模板、上下文服务（知识源与 MCP 服务器）每行新增「授权」按钮，展开内嵌授权面板（授权列表 / 授予 / 撤销，可填到期时间，显示「到期」列与「已过期」标记）；资源授权页同样新增到期时间输入与「到期」列。
- 新增模块：无（沿用 `resource_grants.py`、`resource_grant_api.py`，控制面仍 56 个模块）；控制台新增共享组件 `components/GrantPanel.tsx`。

```bash
# 授权并设置到期时间（带时区偏移）；不传 expires_at 再授权即清除到期时间
curl -sS -X POST https://<地址>/api/resource-grants -H "Authorization: Bearer <会话令牌>" \
  -H "Content-Type: application/json" -d '{"resource_type":"model","resource_id":"model_…","principal_type":"user",
  "principal_id":"user_…","level":"access","expires_at":"2027-06-30T18:00:00+08:00"}'
# 列表：每条含 expires_at 与 expired
curl -sS "https://<地址>/api/resource-grants?resource_type=model&resource_id=model_…" -H "Authorization: Bearer <会话令牌>"
```

### 7.17 客户端同步包（V1.2 C4）

- `GET /api/me/bootstrap`（会话、PAT 或服务令牌，均需 `agent.use`；无令牌 401、无权限 403）——桌面端/TUI/CLI 单次拉齐的只读同步包：
  - `subject`：`{"id","name","org_id","idp","role_ids"}`（会话为登录方式，PAT 为 `"pat"`，服务令牌为 `"service"`）；
  - `preset`、`resolved_context_sources`、`resolved_mcp_servers`、`resolved_from`：与 `GET /api/me/preset` 相同的解析（用户绑定优先、沿团队链向上、停用预设跳过）；**无生效预设时 `preset=null`、`resolved_from=null` 且两个 resolved 数组恒为 `[]`**（`/me/preset` 此时省略这两个字段）；
  - `skills`：与 `GET /api/me/skills` 相同的生效技能包（`name`/`description`/`version`/`sha256`/`size_bytes`/`source`）；
  - `models`：当前可调用的启用**对话**模型（`kind=chat`，按角色可见性 OR 资源级授权过滤；不含 embedding 模型，不暴露 `upstream_url`），每项 `{"name","display_name","provider","upstream_model"}`；
  - `client_version`：`{"min_supported_version","stable","canary"}`——组织最低支持版本（未设置或已清空为 `null`）与当前 serving 的正式/灰度发布元数据（`version`/`notes`/`download_url`/`sha256`，无则 `null`；草稿与退役发布不出现）。设备按自身 id 的灰度分桶仍由 `POST /api/devices/heartbeat` 评估。
- 服务令牌调用返回其角色可见的生效内容（无个人预设/技能绑定时为 `preset=null`、`skills=[]`）；服务令牌与管理接口隔离不变（`/api/service-accounts` 等仍 401，令牌吊销后本接口立即 401）。本接口不写审计，只按既有令牌校验刷新 PAT/服务令牌的 `last_used_at`。
- 新增模块 `control_plane/me_bootstrap_api.py`（控制面 57 个模块）；无新 migration（schema 仍为 v27）、无新权限；对外 OpenAPI 文档同步新增 `/me/bootstrap` 路径（共 12 个路径）。

```bash
curl -sS https://<地址>/api/me/bootstrap -H "Authorization: Bearer <PAT 或会话令牌或服务令牌>"
```

### 7.18 服务令牌作用域细分与 NDJSON 审计导出（V1.2 C5）

**服务令牌作用域**：`POST /api/service-accounts/{id}/tokens` 新增可选字段 `scopes`（非空子集，未知值 400；缺省 `["agent.use"]`，存量令牌行为不变；多个 scope 去重并按目录序返回）：

| 作用域 | 能调用的面 | 不能调用的面 |
|---|---|---|
| `agent.use`（默认） | 网关全量：`/v1/models`、`/v1/chat/completions`、上下文检索、`/me/preset`、`/me/skills`、`/me/bootstrap`、MCP 代理与平台 MCP 端点 | 管理面（审计三接口除外——仍需 `console.read`） |
| `agent.read` | 网关只读：`GET /v1/models`、`GET /api/me/bootstrap`、`GET /api/me/preset`、`GET /api/me/skills`（含下载）、`GET /api/context/sources`、`POST /api/context/sources/{id}/retrieve`、`GET /api/context/tools` | `POST /v1/chat/completions`（401）、MCP 工具调用与平台 MCP 端点、管理面 |
| `console.read` | 管理面审计三接口：`GET /api/audit/search`、`GET /api/audit/integrity`、`GET /api/audit/export`（需账号角色含 `audit.view`，如 `auditor`/`org_admin`） | 其余全部管理面接口、网关推理与 MCP |

- 三面仍统一受账号角色 RBAC 限制（`agent.read` 持有者角色仍需含 `agent.use` 权限）；停用账号/吊销/过期令牌一律 fail closed；令牌校验照常刷新 `last_used_at`。
- 控制台「服务账号」页签发表单新增「作用域」三选一下拉，令牌列表作用域列不变。

**NDJSON 审计导出** `GET /api/audit/export`（会话或 `console.read` 服务令牌，需 `audit.view`；非平台管理员传他组织 `org_id` 403）：

- 查询参数与 `GET /api/audit/search` 相同（`actor_id`/`org_id`/`action`/`start`/`end`）外加 `max_rows`（默认 1000，1–10000，越界 400）；
- 响应 `application/x-ndjson`，**按哈希链插入顺序逐行**（与 `verify_chain` 校验顺序一致）：每行一个 JSON 对象，字段 `id`/`ts`/`actor_id`/`org_id`/`action`/`target`/`detail`（已解析对象）/`prev_hash`/`hash`——SIEM/归档方可逐行重算 `hash = SHA256(canonical(fields) + prev_hash)` 与上一行 `hash` 比对，离线复核整条链；
- 响应头 `X-Audit-Export-Count` 为导出行数；导出动作本身计入审计（`audit.export`，detail 含行数与过滤条件），且发生在取数之后——本次导出不含该事件本身；
- 控制台「审计日志」页新增「导出 NDJSON」按钮（按当前事件类型过滤下载 `audit-events.ndjson`）。

无新 migration（schema 仍为 v27）、无新权限；`GET /api/audit/search`、`GET /api/audit/integrity` 额外接受 `console.read` 服务令牌，会话行为不变。

```bash
# 签发管理面审计令牌（账号需已挂 auditor 等含 audit.view 的角色）
curl -sS https://<地址>/api/service-accounts/<id>/tokens -H "Authorization: Bearer <会话>" \
  -H "Content-Type: application/json" \
  -d '{"name":"siem-export","scopes":["console.read"],"expires_in_days":30}'
# 用该令牌导出全链 NDJSON（行序=链序，可逐行验哈希）
curl -sS https://<地址>/api/audit/export -H "Authorization: Bearer eap_svc_…" -o audit-events.ndjson
```

### 7.19 文档管理增强：预览分页、批量导入与按文档重建（V1.2 C6）

**文档预览/分页**：`GET /api/context-sources/{id}/documents/{document_id}/preview`（需该源 manage 权限；非 builtin 源 400、文档不存在 404）：

- 查询参数 `offset`（默认 0，≥0）与 `limit`（默认 2000，1–5000，越界 422）；
- 响应在文档条目（`id`/`title`/`char_count`/`chunk_count`/`semantic_chunks`/…）之上追加 `offset`、`limit`、`total_chars`、`text`、`has_more`、`next_offset`（无更多时为 `null`；`offset` 超过末尾返回空 `text` 且 `offset=total_chars`）；
- 文档正文自 migration v28 起持久化在 `kb_documents.content`（入库时写入归一化正文）；**存量文档**（v28 之前入库、`content` 为空）预览时按分块顺序回拼（去重叠）兜底，`total_chars` 以回拼结果为准。

**文档列表分页**：`GET /api/context-sources/{id}/documents` 新增可选 `offset`（默认 0）与 `limit`（1–500，缺省返回全部），响应追加 `total`/`offset`/`limit`（`documents` 仍为数组）。

**批量导入**：`POST /api/context-sources/{id}/documents/import-batch`，请求体 `{"files":[{"filename","content_base64","title"?}, …]}`：

- 单批 1–20 个文件、解码后合计 ≤10 MB（越界 400/413）；逐文件同 `POST …/documents/import` 的校验与入库逻辑（`.docx`/`.md`/`.markdown`/`.txt`，单文件 ≤5 MB）；
- **逐项容错**：单个文件失败不中断其余文件；响应 `{source_id,total,succeeded,failed,results:[…]}`，成功项 `ok:true` 并带 `document_id/title/filename/format/char_count/chunk_count/replaced/semantic_chunks/semantic_dim/semantic_model/semantic_error`，失败项 `ok:false,filename,error`；
- 同批内/跨批同标题按覆盖处理（`replaced:true`）；
- 权限同单文件导入（模块权限或 B8 该源 manage 授权）；审计 `context_source.document.import_batch`（detail 含总数/成功/失败/文件名，不含正文）。

**按文档重建语义向量**：`POST /api/context-sources/{id}/documents/{document_id}/reindex`：

- 仅对该文档的分块重算并写入语义向量（其余文档不动），先算后写、上游失败 502 不改旧向量；无启用的 `kind=embedding` 模型 400；文档不在该源 404；
- 响应 `{source_id,document_id,chunks,semantic_chunks,semantic_dim,semantic_model}`；审计 `context_source.document.reindex`。

控制台：上下文服务「文档」面板新增「预览」（内嵌分页预览，上一页/下一页/关闭）与行内「重建语义」按钮；导入按钮支持多选（多选时走批量导入并汇总成功/失败）。

升级：migration v28 追加 `kb_documents.content` 列（默认空串），无新权限；存量文档预览自动按分块回拼，其他行为不变。

---

## 8. 交付验收清单（逐项打勾，双方签字）

| # | 验收项 | 通过标准 | 结果 |
|---|---|---|---|
| 1 | 发行包完整性 | `shasum -a 256 -c` 输出 OK | ☐ |
| 2 | 容器栈状态 | `docker compose ps` 两容器 Up，control-plane `(healthy)` | ☐ |
| 3 | 健康检查 | `curl -s https://<地址>/api/health` 返回 `status:ok`、`version:0.21.0`、不含数据库路径 | ☐ |
| 4 | HTTPS 生效 | 域名部署证书链有效；自签部署客户端无告警 | ☐ |
| 5 | 强制改密门 | 首次登录出现改密页；改密前业务 API 返回 403 | ☐ |
| 6 | 一次性密码作废 | 交接后旧密码登录返回 401 | ☐ |
| 7 | 登录锁定 | 连续 5 次错误密码后第 6 次返回 429（15 分钟后自动解锁） | ☐ |
| 8 | 备份可用 | `docker compose exec -T control-plane python /app/backup.py /var/lib/linggen/backups` 输出 `integrity: ok` | ☐ |
| 9 | 指标暴露 | `curl -s https://<地址>/api/metrics | grep eap_build_info` 有输出（未关闭 metrics 时） | ☐ |
| 10 | 重启不丢数据 | `docker compose restart` 后管理员登录仍正常（数据库在卷中） | ☐ |
| 11 | 密钥移交 | `EAP_CREDENTIAL_ENCRYPTION_KEY` 已存入客户密钥管理系统，交付方不留副本 | ☐ |
| 12 | 模型网关可用（V1.1） | 控制台登记凭证 + 模型后，`/api/v1/models` 列出该模型；`/api/v1/chat/completions` 返回厂商响应；用量报表出现计量；停用后返回 404 | ☐ |
| 13 | 个人接入（V1.1 增量） | 员工账号在「个人接入」生成 PAT → 用 PAT 调 `/api/v1/models` 返回 200；吊销后同令牌返回 401；登记个人模型账号后调用（用量记录 `credential_id` 为个人凭证 `ucred_…`），禁用个人凭证后回退组织池 | ☐ |
| 14 | 上下文服务（V1.1 增量） | 管理员在「上下文服务」登记知识源（含密钥）与 MCP 工具 → 员工用 PAT 调 `GET /api/context/sources` 可见、`POST /api/context/sources/{id}/retrieve` 返回 `hits`（上游收到解密后的密钥）；审计 `context.retrieve` 无查询原文；停用或不可见返回 404；`GET /api/context/tools` 列出可见 MCP 工具 | ☐ |
| 15 | Agent 预设模板（V1.1 增量） | 管理员在「预设模板」登记预设（提示词 + 默认模型 + 技能 + 工具 + 配额引用）并指派给团队 → 该团队**新建**员工用 PAT 调 `GET /api/me/preset` 立即返回该预设（`resolved_from.target_type=team`）；给该员工单独指派其它预设后改为用户绑定；停用预设后回落团队/上级团队或返回 `preset:null` | ☐ |
| 16 | 技能包管理（V1.1 增量） | 管理员在「技能包」上传 SKILL.md 技能包 ZIP → 绑定到预设或用户 → 目标员工（PAT）调 `GET /api/me/skills` 可见（含版本与 sha256）、`GET /api/me/skills/{name}/download` 拿到 ZIP（`X-Skill-Sha256` 与内容一致）；传入新版后下载变为新版本、回滚后恢复；停用或未绑定返回 404；非法 ZIP（缺 SKILL.md/越界路径/超大）返回 400/413 | ☐ |
| 17 | 企业目录（LDAP/AD）登录（V1.1 增量） | `.env` 配好 `EAP_LDAP_*` 后，`GET /api/auth/methods` 显示 `ldap:true`；管理台登录页「企业目录（LDAP/AD）」用 AD 账号密码登录成功，首次登录自动建号并授予 `EAP_LDAP_ROLE_MAP` 对应角色或默认角色；错误密码 401 并计入锁定（5 次 → 429）；目录不可达 503 | ☐ |
| 18 | 两步验证 TOTP（V1.1 增量） | 在「个人接入 → 两步验证（TOTP）」生成密钥并用验证器扫码/手输，输入动态码确认启用；退出后登录（本地或目录）不填 `otp` → 401 `invalid or missing TOTP code`，填当前动态码 → 成功，同一动态码立即重放 → 401；用动态码可停用 | ☐ |
| 19 | 客户端版本治理（V1.1 增量） | 管理员在「客户端版本」登记 `0.3.1` 发布并设为正式版；设备心跳 `POST /api/devices/heartbeat {"version":"0.2.0"}` 返回 `target_version:0.3.1`、`update_available:true`；设最低支持版本 `0.3.0` 后该设备 `upgrade_required:true` 且任务拉取 403，升级上报 `0.3.1` 后恢复；灰度版仅命中对应比例设备，退役灰度或把旧版重新设为正式版即回滚；版本看板按版本统计设备数与低于最低版本数 | ☐ |
| 20 | MCP 只读传输代理（V1.1 增量） | 管理员登记 `transport=http` 的 MCP 服务器并带上游令牌、`proxy_mode=read_only` 与 `read_only_tools` 白名单；员工用 PAT 调 `GET /api/context/mcp/{id}/tools` 只看到 `readOnlyHint=true` 或白名单内的工具（标 `readOnlyHint=false` 的一律不出现）；`POST /api/context/mcp/{id}/call` 转发只读工具成功且审计 `mcp.tool_call` 不记参数值，调用写工具 403、未知工具 404；上游收到服务端注入的 Bearer 令牌；`proxy_mode=off` 或 stdio/sse 服务器返回 409；停用或不可见服务器 404 | ☐ |
| 21 | 服务账号 / 对外 API / 平台 MCP 端点（V1.1 增量） | 管理员在「服务账号」页创建服务账号（指派 `user` 角色）并签发 `eap_svc_…` 令牌（明文仅显示一次）；用该令牌调 `GET /api/v1/models` 成功且只看到该角色可见的模型，调 `GET /api/service-accounts` 得 401；吊销令牌或停用服务账号后立即 401；`GET /api/public-api/openapi.json` 无需鉴权返回 OpenAPI 3.1 契约（含 `/v1/models`…`/mcp` 共 12 个路径）；「对外 API」页展示端点表与 curl 示例；`POST /api/mcp` 依次完成 `initialize`（返回协议版本与 `serverInfo`）、`tools/list`（5 个工具）、`tools/call` 的 `list_models` / `list_context_sources` / `retrieve_context`（经控制面代理并注入上游密钥）/ `get_my_preset`，未知方法返回 `-32601`、未知工具 `-32602`，`notifications/initialized` 返回 202，审计 `mcp_endpoint.call` 不记参数值 | ☐ |
| 22 | 资源级授权（V1.1 增量） | 管理员在「资源授权」页（或 `POST /api/resource-grants`）把某知识源/模型/MCP 服务器（`visible_roles` 限管理员角色）以 `level=access` 授权给普通用户或团队：该用户立即在 `GET /api/context/sources`、`/v1/models`、`/api/context/tools` 看到该资源并可用（检索/调用）；撤销后恢复不可见；团队授权对其子团队成员生效；组织凭证被授予任一授权后仅获授权者可取用（其余用户取到 401/503 池空），取消全部授权或停用凭证后行为恢复；把某预设 `level=manage` 授权给无 `presets.manage` 的用户后，该用户可更新/停用该预设但看不到预设列表、对其它预设仍 403、也不能再转授权；`preset`/`skill` 的 `level=access` 返回 400；审计 `resource_grant.create`/`resource_grant.revoke` | ☐ |
| 23 | 内置向量知识库与预设挂载知识源（V1.1 增量） | 管理员登记 `kind=builtin` 知识源（无需地址）→ 在「上下文服务」页「文档」面板（或 `POST /api/context-sources/{id}/documents`）入库两篇文档（同标题重传为覆盖）→ 普通用户用 PAT 调 `POST /api/context/sources/{id}/retrieve` 按关键词命中对应文档片段（`hits[].source` 为文档标题、`kind=builtin`、`raw.engine=builtin-hashing-vector`），平台 MCP `retrieve_context` 同样可用；删除文档后不再命中；停用或 `visible_roles` 不匹配（且无 B8 授权）一律 404；把 `builtin` 源挂到预设 `context_sources` 并指派团队 → 成员 `GET /api/me/preset` 返回 `preset.context_sources` 与按可见性过滤的 `resolved_context_sources`；引用不存在/跨组织知识源返回 400；审计 `context_source.document.create/delete` 与 `context.retrieve` 不含正文或查询原文 | ☐ |
| 24 | 知识库语义检索（V1.2 C1） | 管理员在「模型目录」登记 `kind=embedding` 模型（上游填 `/embeddings` 地址）并确保该 provider 在凭证池有可用密钥 → 向 builtin 知识源入库文档的响应 `semantic_chunks > 0`（未配置时 `0` 且 `semantic_model=null`，上游失败时文档仍入库并给出 `semantic_error`）→ 用 PAT 调 `POST /api/context/sources/{id}/retrieve`，`raw.engine=hybrid-hashing+embedding`、命中 `hits[].semantic_score` 与 `lexical_score` 按 0.65/0.35 加权成 `score`（同义查询可命中无字面重合的文档）；停用/删除 embedding 模型或上游不可用即退回 `builtin-hashing-vector` 并标注 `semantic_error`；对存量文档执行 `POST /api/context-sources/{id}/reindex` 后 `GET …/documents` 的 `semantic_chunks` 覆盖全部分块，无启用 embedding 模型时 reindex 返回 400；`GET /api/v1/models` 不出现 embedding 条目、以 embedding 模型名调 `/v1/chat/completions` 返回 404；审计 `context_source.document.create` 含 `semantic_chunks`/`semantic_error`、`context_source.reindex` 记账 | ☐ |
| 25 | 多格式文档导入与预设挂载 MCP 服务（V1.2 C2） | 在「上下文服务」内置知识库文档面板或用 `POST /api/context-sources/{id}/documents/import` 导入 `.docx`（含表格，检索命中文本含 `单元格 | 单元格`）、`.md`、`.txt`（GB18030 中文）→ 返回 `format`/`char_count`/`chunk_count` 且标题默认取文件名，重名导入 `replaced:true` 覆盖，`GET …/documents` 与检索可查；不支持的扩展名 / 坏 base64 / 坏 docx / 空文本 400、超 5 MB 413、非 builtin 源 400、无管理权限 403（B8 该源 manage 授权可放行）；审计 `context_source.document.import` 不含正文。管理员建两个 MCP 服务（其一限定 org_admin 可见）→ `POST /api/presets` 传 `mcp_servers` 成功，未知 id / 跨组织 id / 21 个不同 id 均 400，重复 id 去重；将预设绑定到 user 角色用户 → `GET /api/me/preset` 与平台 MCP `get_my_preset` 返回 `preset.mcp_servers` 原文与 `resolved_mcp_servers`（仅启用且可见/有 B8 access 授权的服务，字段 id/name/transport/endpoint/proxy_mode），停用或 B8 授权后列表相应变化；可用 `POST /api/presets/{id}` 改/清空列表 | ☐ |
| 26 | 资源级授权增强（V1.2 C3） | 用 `POST /api/resource-grants` 给某受限模型/知识源以 `level=access` 授予普通用户并带 `expires_at`（如 `2099-01-01T08:00:00+08:00`）→ 响应 `grant.expires_at` 归一化为 `2099-01-01T00:00:00Z`、`expired:false`，该用户在 `/v1/models` 可见并可检索；传过去时间/无时区时间/非法串均 400；把库中 `expires_at` 改为过去时间后该用户立刻不可见该模型，且 `GET /api/resource-grants` 列表仍返回该条并标 `expired:true`；凭证授权全部过期后非授权用户可取回组织凭证（退出白名单）。用仅含 `context.manage` 自定义角色的用户创建知识源 → 库中 `created_by` 为该用户；移除其 `context.manage` 后不能再新建（403）但仍可修改自己创建的知识源（200），其他普通用户 403；管理员创建的模型/预设/技能包/MCP 服务器/凭证 `created_by` 均为创建者。控制台模型目录/预设模板/上下文服务行内点「授权」打开内嵌授权面板完成授予与撤销并显示到期/已过期；`POST /api/resource-grants` 的审计 `detail.expires_at` 为归一化值 | ☐ |
| 27 | 客户端同步包（V1.2 C4） | 用 PAT（或会话/服务令牌；无 `agent.use` 的审计角色 403、无令牌 401）调 `GET /api/me/bootstrap` 一次得到 `subject`（`id`/`name`/`org_id`/`idp`/`role_ids`）、`preset` 与 `resolved_context_sources`/`resolved_mcp_servers`/`resolved_from`（与 `GET /api/me/preset` 完全一致）、`skills`（与 `GET /api/me/skills` 一致）、`models`（仅启用 `kind=chat` 且角色可见或有资源授权；不含 embedding、不含 `upstream_url`）、`client_version`（`min_supported_version` + 当前 `stable`/`canary` 发布，草稿不出现）；无生效预设的用户/服务令牌得到 `preset:null`、`resolved_*:[]`、`skills:[]`；修改预设、停用模型、切换灰度/正式发布、清空最低版本后立即反映；跨组织账号看不到本组织资源；服务令牌吊销后 401 | ☐ |
| 28 | 服务令牌作用域与审计导出（V1.2 C5） | 建服务账号挂 `auditor` 角色，`POST /api/service-accounts/{id}/tokens` 带 `scopes:["console.read"]` 签发令牌（未知/空 scopes 400，默认 `["agent.use"]`）→ 该令牌调 `GET /api/audit/search`、`GET /api/audit/integrity` 200，`GET /api/audit/export` 返回 `application/x-ndjson`：逐行 JSON 含 `id/ts/actor_id/org_id/action/target/detail/prev_hash/hash`、行序与哈希链一致（每行 `prev_hash` 等于上一行 `hash`、首行为全零 genesis）、每行 `hash` 可离线重算复核，`X-Audit-Export-Count` 等于行数，`action` 过滤与 `max_rows`（1-10000，越界 400）生效，导出本身计入审计 `audit.export`；仅 `agent.use` 的令牌对三个审计接口 401、`console.read` 但无 `audit.view` 角色 403、非平台管理员指定他组织 403；另签 `scopes:["agent.read"]` 令牌 → `GET /v1/models`、`GET /api/me/bootstrap`、`/api/me/preset`、`/api/me/skills`、`POST /api/context/sources/{id}/retrieve` 均 200，`POST /v1/chat/completions` 401、管理面（如 `/api/service-accounts`）401；控制台服务账号页签发可选作用域、审计页可导出 NDJSON | ☐ |
| 29 | 文档管理增强（V1.2 C6） | 入库长文档（超过 2000 字）后调 `GET /api/context-sources/{id}/documents/{doc_id}/preview` 默认窗口为 2000 字符（`limit:2000`），`has_more:true` 时 `next_offset` 指向下一页；带 `offset=next_offset&limit=…` 取到下一页，末页 `has_more:false`、`next_offset:null`，`offset` 超末尾返回空 `text` 且 `offset=total_chars`；`limit` 超过 5000 或 `offset` 为负 422、未知文档 404、非 builtin 源 400、无管理权限 403；把库中该文档 `content` 置空（模拟存量文档）后预览仍返回按分块回拼的正文；`GET …/documents?offset=1&limit=1` 返回 `total`/`offset`/`limit` 且 `documents` 为 1 条，`limit=0` 422。`POST …/documents/import-batch` 提交混合批次（有效 txt + 不支持的 .pdf + 坏 base64）→ 200 且 `succeeded=2`/`failed=2`，失败项 `ok:false` 带 `error`、成功项带 `document_id`/`format`，检索可命中新导入文档；再导同标题 → `replaced:true`；空 `files` 400、21 个文件 400、合计超 10 MB 413、无管理权限 403、B8 该源 manage 授权放行；审计 `context_source.document.import_batch`。登记 `kind=embedding` 模型后对知识源内**一篇**文档 `POST …/documents/{doc_id}/reindex` → 200 且 `semantic_chunks==chunks`、`semantic_dim`/`semantic_model` 正确；`GET …/documents` 中该文档 `semantic_chunks>0` 而其它文档仍为 0 → 检索该文档命中带 `semantic_score`、未重建文档 `semantic_score:null`；上游失败 502 且旧向量仍可检索；无启用 embedding 模型 400；未知文档 404；无权限/跨组织 403/404；审计 `context_source.document.reindex`。控制台文档面板可「预览」翻页（上一页/下一页/关闭）、行内「重建语义」、多选文件批量导入并显示成功/失败汇总 | ☐ |

---

## 9. 日常运维（移交客户）

### 9.1 备份与恢复

```bash
# 手动备份（在线、原子快照、自带完整性校验）
docker compose exec -T control-plane python /app/backup.py /var/lib/linggen/backups --keep 7

# 恢复：停栈 → 拷回 → 起栈
docker compose down
docker cp <backup>.db linggen-enterprise-server-control-plane-1:/var/lib/linggen/control_plane.db
docker compose up -d
```

systemd 客户机可启用发行包内定时器（每日 03:00，保留 7 份）：

```bash
sudo cp linggen-backup.service linggen-backup.timer /etc/systemd/system/
sudo systemctl enable --now linggen-backup.timer
```

### 9.2 升级

```bash
tar -xzf LingGenAI-Enterprise-Server-<新版本>.tar.gz -C <新目录>
cd <新目录>/deploy/server && cp <旧部署>/.env .
docker compose up -d --build     # schema migration 启动时自动按版本应用
```

升级前先做一次手动备份；`caddy-data` 卷不动则自签信任持续有效。
从 v0.4.0 升级到 v0.5.x：启动时自动应用 migration v13（模型目录）与 v14（可见角色/目录单价），追加式变更，无需手工迁移。自 0.5.1 起管理台静态资源带缓存策略（index.html 每次回源校验、/assets/* 长期缓存且缺失即 404），升级后不会再被旧页面指向已删除的旧资源；若浏览器里仍残留旧页面，强刷一次（⌘⇧R）即可。
从 v0.5.x 升级到 v0.6.0：自动应用 migration v15（`personal_access_tokens`、`user_credentials`，并重建 `usage_records` 让 `credential_id` 兼容个人/组织两类凭证 id），既有数据保留。
从 v0.6.x 升级到 v0.7.0：自动应用 migration v16（`context_sources`、`mcp_servers` 两张追加表），并自动补 `context.manage` 权限（`platform_admin`/`org_admin` 获得），既有数据保留。
从 v0.7.x 升级到 v0.8.0：自动应用 migration v17（`agent_presets`、`agent_preset_assignments` 两张追加表），并自动补 `presets.manage` 权限（`platform_admin`/`org_admin` 获得），既有数据保留。
从 v0.8.x 升级到 v0.9.0：自动应用 migration v18（`skill_packages`、`skill_versions`、`skill_assignments` 三张追加表），并自动补 `skills.manage` 权限（`platform_admin`/`org_admin` 获得），既有数据保留。
从 v0.9.x 升级到 v0.10.0：自动应用 migration v19（`user_totp` 追加表），无新权限；LDAP 为可选配置，不配置时行为与 0.9.0 完全一致，既有数据保留。
从 v0.10.x 升级到 v0.11.0：自动应用 migration v20（`devices` 追加 `client_version` / `client_version_seen_at` 列；新增 `client_releases`、`client_version_policies` 表），并自动补 `clients.manage` 权限（`platform_admin`/`org_admin` 获得），既有数据保留。
从 v0.11.x 升级到 v0.12.0：自动应用 migration v21（`mcp_servers` 追加 `proxy_mode`（默认 `off`，仅目录）/`secret_ciphertext`/`key_hint`/`read_only_tools`/`use_count`/`last_used_at` 列），无新权限；既有 MCP 服务器保持仅目录，行为不变。
从 v0.12.x 升级到 v0.13.0：自动应用 migration v22（新增 `service_accounts`、`service_account_roles`、`service_tokens` 表），并自动补 `service_accounts.manage` 权限（`platform_admin`/`org_admin` 获得），既有数据保留。
从 v0.13.x 升级到 v0.14.0：自动应用 migration v23（新增 `resource_grants` 表），无新权限；存量资源在没有任何授权记录时行为不变（仍按角色可见性 / 组织共享凭证池）。
从 v0.14.x 升级到 v0.15.0：自动应用 migration v24（新增 `kb_documents`、`kb_chunks` 表，并给 `agent_presets` 增加 `context_sources` 列，存量预设默认 `[]`），无新权限；既有外部检索源不受影响，新增知识源类型 `builtin`。
从 v0.15.x 升级到 v0.16.0：自动应用 migration v25（`models.kind` 默认 `'chat'`；`kb_chunks` 增 `semantic_embedding`/`semantic_dim`/`semantic_model`），无新权限；存量模型全部视为对话模型，存量知识库分块无缩放向量时维持纯词汇检索，登记 `kind=embedding` 模型后可对知识源执行 reindex。
从 v0.16.x 升级到 v0.17.0：自动应用 migration v26（`agent_presets` 增 `mcp_servers` 列，默认 `[]`），无新权限；存量预设未挂载 MCP 服务，`/me/preset` 的 `resolved_mcp_servers` 为 `[]`。
从 v0.17.x 升级到 v0.18.0：自动应用 migration v27（`resource_grants` 增 `expires_at` 列；`agent_presets`/`skill_packages`/`context_sources`/`mcp_servers`/`models`/`credentials` 增 `created_by` 列），无新权限；存量授权无到期时间（永久），存量资源无归属（行为不变）。
从 v0.18.x 升级到 v0.19.0：无新 migration（schema 仍为 v27）、无新权限；新增只读接口 `GET /api/me/bootstrap`（客户端同步包），既有接口行为不变。
从 v0.19.x 升级到 v0.20.0：无新 migration（schema 仍为 v27）、无新权限；`POST /api/service-accounts/{id}/tokens` 新增可选 `scopes`（默认 `["agent.use"]`，存量令牌行为不变），新增 `GET /api/audit/export`（NDJSON，需 `audit.view`），`GET /api/audit/search`、`GET /api/audit/integrity` 额外接受 `console.read` 作用域的服务令牌（会话行为不变）。

从 v0.20.x 升级到 v0.21.0：自动应用 migration v28（`kb_documents` 追加 `content` 列，默认空串），无新权限；存量文档正文为空的在预览时按分块顺序回拼兜底，`GET /api/context-sources/{id}/documents` 响应新增 `total`/`offset`/`limit` 字段（`documents` 数组不变），新增 `GET …/documents/{document_id}/preview`、`POST …/documents/import-batch`、`POST …/documents/{document_id}/reindex` 三个接口，既有接口行为不变。
### 9.3 迁移主机

停栈 → 备份 → 新机解压发行包 → `.env` 原样拷贝（密钥必须同值，否则旧凭据不可解）→ 恢复数据库 → 起栈。

### 9.4 日志与监控

```bash
docker compose logs -f control-plane     # JSON 访问日志 + 运行日志
curl -s https://<地址>/api/metrics       # Prometheus 文本格式（eap_* 前缀，基数有界）
```

Prometheus 抓取示例：`scrape_configs` 指向 `https://<地址>/api/metrics`。不希望暴露指标时设 `EAP_METRICS_ENABLED=false`。

---

## 10. 安全基线（交付时向客户说明）

- control-plane **不映射宿主机端口**，唯一入口是 Caddy TLS 边缘；跨站请求（`Sec-Fetch-Site: cross-site`）在边缘直接 403。
- 容器内进程以非 root（uid 10001）运行。
- 本地登录失败 5 次锁定 15 分钟（未知账号同样计数，防用户名枚举）。
- CORS 默认关闭；多域名控制台需显式 `EAP_ALLOWED_ORIGINS` 白名单。
- `/health` 不泄露内部路径；`.env` 权限 600；一次性密码不落盘。
- PAT 只对模型网关有效（管理接口仅接受交互式会话）；库里只存 SHA-256 摘要，到期/吊销/员工停用即失效；个人凭证与组织凭证池同样 Fernet 加密，仅留末四位提示。
- 密钥与密码一律不进聊天、邮件、文档；客户侧走密钥管理系统/密码管理器。

---

## 11. 故障排查

| 症状 | 定位 | 处置 |
|---|---|---|
| `docker compose ps` 显示 restarting | `docker compose logs control-plane` 看首行 traceback | 常见：`.env` 缺 `EAP_CREDENTIAL_ENCRYPTION_KEY` |
| build 时 `pull python:3.12-slim` 超时 | 网络不通 Docker Hub | §4.1 镜像源或 `docker save/load` 离线导入 |
| build 报 `COPY apps/console/dist: not found` | 发行包不完整或目录被挪 | 重新解压官方 tarball 并过 sha256 校验 |
| control-plane 一直 unhealthy | `docker compose logs control-plane`；`docker compose exec -T control-plane curl -sf localhost:8000/health` | 数据库卷权限/磁盘满；修复后 `docker compose restart control-plane` |
| 浏览器证书告警 | 域名→DNS/80 端口；自签→根证书未装 | §6；Firefox 需单独导入 |
| 登录 429 | 锁定保护触发 | 等 15 分钟或管理员重置（本期通过数据库/重启进程不解除，属预期设计） |
| 升级后数据"丢了" | 检查是否在新目录起栈、`eap-data` 卷属新 project | 同目录升级，或按 §8.3 迁移流程走 |

---

## 12. 版本与支持

- 本手册对应 **server v0.21.0**（发行包大小与 sha256 见 Release 资产 `LingGenAI-Enterprise-Server-0.21.0.tar.gz` 及同名 `.sha256`）。
- 版本线说明：server 版本（0.19.x）与桌面客户端版本（0.3.x）独立演进，互不绑定。V1.1 起控制面内置企业模型网关（见 §7）、上下文服务（§7.5）、Agent 预设模板（§7.6）、技能包管理（§7.7）、企业目录登录与两步验证（§7.8）、客户端版本治理（§7.9）、MCP 只读传输代理（§7.10）、服务账号 / 对外 OpenAPI / 平台 MCP 端点（§7.11）、资源级授权（§7.12）、内置向量知识库与预设挂载知识源（§7.13）、知识库语义检索（§7.14）、多格式文档导入与预设挂载 MCP 服务（§7.15）、资源级授权增强（§7.16）、客户端同步包（§7.17）、服务令牌作用域与审计导出（§7.18）、文档管理增强（§7.19）。
- V1 边界（不承诺）：单机单副本、SQLite、本地账号密码；V2 路线含 PostgreSQL、多副本、SSO/MFA、租户计费。

交付完成后建议归档：验收清单签字件、根证书副本、备份策略确认，随项目档案保存。
