# LingGen 企业控制面对标评估与 V1.1 路线图 Backlog

> 对标对象：[Weftrix](https://github.com/suwtyunwei/Weftrix)（基于 DSH 的开源智能体平台，0.1.0，Apache-2.0）
> 来源文章：《开源项目推荐｜Weftrix：基于 DSH 的智能体平台，让 AI 接入真实业务系统》（公众号 DevOps运维民工，2026-11-30）
> 对标基线：LingGen Enterprise Server 0.4.0（control_plane 0.4.0，`server-v0.4.0` Release）
> 评估方法：文章自述的 13 项能力逐项对照 `control_plane/` 实际代码（8 个权限码、20+ 路由组、oidc/quota_proxy/usage/audit/devices/approvals/license 等模块）

## 一句话结论

运行时能力两边都不缺（LingGen 桌面端 Hermes 原生具备）；**差距集中在「平台级运营物件的管理面」**：模型目录、Agent 预设、技能包分发、LDAP 接入——四样企业 POC 必问。反向看，安全基线 / 计量 / 审计 / 许可 / 审批 LingGen 明显强于 Weftrix。

## Weftrix 能力概览（文章自述）

交互层 Web 对话 + 平台管理层 + DSH 运行时 + MCP 工具接入 + 记忆/知识库扩展 + 容器部署。13 项：统一模型接入、Agent 预设管理、MCP 工具接入、插件扩展、多 Agent 协作、记忆、图片/视频生成、外部知识库集成（RAGFlow/Dify/WeKnora）、RBAC（资源级）、企业认证（本地/LDAP/OIDC/短信码）、OpenAPI & MCP Server 对外、DSH 版本一键升级回滚、技能管理（ZIP）。

部署：Python 3.13 + FastAPI + Node 24，SQLite 默认 / MySQL 可选，Docker Compose；默认账号 `admin/admin123` 首次登录改密；作者自述 0.1.0 处于早期（稳定性/DSH 兼容/多 Agent/桌面端均在规划）。

## 逐项对标（管理面视角）

| 能力 | Weftrix | LingGen 控制面 0.4.0 | 判定 |
|---|---|---|---|
| 统一模型接入 / 模型目录 | ✅ 平台管理，按任务选模型 | ⚠️ 有 `credentials` 加密凭据 + `quota_proxy` 配额代理 + `model_rates` 单价；**控制台无模型目录**，模型配置在桌面端本地 | 差距 P0 |
| Agent 预设（角色+提示词+能力） | ✅ Preset 管理 | ❌ 只 provision 空 profile（`no_skills=True`），无模板库、无批量下发 | 差距 P0 |
| 技能管理（ZIP 上传/绑定/注入） | ✅ | ❌ 技能只在桌面端本地目录 | 差距 P0 |
| 企业身份认证 | 本地 + LDAP + OIDC + 短信码 | 本地 + OIDC + 一次性密码 + 强制改密门 + 登录锁定 + 会话吊销 | 缺 LDAP（刚性需求）；安全细节 LingGen 赢 |
| MCP 工具接入 / 授权 | ✅ 平台接 MCP（监控/K8s 等） | ⚠️ 桌面端支持 MCP，控制面无工具目录、无按组织授权 | 差距 P1 |
| 知识库 / 外部系统集成 | ✅ RAGFlow / Dify / WeKnora | ❌ 控制面无知识源注册 | 差距 P1 |
| RBAC | 角色 + 权限码 + **资源级授权** | 角色 + 8 个模块级权限码（users/roles/quota/credentials/audit/approvals/license/agent.use），无资源级 | 部分差距 P1 |
| OpenAPI / MCP Server 对外 | ✅ | ⚠️ FastAPI 有 openapi.json，但无服务账号/API Token 治理 | 差距 P1 |
| 版本升级治理 | ✅ 平台内查版本、一键升级回滚 | ⚠️ 桌面端自己有 auto-update；控制面 `devices` 有设备管理但无版本看板/门禁 | 差距 P1 |
| 多 Agent 协作 | ✅ | ✅ 桌面端 delegate_task 子代理（运行时，非管理面） | 持平 |
| 记忆 / 图片视频生成 | ✅ | ✅ 桌面端原生（memory、图像生成插件） | 持平（管理面缺策略开关） |
| 插件扩展 | ✅（部分兼容 DSH） | ✅ 桌面端 Hermes 插件体系 | 持平 |
| 计量/配额/审计/审批/许可证 | 泛提「审计、用量」 | ✅ 幂等计量、配额代理、审计哈希链完整性、审批流、许可证签名+席位 | LingGen 赢 |
| 部署 | Compose + SQLite/MySQL 可选 | Compose + SQLite WAL（PG 在 V2） | Weftrix 多一个 MySQL 选项 |
| 首次口令 | ⚠️ admin/admin123 改密 | 一次性随机密码 + 强制改密门 | LingGen 赢 |

## 差距分层

### P0 — 企业 POC 必被问到（建议 V1.1 补）

| # | 项 | 差距描述 | 已有地块 |
|---|---|---|---|
| B1 | **控制面模型目录** | 定义模型条目（provider / endpoint / 凭据引用 / 单价 / 按组织或角色可见），下发到桌面端选型 | credentials、quota_proxy、model_rates 已有 2/3，差「目录数据模型 + 下发 + UI」 |
| B2 | **Agent 预设模板库** | 提示词 + 技能 + 工具 + 模型 + 配额 打包成模板，团队级下发，新 profile 自动套用 | **已交付（control_plane 0.8.0）**：`agent_presets` + `agent_preset_assignments` 表、`GET /me/preset` 读时解析（本人 → 团队 → 上级团队），控制台「预设模板」页 |
| B3 | **技能包管理** | ZIP 上传 → 校验 → 组织技能库 → 绑定预设/用户 → 版本管理 | **已交付（control_plane 0.9.0）**：`skill_packages`/`skill_versions`/`skill_assignments` 表、`POST /skills` ZIP 校验、`GET /me/skills` + 下载、控制台「技能包」页 |
| B4 | **LDAP/AD 登录** | OIDC 已有（oidc.py），LDAP 直连是国内大企业硬门槛；顺带 TOTP MFA | **已交付（control_plane 0.10.0）**：`ldap_client.py` 纯 Python LDAPv3、`auth.ldap_login`（先搜后绑/直绑模板、JIT、组→角色映射）、`totp.py` + `/me/totp` 两步验证、登录页目录模式 |

### P1 — V1.2 ~ V2

| # | 项 | 说明 |
|---|---|---|
| B5 | MCP 服务器目录 + 按组织/角色工具授权 + 只读传输代理 | **已交付（control_plane 0.7.0 目录 + 0.12.0 只读代理）**：`mcp_servers` 表 + 按角色可见的 `GET /context/tools`；`proxy_mode=read_only` 时控制面经 `GET/POST /context/mcp/{id}/tools|call` 代理 JSON-RPC over HTTP（服务端注入上游令牌、只转发 `readOnlyHint=true` 或白名单工具、`readOnlyHint=false` 一律拒绝） |
| B6 | 客户端版本治理 | 基于 `devices` 做版本看板、最低版本门禁、灰度/回滚 | **已交付（control_plane 0.11.0）**：migration v20（`devices.client_version`、`client_releases`、`client_version_policies`）、`/devices/heartbeat` 上报与目标版本下发、`/client-releases*` 管理面、最低版本门禁（tasks/pull 403）、控制台「客户端版本」页 |
| B7 | 服务账号 / API Token + 对外开放 OpenAPI 文档；MCP Server 暴露平台能力 | system-to-system 接入 |
| B8 | 资源级 RBAC | 预设 / 技能 / 知识源 / 凭据级别授权（当前 8 个权限码为模块级） |
| B9 | 知识源目录 | **已交付目录 + 检索代理（control_plane 0.7.0）**：`context_sources` 表、`GET /context/sources`、`POST /context/sources/{id}/retrieve`（RAGFlow / Dify / HTTP，服务端注入上游密钥）；「挂载到预设」未做（B2 预设已交付，预设字段尚未含知识源） |

### P2 / 形态选择（不建议盲目跟）

- **Web 对话入口**：Weftrix 主入口是浏览器；LingGen V1 定位「Web 管理 + 桌面运行时」。属产品形态差异——先明确不跟，或列入 V2。
- 集中定时任务治理、MySQL 选项、按组织的能力开关（图片生成等）——进 V2 池子。

## LingGen 结构性优势（Weftrix 文章未提及）

一次性密码 + 强制改密门、登录锁定（5 次/15 分钟）、会话吊销、CORS 白名单 / CSP / 跨站 403、审计哈希链完整性、配额代理、审批流、许可证签名 + 席位、设备配对、Prometheus metrics、热备份 + systemd 定时器、容器化交付包（`server-v0.4.0` Release，离线 tarball + 自签 CA 持久卷 + 受损网络镜像指引）。

## V1.1 Backlog（按交付顺序）

- [x] **B1 模型目录 + 企业模型网关**（已交付，control_plane 0.5.0）：migration v13 `models` 表（name / display_name / provider / upstream_url / upstream_model / status，按 org 隔离）+ migration v14（`model_roles` 角色级可见性、`input_price_per_1k` / `output_price_per_1k` 目录单价）+ 管理面 `GET/POST /models`、`POST /models/{id}/status`、`POST /models/{id}`（`models.manage` 权限，审计 `model.create` / `model.status` / `model.update`）+ 控制台「模型目录」页 + 网关 `GET /v1/models`（分发，按组织 + 角色可见性过滤）与 `POST /v1/chat/completions`（按条目上游地址转发并改写上游模型 ID、按 Provider 从凭证池取密钥、配额拦截/降级（降级目标同样校验可见性）、并发上限、计量，支持 SSE 流式）；目录单价优先于平台 `model_rates` 进入用量报表计费。验收：管理员在控制台登记模型（可选可见角色与单价）→ 目标用户 `/v1/models` 可见 → `/v1/chat/completions` 走目录上游并记账、报表按目录单价计费；停用或不可见即 404（tests/control_plane/test_model_gateway.py、test_model_catalog.py）。
- [x] **B7（个人令牌部分）个人访问令牌 PAT + 个人模型账号**（已交付，control_plane 0.6.0）：migration v15 新表 `personal_access_tokens`（只存 SHA-256 摘要、作用域 `agent.use`、有效期 1–365 天、状态 active/revoked、last_used_at）与 `user_credentials`（个人 Provider 密钥，Fernet 加密、按 user+provider+label 唯一），并重建 `usage_records` 让 `credential_id` 兼容个人/组织两类凭证 id；自助接口 `GET/POST /pats`、`POST /pats/{id}/revoke`、`GET/POST /me/credentials`、`POST /me/credentials/{id}/status`（会话鉴权；签发 PAT 需 `agent.use`；审计 pat.create / pat.revoke / user_credential.create / user_credential.status）；网关 Bearer 鉴权同时接受会话令牌与 PAT（`verify_gateway_token`，PAT 仅网关可用、管理面不可用，到期/吊销/员工停用即 401）；网关取密钥改为「个人凭证（LRU）→ 组织凭证池」；控制台新增「个人接入」页（`/access`，工作台分组，`agent.use` 可见），普通员工（内置 user 角色）登录后即落在该页。验收：员工生成 PAT → 用 PAT 调 `/v1/models` 与 `/v1/chat/completions` 成功并按员工记账；吊销/过期/停用即时 401；登记个人凭证后调用改用个人 key、禁用后回退组织池（tests/control_plane/test_pats_and_personal_credentials.py，134 项测试）。**未含**：服务账号、对外 OpenAPI 文档、MCP Server 暴露（B7 其余部分）。
- [x] **B9 知识源目录 + 上下文检索代理；B5 MCP 工具目录（轻量）**（已交付，control_plane 0.7.0）：migration v16 新表 `context_sources`（按组织：名称、类型 `ragflow`/`dify`/`http`、上游检索地址、密钥 Fernet 加密仅示末四位 `key_hint`、`options` JSON、`visible_roles`、状态 active/disabled、`use_count`/`last_used_at`）与 `mcp_servers`（名称、传输 stdio/sse/http、端点、描述、`visible_roles`、状态）；新权限 `context.manage`（`platform_admin`/`org_admin` 自动获得）。管理面：`GET/POST /context-sources`、`POST /context-sources/{id}`、`POST /context-sources/{id}/status`；`GET/POST /mcp-servers`、`POST /mcp-servers/{id}`、`POST /mcp-servers/{id}/status`（审计 `context_source.*` / `mcp_server.*`）。网关面（会话令牌或 PAT，需 `agent.use`）：`GET /context/sources`（可见启用知识源）、`POST /context/sources/{id}/retrieve`（`{"query","top_k"}`，按类型改写上游载荷——ragflow `question/dataset_ids/top_k`、dify `query/retrieval_model`、http `query/top_k`——服务端注入上游密钥，响应归一化 `hits[{text,score,source}]` 并附 `raw`；审计 `context.retrieve` 不记查询原文；计入 `use_count`/`last_used_at`）、`GET /context/tools`（可见 MCP 工具）。控制台新增「上下文服务」页（`/context`，资源管理分组，`context.manage` 可见）登记/启停知识源与 MCP 工具；「个人接入」页展示本人可用的知识源与工具。验收：管理员登记知识源（含密钥）→ 员工用 PAT 发现并检索成功、上游收到解密后的密钥、审计记 `context.retrieve` 无原文、禁用或不可见一律 404、管理面不收 PAT（tests/control_plane/test_context_sources_and_mcp.py，141 项测试）。**未含**：控制面代理 MCP 传输（工具凭据仍在客户端）、本地内置向量知识库、预设挂载（待 B2）。
- [x] **B2 Agent 预设模板库**（已交付，control_plane 0.8.0）：migration v17 新表 `agent_presets`（按组织唯一名称：`description`、`system_prompt`、默认模型 `model`、`skills` JSON、`tools` JSON、`quota_policy_id`、状态 active/disabled）与 `agent_preset_assignments`（主键 `(org_id,target_type,target_id)`，`target_type` = `team`/`user`，一个目标只挂一个预设，重新指派即替换）；新权限 `presets.manage`（`platform_admin`/`org_admin` 自动获得）。管理面：`GET/POST /presets`（列表含各预设 `assignments` 与 `target_label`）、`POST /presets/{id}`、`POST /presets/{id}/status`、`POST /presets/{id}/assignments`、`POST /presets/{id}/assignments/remove`（审计 `preset.create/update/status/assign/unassign`；引用校验：`model` 必须在模型目录、`quota_policy_id` 必须属于本组织；`system_prompt` ≤ 8000 字、`skills`/`tools` 各 ≤ 50 项、每项 ≤ 64 字自动去重）。网关面（会话令牌或 PAT，需 `agent.use`）：`GET /me/preset` 读时解析本人生效预设——本人绑定 → 所属团队 → 逐级上级团队（跳过停用预设、防父环、深度上限）——返回 `{"preset","resolved_from"}`；新建用户入队即自动继承团队预设，无需额外 provision 步骤。控制台新增「预设模板」页（`/presets`，资源管理分组，`presets.manage` 可见）登记/指派/解绑/启停；「个人接入」页新增「我的 Agent 预设」卡片。验收：管理员建预设并挂团队 → 新建用户用 PAT 调 `/me/preset` 立即拿到团队预设、用户级绑定覆盖团队、停用后回落（tests/control_plane/test_agent_presets.py，146 项测试）。**未含**：预设挂载知识源/MCP 工具（B9 剩余）、桌面端客户端自动消费 `/me/preset`。
- [x] **B3 技能包管理**（已交付，control_plane 0.9.0）：migration v18 新表 `skill_packages`（按组织唯一名称、描述、状态 active/disabled、`current_version_id`）、`skill_versions`（不可变版本：`version`、规范化重打包 ZIP 的 `sha256`/`size_bytes`/`file_count`、`manifest_json`、`archive` BLOB、`created_at`，`UNIQUE(package_id, version)`）、`skill_assignments`（用户级直接绑定，PK `(org_id, skill_id, user_id)`）；新权限 `skills.manage`（`platform_admin`/`org_admin` 自动获得）。管理面：`GET /skills`（当前版本 + 历史版本 + 绑定 `bindings.presets/users` + `pending` 未上传引用）、`POST /skills`（ZIP 原始请求体，≤ 2 MiB / ≤ 200 文件 / 解压 ≤ 8 MiB / 拒符号链接·加密·绝对路径·`..`·反斜杠 / 恰好一个 `SKILL.md`，frontmatter 取 `name`/`description`/`version`，缺省 `1.0.0`，规范化重打包并记 `sha256`；同名再传即新增版本并设为当前，同版本重复 400）、`POST /skills/{id}/version`（回滚当前版本）、`POST /skills/{id}/status`、`POST /skills/{id}/bindings` 与 `.../bindings/remove`（`user` 写 `skill_assignments`；`preset` 把技能名追加/移出该预设的 `skills` 列表）；审计 `skill.upload/version/status/bind/unbind`。网关面（会话令牌或 PAT，需 `agent.use`）：`GET /me/skills`（生效预设技能名 ∩ 启用技能包 ∪ 用户直接绑定的启用技能包，读时解析，新建用户自动继承团队预设的技能）、`GET /me/skills/{name}/download`（当前版本 ZIP，响应头 `X-Skill-Version`/`X-Skill-Sha256`；不可见或停用 404）。控制台新增「技能包」页（`/skills`，资源管理分组，`skills.manage` 可见）：上传 ZIP、绑定预设/用户、解绑、版本回滚、启停；「个人接入」页新增「我的技能包」卡片（含下载）。验收：管理员上传技能包并绑定预设/用户 → 员工用 PAT `GET /me/skills` 可见、下载 ZIP 的 sha256 与列表一致、新版本与回滚即时生效、停用或未绑定 404（tests/control_plane/test_skill_packages.py，149 项测试）。**未含**：桌面端客户端内置自动拉取/解压到 `~/.hermes/skills/`（同步接口与下载已就绪，客户端消费待接）、技能包签名。
- [x] **B4 LDAP/AD 认证 + TOTP**（已交付，control_plane 0.10.0）：migration v19 新表 `user_totp`（`user_id` PK、`org_id`、`secret_ciphertext`（Fernet，键来自 `EAP_CREDENTIAL_ENCRYPTION_KEY`）、`status` pending/active、`last_used_step` 防重放、`created_at`/`confirmed_at`）。`control_plane/ldap_client.py`：纯 Python BER 的 LDAPv3 最小客户端（simple bind + subtree equality search + unbind；ldaps 校验证书可配 `EAP_LDAP_CA_CERT_PATH`），无第三方依赖。`AuthService.ldap_login`：先搜后绑（服务账号 `bind_dn`/`bind_password` + `user_attribute` 等式搜索必须恰好命中 1 条）或直接绑定模板 `user_dn_template`（`{username}` 支持 DN 或 UPN 形式，DN 值 RFC 4514 转义、过滤值 RFC 4515 转义）；空密码在联网前拒绝（RFC 4513）；错误/未知统一 401 并计入与本地共享的失败锁定（429）；目录不可达/服务账号失败 503；首次登录 JIT 建号（`subject=ldap:<DN>`，`user.provision` detail `source=ldap-jit, ldap_dn`），`role_map`（组值 → 角色名，大小写不敏感）或 `default_role` 授权，已链接用户每次登录幂等重放映射；同名本地密码账号或已绑定其它 IdP 的账号拒绝（403）；`org` 可留空走 `EAP_LDAP_DEFAULT_ORG`；会话 `idp=ldap`，审计 `auth.login`（含 `ldap_dn`）。`GET /auth/methods`（pre-auth）暴露 `local_login_enabled/ldap/oidc/ldap_default_org`。**TOTP**（`control_plane/totp.py`，RFC 6238 SHA-1/6 位/30 秒/±1 步）：`GET /me/totp`、`POST /me/totp/enroll`（一次性密钥 + `otpauth://` URI）、`POST /me/totp/verify`（pending→active）、`POST /me/totp/disable`（凭动态码）；启用后本地与 LDAP 登录的 `otp` 字段必填，缺失/错误 401 `invalid or missing TOTP code` 并计失败，匹配到的时间步记入 `last_used_step` 拒绝重放；会话专属（PAT 401）；审计 `totp.enable/disable`。控制台：登录页「本地账号 / 企业目录（LDAP/AD）」切换 + 组织可留空 + 动态验证码输入 + 中文错误映射；「个人接入」页新增「两步验证（TOTP）」卡片。配置：`.env.example` / docker-compose 全量传递 `EAP_LDAP_URL/BASE_DN/BIND_DN/BIND_PASSWORD/USER_DN_TEMPLATE/USER_ATTRIBUTE/GROUP_ATTRIBUTE/ROLE_MAP/DEFAULT_ROLE/DEFAULT_ORG/CA_CERT_PATH/TIMEOUT_SECONDS`。测试：tests/control_plane/test_ldap_and_totp.py（回环假目录真实 BER 握手：先搜后绑、直绑模板、空密码零请求、不可达 503、JIT/组映射/冲突 403、锁定 429、TOTP 全流程与重放拒绝、密钥缺失 503；共 153 项通过）。**未含**：startTLS、LDAP 连接池/缓存、凭据轮换 API。
- [x] **B6 客户端版本治理**（已交付，control_plane 0.11.0）：migration v20 给 `devices` 追加 `client_version` / `client_version_seen_at`，新表 `client_releases`（`org_id` 内版本唯一、状态 `draft/canary/active/retired`、`canary_percent`、`notes/download_url/sha256`）与 `client_version_policies`（`org_id` → `min_supported_version`）；新权限 `clients.manage`（`platform_admin`/`org_admin`）。`control_plane/client_versions.py`：版本号 1–4 段纯数字点分（按段数字比较，`0.10.0` > `0.9.0`）、同 org 至多一个 `active` 与一个 `canary`（激活/灰度自动退役同类旧版并返回 `demoted`）、灰度按 `sha256(org:device) mod 100 < canary_percent` 稳定分流、`update_available` 仅目标版本更高时为真（回滚不要求降级）。管理面 `client_version_api.py`：`GET/POST /client-releases`、`POST /client-releases/{id}`（改说明/地址/sha256）、`POST /client-releases/{id}/status`、`POST /client-version-policy`；`GET` 回答发布列表 + 策略 + 设备版本看板（`devices_total`、`devices_below_min`、`by_version[{version,count,below_min}]`、`unknown_version`）；审计 `client_release.create/update/status/policy`。设备面：`POST /devices/heartbeat`（设备令牌）上报版本并返回 `channel/target_version/update_available/upgrade_required/blocked/release`；低于最低支持版本的设备 `POST /devices/tasks/pull` 返回 403（`version_gate_error`），上报达标版本后解除；从未上报版本的设备不拦截。控制台：「客户端版本」页（最低支持版本设置、登记发布、设为正式版/灰度 %/退役、版本看板）。测试：tests/control_plane/test_client_versions.py 3 项（发布/灰度/回滚/看板、最低版本门禁与 403、权限与审计；全量 156 项通过）。**未含**：客户端自动下载安装器、按渠道（beta/stable）多通道、按组织分渠道灰度。
- [x] **B5 剩余：控制面 MCP 只读传输代理**（已交付，control_plane 0.12.0）：migration v21 给 `mcp_servers` 追加 `proxy_mode`（默认 `off` 仅目录；`read_only` 开启代理且要求 `transport=http`）、`secret_ciphertext`/`key_hint`（上游 Bearer 凭据 Fernet 加密，仅示末四位）、`read_only_tools`（白名单 ≤100 项）、`use_count`/`last_used_at`。`control_plane/mcp_proxy.py`：`McpProxyClient` 每次调用独立 `initialize` 握手（响应带 `Mcp-Session-Id` 则发 `notifications/initialized` 并携带会话头，无则按无状态服务器直发），JSON-RPC 2.0 over HTTP POST（`MCP-Protocol-Version: 2025-03-26`），响应兼容普通 JSON 与 SSE `data:` 行；只读策略 `is_read_only_tool`：`readOnlyHint=true` 或列白名单才转发，`readOnlyHint=false` 一律拒绝（fail closed）；`normalize_tools`/`classify_tool` 过滤并归一化工具，`validate_tool_call`（工具名规则 `[A-Za-z0-9_.-]{1,128}`，参数为对象且 ≤64 KiB）。`control_plane/mcp_proxy_api.py`（网关面，会话或 PAT + `agent.use`）：`GET /context/mcp/{id}/tools` 返回只读工具、`hidden_tools` 计数；`POST /context/mcp/{id}/call` 每次先重拉 `tools/list` 校验（未知 404、非只读 403、上游 `isError:true` 以 200 + `is_error:true` 返回），审计 `mcp.tool_call` 只记服务器/工具/参数字节数/`is_error` 不记参数值，成功计入 `use_count`/`last_used_at`；`proxy_mode=off` 或 `stdio`/`sse` 409；上游错误/非法响应 502；凭据无法解密 503。管理面 `context_api.py` 增 `proxy_mode`/`secret`/`read_only_tools` 字段与序列化；`GET /context/tools` 每项增 `proxy_mode`。控制台「上下文服务」页 MCP 表单与列表增代理模式、只读白名单、上游令牌、调用次数。测试：tests/control_plane/test_mcp_proxy.py 3 项（只读策略+白名单+审计+权限可见性、会话握手+SSE+错误路径、凭据 503；全量 159 项通过）。**未含**：legacy SSE（2024-11-05 双通道）与 stdio 代理、OAuth 授权型 MCP 服务器、按用户粒度工具授权。
- [ ] B7 剩余部分（服务账号、对外 OpenAPI 文档、MCP Server 暴露）· B8 资源级 RBAC · B9 剩余（挂载到预设、内置向量知识库）（按路线图顺序继续）。

## 备注

- Weftrix 为 0.1.0，以上能力为其文章自述（未实测）；LingGen 控制面 0.4.0 为 107 项测试 + 容器 E2E 验证过的交付物。
- 本文档为规划稿；**V1.1 进展：B1 已交付（control_plane 0.5.x），B7 个人令牌部分（PAT + 个人模型账号）已交付（0.6.0），B9 知识源目录 + 上下文检索代理与 B5 MCP 工具目录轻量版已交付（0.7.0），B2 Agent 预设模板库已交付（0.8.0），B3 技能包管理已交付（0.9.0），B4 LDAP/AD 登录 + TOTP 已交付（0.10.0），B6 客户端版本治理已交付（0.11.0），B5 MCP 只读传输代理已交付（0.12.0）；当前 0.12.0、159 项测试；B8 及 B7/B9 剩余部分未开始**。B1 交付范围见 `deploy/server/README.md`「企业模型网关（V1.1）」：模型目录（org 隔离 + 角色级可见性 + 目录单价）→ 管理面 → 控制台 → 网关下发 `GET /v1/models` 与 `/v1/chat/completions` 路由（配额/并发/降级、凭证池、计量、SSE 流式）；目录单价优先于 `model_rates` 参与报表计费。尚未含：桌面端自动消费 `/v1/models`（客户端模型选型仍由桌面端自身配置）。
