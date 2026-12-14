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
