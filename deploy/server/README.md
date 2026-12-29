# LingGenAI Enterprise Server — V1 私有化单节点部署

`deploy/server/` 把管理台（React console）+ 控制面（FastAPI + SQLite）打包成一个可在企业服务器或云端运行的完整产品：

```
            ┌────────────────────────── 容器：console (Caddy) ─────────────────────────┐
 80 / 443 → │  TLS 终止 + 安全响应头 + SPA 静态文件 + /api/* 反向代理                    │
            └────────────────────────────────┬─────────────────────────────────────────┘
                                             │ 内部网络（未对外发布端口）
                                            ┌▼───────────────┐
                                            │ control-plane  │ :8000 (仅 expose)
                                            │ FastAPI+SQLite │ /var/lib/linggen (卷)
                                            └────────────────┘
```

- **单一对外入口**：只有 80/443 发布在 `console` 容器上；控制面 `8000` 不映射到宿主机。
- **持久化**：命名卷 `eap-data` 挂 `/var/lib/linggen`（SQLite 数据库、初始密码交接文件）。
- **镜像精简**：控制面镜像只含 FastAPI/uvicorn/PyJWT/cryptography，不含桌面运行时与 Chromium。

## 文件一览

| 文件 | 用途 |
| --- | --- |
| `docker-compose.yml` | 单节点编排：control-plane + console 两个服务 |
| `Dockerfile.control-plane` | 控制面 slim 镜像（含 `backup.py`） |
| `Dockerfile.console` | Caddy 边缘镜像（内嵌 console 构建产物 + TLS Caddyfile） |
| `Caddyfile.tls` | 默认 TLS 入口（自动证书；`localhost` 用自签证书） |
| `Caddyfile.plain` | 纯 HTTP 入口（前置 LB 终止 TLS 时用） |
| `backup.py` | SQLite 在线热备（online backup API + 完整性校验 + 保留 N 份） |
| `.env.example` | 环境变量模板（复制为 `.env` 后填写） |

## 快速开始

前置：Docker 20+ / docker compose v2；本仓库代码。

> **网络受限环境**：Docker Hub 直连超时时，先经镜像源拉取基础镜像再构建：
> ```bash
> docker pull docker.m.daocloud.io/library/python:3.12-slim && docker tag docker.m.daocloud.io/library/python:3.12-slim python:3.12-slim
> docker pull docker.m.daocloud.io/library/caddy:2-alpine && docker tag docker.m.daocloud.io/library/caddy:2-alpine caddy:2-alpine
> ```

```bash
cd deploy/server
cp .env.example .env

# 1. 生成必填的凭证池加密密钥
python3 -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
#    填入 .env 的 EAP_CREDENTIAL_ENCRYPTION_KEY

# 2. 构建管理台静态产物（如需自定义 console）
#    在仓库根目录: pnpm --dir apps/console run build

# 3. 起服务（80/443 需要权限，可先用高位端口：HTTP_PORT=8080 HTTPS_PORT=8443）
docker compose up -d --build

# 4. 首次管理员：不设 EAP_BOOTSTRAP_ADMIN_PASSWORD 时，一次性密码打印在日志里
docker compose logs control-plane | grep 一次性密码
#    登录 https://<主机名>/ → 按提示强制修改初始密码后才能使用管理台
```

### 自签证书信任（内网/localhost 部署）

`SITE_ADDRESS` 不是公网域名时，Caddy 用内置本地 CA 签发自签证书，浏览器首次会拒绝。把根证书装入客户端信任链一次即可（根证书持久在 `caddy-data` 卷中，容器重建不变）：

```bash
# 导出根证书（在部署机或任一能访问 Docker 的机器）
docker compose exec -T console cat /data/caddy/pki/authorities/local/root.crt > caddy-local-root.crt
# macOS：装入当前用户钥匙串并信任（Safari/Chrome 即生效）
security add-trusted-cert -r trustRoot -p ssl -k ~/Library/Keychains/login.keychain-db caddy-local-root.crt
```

Linux 客户端：`cp caddy-local-root.crt /usr/local/share/ca-certificates/ && update-ca-certificates`。
Firefox 自带独立信任库，需在 设置→隐私与安全→证书→导入 中单独导入。生产环境应设 `SITE_ADDRESS=<域名>` 走 ACME 自动签发公网证书。

### 同一台机器上的桌面客户端登录（连不上控制面时）

桌面客户端登录走的是**控制面 API**（不是管理台网页），登录对话框默认地址是
`http://127.0.0.1:18080/api`。本 compose 默认只发布 console 的 80/443（自签证书，桌面客户端会拒绝不受信任的证书），控制面留在内网，所以单机演示常读到“无法连接控制面”。

最省事的做法：用可选 override 加一层**仅回环**的明文边缘（复用的就是 `Caddyfile.plain`，它剥离 `/api` 前缀后转发到 `control-plane:8000`，与 TLS 边缘同一套规则）：

```bash
cd deploy/server
docker compose -f docker-compose.yml -f docker-compose.local-api.yml up -d
curl http://127.0.0.1:18080/api/health   # {"status":"ok",...}
```

客户端控制面地址保持默认 `http://127.0.0.1:18080/api` 即可（组织填 `默认组织`，账号密码与管理台相同）。该端口只监听 127.0.0.1，其它机器无法访问。

要走与生产一致的 TLS 边缘：先按上一节把 `caddy-local-root.crt` 装入本机钥匙串并信任，客户端控制面地址填 `https://localhost:8443/api`。

## 企业模型网关（V1.1）

控制面内置 OpenAI 兼容的企业模型网关（与主应用同进程、同数据库，经 Caddy 同源暴露在 `/api/v1/*`）：

| 端点 | 用途 |
| --- | --- |
| `GET /api/v1/models` | 模型目录分发接口：列出当前组织**已启用**的模型（Bearer 会话令牌，需 `agent.use` 权限） |
| `POST /api/v1/chat/completions` | 对话转发：`model` 取「模型目录」登记的模型名；`stream: true` 以 SSE 透传 |

调用链路：会话鉴权 → License → `agent.use` → 按组织解析目录条目（仅 active；停用模型 404）→ 日/月配额（超限可拦截，或按策略降级到目录中另一模型）→ 并发上限 → 按条目 Provider 从凭证池取密钥 → 转发到条目上游地址并把 `model` 改写为「上游模型 ID」→ 计量（流式取末包 `usage`；无 usage 记 estimated）→ 返回。

配置流程（管理台 → 资源管理）：

1. 「凭证池」添加 Provider 凭证（如 Provider=`deepseek`，密钥=`sk-...`）
2. 「模型目录」登记模型条目：模型名（网关别名，如 `deepseek-chat`）、Provider（决定用哪组凭证）、上游地址（完整 chat-completions URL，如 `https://api.deepseek.com/v1/chat/completions`）、上游模型 ID（留空则同名）、显示名
3. 客户端以会话令牌调用：

```bash
# 模型清单（分发）
curl -sS https://<主机名>/api/v1/models -H "Authorization: Bearer $EAP_TOKEN"

# 非流式
curl -sS https://<主机名>/api/v1/chat/completions \
  -H "Authorization: Bearer $EAP_TOKEN" -H "Content-Type: application/json" \
  -d '{"model":"deepseek-chat","messages":[{"role":"user","content":"hello"}]}'

# 流式（SSE）
curl -sS -N https://<主机名>/api/v1/chat/completions \
  -H "Authorization: Bearer $EAP_TOKEN" -H "Content-Type: application/json" \
  -d '{"model":"deepseek-chat","stream":true,"messages":[{"role":"user","content":"hello"}]}'
```

- 权限：`models.manage` 管理「模型目录」（`platform_admin` / `org_admin` 内置拥有）；`agent.use` 调用网关（内置角色 `user` 即有）。
- 停用（`disabled`）的模型既不出现在 `/v1/models`，调用也返回 404，不消耗凭证。
- 模型目录条目按组织隔离：组织 A 的目录对组织 B 不可见、不可调用。
- **可见角色（可选）**：条目设置 `visible_roles`（角色 id 或角色名，如 `user`、`org_admin`、自建角色名）后，只有持有这些角色的用户能在 `/v1/models` 看到并调用该模型；留空 = 全组织可见。降级目标模型对调用者不可见时按配置错误拒绝（500）。
- **目录单价（可选）**：条目可设 `input_price_per_1k` / `output_price_per_1k`（每 1K tokens，须成对设置，同为 0 或正数；置空清除）。用量报表优先用本组织目录单价计费，未设时回退到平台 `model_rates`；两者都无则列入 `unrated_models`。

## 登录即用：企业模型自动接入（V1.2 增量）

员工在桌面端登录后**不需要自己配 provider**：登录成功后桌面端会自动调一次 `hermes enterprise sync`，从 `GET /api/me/bootstrap` 取当前员工可见的 chat 模型，写进本机 `config.yaml` 的 `providers.linggen-enterprise`（`base_url` 指向 `<控制面>/api/v1`），模型随即出现在模型选择器里；登出时自动 `hermes enterprise remove` 撤掉这一行。

- **凭证不落盘**：写入的行只有 `key_cmd`（指向本机 `$HERMES_HOME/bin/enterprise-gateway-token`），每次请求时读取本机登录会话 `$HERMES_HOME/enterprise-auth.json` 打印短期令牌——`config.yaml` 里没有 `api_key` / `key_env`。
- **前置条件**：控制面「模型目录」至少有一个 `kind=chat` 且 `active` 的模型（并在「凭证池」配好对应 Provider 凭证），否则同步返回 `no-models`，本机配置**零写入**。
- 手动等价命令（诊断/脚本里用）：

```bash
# 直接用桌面端的 HERMES_HOME 同步
HERMES_HOME=~/.linggen-agent hermes enterprise sync --json

# 撤掉企业 provider 行
HERMES_HOME=~/.linggen-agent hermes enterprise remove --json
```

`--json` 结果：`{"status":"synced","message":"…","provider":{"key":"linggen-enterprise","label":"企业模型","base_url":"…/api/v1","models":[{"name":"…","display_name":"…"}]},"default_model":null,"default_applied":false}`。`status` 取值：`synced` / `unchanged`（本机配置已是最新）/ `no-models` / `no-session`（无登录会话，非致命，退出码 0）；`remove` 为 `removed` / `unchanged`。

## 个人接入：访问令牌（PAT）与个人模型账号（V1.1 增量）

员工个人 agent 无人值守调用企业模型网关时用 **PAT** 代替登录密码；需要自带模型服务商密钥的员工可在控制台登记 **个人模型账号**。

**访问令牌（PAT）**

- 控制台「个人接入」页（`/access`，需 `agent.use` 权限；内置角色 `user` 即可见）→ 填名称与有效期（1–365 天，默认 90）→ 生成令牌（形如 `eap_pat_…`，**只显示一次**）。
- API：`POST /api/pats`（`{"name":"laptop-agent","expires_in_days":90}`，带会话令牌）返回 `{"id","token","scopes":["agent.use"],"expires_at"}`；`GET /api/pats` 列出本人员牌元数据（不含明文/摘要）；`POST /api/pats/{id}/revoke` 吊销本人令牌。
- 用法：把 `Authorization: Bearer` 换成 PAT 即可调 `/api/v1/models` 与 `/api/v1/chat/completions`；OpenAI SDK 里 `api_key` 填 PAT、`base_url=https://<主机名>/api/v1`。
- 约束：**PAT 只对模型网关有效**，管理接口一律要交互式会话；到期、吊销、员工被禁用后立即 401；配额、用量、审计照常记在该员工名下；库里只存 SHA-256 摘要。
- 审计事件：`pat.create`（名称、作用域、过期时间）、`pat.revoke`。

**个人模型账号（个人凭证优先）**

- 控制台「个人接入」页 →「个人模型账号」填 Provider、标签、密钥保存（`POST /api/me/credentials`；`GET /api/me/credentials` 查看；`POST /api/me/credentials/{id}/status` 启停本人密钥）。
- 网关取密钥顺序：调用者的个人凭证（同 Provider、active、按 LRU）→ 组织凭证池。个人凭证被禁用或没有时自动回退组织池；`usage_records.credential_id` 记录实际使用的密钥（`ucred_…` 个人 / `cred_…` 组织）。
- 密钥同样 Fernet 加密存储，仅展示末四位。审计事件：`user_credential.create`、`user_credential.status`。

```bash
# 登录拿会话令牌后生成 90 天有效的 PAT
curl -sS https://<主机名>/api/pats -H "Authorization: Bearer $EAP_SESSION" -H "Content-Type: application/json" \
  -d '{"name":"laptop-agent","expires_in_days":90}'
# 之后个人 agent 直接用 PAT（无需会话/密码）
curl -sS https://<主机名>/api/v1/models -H "Authorization: Bearer eap_pat_…"
```

## 上下文服务：知识源与 MCP 工具目录（V1.1 增量）

个人 agent 除模型网关外，还可经控制面检索企业知识源、发现 MCP 工具：

**管理面（控制台 → 资源管理 → 上下文服务，`/context`；需 `context.manage`，组织管理员默认拥有）**

- **知识源**：名称、类型（`http` 通用 JSON 检索 / `ragflow` / `dify`）、上游检索地址、上游密钥（可选，Fernet 加密、仅显示末四位）、附加参数（JSON）、可见角色（留空=全组织）。API：`GET /api/context-sources`、`POST /api/context-sources`、`POST /api/context-sources/{id}`（改名称/地址/类型/密钥/可见角色）、`POST /api/context-sources/{id}/status`（`active`/`disabled`）。
  - `ragflow` 需附加参数 `{"dataset_ids":["ds-1"]}`；上游请求体 `{"question","dataset_ids","top_k"}`，命中取 `data.chunks`。
  - `dify` 可带 `{"retrieval_model":{...}}`（自动并入 `top_k`）；命中取 `records[].segment`。
  - `http` 请求体 `{"query","top_k"}`；响应含 `hits`/`results`/`chunks`/`documents` 列表时归一化为 `hits`，原始响应随 `raw` 返回。
- **MCP 工具目录**：名称、传输（`stdio`/`sse`/`http`）、端点（stdio 为启动命令，sse/http 为 URL）、描述、可见角色。API：`GET/POST /api/mcp-servers`、`POST /api/mcp-servers/{id}`、`POST /api/mcp-servers/{id}/status`。

**员工 / agent 侧（会话令牌或 PAT 均可，需 `agent.use`）**

- `GET /api/context/sources` → 本人角色可见的启用知识源 `[{"id","name","kind"}]`。
- `POST /api/context/sources/{id}/retrieve`，体 `{"query":"…","top_k":5}` → `{"source_id","source_name","kind","count","hits":[{"text","score","source"}],"raw"}`。**上游密钥由控制面服务端注入，agent 看不到**。
- `GET /api/context/tools` → 可见 MCP 工具 `[{"id","name","transport","endpoint","description"}]`。

约束：停用或对调用者角色不可见的知识源一律 404（不可见即不存在）；`query` 最长 4000 字，`top_k` 1–20；上游失败返回 502 `context source endpoint failed`；每次检索更新 `use_count`/`last_used_at` 并记审计 `context.retrieve`（只记来源、字数、命中数，**不记查询原文**）。管理操作审计：`context_source.*`、`mcp_server.*`。

```bash
# 员工视角（PAT）
curl -sS https://<主机名>/api/context/sources -H "Authorization: Bearer $EAP_PAT"
curl -sS https://<主机名>/api/context/sources/<source_id>/retrieve \
  -H "Authorization: Bearer $EAP_PAT" -H "Content-Type: application/json" \
  -d '{"query":"MES 报工流程","top_k":5}'
```


## Agent 预设模板（V1.1 增量）

把系统提示词、默认模型（模型目录中的模型名）、技能、工具与配额策略引用打包成「Agent 预设」，指派给团队或用户；个人 agent 通过 `GET /api/me/preset` 获取本人生效预设，桌面端据此套用同一个 persona。

**管理面（控制台 → 资源管理 → 预设模板，`/presets`；需 `presets.manage`，组织管理员默认拥有）**

- 预设库：`GET /api/presets`（含各预设的 `assignments`：`target_type`/`target_id`/`target_label`）、`POST /api/presets`（`name`、`description`、`system_prompt`、`model`、`skills[]`、`tools[]`、`quota_policy_id`）、`POST /api/presets/{id}`（同字段，仅改传入项）、`POST /api/presets/{id}/status`（`active`/`disabled`）。
- 绑定：`POST /api/presets/{id}/assignments`，体 `{"target_type":"team"|"user","target_id":"…"}`；同一目标只挂一个预设（重新指派即替换）；`POST /api/presets/{id}/assignments/remove` 解绑。目标必须是本组织的团队/用户。

**员工 / agent 侧（会话令牌或 PAT 均可，需 `agent.use`）**

- `GET /api/me/preset` → `{"preset":{…}|null,"resolved_from":{"target_type","target_id","target_label"}|null}`。

**生效解析（读时解析，新建用户自动继承）**：本人绑定（启用中）→ 所属团队 → 逐级上级团队（跳过停用预设、防父环）。`model` 必须在模型目录中存在；`quota_policy_id` 必须指向本组织可见的配额策略。审计：`preset.create` / `preset.update` / `preset.status` / `preset.assign` / `preset.unassign`。

约束：`system_prompt` ≤ 8000 字；`skills`/`tools` 各 ≤ 50 项、每项 ≤ 64 字（自动去重）；同组织预设名唯一。

```bash
# 管理面：登记预设并挂到团队
curl -sS https://<主机名>/api/presets -H "Authorization: Bearer $EAP_TOKEN" -H "Content-Type: application/json" \
  -d '{"name":"产线助手","system_prompt":"你是产线助手，先查 SOP 再回答。","model":"deepseek-chat","skills":["mes-sop"],"tools":["terminal","files"]}'
curl -sS https://<主机名>/api/presets/<preset_id>/assignments -H "Authorization: Bearer $EAP_TOKEN" -H "Content-Type: application/json" \
  -d '{"target_type":"team","target_id":"<team_id>"}'
# 员工视角（PAT）：本人生效预设
curl -sS https://<主机名>/api/me/preset -H "Authorization: Bearer $EAP_PAT"
```

## 技能包管理（V1.1 增量）

把 Hermes 技能打包成 ZIP 上传到组织技能库，版本化保存，按预设或用户下发，个人 agent / 桌面端经 `/api/me/skills` 同步。

**管理面（控制台 → 资源管理 → 技能包，`/skills`；需 `skills.manage`，组织管理员默认拥有）**

- 上传：`POST /api/skills`（原始 ZIP 作请求体，`Content-Type: application/zip`；可选查询覆盖 `?name=&version=&description=`）→ `201 {"skill_id","name","version","version_id","sha256","size_bytes","file_count","created"}`。同名再传即新增版本并设为当前；同版本重复上传返回 400。
- 校验：≤ 2 MiB（超出 413）、≤ 200 个文件、解压后 ≤ 8 MiB；拒绝符号链接、加密条目、绝对路径、`..`、反斜杠；ZIP 根或单层目录下须恰好一个 `SKILL.md`（UTF-8，YAML frontmatter 取 `name`/`description`/`version`，缺省版本 1.0.0）；名称 `^[a-z0-9][a-z0-9_-]{0,63}$`；`__MACOSX/` 与 `.DS_Store` 自动忽略。存档会规范化重打包并记录 `sha256`。
- 版本与状态：`POST /api/skills/{id}/version`（体 `{"version_id":"…"}` 回滚当前版本）、`POST /api/skills/{id}/status`（`active`/`disabled`）。
- 绑定：`POST /api/skills/{id}/bindings`，体 `{"target_type":"user"|"preset","target_id":"…"}`；`POST /api/skills/{id}/bindings/remove` 解绑。绑定到 `preset` 即把技能名追加进该预设的 `skills` 列表（预设页同时可见）；绑定到 `user` 记入 `skill_assignments`。
- 列表：`GET /api/skills` → 每包当前版本、历史版本、绑定（`bindings.presets`/`bindings.users`）及 `pending`（预设引用了但还没上传的技能名）。

**员工 / agent 侧（会话令牌或 PAT 均可，需 `agent.use`）**

- `GET /api/me/skills` → 本人生效技能（生效预设的技能名 ∩ 启用技能包 ∪ 直接绑定给本人的启用技能包）：`[{"name","description","version","sha256","size_bytes","source":"preset"|"user"}]`。
- `GET /api/me/skills/{name}/download` → 当前版本 ZIP 字节（`application/zip`），响应头 `X-Skill-Version`、`X-Skill-Sha256`；不在本人生效集合内或已停用返回 404。

审计：`skill.upload` / `skill.version` / `skill.status` / `skill.bind` / `skill.unbind`。

```bash
# 管理面：上传技能包（ZIP 直接作请求体）
curl -sS -X POST "https://<主机名>/api/skills" -H "Authorization: Bearer $EAP_TOKEN" \
  -H "Content-Type: application/zip" --data-binary @mes-sop-1.0.0.zip
# 绑定到预设（或 target_type=user 绑定到用户）
curl -sS -X POST "https://<主机名>/api/skills/<skill_id>/bindings" -H "Authorization: Bearer $EAP_TOKEN" \
  -H "Content-Type: application/json" -d '{"target_type":"preset","target_id":"<preset_id>"}'
# 员工视角（PAT）：同步列表 + 下载
curl -sS https://<主机名>/api/me/skills -H "Authorization: Bearer $EAP_PAT"
curl -sS -OJ https://<主机名>/api/me/skills/mes-sop/download -H "Authorization: Bearer $EAP_PAT"
```

## 企业目录（LDAP/AD）登录与两步验证（TOTP）（V1.1 增量）

**目录登录**：控制面内置最小 LDAPv3 客户端（纯 Python BER，无额外依赖），按「bind 校验」认证企业目录账号，首次登录自动 JIT 建号（`subject = ldap:<DN>`）并授予角色；与本地账号、OIDC 并存。

配置（`.env`，详见 `.env.example`）：`EAP_LDAP_URL`（`ldap://` 或 `ldaps://host:636`，ldaps 默认校验证书，可用 `EAP_LDAP_CA_CERT_PATH` 指定内网 CA）、`EAP_LDAP_BASE_DN`、两种查找模式二选一：

- **先搜后绑**（服务账号）：`EAP_LDAP_BIND_DN` + `EAP_LDAP_BIND_PASSWORD`，按 `EAP_LDAP_USER_ATTRIBUTE`（默认 `uid`；AD 常用 `sAMAccountName` / `userPrincipalName`）在 `base_dn` 下做等式搜索（subtree，最多 2 条），必须恰好命中 1 条，再以该 DN + 用户密码做 simple bind。
- **直接绑定模板**：`EAP_LDAP_USER_DN_TEMPLATE`（如 `uid={username},ou=people,dc=example,dc=com` 或 `{username}@corp.example.com`），跳过服务账号与搜索，直接 bind 该 DN。

角色与组织：`EAP_LDAP_GROUP_ATTRIBUTE`（默认 `memberOf`）返回的组值与 `EAP_LDAP_ROLE_MAP`（JSON：组值 → 角色名，组值比对不区分大小写）匹配时授予对应角色；一个都没匹配上新用户授 `EAP_LDAP_DEFAULT_ROLE`（默认 `user`）。`EAP_LDAP_DEFAULT_ORG` 为未建号用户落入的组织名（同时是登录表单「组织名称」留空时的默认值）。空密码在任何网络请求之前就被拒绝（RFC 4513 未认证 bind）；目录不可达/服务账号绑定失败返回 503，不当作密码错误；错误密码、未知用户、未知组织统一 401 `invalid organization, username or password`，与本地登录共用失败锁定（默认 5 次/900 秒 → 429）。同名本地密码账号或已绑定其它 IdP 的账号不允许被目录接管（403）。

```bash
# 登录（组织可留空 → 使用 EAP_LDAP_DEFAULT_ORG）
curl -sS -X POST https://<主机名>/api/auth/ldap/login -H "Content-Type: application/json" \
  -d '{"org":"","username":"zhang","password":"<目录密码>"}'
# 管理台登录页可选「企业目录（LDAP/AD）」模式；GET /api/auth/methods 返回可用登录方式（pre-auth）
```

**两步验证（TOTP，RFC 6238）**：SHA-1 / 6 位 / 30 秒 / ±1 步容差。登录后自助开启：

- `GET /api/me/totp` → `{"enabled","pending"}`；
- `POST /api/me/totp/enroll` → 返回一次性 `secret` 与 `otpauth://totp/LingGen:<账号>?...`（密钥仅以 Fernet 密文存库，依赖 `EAP_CREDENTIAL_ENCRYPTION_KEY`；未配置时 503）；
- `POST /api/me/totp/verify` `{"code":"123456"}` → 验证通过后状态 pending → active；
- `POST /api/me/totp/disable` `{"code":"..."}` → 用当前动态码证明持有后停用；
- 启用后，**本地与目录登录**都必须带 `otp` 字段（否则 401 `invalid or missing TOTP code`）。每个动态码匹配到的 30 秒时间步会被记录，同一时间步（含更早）的码再次使用一律拒绝（防重放）；会话令牌专属（PAT 不可管理或绕过第二步验证）。审计 `totp.enable` / `totp.disable`。

```bash
# 启用后再登录：body 加 "otp":"123456"
curl -sS -X POST https://<主机名>/api/auth/local/login -H "Content-Type: application/json" \
  -d '{"org":"默认组织","username":"alice","password":"<密码>","otp":"123456"}'
```

## 客户端版本治理（V1.1 增量）

管理桌面客户端发布版本并对设备下发目标版本：

- **管理面**（`clients.manage`）：`GET /api/client-releases`（发布列表 + 最低支持版本 + 设备版本看板）、`POST /api/client-releases`（登记草稿，版本号 1–4 段纯数字点分、org 内唯一，可带 `notes`/`download_url`/`sha256`）、`POST /api/client-releases/{id}`（改说明/地址/校验和）、`POST /api/client-releases/{id}/status`（`active` 正式版 / `canary` + `canary_percent` 1–99 灰度 / `retired` / `draft`）、`POST /api/client-version-policy`（`min_supported_version`，留空关闭）。同一时刻至多一个正式版与一个灰度版：激活新版自动退役旧正式版，**把旧版本重新设为正式版即回滚**。
- **设备面**：`POST /api/devices/heartbeat`（设备令牌）上报 `{"version":"0.3.0"}`，返回 `target_version`、`channel`、`update_available`、`upgrade_required` 与发布信息（`notes`/`download_url`/`sha256`）。灰度按 `sha256("<org_id>:<device_id>") mod 100 < canary_percent` 稳定分流；`update_available` 只在目标版本高于当前版本时为真（回滚不要求降级）。版本比较按段数字（`0.10.0` > `0.9.0`）。
- **最低版本门禁**：设备上报版本低于 `min_supported_version` 时心跳标记 `upgrade_required/blocked`，`POST /api/devices/tasks/pull` 返回 403 直到上报达标版本；从未上报版本的设备不拦截。
- **控制台**：资源管理「客户端版本」页（最低支持版本、登记发布、设为正式版 / 灰度 % / 退役、版本看板）。
- 审计：`client_release.create` / `client_release.update` / `client_release.status` / `client_release.policy`。

```bash
curl -sS -X POST https://<主机名>/api/devices/heartbeat -H "Authorization: Bearer <设备令牌>" \
  -H "Content-Type: application/json" -d '{"version":"0.3.0"}'
```

## MCP 只读传输代理（V1.1 增量）

把组织登记的 **http** MCP 服务器经控制面代理给个人 agent：客户端不直连工具服务器、不持有上游令牌，控制面**只转发只读工具**。

- **管理面**（`context.manage`）：`POST /api/mcp-servers` / `POST /api/mcp-servers/{id}` 支持 `proxy_mode`（`off` 默认=仅目录；`read_only`=开启只读转发，要求 `transport=http`）、`secret`（上游 Bearer 令牌，Fernet 加密，只回 `has_secret`/`key_hint`）、`read_only_tools`（白名单，≤100 项）。`GET /api/mcp-servers` 返回 `proxy_mode`/`has_secret`/`key_hint`/`read_only_tools`/`use_count`/`last_used_at`。
- **网关面**（会话或 PAT，`agent.use`；不可见/停用/跨组织 404）：
  - `GET /api/context/mcp/{id}/tools` → 只读工具列表：上游 `annotations.readOnlyHint=true` 或列在白名单；标 `readOnlyHint=false` 的一律不转发（fail closed）；同时返回 `hidden_tools` 计数。
  - `POST /api/context/mcp/{id}/call` `{"tool","arguments"}` → 每次调用先重拉 `tools/list` 校验（无缓存），未知工具 404、非只读 403、参数 >64 KiB 400；转发后返回 `{"tool","is_error","result"}`（上游 `isError:true` 以 200 + `is_error:true` 返回）。审计 `mcp.tool_call`（不记参数值）并计入 `use_count`/`last_used_at`。
  - `proxy_mode=off` 或 `stdio`/`sse` 传输 → 409 不代理；上游不可达/JSON-RPC 错误 → 502；凭据无法解密 → 503。
- **协议**：JSON-RPC 2.0 over POST（`Accept: application/json, text/event-stream`）；按次 `initialize` 握手，`Mcp-Session-Id` 存在则带 `notifications/initialized` 与会话头；兼容普通 JSON 与 SSE 响应；服务端注入 Bearer 令牌。
- **控制台**：「上下文服务」页 MCP 表单新增代理模式 / 只读白名单 / 上游令牌，列表显示代理与调用次数。

```bash
curl -sS https://<主机名>/api/context/mcp/<server_id>/tools -H "Authorization: Bearer <PAT>"
curl -sS -X POST https://<主机名>/api/context/mcp/<server_id>/call -H "Authorization: Bearer <PAT>" \
  -H "Content-Type: application/json" -d '{"tool":"read_table","arguments":{"table":"orders"}}'
```

## 服务账号 / 对外 OpenAPI / 平台 MCP 端点（V1.1 增量）

**服务账号与服务令牌**（权限 `service_accounts.manage`，`platform_admin`/`org_admin`）

- 服务账号是组织内的非人类身份（不占用户席位、不能登录控制台），经 `service_account_roles` 指派角色，角色决定网关权限与可见性。
- 服务令牌 `eap_svc_…` 仅签发时显示一次、库里只存摘要，作用域 `agent.use`，有效期 1–365 天；**仅网关面有效**（模型、上下文、预设、技能、MCP 代理、平台 MCP 端点），管理面仍需人员会话；吊销/到期/停用即 401。
- `GET/POST /api/service-accounts`、`POST /api/service-accounts/{id}`、`POST /api/service-accounts/{id}/status`、`POST /api/service-accounts/{id}/tokens`、`POST /api/service-accounts/{id}/tokens/{token_id}/revoke`；控制台「服务账号」页。

**对外 OpenAPI 文档**

- `GET /api/public-api/openapi.json`（公开）返回 OpenAPI 3.1 契约，覆盖网关面、平台 MCP 端点与客户端同步包共 12 个路径（`servers[0].url=/api`）；控制台「对外 API」页（`agent.use` 可见）渲染端点表与 curl 示例。

**平台 MCP 端点**

- `POST /api/mcp`：JSON-RPC 2.0 over HTTP，无状态（无会话 ID、无 GET SSE 流）；鉴权为网关 Bearer + `agent.use`。
- 方法：`initialize`、`notifications/initialized`（202）、`ping`、`tools/list`、`tools/call`；错误码 `-32600/-32601/-32602`，非法 JSON 400 + `-32700`；工具失败以结果 `isError: true` 表达。
- 工具：`list_models`、`list_context_sources`、`retrieve_context`（`{source_id, query, top_k?}`，经控制面代理并注入上游密钥）、`get_my_preset`、`list_my_skills`；每次调用审计 `mcp_endpoint.call`（不记参数值）。

```bash
curl -sS -X POST https://<主机名>/api/service-accounts -H "Authorization: Bearer <会话令牌>" \
  -H "Content-Type: application/json" -d '{"name":"ci-bot","roles":["user"]}'
curl -sS -X POST https://<主机名>/api/mcp -H "Authorization: Bearer eap_svc_…" \
  -H "Content-Type: application/json" -d '{"jsonrpc":"2.0","id":1,"method":"tools/list"}'
curl -sS https://<主机名>/api/public-api/openapi.json
```

## 资源级授权（V1.1 增量）

- migration v23 新表 `resource_grants`（`org_id, resource_type, resource_id, principal_type ∈ user|team, principal_id, level ∈ access|manage`，唯一约束 + upsert）；主体为团队时用户继承其所属团队及上级团队授权。
- **access**：越过 `visible_roles` —— 模型/知识源/MCP 服务器在网关可见与可用（`/v1/models`、`/context/sources`、检索、`/context/tools`、只读代理、平台 MCP 工具）；**组织凭证**一旦存在任一授权即转为白名单（仅获授权用户/团队可取用），无授权的凭证保持全组织共享。
- **manage**：无需模块权限即可管理单个资源（预设：更新/状态/指配；技能包：切版本/状态/绑定；知识源与 MCP 服务器：更新/状态；模型：更新/状态；组织凭证：状态）；列表/新建/上传仍需模块权限，被授权者不能转授权。
- `preset`/`skill` 仅支持 `manage`（使用授权沿用各自的指配/绑定表）。
- 接口（需对应资源类型的模块权限）：`GET /api/resource-grants?resource_type=&resource_id=`、`POST /api/resource-grants`、`POST /api/resource-grants/revoke`；审计 `resource_grant.create`/`revoke`。控制台「资源授权」页。

```bash
curl -sS -X POST https://<主机名>/api/resource-grants -H "Authorization: Bearer <会话令牌>" \
  -H "Content-Type: application/json" \
  -d '{"resource_type":"context_source","resource_id":"src_…","principal_type":"user","principal_id":"u_alice","level":"access"}'
```

## 内置向量知识库与预设挂载知识源（V1.1 增量）

- 知识源新增 `kind=builtin`：无需外部检索服务。管理员经 `POST /api/context-sources/{id}/documents`（`{"title","text"}`）上传正文，控制面按 480 字 / 重叠 60 字分块并用本地 512 维哈希向量（中文二元组 + 英文单词，纯本地、确定性，**词汇级**向量检索而非语义 embedding）入库；`POST /api/context/sources/{id}/retrieve` 与平台 MCP `retrieve_context` 对 builtin 源直接本地检索（`hits[].source` 为文档标题，`raw.engine=builtin-hashing-vector`）；同标题重传覆盖；`GET …/documents`、`POST …/documents/{document_id}/delete`；需 `context.manage` 或该源的 B8 `manage` 授权；审计 `context_source.document.create/delete`（不记正文）。
- migration v24：新增 `kb_documents`、`kb_chunks` 表，`agent_presets` 增加 `context_sources` 列（存量默认 `[]`）。
- 预设挂载知识源：`POST /api/presets` / `POST /api/presets/{id}` 接受 `context_sources`（≤20 项、去重，必须是本组织知识源）；`GET /api/me/preset` 与平台 MCP `get_my_preset` 返回 `preset.context_sources` 及按可见性过滤的 `resolved_context_sources`（`visible_roles` 或 B8 授权、且启用）。
- 控制台：上下文服务页可登记 builtin 知识源并通过「文档」面板入库/覆盖/删除文档；预设模板页表单与列表新增知识源列。

```bash
curl -sS -X POST https://<主机名>/api/context-sources -H "Authorization: Bearer <会话令牌>" \
  -H "Content-Type: application/json" -d '{"name":"工艺知识库","kind":"builtin"}'
curl -sS -X POST https://<主机名>/api/context-sources/src_…/documents -H "Authorization: Bearer <会话令牌>" \
  -H "Content-Type: application/json" -d '{"title":"首件检验规程","text":"…正文…"}'
```

## 知识库语义检索（V1.2 增量）

- 模型目录新增 `kind`（`chat` | `embedding`，默认 `chat`，迁移 v25）：`POST /api/models` 接受 `kind`，`POST /api/models/{id}` 可更正；列表/序列化含 `kind`。**embedding 条目只服务内置知识库**，不出现在 `GET /v1/models`，也不能被 `/v1/chat/completions`（含降级目标）或平台 MCP `list_models` 列出；其 `upstream_url` 填 OpenAI 兼容 `/embeddings` 完整地址、`provider` 走组织凭证池。知识库固定使用本组织按名称排序第一个启用的 embedding 模型。
- 入库 `POST /api/context-sources/{id}/documents` 响应新增 `semantic_chunks` / `semantic_dim` / `semantic_model` / `semantic_error`：每块写入 L2 归一化语义向量（`kb_chunks.semantic_embedding` / `semantic_dim` / `semantic_model`，批量 16、单输入截断 8000 字）；embedding 未配置或上游/凭据失败时**不阻断入库**，只记录 `semantic_error`。`GET …/documents` 每条文档新增 `semantic_chunks`。
- 检索（`POST /api/context/sources/{id}/retrieve` 与平台 MCP `retrieve_context`）：`score = 0.65 × max(语义余弦, 0) + 0.35 × max(词汇余弦, 0)`，`hits[]` 附 `lexical_score` / `semantic_score`（缺语义向量时为 `null`，仅保留 0.35 × 词汇分）；`raw.engine` 在语义生效时为 `hybrid-hashing+embedding`，否则 `builtin-hashing-vector`，并附 `raw.semantic_model` / `raw.semantic_error`。
- `POST /api/context-sources/{id}/reindex`（`context.manage` 或该源 B8 `manage` 授权；仅 builtin 源）：为整库分块重算语义向量（先算后写，上游失败 502 且旧向量不变；无启用 embedding 模型 400），审计 `context_source.reindex`。
- 控制台：模型目录页新增类型选择与「类型」列；上下文服务页文档面板新增「语义」列（已嵌入/总分块）与「重建语义索引」按钮。

```bash
curl -sS -X POST https://<主机名>/api/models -H "Authorization: Bearer <会话令牌>" -H "Content-Type: application/json" \
  -d '{"name":"emb-small","provider":"localemb","kind":"embedding","upstream_url":"https://emb.example.com/v1/embeddings","upstream_model":"text-embed-3"}'
curl -sS -X POST https://<主机名>/api/context-sources/src_…/reindex -H "Authorization: Bearer <会话令牌>"
```

## 多格式文档导入与预设挂载 MCP 服务（V1.2 增量）

- **文件导入** `POST /api/context-sources/{id}/documents/import`（仅 builtin 源；`context.manage` 或该源 B8 `manage`）：`{"filename","content_base64","title"?}`，base64（可带 `data:…;base64,` 前缀），解码 ≤5 MB（超出 413）。支持 `.docx`（纯标准库解析：段落按序、表格行 `单元格 | 单元格`、tab/换行保留）、`.md`/`.markdown`（纯文本，CRLF→LF）、`.txt`（UTF-8/BOM/GB18030 自动识别）；其他扩展名 400。`title` 缺省取文件主文件名，同标题覆盖（`replaced: true`）；与正文入库共用分块、哈希向量与语义向量流程，响应在正文入库字段外增 `filename`/`format`/`char_count`；审计 `context_source.document.import`（不记正文）。
- **预设挂载 MCP 服务**（migration v26：`agent_presets.mcp_servers`，默认 `[]`）：`POST /api/presets`、`POST /api/presets/{id}` 接受 `mcp_servers`（去重、≤20、本组织已存在 MCP 服务；传 `[]` 清空）；`GET /api/me/preset` 与平台 MCP `get_my_preset` 返回 `preset.mcp_servers` 原文与 `resolved_mcp_servers: [{"id","name","transport","endpoint","proxy_mode"}]`（仅启用且当前用户可见/有 B8 授权的服务）。
- **控制台**：上下文服务页内置知识库文档面板新增「导入 DOCX / MD / TXT」按钮；预设模板页新增「挂载 MCP 服务（逗号分隔）」输入与「MCP 服务」列。

```bash
B64=$(base64 < 设备点检规程.docx | tr -d '\n')
curl -sS -X POST https://<主机名>/api/context-sources/src_…/documents/import -H "Authorization: Bearer <会话令牌>" \
  -H "Content-Type: application/json" -d "{\"filename\":\"设备点检规程.docx\",\"content_base64\":\"$B64\"}"
curl -sS -X POST https://<主机名>/api/presets/preset_… -H "Authorization: Bearer <会话令牌>" \
  -H "Content-Type: application/json" -d '{"mcp_servers":["mcp_…"]}'
```

## 资源级授权增强：到期时间、资源归属与内嵌授权入口（V1.2 增量）

- 授权到期：`POST /api/resource-grants` 新增可选 `expires_at`（ISO-8601，须带时区偏移且晚于当前时间，否则 400；服务端归一化为 UTC `YYYY-MM-DDTHH:MM:SSZ`）。`GET /api/resource-grants` 每条授权返回 `expires_at` 与 `expired`。到期授权保留在列表中（`expired:true`）但不再参与任何判定（访问、管理、网关模型可见性、凭证白名单）；组织凭证全部授权过期后自动回到组织共享池。重新授权不传 `expires_at` 即清除到期时间。
- 资源归属：六类资源（模型、知识源、MCP 服务器、预设模板、技能包、组织凭证）新增 `created_by` 记录创建者；创建者无需 `manage` 授权即可管理并看到自己创建的资源（模块权限仍有效）。存量资源无归属，行为不变。
- 控制台：模型目录、预设模板、上下文服务（知识源/MCP 服务器）每行新增「授权」按钮，内嵌面板可查看/授予/撤销该资源的资源级授权并设置到期时间；资源授权页新增到期时间输入与「到期」列（过期项标「已过期」）。
- 升级：migration v27 自动追加 `resource_grants.expires_at` 与六张资源表的 `created_by` 列，无新权限。

## 客户端同步包（V1.2 增量）

- `GET /api/me/bootstrap`（会话 / PAT / 服务令牌，需 `agent.use`）供桌面端、TUI、CLI 单次拉齐：
  - `subject`：`id` / `name` / `org_id` / `idp`（会话为登录方式、PAT 为 `pat`、服务令牌为 `service`）/ `role_ids`；
  - 生效预设：`preset`、`resolved_context_sources`、`resolved_mcp_servers`、`resolved_from`（与 `GET /api/me/preset` 同源解析；无预设时 `preset:null` 且 arrays 为 `[]`）；
  - `skills`：生效技能包（同 `GET /api/me/skills`，含 `version`/`sha256`/`size_bytes`/`source`）；
  - `models`：可调用的启用对话模型（`kind=chat`，角色可见 OR 资源授权；不含 embedding 与 `upstream_url`）；
  - `client_version`：`min_supported_version` + 当前 serving 的 `stable` / `canary` 发布元数据（草稿与退役不出现；灰度分桶仍由 `POST /api/devices/heartbeat` 评估）。
- 服务令牌与管理接口隔离不变（吊销后立即 401）；本接口不写审计。无新 migration、无新权限。

```bash
curl -sS https://<主机名>/api/me/bootstrap -H "Authorization: Bearer <PAT 或会话令牌或服务令牌>"
```

## 服务令牌作用域细分与审计导出（V1.2 增量）

- 服务令牌签发（`POST /api/service-accounts/{id}/tokens`）新增可选 `scopes`（缺省 `["agent.use"]`，存量令牌行为不变）：
  - `agent.use`——网关全量（模型、上下文、预设、技能、MCP 代理、平台 MCP 端点）；
  - `agent.read`——网关只读：模型列表、`/me/bootstrap`、`/me/preset`、`/me/skills`（含下载）、知识源列表与检索；**不可** `/v1/chat/completions` 与 MCP 工具调用；
  - `console.read`——管理面审计：`GET /api/audit/search`、`GET /api/audit/integrity`、`GET /api/audit/export`（账号角色仍需含 `audit.view`）。
- `GET /api/audit/export`（需 `audit.view`，会话或 `console.read` 令牌）：NDJSON 按哈希链插入顺序逐行导出，每行含 `detail` 对象与 `prev_hash`/`hash`，可离线逐行重算复核整条链；过滤参数同 `audit/search`，`max_rows` 1–10000；导出本身计入审计 `audit.export`。
- 控制台：服务账号签发表单可选作用域；审计页新增「导出 NDJSON」。无新 migration、无新权限。

```bash
curl -sS https://<主机名>/api/audit/export -H "Authorization: Bearer eap_svc_<console.read 令牌>" -o audit-events.ndjson
```

## 文档管理增强：预览分页、批量导入与按文档重建（V1.2 增量）

- 文档预览：`GET /api/context-sources/{id}/documents/{document_id}/preview?offset=0&limit=2000`（需该源 manage 权限）→ 文档元信息 + `offset`/`limit`/`total_chars`/`text`/`has_more`/`next_offset`。`limit` 默认 2000、上限 5000；`offset` 超末尾返回空 `text`。正文入库时持久化到 `kb_documents.content`（migration v28），存量文档自动按分块回拼兜底。
- 文档列表分页：`GET /api/context-sources/{id}/documents?offset=0&limit=50` → 追加 `total`/`offset`/`limit`（`limit` 1–500，缺省返回全部）。
- 批量导入：`POST /api/context-sources/{id}/documents/import-batch`，`{"files":[{"filename","content_base64","title"?}]}`，1–20 个文件、合计 ≤10 MB；逐项容错，响应 `{total,succeeded,failed,results}`（成功项 `ok:true` + 文档信息，失败项 `ok:false,filename,error`）；审计 `context_source.document.import_batch`。
- 按文档重建语义向量：`POST /api/context-sources/{id}/documents/{document_id}/reindex` → 仅重算该文档分块（先算后写，上游失败 502、旧向量保留；无启用 embedding 模型 400）；审计 `context_source.document.reindex`。
- 控制台：文档面板新增「预览」（分页窗口）、行内「重建语义」、导入支持多选（自动走批量导入并汇总结果）。无新权限。

```bash
# 预览第 1 页（默认 2000 字符）
curl -sS "https://<主机名>/api/context-sources/<源id>/documents/<文档id>/preview?offset=0&limit=2000" \
  -H "Authorization: Bearer $TOKEN"
# 批量导入：files 为 base64 编码的文件数组
curl -sS https://<主机名>/api/context-sources/<源id>/documents/import-batch \
  -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"files":[{"filename":"a.md","content_base64":"IyDlpIfooYw="}]}'
```

## TLS

- **域名部署**：`.env` 里 `SITE_ADDRESS=console.example.com`，Caddy 自动签发/续期（80 端口需可达）。
- **内网自签**：默认 `SITE_ADDRESS=localhost`，浏览器需信任自签证书（容器内 `/data/caddy/pki`）。
- **前置负载均衡**：用 `Caddyfile.plain`（替换 `Dockerfile.console` 中的 COPY 行或挂载），只暴露一个 HTTP 端口。

## 备份

`backup.py` 使用 SQLite 在线备份 API，运行中热备不阻塞、不断页，写完做 `PRAGMA quick_check` 完整性校验，保留最近 N 份：

```bash
# 手动备份
docker compose exec control-plane python /app/backup.py \
    /var/lib/linggen/control_plane.db /var/lib/linggen/backups --keep 7

# 每日凌晨 3 点自动备份（宿主机 cron）
0 3 * * * cd /opt/linggen/deploy/server && docker compose exec -T control-plane python /app/backup.py /var/lib/linggen/control_plane.db /var/lib/linggen/backups --keep 7 >> /var/log/linggen-backup.log 2>&1
```

systemd 定时器模板见 `linggen-backup.service` / `linggen-backup.timer`。

## 监控

- 健康检查：`GET /health`（200 = 数据库可用；不含任何路径信息）。
- 指标：`EAP_METRICS_ENABLED=true`（默认）时 `GET /metrics` 输出 Prometheus 文本格式（请求计数、耗时、构建信息、RSS）。控制面未对外发布端口，在容器内或经 Caddy 临时放行抓取：
  ```bash
  docker compose exec control-plane curl -s localhost:8000/metrics
  ```
- 访问日志：JSON 行（method/route/status/duration_ms），随 `docker compose logs` 输出。

## 安全基线（V1）

| 项 | 行为 |
| --- | --- |
| 初始管理员 | 首启创建后 `must_change_password=1`，改密前所有业务 API 返回 403 |
| 登录锁定 | 同一 (组织, 用户名) 15 分钟内 5 次失败 → HTTP 429（含不存在的账号，防枚举） |
| 密码策略 | 改密最小长度 12（`EAP_PASSWORD_MIN_LENGTH`），新密码不得与当前相同 |
| 会话 | 改密成功即吊销该用户其余会话 |
| CORS | 默认不发任何 CORS 头（同源）；`EAP_ALLOWED_ORIGINS` 显式白名单才注入 |
| /health | 只报状态与版本，不泄露数据库绝对路径 |
| 浏览器跨站 | Caddy 层 `Sec-Fetch-Site: cross-site` → 403 |
| CSP | `default-src 'self'`，无外部资源 |

## 升级与数据

- 升级：`git pull` → `docker compose build` → `docker compose up -d`（schema migration 在启动时自动按版本应用，SQLite 数据在卷中持久保留）。
- 迁移主机：停服 → 备份 → 新机恢复卷（或拷贝 `/var/lib/linggen/control_plane.db` + `.env`）。

## V1 边界（下一版路线）

单实例 SQLite（WAL + busy_timeout 已开）；V2 引入 PostgreSQL、共享存储、队列 worker、多副本、租户计费与强制 SSO/MFA。当前不适合跨节点横向扩展。
