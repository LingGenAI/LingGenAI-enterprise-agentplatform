# Design — LingGenAI-enterprise-agent-platform（EAP）

## 1. 总体架构

```mermaid
flowchart TB
  subgraph FE["双前端"]
    UA["用户台<br/>Hermes Web/Desktop + 用量页"]
    AD["管理台 apps/console<br/>React + Vite"]
  end
  subgraph CP["自研控制面 control_plane（FastAPI + SQLite）"]
    IAM["IAM：OIDC/本地账号、Session、RBAC"]
    REG["Profile 编排器：用户与 Hermes Profile 生命周期"]
    QUOTA["Quota Proxy：配额检查 → 放行 → 计量"]
    AUDIT["审计服务：哈希链追加写"]
    WF["审批流引擎：挂接 Hermes approval"]
    LIC["License 本地校验：Ed25519"]
    DB[("元数据、计量明细、审计日志")]
  end
  subgraph DP["Hermes 数据面（上游本体，最小改动）"]
    GW["gateway / api-server / ACP"]
    P1["Profile: alice"]
    P2["Profile: bob"]
    CRED["credential pool 多 key 轮换"]
    TOOLS["tools / skills / cron / kanban / MCP"]
  end
  LLM["企业 LLM 端点 / Provider"]
  ISSUER["厂商侧 License Issuer CLI<br/>SQLite 签发台账"]

  UA --> IAM
  AD --> IAM
  IAM --> REG --> GW
  GW --> P1
  GW --> P2
  P1 --> CRED
  P2 --> CRED
  CRED --> QUOTA --> LLM
  GW --> WF
  IAM --> AUDIT
  QUOTA --> AUDIT
  WF --> AUDIT
  LIC --> AUDIT
  CP --> DB
  ISSUER -. 离线签名许可文件 .-> LIC
```

## 2. 关键设计决策

| 编号 | 决策 | 结论 | 理由 |
| --- | --- | --- | --- |
| D1 | 控制面形态 | 独立 FastAPI 服务，不侵入 Hermes 核心 | 降低上游升级和 rebase 成本 |
| D2 | 上游改动策略 | fork + `branding/` 可重放补丁层 + 少量 adapter 挂点；自研代码放入 `control_plane/` | 品牌与治理改动可识别、可审计、可升级 |
| D3 | 用户隔离 | 复用 Hermes Multi-User Profiles，控制面只负责创建、绑定、冻结和恢复 | 避免重造隔离机制 |
| D4 | 计量位置 | 独立 quota-proxy 位于 credential pool 出口与 LLM 端点之间 | 单点拦截模型流量，便于配额和对账 |
| D5 | 管理台 | 新增 `apps/console`（React + Vite）；用户台复用 Hermes Web/Desktop | 管理台自研，用户台最大化复用 |
| D6 | License | 离线 Ed25519 签名 JSON 文件，产品内置公钥校验 | 适配企业内网，无厂商联网依赖 |
| D7 | 打包 | 复用上游 desktop CI 矩阵并替换品牌和更新源；Web 端增加 Compose | 复用已有安装和烟雾测试能力 |
| D8 | 桌面更新源 | 指向 Gitee/GitHub Releases 自有通道，关闭 Nous 更新和遥测 | 白标完整性与合规 |
| D9 | License 签发统计 | 厂商侧 `tools/license_issuer/` CLI 自带 SQLite 台账和按客户聚合报表 | 满足签发数量按客户统计，且台账不进入客户交付物 |
| D10 | Windows 签名 | 默认不购买代码签名证书，提供 SmartScreen 与 SHA256 指引 | 遵循项目成本决策，风险透明 |
| D11 | 移动端路线 | V1 采用 Web PWA + IM 渠道；V2 基于官方 `hermes-mobile-app-connector` 配对协议建设自有客户端；不使用 Nous 官方 App | 官方 App 是闭源 Nous 产品，含 Nous 账号与云电脑入口，无法满足白标；服务端配对与 Device Access 能力可复用 |

## 3. 代码边界

```text
LingGenAI-enterprise-agent-platform/
├── .kiro/specs/linggenai-enterprise-agent-platform/  # 已审定的需求、设计和任务
├── branding/                         # 品牌源图、派生资源、brand.yaml、替换规则
├── control_plane/                    # 自研 FastAPI 控制面
├── apps/console/                     # 自研管理台
├── apps/mobile/                      # V2 自有移动客户端（iOS/Android，可选）
├── tools/license_issuer/             # 厂商侧签发 CLI（不打包进客户产品）
├── scripts/                          # 构建、同步、合规扫描与验证脚本
├── NOTICE                            # 上游版权与项目说明
├── UPSTREAM.md                       # 基线、补丁清单和升级流程
└── Hermes 上游目录                    # 原则上最小改动
```

控制面不得导入具体业务前端；前端仅通过控制面公开 API 访问治理能力。Hermes 内部路径不是控制面的稳定 API，所有挂点必须集中在 adapter 模块并记录到 UPSTREAM.md。

## 4. 数据模型

### 4.1 控制面 SQLite

- `organizations(id, name, status)`
- `teams(id, org_id, parent_id, name)`
- `users(id, org_id, team_id, subject, username, password_hash, status, profile_id)`
- `roles(id, org_id, name, builtin)`
- `permissions(code)`
- `role_permissions(role_id, permission_code)`
- `user_roles(user_id, role_id)`
- `sessions(id, user_id, token_hash, expires_at, idp)`
- `quota_policies(id, scope, scope_id, period, token_limit, request_limit, concurrency_limit, overflow_action, degrade_model)`
- `usage_records(id, ts, org_id, user_id, model, input_tokens, output_tokens, requests, tool_calls, request_id, usage_source, estimated)`
- `usage_daily(org_id, user_id, model, day, input_tokens, output_tokens, requests, tool_calls)`
- `audit_events(id, ts, actor_id, org_id, action, target, detail_json, prev_hash, hash)`
- `approval_flows(id, name, trigger, approver_role, timeout_action)`
- `approval_requests(id, flow_id, requester_id, payload_json, status, decided_by, decided_at)`
- `licenses(id, serial_no, customer, seats, edition, issued_at, expires_at, signature, status)`

所有表包含必要的外键、唯一约束和查询索引。`usage_records.request_id` 唯一，避免重试重复记账；聚合更新与明细写入处于同一事务。

### 4.2 厂商侧签发台账

`issued_licenses(id, serial_no UNIQUE, customer, seats, edition, issued_at, expires_at, status, file_path, revoked_at)`

统计按 `customer` 分组，输出发行文件数、累计席位和各状态数量。状态变更只影响厂商台账；离线产品端撤回限制按 R8.7 处理。

## 5. 核心流程

### 5.1 SSO JIT 登录与开通

1. OIDC 回调校验 state、nonce、签名和 issuer/audience。
2. 按 org_id/groups claim 映射组织和角色。
3. upsert 用户；若无 Profile，则由 REG 创建并绑定 Hermes Profile。
4. 检查 License 席位和有效期。
5. 签发 session，写审计事件。

### 5.2 带配额的模型调用

1. Hermes 请求经 credential pool 出口进入 quota-proxy。
2. proxy 解析用户、组织和模型上下文，不信任客户端自报身份。
3. 读取组织、角色、用户策略并取最严格限制。
4. 检查周期用量和并发；决定放行、阻断或降级。
5. 请求完成后按 provider usage 落明细和日聚合；流式请求在流结束后结算。
6. 超额返回 429 和用量页指引；所有超额与降级写审计。

### 5.3 审批

高危动作触发 approval_request，通知对应 approver_role。审批通过后由原执行上下文继续，不允许审批人替换请求参数。通过、驳回、取消和超时均写审计。

### 5.4 License 门控

控制面启动和每次登录时校验签名、序列号、有效期、版本等级和席位。无许可进入试用；过期进入宽限期或只读。签发 CLI 在厂商侧生成密钥对、序列号和许可文件，并记录台账。

## 6. 品牌白标方案

- `branding/assets/source-logo.png`：用户确认的品牌源图。
- `branding/assets/`：构建时生成 icns、ico、png、tray 和 splash，派生文件不手工修改。
- `branding/brand.yaml`：产品名、资源映射、文案映射和主题配置。
- 构建脚本：替换图标、关于页、OAuth 回调页；移除 Nous Portal 登录路由与 portal 入口；关闭 Nous 更新和遥测端点。
- OAuth：所有第三方 OAuth Client 均由企业或项目自有配置提供，不复用 Nous Client ID。
- 合规扫描：扫描产品可见保留词，并对 LICENSE、NOTICE、UPSTREAM.md 和必要兼容代码设置精确豁免。

## 7. 控制面 API 概要

所有业务 API 需要鉴权，管理 API 需要对应权限点。

| API | 用途 |
| --- | --- |
| `/health` | 健康检查 |
| `/auth/oidc/*` | OIDC 登录和回调 |
| `/auth/local/login` | 本地兜底登录 |
| `/users` | 用户 CRUD、禁用和 Profile 状态 |
| `/roles` | 角色和权限管理 |
| `/quota/policies` | 配额策略管理 |
| `/usage/report` | 用量与账单报表，支持 CSV |
| `/audit/search` | 审计检索与导出 |
| `/approvals/*` | 审批申请和处理 |
| `/license/status` | 许可状态 |
| `/license/activate` | 离线许可激活 |
| `/admin/profiles/{freeze,resume}` | Profile 冻结和恢复 |

## 8. 错误处理与安全边界

- quota-proxy 故障默认 fail-close；如管理员配置 fail-open，必须告警并写审计。
- 控制面不可用时，不允许新的鉴权、配额、审批或许可动作。
- 计量异常保留原始 provider usage 和代理日志，以对账补齐；差异写审计。
- 密码采用专用慢哈希；session 和敏感凭证只存哈希或密文。
- 审计哈希链使用规范序列化，密钥和校验参数不入日志。
- License 公钥可随产品发布，签发私钥只存在厂商侧安全存储中。

## 9. 打包与同步

- GitHub 保留完整上游历史和权威 commit/tag；Gitee `LingGenAI-EAP` 使用线性产品快照，不带上游历史。发布时 GitHub tag 映射为同版本 Gitee Release，安装包附 SHA256SUMS。
- 双远端同步采用显式、可重复脚本：GitHub 推送产品分支，Gitee 由 `scripts/sync-gitee-slim.py` 生成新的快照提交，不使用会覆盖未同步工作的强制推送。
- upstream 只读追踪，不作为产品镜像同步目标。
- Windows 未签名包的下载页必须展示 SmartScreen 提示和校验和验证方式。

## 10. 测试策略

- 单元测试：RBAC、最严配额策略、聚合与幂等、License 签验、签发统计、审计哈希链。
- 集成测试：SSO JIT、Profile 创建与冻结、alice/bob 隔离、超额阻断与降级。
- E2E：安装、登录、开通、会话、计量、审计和 CSV 导出。
- 构建验证：macOS/Windows 安装包烟雾测试和 Web Compose 健康检查。
- 合规测试：MIT 文件存在、Nous 登录入口不可用、自有 OAuth 配置生效、保留词扫描通过。
- 移动端测试（V1/V2）：iOS Safari PWA 安装与安全区适配、IM 渠道配对与审批、Device Access 六类能力、逐设备授权撤销、推送加密预览。

## 11. 移动端方案

### 11.1 V1：Web PWA + IM 渠道

- 用户台 Web 端提供 responsive 布局、Web App Manifest、iOS `apple-mobile-web-app-capable` 与安全区适配，可在 iOS Safari「添加到主屏幕」后全屏使用。
- 企业微信、钉钉、飞书等 IM 渠道复用 gateway 平台插件接入；账号与组织仍由控制面会话和 Profile 绑定，不引入 Nous 账号。
- 手机端可完成登录、对话、审批和用量查询；V1 不承诺原生 Device Access。

### 11.2 V2：自有移动客户端

- 客户端通过控制面鉴权的 dashboard 连接调用 `hermes-mobile-app-connector` 配对接口：`POST /api/plugins/hermes-mobile-app-connector/pair`、`PUT /devices/{device_id}`、`POST /devices/{device_id}/pending`、`POST /devices/{device_id}/results/{request_id}`。
- Device Access 复用 `mobile_device` 工具集（16 个工具），手机执行原生 API，agent 不运行在手机上。
- iOS 能力矩阵：EventKit 日历与提醒事项、HealthKit、Contacts、前台定位、AlarmKit 闹钟与计时器、静默 APNs 后台唤醒；Android 提醒事项不可用。
- push relay 自托管，配置 `HERMES_MOBILE_PUSH_RELAY_URL` 与安装密钥；通知预览 AES-256-GCM 端到端加密，Live Activity 只发送计数与 HMAC 标识。
- 客户端独立品牌与图标，不出现 Nous 登录、账号或云电脑入口；分发按客户许可模式选择 App Store、TestFlight、企业签名或 MDM，并记录 Apple Developer 账号与证书责任人。

### 11.3 安全与限制

- 配对令牌服务端只存哈希；每次 agent 启动默认无设备权限，授权按设备和 Profile 隔离。
- 撤销授权立即取消排队请求并清理服务端缓存；请求与结果默认 24 小时清理。
- 已知限制：定位仅前台；iOS 提醒事项可用而 Android 不可用；后台唤醒依赖 APNs/FCM 与 relay 配置；TestFlight 构建有效期 90 天，不适合作为长期企业分发通道。

## 12. Web 用户台重构（Track W）

- 范围：`web/` 用户台（`hermes dashboard` → 9119）；对话面继续是内嵌 `hermes --tui`（xterm + `/api/pty`），不重写为 React（`web/AGENTS.md` 约束）。
- 品牌：`LingGenBrand`（`web/public/linggenai-mark.png` + 字标 + 副标）；图标/ favicon 由 `branding.assets` 从 `branding/assets/source-logo.png` 生成并 `--check` 校验；i18n 17 locale 去 Hermes/Nous，保留小写 CLI 与 `~/.hermes` 路径；`branding.compliance` 覆盖 `Nous Research`/`Nous-reviewed`。
- 动效：`web/src/lib/motion-preference.ts` 管 `system | on | off`（localStorage `linggen-motion`），解析结果写 `<html data-motion="on|off">`，系统 `prefers-reduced-motion` 永远优先；`AnimatedNavIcon` 与 `brand-loader` 等 CSS 动效全部由该属性门控，ThemeSwitcher 提供「动效」段。
- OpenBot 借鉴边界：只借鉴布局/交互模式（图标动效、Motion 开关、动态 logo/加载、Needs you 分组、主题过渡），**不复制** openbot-hub 代码或资产（PolyForm Noncommercial，商用不可用）。
- 桌面差距（W1 已交付）：命令面板（`CommandPalette`，⌘K）、统一设置中心（`/settings`）、收件箱（`/inbox` 控制面 approvals + 侧栏角标）、会话导入（`/session-import` 走网关 `session.foreign.*`）、会话搜索（面板 FTS + SessionsPage）、主题切换过渡（`theme-transition` 320ms，data-motion 门控）。
- W2 企业能力接入（已交付）：
  - 控制面 Track A A0：迁移 v14 新增 `agents`（owner/sponsor/team/risk_tier/version/blueprint/lifecycle_state）、`agent_lifecycle_events`、`context_candidates`；`registry_api.py` 暴露 `GET/POST /agents`、`GET/PATCH /agents/{id}`、`POST /agents/{id}/transition`、`GET /agents/{id}/events`、`GET/POST /context/candidates`、`POST /context/candidates/{id}/decision`。组织边界内读取/写入，跨组织 404；RBAC 新增 `agents.manage`/`agents.approve`/`context.review`；审批/评审职责分离（审批人/评审人 ≠ 负责人/作者）；写操作写审计事件；`/auth/me` 返回 `permissions` 供前端门控。
  - 用户台：`/agents` 花名册页（状态机按钮、蓝图、生命周期记录、登记表单，按权限门控）；`useNeedsYou` 5s 轮询聚合 approvals（inbox pending + mine approved）与 context candidates（inbox pending），失败 fail-open；`/inbox` 增加候选评审/我的候选两块。
- W3 收尾（已交付）：
  - 用户台可见品牌清零：`web/src` 剩余可见 "Hermes" 文案（错误串、System/Plugins/Channels/Skills/MCP 文案、会话来源名、主题显示名）统一改 LingGenAI；仅保留 i18n 键名/代码标识符与小写 CLI。
  - 管理台（`apps/console`）：权限模型与后端对齐（`agents.manage`/`agents.approve`/`context.review`，`NavEntry.orPermissions`）；新增「智能体花名册」与「上下文候选」两页（`/agents`、`/candidates`），复用控制面 `/agents`、`/context/candidates`；职责分离与权限门控在前端隐藏/禁用、后端强制。
- W4 收尾（已交付）：
  - `hermes agents` CLI（Track A A0）：`discover` 纯文件系统发现本机 Agent（Hermes profiles / Claude Code / Codex / OpenCode / WorkBuddy，blueprint 用 `~/` 相对路径）；`register` 读 `/agents` 后按名称幂等 `POST /agents`（默认 owner=token 用户，新建 `draft`），部分失败返回 1；凭据 `--control-plane`/`EAP_CONTROL_PLANE_URL` 与 `--token`/`EAP_CONTROL_PLANE_TOKEN`（stdlib urllib 客户端，不引入 FastAPI 依赖）。
  - 文档：`cli-commands.md`（en + zh-Hans）与 `deploy/README.md` 增加 `hermes agents` 说明/运行手册。
- W5 Agent Token + 策略引擎（已交付，Track A A1 第一批 A1-1/A1-3）：
  - 迁移 v15：`agent_tokens`（token_hash 唯一、TTL、revoked_at、use_count/last_used_at、org/agent 外键）与 `policy_rules`（org 隔离、action/resource 模式、effect `allow|ask|block`、enabled、`(org_id, name)` 唯一）。
  - `agent_tokens.py`：仅 `active` agent 可签发（409）；明文 `agt_…` 只在签发响应出现一次，库中只存 SHA-256；TTL 上限 1h；`verify_agent_token` 同时校验哈希命中、未撤销、未过期、agent 仍为 `active`，命中即更新使用计数（撤销即时生效，满足 < 60s 退出条件）；`transition_agent` 到 `suspended`/`retired` 联动撤销该 agent 全部 token。
  - `policy.py`：action 精确或 `*` 结尾前缀匹配，resource 精确或 `*`；specificity（精确 action > 前缀；resource 精确 > 通配 > 不限）排序取第一条命中；无匹配默认 `block`（fail-closed，未知动作即 block）。
  - `policy_api.py`：`POST/GET /agents/{id}/tokens`、`POST /agents/tokens/{id}/revoke`（`agents.manage`）；`GET/POST/PATCH/DELETE /policy/rules`（新权限 `policy.manage`，org_admin 具备）；`POST /policy/evaluate` 双鉴权（session 可评估本 org 任意 agent；agent token 只能评估所属 agent，否则 403）。
  - 审计：`agent.token.issued/revoked`、`policy.rule.created/updated/deleted` 进哈希链；`/policy/evaluate` 为高频只读判定，不进审计链（A1-5 审计扩字段留 W6）。
- W6 A1 收尾（已交付：审批闭环 + 审计扩字段 + 网关接入，A1-4/A1-5/A1-1 网关侧）：
  - 迁移 v16：`approval_requests` 增 `requester_type`（`user|agent`）与 `requester_agent_id`；`usage_records` 增可空 `agent_id`。
  - `POST /policy/enforce`：动作闸门——`block` → 403（含 rule_hit）；`allow` → 200；`ask` → 创建 `agent.action` 审批（`requester_id` = agent owner 人类责任人、`requester_type=agent`、`requester_agent_id`；payload 原样保存），无 flow 配置 → 403 fail-closed（`ask` 永不放行）；审批人 ≠ owner（`decide` 扩职责分离校验）。
  - 审计扩字段：`record_event` 新增可选 `initiator_type/initiator_id/on_behalf_of/agent_chain/rule_hit`，写入 detail JSON（哈希链覆盖，旧事件形状不变）；`search_events` 与 `/audit/search` 新增 `initiator_type`/`agent_id` 过滤（`json_extract`）。
  - quota-proxy：`Authorization: Bearer agt_…` 走 `verify_agent_token`（身份=agent、配额按 owner 判定），`usage_records.agent_id` 落库；session 与 agent token 双通道，均无效 → 401。
- W7 管理台企业能力可视化（已交付，console）：
  - `lib/permissions.ts`：`policy.manage` 权限 + `/policy`「策略规则」导航（org_admin 具备）；`lib/api.ts`：`PolicyRuleItem`/`AgentTokenItem` 客户端（list/create/toggle/delete rules；issue/list/revoke tokens），`ApprovalItem` 扩 `requester_type`/`requester_agent_id`。
  - 新页 `pages/PolicyPage.tsx`：规则列表（effect 徽标 allow/ask/block）、创建表单（action/resource/effect）、启停、删除，写操作按 `policy.manage` 门控。
  - `AgentsPage.tsx` 详情新增 token 管理面板：仅 `active` 显示「签发」；签发响应的明文 `agt_…` 一次性展示（提示不再可见）；列表只含 key_hint/过期/撤销/使用计数；单条撤销。
  - `ApprovalsPage.tsx`：申请人列显示「智能体」徽标（requester_type=agent 时附 agent_id）；审批流 trigger 下拉新增 `agent.action`。`AuditPage.tsx`：检索加 `initiator_type` 下拉与 `agent_id` 输入。`App.tsx` 注册 `/policy` 路由。
- W8 委托 OBO 链 + A1 收官（已交付，A1-2）：
  - 迁移 v17：`agent_delegations`（`from_agent_id`/`to_agent_id` CHECK ≠、`scope` 动作模式、`token_hash` UNIQUE、TTL、`revoked_at`、use_count、双向索引）。
  - `delegations.py`：凭证模式与 agent_tokens 一致（明文 `dlgt_…` 仅签发响应一次、库存 SHA-256、TTL ≤ 1h）；签发要求双方 `active`（409）；`verify_delegation` 同时校验双方仍 `active`；挂起/退役双向联动全撤。
  - 路由：`POST /agents/{id}/delegations`（session `agents.manage` 或 from agent 的 agent token；`max_depth>1` → 400 不支持链式转委托）、`GET /agents/{id}/delegations`（from/to 双视角）、`POST /agents/delegations/{id}/revoke`。
  - enforce 委托分支：`body.delegation_token`（仅 agent token 通道；delegation 的 to 必须是持 token 的受托方，否则 403）→ 判定 = scope 覆盖 AND `strictest(evaluate(from), evaluate(to))`（block>ask>allow，交集不放大）；`ask` 交集走 `agent.action` 审批（requester=受托方 owner）；审计 `policy.enforced` 带 `agent_chain=[from, to]`、`on_behalf_of`、`delegation_id`。console `AgentsPage.tsx` 委托面板（受托方下拉=本 org 运行中智能体、一次性明文、双向列表、撤销）。
- 仍未交付：桌面专有 Bot Mode / Starmap / Pets 不在一期；`context/candidates` 是控制面 SQLite 轻量队列（完整 ECL 在独立 PostgreSQL 库）；链式转委托（v1 单层 OBO，`max_depth>1` 显式拒绝）；用户台（web/）普通用户策略自查；A2 生命周期（离职联动/不活跃/chargeback）。Track A A1（身份+委托+策略）本仓范围至此全部交付。
- W9 治理运营（已交付，A2-1/A2-2/A2-3/A2-4）：
  - `control_plane/hr.py` + `POST /users/{user_id}/offboard`（`users.manage`，body 可带 `successor_id`）：撤销该用户全部 session → 名下智能体全撤 token 与双向委托 → 有继任者则 `UPDATE agents SET owner_id`（审计 `agent.owner_transferred`），否则经 `transition_agent` 转 `suspended`（复用 W5/W8 联动）；用户置 `disabled`；审计 `user.offboarded`（含处置计数）。
  - `control_plane/agent_activity.py` `sweep_inactive_agents`：最后活动 = `max(agent_tokens.last_used_at, usage_records.ts)` 回退 `created_at`；超 `agent_inactive_warn_days`（默认 30）审计 `agent.inactivity_warning`；超 `agent_inactive_suspend_days`（默认 90）悬停并全撤凭证（审计 `agent.suspended_inactive`）。app lifespan 周期任务（`agent_sweep_interval_seconds` 默认 3600，单次失败不杀循环）+ `POST /agents/sweep-inactive` 手动触发（`agents.manage`）。
  - `reports.py` scope 扩 `agent`（`usage_records.agent_id` 明细聚合、label=智能体名）与 `cost_center`（join `agents.cost_center`）；成本经 `model_rates`，无费率入 `unrated_models`；agent 维度仅覆盖 agent token 流量（usage_daily 无 agent 列，已写明）。console ReportsPage scope 下拉新增「智能体」「成本中心」。
- W10 用户台策略自查（已交付，web/）：
  - `web/src/lib/control-plane.ts`：`PolicyDecisionView` + `evaluatePolicy(agentId, action, resource?)`（`POST /policy/evaluate` 的 session 通道，零后端改动）。
  - `AgentsPage.tsx` 详情面板新增「模拟动作判定」卡片：action/resource 输入 → 判定徽标（allow/ask/block）+ 命中规则名；无匹配显示「未命中任何规则（默认禁止）」——fail-closed 语义对普通用户可见。自查只读，不产生审批或执行；写操作（登记/流转）权限门控不变。
  - i18n：`agentsPage` 扩自查文案（en/zh/zh-hant）。
- W11 managed policy 落地（已交付，A3-2 v1 组织级 limits）：
  - 迁移 v18：`managed_settings`（`org_id` PK，`agent_token_max_ttl`/`delegation_max_ttl` 可空=默认）。`managed.py`：无行 → 默认 3600（硬顶代码常量）；org 值 ∈ (0, 3600]（管理员只能收紧不能放宽）；`upsert` 审计 `managed_settings.updated`。
  - 域接入（limits 生效）：`issue_agent_token` / `grant_delegation` 将 TTL clamp 至 org 上限（超硬顶仍 400）；无配置行为不变（向后兼容）。
  - `managed_api.py`：`GET /managed-settings`（返回生效值 + 默认值）、`PUT /managed-settings`（`policy.manage`）。
  - console PolicyPage「组织管控」卡片（两上限 + 保存）。**边界**：`locked` 默认值与 `maxRuntimeMode` 裁剪在 agent runtime（A3-1 ACP 适配）接入前无消费者，不做 dead config；待 A3-1 落地时随 `linggen_policy_client` 一并移植。
- W12 A3-1 第一批（已交付：agent 心跳与能力上报 + hermes 侧 policy 客户端）：
  - 迁移 v19：`agents` 增 `last_seen_at` 与 `runtime_capabilities`（JSON 字符串，capabilities {models, tools, version}）。
  - `agents.py`：`Agent` 扩两字段；`record_heartbeat`（须 `active` 409；`last_seen_at=CURRENT_TIMESTAMP`）。`POST /agents/{id}/heartbeat` **仅 agent token**（session → 403 机器通道；挂起/退役后 token 已被联动撤销 → 401，runtime 即知下线）。心跳不进审计链（运营信号）。
  - `agent_activity.py`：last_activity = `max(token last_used, usage ts, last_seen_at)` 回退 `created_at`——心跳参与不活跃判定。
  - `hermes_cli/policy_client.py`：复用 `control_plane_client._request`；`evaluate`/`enforce`/`heartbeat`（凭据 `EAP_CONTROL_PLANE_URL`/`EAP_AGENT_TOKEN`）；CLI `hermes agents heartbeat` 一次性上报。console AgentsPage 显示「最后心跳」与 capabilities。
- W13 治理通知触达（已交付，A2-2 闭环 + W12 文档补账）：
  - 迁移 v20：`notifications`（org/recipient/kind/agent_id/title/detail_json/created_at/read_at）。
  - `notifications.py`：`notify` 落一行；`notify_agent_governance` 送 owner + org 内 `agents.manage` 持有者（builtin/自定义角色并查，收件人去重）；`list_notifications`（未读在前，本人 org 内）；`mark_notification_read`（仅收件人本人）。
  - sweeper 集成：`inactivity_warning` / `suspended_inactive` 分支在写审计事件的同时插通知。通知本体不进审计链（触发事件已在链上）。
  - `notifications_api.py`：`GET /notifications`（登录即可，`{notifications, unread}`）、`POST /notifications/{id}/read`。
  - web `InboxPage.tsx` 第五块「治理通知」（卡片 + 标记已读，未读高亮）+ i18n 三份；`cli-commands.md`（en/zh-Hans）补 `hermes agents heartbeat` 文档。
- W14 企业能力总验收套件（已交付）：
  - `scripts/e2e/enterprise_acceptance.py`：单次 demo 环境顺序执行 W2–W13 全场景——真实 `discover_local_agents()`（本机 21 agent：16 Hermes profiles + Claude Code/Codex/OpenCode/WorkBuddy）→ 真实登记两个并推 active → enforce 三态 / 自批 403 / 双人审批执行 → 委托交集不放大 + 链审计 → managed clamp（token span 断言）→ **`hermes_cli.policy_client` 真实心跳与 evaluate**（客户端库代码路径，非裸 urllib）→ `POST /agents/sweep-inactive` 手动触发 → 通知送达 + 已读 → 离职全回收（含继任者路径）。一条命令（`start_demo → enterprise_acceptance → stop_demo`）可重复验收。
- W15 A3-1 v1 企业管控运行时（已交付：策略裁剪 → 运行 → 上报）：
  - **边界实证**：本机 CLI 无 JSON-RPC ACP——`claude --help` 无 `acp` 子命令，其编程接口为 `-p --output-format=json` + 预授权参数（`--allowedTools`/`--disallowedTools`/`--permission-mode`）。因此 EAP 的管控语义为**启动前策略裁剪 + 事后上报**（`workbuddy acp` 的 JSON-RPC 实时应答留后续适配）。`locked`/`maxRuntimeMode` 的移植随此后置。
  - `hermes_cli/agent_runtime.py`：`gate_tools`（逐工具 `policy_client.enforce("tool.<name>")`：allow→放行；`ask`/`block`→拒——ask 未获批准不放行；**持凭据但控制面不可达 → 抛错拒绝运行**（fail-closed）；无凭据 → `None`（本地模式））；`run_claude`（spawn `claude -p --output-format=json [--model] [--allowedTools …] [--disallowedTools …]`，超时控制，解析结果 JSON：`result`/`total_cost_usd`/`num_turns`/`is_error`）。
  - CLI `hermes agents run --agent claude --prompt … [--model] [--tool …]`（`--tool` 候选集，默认常用八工具）：gate → 运行 → 输出结果与成本。测试以 PATH 注入假 `claude` 桩验证 argv 翻译与 JSON 解析（不调真实 API）。
- W16 A3-1 用量上报闭环（已交付，CLI 直跑流量进 chargeback）：
  - `POST /agents/self/usage`（**仅 agent token**）：body `{model, input_tokens, output_tokens, requests?, tool_calls?, request_id?}` → `usage_records`（`estimated=1`、`usage_source="runtime"`、`user_id`=owner、`agent_id` 派生自 token、`request_id` 幂等 INSERT OR IGNORE）；不写审计（运营数据）。挂起/退役 → token 已撤 → 401。
  - `hermes_cli/policy_client.report_usage`；`run_claude` 解析 payload 的 `usage`/`model` 入 `RunResult`；`hermes agents run` 有凭据且拿到 usage 时运行后自动上报（上报失败仅警告不阻断输出）。报表 `agent`/`cost_center` 维度因此自动覆盖 CLI 直跑流量（estimated 口径，成本仍按 `model_rates` 从 tokens 计算，自报 `cost_usd` 仅终端展示不入库）。
- W17 hermes 自身作为受控 runtime（已交付，A3-1 多 runtime）：
  - **实证**：本机 `codex` 为 hermes profile 包装（非 OpenAI Codex CLI）——多 runtime 的现实对象是 hermes 自己；hermes 自带 `-z` oneshot、`-t` toolsets 白名单与 `--usage-file`（estimated cost/tokens/model/api_calls 报告，`hermes_cli/oneshot.py::_write_usage_file`）。
  - `agent_runtime.py` 扩：`build_hermes_argv`（`hermes -z <prompt> -t <allowed,toolsets> --usage-file <path> [-m <model>]`——`-t` 即白名单，deny 即不启用）与 `run_hermes`（spawn + 读 usage-file JSON 入 `RunResult`：model/tokens/`requests=api_calls`/cost）。
  - `hermes agents run --agent hermes`：gate 候选 = toolsets（默认 `safe/web/vision/debugging`，策略 action `tool.<toolset>`）→ `run_hermes` → 自动上报（W16 通道）。测试以假 `hermes` 桩（写 usage-file）验证。
- W18 ACP client 会话（已交付，A3-1 完整会话核心——实时权限应答）：
  - **纯 stdlib 自实现**（本机未装 `acp` extra，控制面/CLI 测试不能依赖 optional 依赖）；协议事实取自本仓 server 源码（`acp_adapter/permissions.py`：选项集 `allow_once/allow_session/allow_always/deny/deny_always` 与 `AllowedOutcome(optionId)` 应答结构）。
  - `hermes_cli/acp_client.py`：换行分隔 JSON-RPC 帧层；`AcpAgentSession`（读泵线程 + 同步 API）：`initialize` → `session/new` → `session/prompt`（流式收 `session/update` 的 `agent_message_chunk` 汇总文本）；**`session/request_permission`（server→client 请求）实时应答接 `policy_client.evaluate`**——action = `tool.<toolCall.kind>`，allow → `allow_once`（无则首个 `allow_*`），ask/block → `deny`（fail-closed，策略不可达也 deny）。
  - CLI `hermes agents run --agent acp`（spawn `hermes acp`）。测试与验收以**桩 ACP server**（python 脚本）为主——真实 `hermes acp` 依赖未装的 `acp` extra，为显式边界。
- W19 console 治理通知（已交付，管理台侧收件箱，零后端改动）：
  - `lib/api.ts`：`NotificationView` + `fetchNotifications`/`markNotificationRead`（复用 W13 的 `GET /notifications` 与 `POST /{id}/read`）。
  - `permissions.ts`：导航 `/notifications`（`agent.use`——管理台所有角色持有；auditor 不是 agent 治理收件人故无入口）；`NotificationsPage.tsx`（未读琥珀高亮、已读置灰、标记已读、kind 中文徽标）；`App.tsx` 注册路由。
- W20 managed policy `locked` 语义落地（已交付，组织锁定工具集）：
  - W11 曾判定 `locked` 无消费者不造 dead config——W15 的 gate 层已是真实消费者，语义成立。
  - 迁移 v21：`managed_settings.locked_tools`（JSON 数组，空=未锁定）。`managed.py`：`upsert_managed_settings` 接受 `locked_tools`（校验：列表、元素非空字符串、去重；空列表=清除锁定）；`get_managed_settings` 返回解析后数组；`effective_locked_tools` 返回 `list[str] | None`。
  - 机器读取通道：`GET /agents/self/locked-tools`（policy_api，agt_ token 解析到本 org；session 同样可读——答案 org 级非机密）。`GET /managed-settings` 保持 `policy.manage`（管理读写面），机器 token 不走它。
  - gate 集成：`hermes agents run` 有凭据时先取锁定集——非空时候选 = **locked ∩ 用户请求**（锁定优先裁剪，空交集拒跑）；未配置行为不变。console PolicyPage 管控卡片加锁定工具输入（逗号分隔）。opencode 适配因沙盒拦截接口探测，记为后续候选。
- W21 受控链式转委托（已交付，OBO 多跳 ≤ 深度 3）：
  - v1 的 `max_depth > 1` 显式拒绝升级为受控链：迁移 v22 `agent_delegations.parent_delegation_id`（NULL=根）。
  - `delegations.py`：`MAX_DEPTH=3`；grant 校验父链（同 org、父有效、新 from = 父 to、`_scope_narrows`（父通配 ⇒ 子以前缀开头；父精确 ⇒ 相等）、expires ≤ 父）；`verify_delegation` 沿 parent 上溯整链（任一环撤销/过期/挂起 → None，fail-closed 懒失效，不级联写）；`DelegationContext` 扩 `agent_chain`（根→…→from）+ `scopes`（全链）；`list_delegations` 返回 `parent_delegation_id`/`depth`。grant 形参 `max_depth` 删除（深度由链决定）。
  - enforce（policy_api）：链上每个 scope 都须覆盖 action；decision = strictest(链上所有 agent 策略)（三方以上同理循环）；`on_behalf_of` = 链根；审计 `agent_chain` = 全链 + trustee。审批 accountable human 仍 trustee owner（语义不变）。
  - 诚实边界（W22 关闭）：策略规则当时为 org 级（`evaluate_policy` 对 `agent_id` 形参 `del`）——链交集机制就位但 per-agent 区分不生效。
- W22 agent 维度策略规则（已交付）：
  - 迁移 v23：`policy_rules.agent_id`（NULL=组织级）+ `idx_policy_rules_agent`；创建智能体级规则校验 agent 属本 org（404），名称唯一性仍 org 级（无论作用域）。
  - `evaluate_policy` 覆盖语义：`agent_id` 给定时先查该 agent 专属规则，**有命中即完全覆盖组织级**（不混排——agent 管理员的一票决定，可预测），无命中回退组织级；两段各自仍按 specificity、平局取最早；两段均无命中 → block。`agent_id=None` 时只查组织级（原行为不变）。
  - 自动受益面：`/policy/evaluate`（W10 用户台策略自查）、`/policy/enforce` 单 agent、W21 链式逐跳交集（per-agent 区分生效）、W15/W17 gate `enforce` 路径。
  - console PolicyPage：规则表「作用域」列（组织 / 智能体名——名称取自花名册）、创建表单「适用智能体」下拉（默认组织级）。
- W23 审批超时通知闭环（已交付）：
  - `approvals.py` `expire_due`：置 `expired` 的同时向 requester 投 `approval.expired` 通知（`notifications.notify`；title 含触发器与请求摘要、detail 带 `request_id`）。懒触发时机（GET /approvals）、审计、410 语义不变——通知只是把已有事件送达人。
  - console `ApprovalsPage` 与 web `InboxPage`：审批卡片显示 `expires_at`，过期「已超时」徽标 + 置灰。
- W24 用户台自助提额申请（已交付，quota.overflow 生产者 UI）：
  - W6 的 `POST /approvals`（trigger `quota.overflow`，`_validate_overflow_scope` 限本人/本 org）一直是生产者端点但无 UI。web `lib/control-plane.ts` 加 `QuotaRaisePayload` + `requestQuotaRaise()`。
  - `UsagePage` 配额策略行：`user`（scope_id=自己）与 `org` 行提供「申请提额」行内表单——**全字段预填现值**（执行器 `upsert_policy` 全列覆盖，漏填即清空，预填防误清）；`role` 行提示联系管理员；提交后显示审批号。
  - 审批侧走既有管理台 inbox（ApprovalsPage）与双人审批 + `_execute_quota_overflow`；验收场景 16 全链（限额 → 超额 block → 申请 → 审批 → 执行 → 策略提升 → 放行）。
- W25 用户 API key 自助管理（已交付，程序化访问凭证）：
  - 迁移 v24 `user_api_keys`；`user_keys.py`：`issue_user_key`（`usr_` 前缀一次性明文、SHA-256、TTL 默认 30 天/硬顶 90 天——与 agt_ 短期凭证不同属长期凭证语义）、`verify_user_key` 返回 `verify_session` 同形 7 元组（id=key_id、idp=`api_key`；join users 校验 active）、list（无明文）、revoke。
  - `http_common.authenticated_user`：session miss 且 `usr_` 前缀 → key 解析——全部既有端点自动接受，权限=本人角色；key 亦可管理本人 key。
  - API：`POST/GET /auth/keys` + `POST /auth/keys/{id}/revoke`（session 或 key 鉴权）；审计 `user_key.issued/revoked`。web 新页 `/api-keys`（签发/一次性明文/撤销）+ UsagePage 入口。
- W26 管理台治理补齐（已交付，审计导出 + 用户密钥治理）：
  - `user_keys.py`：`list_org_user_keys`（org 全量、join users 带 username、无明文）；`revoke_org_user_key`（org 维度撤销任意用户的 key——审计 `user_key.revoked` 的 **actor=执行管理员**，与自管撤销区分）。admin_api：`GET /admin/user-keys`（`users.manage`）+ `POST /admin/user-keys/{id}/revoke`。
  - console：AuditPage「导出 CSV」（过滤参数透传 `format=csv`，blob 下载——后端 `events_csv` 已在，UI 是超前承诺的补齐）；新页 `UserKeysPage`（`/user-keys`，`users.manage`）：org 全量 key 表 + 撤销。验收场景 18。
- W27 审批待办通知 approver（已交付，审批通知闭环另一半）：
  - `request_approval` 在 pending 落库后向 flow 的 approver_role 持有者投 `approval.pending` 通知（role 解析沿 notifications.py 的 builtin 模式——`r.org_id = ? OR (r.org_id IS NULL AND r.builtin = 1)`；title=触发器+payload 摘要；detail 带 `request_id`/`trigger`）。requester 兼任 approver 也收（知情非决策）；decide/expire 不重复投。
  - console `NotificationsPage` 与 web `InboxPage` kind 映射加 `approval.pending` →「待审批」。验收场景 19。
- W28 opencode runtime 适配（已交付，text 输出级）：
  - **argv 证据（grep -a 二进制字符串，执行被沙盒拦而读取不拦）**：`opencode run … for non-interactive scripting`、`-f file.ts attach files via CLI`、`--attach connect to a running server`。`--json` 在二进制出现 16 次但不能确凿归给 `run`——**不猜**，故无 JSON 解析。
  - `agent_runtime.py`：`build_opencode_argv`（`["opencode", "run", prompt]`）+ `run_opencode`（stdout 文本级 `RunResult`；非零退出 `GateError`；无 model/tokens → `usage_payload=None` 不上报）。
  - `agents run --agent opencode`：整体准入（gate 沿 `DEFAULT_TOOL_CANDIDATES`，action `tool.Read`）→ run → 打印文本。验收场景 20。
- W29 maxRuntimeMode 落地（已交付，claude 运行模式上限）：
  - **证据（grep -a claude 二进制字符串）**：`--permission-mode acceptEdits`、`else if(K==="auto")_.push("--permission-mode auto")` 的 push 逻辑、`bypassPermissions`×181/`acceptEdits`×135。管控序 `default`(0) < `acceptEdits`(1) < `bypassPermissions`(2)；`plan` 是只读并行模式不入管控序。
  - 迁移 v25 `managed_settings.max_runtime_mode`（''=未设）；`managed.py` MODE 层级 + `effective_max_runtime_mode`；`GET /agents/self/locked-tools` 响应加 `max_runtime_mode`（向后兼容）。
  - `build_claude_argv` 加 `permission_mode`（实证旗标）；`clamp_runtime_mode`（requested 超上限 → 钳到上限，上限只降不升）；`agents run --mode`（claude 专用）。console 管控卡片「运行模式上限」下拉。验收场景 21。
- W30 密码策略（已交付，强度校验 + 登录失败锁定）：
  - 迁移 v26：`users.failed_login_count`/`locked_until`。
  - `security.validate_password_strength`（非空密码 ≥10 字符且含字母与数字；空串通过——SSO 用户）；校验挂 **API 层**（`directory_api.create_user_api` 哈希前）——域函数 `create_user` 不动（seed/内部路径可信，测试弱密码不受影响）。
  - `auth.local_login`：锁定中 401 明示剩余分钟（内部平台 UX 优先于防枚举）；密码错 `failed_login_count+1` + 审计 `auth.login_failed`；达到 5 次锁 15 分钟（审计 `auth.lockout`）；成功登录清零。常量 `LOGIN_FAILURE_THRESHOLD=5`/`LOGIN_LOCKOUT_SECONDS=900`。验收场景 22。
- W31 密码自助修改 + 管理员重置（已交付，W30 闭环延伸）：
  - `AuthService.change_password`（旧密码验证——错误走 W30 失败计数（防暴力猜旧密码）；新密码 `validate_password_strength`；哈希更新；审计 `auth.password_changed`；SSO 无密码用户 400）；`POST /auth/password`（session 与 `usr_` key 统一鉴权）。
  - `POST /users/{user_id}/password-reset`（`users.manage`；新密码强度校验；**重置即解锁清零**；审计 `user.password_reset` actor=管理员）。web UsagePage 顶栏「修改密码」表单；console UsersPage「重置密码」。验收场景 23。
- W32 组织公告（已交付，broadcast 通知）：
  - `notifications.broadcast_notification`（org 全体 **active** 用户逐人插入 `announcement` 通知、disabled 排除；返回收件人列表；审计 `announcement.sent` 带收件人数）。
  - `POST /admin/announcements`（`users.manage`；title 必填 ≤200、detail 可选文本）。console NotificationsPage 顶部「发布全员公告」表单（`users.manage` 才显示）；双端 kind 徽标「公告」。验收场景 24。
- W33 用户会话管理（已交付，安全面板收官）：
  - `sessions.list_user_sessions`（id/idp/created_at/expires_at，**无 token 回显**）+ `revoke_session_by_id`（仅限本人会话；DELETE 即时生效）。
  - `GET /auth/sessions` + `POST /auth/sessions/{id}/revoke`（session/usr_ 统一鉴权；他人会话 404）。web UsagePage「登录会话」节（`/auth/me` 的 session_id 对照标记「当前」；踢出当前会话后客户端跳登录）。验收场景 25。
- W34 可见性增强（已交付，纯前端轮）：
  - web UsagePage：配额策略表有限制列按 current/limit 比例预警——≥80% 琥珀「接近上限」、≥100% 红「已超限」（`quotaTone` 纯函数 + 徽标）。
  - console App 侧栏：`/approvals` pending 徽标 + `/notifications` 未读徽标（登录后拉取 + 60s 轮询；403 归零；0 不渲染）。零后端改动——验收 134 项维持（后端链路已有覆盖）。
- W35 候选评审到达通知（已交付，W27 同构第三处）：
  - `submit_candidate` 落库后向 `context.review` 持有者投 `candidate.pending` 通知（role 解析沿 W27 builtin 模式；title=候选标题；detail 带 candidate_id/kind/scope；作者兼任 reviewer 也收知情）。
  - console/web kind 映射 `candidate.pending` →「待评审」。验收场景 26。
- W36 凭证签发频控（已交付，敏感端点限流）：
  - `rate_limit.py`：`allow(actor_key, *, limit, window_s, now)` 内存滑动窗（`dict[str, deque]` + `threading.Lock`；`now` 注入可测；跨端点以 key 前缀隔离）——单进程语义（uvicorn 单 worker 部署）。
  - 调用点：`POST /agents/{agent_id}/tokens` 与 `POST /auth/keys` per-actor 频控（`ISSUE_RATE_LIMIT = 10`/分钟）——429；不写审计（防护动作自我放大）。登录端点不重复限流（W30 锁定已覆盖）。验收场景 27。
- W38 fork 首次通过自家 CI lint（已交付）：`scripts/check` 25 项全绿——footguns 3（utf-8-sig）/profile-archives 2（构建残留）/ty 11/health 9（BLE001 收窄、main.py ratchet -5、5 处前端 `// health: allow` 豁免注 follow-up）。
- W39 前端组件拆分（交付中，消掉 W38 豁免）：console `AgentsPage` 抽 `AgentDetailCard`；web `AgentsPage` 抽策略自查/作用域区、`InboxPage` 抽通知区、`SessionImportPage` 抽步骤、`App.tsx` ratchet 削减——data-testid/文案保持（测试不动），每处拆后移除对应豁免。
