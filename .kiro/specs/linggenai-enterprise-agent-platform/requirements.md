# Requirements — LingGenAI-enterprise-agent-platform（EAP）

## Introduction

LingGenAI-enterprise-agent-platform 是基于 Hermes Agent（MIT，基线 v1.0.2）二次开发的企业智能体平台工具软件，以软件许可（License）方式收费交付给企业客户。产品由 Hermes 开源本体（数据面）和自研企业控制面组成；控制面提供组织、RBAC、配额、计量、账单报表、审计、审批、双前端和 License 能力。交付物包括 macOS、Windows 桌面安装包与 Web 端 Docker 部署，并发布到 Gitee 与 GitHub Releases。

## Decision Baseline

| 决策项 | 已确认结论 |
| --- | --- |
| 上游基线 | NousResearch/hermes-agent v1.0.2，提交 `750c82d8c6ea29fe0d431cd71d4baef86692eb64` |
| 产品名 | `LingGenAI-enterprise-agent-platform` |
| 仓库名 | GitHub `zhou-enterprise-agent`；Gitee `LingGenAI-EAP` |
| GitHub 仓库 | `https://github.com/LingGenAI/LingGenAI-enterprise-agentplatform`（完整上游历史） |
| Gitee 仓库 | `https://gitee.com/zhoujiarongs/LingGenAI-EAP`（产品快照历史） |
| 计费边界 | V1 仅计量和账单报表，不接支付网关 |
| License | 离线 Ed25519 签名文件，无厂商联网验证，签发数量按客户统计 |
| Windows 签名 | 不自购代码签名证书 |
| 控制面 | Python FastAPI + SQLite |
| 管理台 | React + Vite，新增 `apps/console` |

## Glossary

- **数据面**：Hermes 本体，每用户一个独立 Profile，隔离记忆、技能、凭证和会话。
- **控制面**：自研治理服务，负责身份、权限、配额、计量、审计、审批和许可。
- **用户台**：终端用户前端。
- **管理台**：管理员前端。
- **License 签发台账**：厂商侧签发工具维护的本地记录，不随产品交付给客户。

## R1 品牌与白标

### User Story

作为企业客户，我希望产品具有独立的 LingGenAI-enterprise-agent-platform 品牌，不出现 Hermes/Nous 的产品品牌与 Nous 登录页，同时保留开源协议要求的版权声明。

### Acceptance Criteria

1. WHEN 应用启动、显示关于页或系统托盘 THEN THE SYSTEM SHALL 展示经确认的品牌源图派生的 logo，并提供 icns、ico、png 和 splash 所需尺寸。
2. WHEN 用户打开登录流程 THEN THE SYSTEM SHALL 展示 LingGenAI-enterprise-agent-platform 自有登录页，且 SHALL NOT 出现 Nous Portal 登录页与 “Connect with Nous” 入口。
3. WHEN 检索全部用户可见文案 THEN THE SYSTEM SHALL 将产品品牌字样 “Hermes Agent” 和独立品牌词 “Hermes” 替换为 `LingGenAI-enterprise-agent-platform`，但 LICENSE、NOTICE、上游致谢、协议要求保留处和内部兼容标识除外。
4. THE SYSTEM SHALL 使用自有的第三方 OAuth Client 凭证，且 SHALL NOT 复用 Nous Research 的 Client ID。
5. THE SYSTEM SHALL 将品牌元素集中于 `branding/` 配置与资源目录，使上游升级时品牌补丁可重放。
6. THE SYSTEM SHALL 保留 MIT LICENSE 原文及 Nous Research 版权 NOTICE。
7. THE SYSTEM SHALL 提供品牌保留词扫描，扫描白名单 SHALL 仅豁免合规、兼容和上游追踪所需内容。

## R2 源码基线与双仓库

### Acceptance Criteria

1. THE SYSTEM SHALL 基于 NousResearch/hermes-agent 的 v1.0.2 tag 建立开发基线，并保留 upstream remote 以追踪补丁版本。
2. THE SYSTEM SHALL 在 GitHub 建立保留完整上游历史的产品仓库，并在 Gitee 建立 `LingGenAI-EAP` 产品快照仓库；同步脚本 SHALL 保持 Gitee `main` 等于最新产品快照。
3. WHEN 上游发布新 patch THEN THE SYSTEM SHALL 能通过既定 rebase/merge 流程升级基线，且品牌和控制面改动不丢失。
4. THE SYSTEM SHALL 在仓库根提供 NOTICE 和 UPSTREAM.md，记录基线 commit 与改动清单。
5. WHEN 发布产品版本 THEN GitHub 完整历史与 Gitee 精简快照 SHALL 由可重复脚本同步，且 SHALL NOT 将产品提交推送到 NousResearch 上游仓库。

## R3 组织、用户与角色（RBAC）

### Acceptance Criteria

1. THE SYSTEM SHALL 支持多组织（org）、部门/团队（team，可选两级）和用户（user）层级。
2. THE SYSTEM SHALL 内置平台超管、组织管理员、审计员和普通用户角色，并支持自定义角色。
3. THE SYSTEM SHALL 以权限点控制用户管理、角色管理、配额管理、凭证池管理、审计查看、审批处理、License 管理和智能体使用。
4. WHEN 创建用户 THEN THE SYSTEM SHALL 自动为其创建独立 Hermes Profile，且用户间记忆、技能、凭证和会话 SHALL 完全隔离。
5. WHEN 用户被禁用或从组织移除 THEN THE SYSTEM SHALL 立即吊销其会话并冻结其 Profile 的执行入口，数据保留策略可配置。
6. WHEN 用户访问无权限资源 THEN THE SYSTEM SHALL 同时在前端隐藏入口并在后端拒绝请求。

## R4 认证与 SSO

### Acceptance Criteria

1. THE SYSTEM SHALL 支持 OIDC/SSO 登录，并将 IdP 的 org_id/groups claim 映射为组织与角色。
2. THE SYSTEM SHALL 签发 dashboard session token，支持过期、刷新与强制下线。
3. THE SYSTEM SHALL 提供本地账号密码作为离线和兜底登录方式，并允许管理员禁用该方式。
4. WHEN SSO 用户首次登录 THEN THE SYSTEM SHALL 按映射规则自动开通账号与 Profile。
5. THE SYSTEM SHALL 安全存储密码哈希和 session token 哈希，且 SHALL NOT 在日志中记录明文密码、token 或密钥。

## R5 配额、计量与账单报表

### Acceptance Criteria

1. THE SYSTEM SHALL 以 cortex-forge quota-proxy 模式为蓝本，在模型请求路径上实现代理拦截：先配额检查、后放行、再计量记账。
2. THE SYSTEM SHALL 计量 input/output tokens、请求次数、会话数和工具调用次数，并按用户、组织、模型和时间聚合。
3. THE SYSTEM SHALL 支持日/月 token 上限、请求数上限和并发上限；策略可设置到组织、角色和用户三级，并取最严格生效。
4. WHEN 用户超出配额 THEN THE SYSTEM SHALL 阻断或降级到管理员指定模型，并给出明确提示与用量页链接。
5. THE SYSTEM SHALL 提供组织、部门、用户和模型维度的用量与账单报表，并支持 CSV 导出；V1 SHALL NOT 接入支付网关。
6. THE SYSTEM SHALL 支持接入企业自有凭证池进行多 key 轮换，计量数据与凭证池用量可对账。
7. WHEN 提供商未返回完整 usage THEN THE SYSTEM SHALL 标记计量来源与估算状态，且 SHALL NOT 将估算值伪装为精确账单数据。

## R6 审计与审批流

### Acceptance Criteria

1. THE SYSTEM SHALL 记录登录/登出、用户与角色变更、配额变更、凭证操作、License 操作、审批操作和高危工具调用。
2. 审计记录 SHALL 追加写并通过哈希链或 WORM 存储防篡改，支持按人员、组织、类型和时间检索与导出。
3. THE SYSTEM SHALL 提供审批流引擎，高危命令执行、插件安装、凭证签发和配额超额申请可配置为需审批。
4. WHEN 审批通过、驳回或超时 THEN THE SYSTEM SHALL 通知申请人并写入审计。
5. THE SYSTEM SHALL 限制审计日志的修改与删除权限，并记录完整性校验失败事件。

## R7 双前端

### Acceptance Criteria

1. 用户台 SHALL 提供登录、智能体会话、个人技能/记忆入口、个人用量与配额页。
2. 管理台 SHALL 提供组织/用户/角色管理、配额策略、用量报表、审计检索、审批中心、凭证池管理和 License 状态页面。
3. WHEN 非管理员访问管理台 THEN THE SYSTEM SHALL 拒绝并提示无权限，且前后端均执行权限校验。
4. 双前端 SHALL 默认使用中文，并保留 i18n 扩展能力。

## R8 软件许可与签发统计

### Acceptance Criteria

1. THE SYSTEM SHALL 支持 License 文件激活；License 使用 Ed25519 离线签名，包含唯一序列号、客户名、席位数、有效期和版本等级。
2. WHEN License 过期或席位用尽 THEN THE SYSTEM SHALL 限制新登录和新开通；已登录用户进入只读或宽限期，默认宽限期为 14 天且可配置。
3. WHEN 无有效 License THEN THE SYSTEM SHALL 以试用模式运行，默认 5 席、30 天且可配置。
4. License 校验 SHALL 在控制面本地完成，且 SHALL NOT 依赖厂商联网验证。
5. THE SYSTEM SHALL 提供厂商侧 License 签发台账，记录每次签发的序列号、客户名、席位、版本等级、有效期、签发时间和状态，并支持按客户统计累计签发数量、累计席位及有效/过期/吊销状态，台账可导出 CSV。
6. License 签发台账 SHALL 存于厂商侧签发工具的本地 SQLite 数据库，不随产品交付给客户。
7. THE SYSTEM SHALL 明确说明离线许可限制：已签发的许可文件不能被远程撤回；吊销 SHALL 通过后续许可文件中的序列号黑名单或客户侧替换许可实现。

## R9 打包与发布

### Acceptance Criteria

1. THE SYSTEM SHALL 构建 macOS DMG（arm64 必须，x64 可选）和 Windows x64 安装包。
2. THE SYSTEM SHALL 提供控制面、数据面与双前端的 Docker Compose 一键部署。
3. WHEN 发布版本 THEN THE SYSTEM SHALL 将安装包与 SHA256 校验和上传至 Gitee Release 与 GitHub Releases。
4. THE SYSTEM SHALL 提供版本更新说明、升级/回滚指引，数据迁移向前兼容。
5. Windows 安装包 SHALL 默认不使用自购代码签名证书，发布文档 SHALL 说明 SmartScreen 提示和 SHA256 核验方法。
6. 桌面更新源 SHALL 指向自有发布通道，且 SHALL NOT 使用 Nous 更新或遥测端点。

## R10 非功能需求

### Acceptance Criteria

1. 界面默认语言 SHALL 为中文，并保留 i18n 能力。
2. 控制面元数据库 SHALL 默认使用 SQLite，并为企业版保留 PostgreSQL 扩展边界。
3. 密钥和凭证 SHALL 加密落盘，审计与用量数据保留期可配置。
4. 控制面 API SHALL 全部鉴权，管理操作全部留痕，并提供健康检查与结构化日志。
5. 全部自研代码 SHALL 通过单元测试和关键路径 E2E：登录、开通、会话、计量、审计、报表导出。
6. 控制面和代理故障 SHALL 有明确降级策略；默认不得因故障绕过配额、权限或许可校验。

## R11 移动端支持

### User Story

作为企业客户，我希望员工可以用手机安全地使用智能体，并在授权后让智能体操作手机上的日历、提醒事项等原生能力；同时产品不依赖 Nous 官方移动 App 和 Nous 账号体系。

### Acceptance Criteria

1. V1 SHALL 通过 Web PWA 与 IM 渠道网关支持移动设备访问，且 SHALL NOT 依赖 Nous 官方移动 App、Nous 账号或 Nous 云电脑。
2. WHEN 用户在 iOS Safari 打开 Web 端 THEN THE SYSTEM SHALL 支持添加到主屏幕的 PWA 体验，并保持登录会话、对话、审批和用量查询可用。
3. V2 SHALL 支持基于官方 `hermes-mobile-app-connector` 配对协议的自有移动客户端；iOS SHALL 支持日历、提醒事项、健康、联系人、前台定位、闹钟与计时器六类 Device Access 能力。
4. WHEN 启用移动推送 THEN THE SYSTEM SHALL 使用自托管 push relay（APNs/FCM），通知预览 SHALL 端到端加密，且 SHALL NOT 将客户数据发送至第三方推送中继。
5. 自有移动客户端 SHALL 完成品牌替换，且 SHALL NOT 展示 Nous 登录、Nous 账号或 Nous 云电脑入口；分发方式（App Store、TestFlight、企业签名或 MDM）SHALL 在发布文档中明确。
6. 移动端 Device Access SHALL 逐设备、逐 Profile 授权；每次 agent 启动默认无设备权限，撤销授权 SHALL 立即取消该设备的排队请求并清理服务端缓存结果。
7. 移动端文档 SHALL 说明平台限制，至少包括定位仅前台、提醒事项 iOS 可用而 Android 不可用、后台唤醒依赖推送通道配置。

## R12 Web 版重构（用户台）

### User Story

作为企业用户，我希望 Web 用户台与桌面版能力对齐、界面借鉴 OpenBot 的清晰分组与动效，并且看不到 Hermes/Nous 的上游品牌。

### Acceptance Criteria

1. 用户台 SHALL 保留内嵌 TUI 作为对话面，并补齐桌面版已有而 Web 缺失的周边能力：全局命令面板（⌘/Ctrl+K）、会话导入、收件箱/待办、统一设置中心、会话搜索、导航分组。
2. 用户台 SHALL 借鉴 OpenBot 的视觉与交互（侧栏图标动效、动效开关、登录/加载动态 logo 与进度条、主题切换过渡、"待你处理" 分组），并 SHALL NOT 复制 PolyForm Noncommercial 等非商业许可第三方代码或资产。
3. 用户台 SHALL 提供动效偏好（跟随系统/开启/关闭）并持久化；系统 `prefers-reduced-motion` SHALL 始终优先。
4. 用户台可见文案 SHALL NOT 出现 "Hermes Agent"、"Hermes"（产品品牌义）、"Nous Research"、"Nous Portal"；SHALL 使用 LingGenAI 品牌与 `branding/assets/source-logo.png` 派生的 logo/图标（favicon、PWA 图标、mark）；小写 CLI 命令与 `~/.hermes` 路径保留。
5. 品牌资产 SHALL 由 `branding.assets` 从源图生成并可通过 `--check` 校验；`branding.compliance` SHALL 覆盖上述保留词。
6. 用户台改动 SHALL 通过 typecheck、单元测试与生产构建。
7. 用户台 SHALL 接入企业控制面：侧栏「待你处理」聚合 `approvals` 与 `context/candidates` 并在 5 秒内反映新审批；`/agents` 花名册页与 `/inbox` 评审队列依 `/auth/me` 的 `permissions` 门控写操作；控制面 SHALL 在组织边界内提供 `/agents` 与 `/context/candidates` API（写操作需 `agents.manage` / `agents.approve` / `context.review`，审批/评审职责分离，跨组织访问返回 404），控制面不可用或权限不足时用户台 SHALL fail-open 仅隐藏。
8. 管理台 SHALL 提供「智能体花名册」与「上下文候选」页：读写入口 SHALL 按 `agents.manage` / `agents.approve` / `context.review` 权限显示与禁用（后端仍逐请求强制校验），生命周期流转与候选评审 SHALL 遵守职责分离（审批人/评审人不得为负责人/作者）。
9. CLI SHALL 提供 `hermes agents discover` 与 `hermes agents register`：发现本机 Agent（Hermes profiles / Claude Code / Codex / OpenCode / WorkBuddy，blueprint 不带用户名）并幂等登记到控制面 `/agents`（凭据经 flag 或 `EAP_CONTROL_PLANE_URL`/`EAP_CONTROL_PLANE_TOKEN`，失败可诊断且非零退出）。
10. 控制面 SHALL 为 `active` 状态的智能体签发短时 agent token（TTL ≤ 1 小时、仅存哈希、明文只在签发响应出现一次）；token 撤销与智能体挂起/退役 SHALL 即时失效后续校验。`POST /policy/evaluate` SHALL 按组织内策略规则返回 `allow`/`ask`/`block`（无匹配规则时默认 `block`，fail-closed；agent token 只能评估其所属智能体的动作）；策略规则的读写 SHALL 需 `policy.manage` 权限并按组织隔离，token 与规则的治理操作 SHALL 写审计事件。
11. `POST /policy/enforce` SHALL 成为智能体动作闸门：`block` 返回 403；`ask` SHALL 创建审批请求（发起方为智能体、人类责任人为其 owner；未配置审批流时 SHALL 403 fail-closed 而非放行）；审批人 SHALL NOT 为该智能体 owner。审计事件 SHALL 携带发起方信息（`initiator_type`/`initiator_id`/`agent_chain`/`rule_hit`）并保持哈希链；`/audit/search` SHALL 支持按发起方类型与智能体过滤。模型网关 SHALL 接受 agent token 鉴权（配额按 owner 判定），经此通道的用量 SHALL 记录 `agent_id`。
12. 管理台 SHALL 提供「策略规则」页（按 `policy.manage` 门控：列表/创建/启停/删除，effect 以徽标区分）；智能体详情 SHALL 提供 token 管理面板（仅 `active` 状态可签发，明文仅在签发响应一次性展示，列表只含 key_hint 与状态，撤销即时生效）；审批中心 SHALL 标识智能体发起的申请（含 `agent.action` 触发器选项）；审计页 SHALL 提供发起方类型与智能体过滤。前端门控仅为展示，后端逐请求强制校验。
13. 智能体间委托 SHALL 以一次性 `dlgt_` 凭证表达（哈希落库、TTL ≤ 1 小时、撤销即时生效、挂起/退役双向联动全撤）；受托方执行 SHALL 同时满足：委托 scope 覆盖该动作、委托方与受托方策略交集允许（`block` > `ask` > `allow` 取更严，不放大）；`ask` 交集 SHALL 创建审批（人类责任人为受托方 owner）；审计 SHALL 记录完整链（`agent_chain=[from, to]`、`on_behalf_of`、`delegation_id`）。链式转委托 SHALL 受控支持至深度 3（`parent_delegation_id` 链）：转授 SHALL 要求父委托同 org 且有效、转授方为父受托方、新 scope 收窄于父 scope、过期不晚于父；验证 SHALL 上溯整链（任一环撤销/过期/挂起即整链失效，fail-closed）；链上执行 SHALL 满足全链 scope 覆盖与全链策略交集，`on_behalf_of` 为链根，审计链为全链加受托方；超出深度 3 SHALL 拒绝。
14. 用户离职 SHALL 触发一次性联动（`POST /users/{id}/offboard`，需 `users.manage`）：该用户全部会话与名下智能体的 token/委托 SHALL 即时失效，智能体 SHALL 移交指定继任者或转入挂起；操作 SHALL 写审计。不活跃智能体 SHALL 由周期任务治理（提醒与挂起阈值可配；挂起连带凭证全撤；任务单次失败 SHALL NOT 终止循环）。用量报表 SHALL 支持按智能体与成本中心聚合出账（费率来自 `model_rates`，无费率模型单列，agent 维度仅覆盖经 agent token 的流量）。
15. 用户台 SHALL 提供策略自查：登录成员可在智能体详情中模拟任意动作（action/resource），得到该智能体的 `allow`/`ask`/`block` 判定与命中规则（无匹配时明确显示默认禁止）；自查 SHALL 为只读（不产生审批或执行）。
16. 组织 SHALL 可配置凭证时长上限（`agent_token_max_ttl`、`delegation_max_ttl`，需 `policy.manage`，值域 (0, 3600] 秒，未配置时为默认 3600）：新签发的 agent token 与委托的 TTL SHALL 被收紧（clamp）至组织上限，超过硬顶的请求 SHALL 被拒绝；配置变更 SHALL 写审计并即时生效于后续签发。
17. 智能体运行时 SHALL 可通过心跳上报存活与能力（`POST /agents/{id}/heartbeat`，仅接受 agent token 鉴权；body 可含 models/tools/version），控制面 SHALL 更新 `last_seen_at` 与能力数据并透出到花名册；心跳 SHALL 参与不活跃判定；挂起/退役后心跳 SHALL 因凭证失效而 401。hermes 侧 SHALL 提供策略客户端（evaluate/enforce/heartbeat，凭据经 `EAP_AGENT_TOKEN`）。心跳为运营信号，SHALL NOT 进入审计哈希链。
18. 不活跃提醒与悬停 SHALL 产生站内通知并送达智能体 owner 与组织内 `agents.manage` 持有者（去重）；成员 SHALL 可查看本人通知列表（未读在前）并标记已读；通知 SHALL 按组织隔离。通知本体 SHALL NOT 重复写入审计链（触发它的治理事件已在链上）。
19. 仓库 SHALL 提供一条可重复执行的总验收命令，在单一演示环境内顺序验证企业能力全链路：本机真实发现与登记、enforce 三态与双人审批、委托交集、组织级限额、运行时心跳（经真实客户端库）、治理通知与已读、离职全回收。
20. 企业管控运行时 SHALL 在启动外部 CLI agent（v1：claude-code；hermes 自身（W17）；opencode（W28））前把组织策略翻译为其工具授权参数（`--allowedTools`/`--disallowedTools`）：`allow` 放行，`ask` 与 `block` 一律不放行（未获批准即拒绝，fail-closed）；持有凭据但控制面不可达时 SHALL 拒绝运行；未配置凭据时 SHALL 以本地模式运行并明示未接入管控。运行 SHALL 解析结构化结果（文本/成本/轮次/错误位）。opencode 无实证的 per-tool 授权与结构化输出通道时 SHALL 以**整体准入**运行（gate 决定启动与否，argv 仅含实证旗标）且结果为文本级、无 usage 上报。
21. 智能体运行时 SHALL 可上报直跑用量（`POST /agents/self/usage`，仅 agent token；含 model 与 token 数；可选 `request_id` 幂等）：记录 SHALL 以 estimated 口径归入其 owner 账户并携带 `agent_id`，从而进入智能体/成本中心维度报表；挂起/退役后上报 SHALL 401；上报 SHALL NOT 写审计链。
22. 企业管控运行时 SHALL 同样支持 hermes 自身（`hermes agents run --agent hermes`）：组织策略按 toolset 门控（action `tool.<toolset>`）并翻译为 `-t` 白名单（未放行的 toolset 不启用）；运行 SHALL 经 `-z --usage-file` 产出结构化用量（model/tokens/api_calls），并自动上报进入 estimated 计费。
23. ACP client 会话 SHALL 支持实时权限应答：agent server（JSON-RPC over stdio，换行分隔）发出 `session/request_permission` 时，client SHALL 就地调 `POST /policy/evaluate`（action `tool.<toolCall.kind>`）——`allow` 选择放行选项（`allow_once` 优先），`ask`（未获批准）与 `block` 选择拒绝（fail-closed）；策略不可达时 SHALL 拒绝。会话 SHALL 汇总 `session/update` 流式文本并报告 stopReason。
24. 管理台 SHALL 提供治理通知收件箱（本人通知列表、未读高亮、标记已读；复用控制面 `/notifications`，后端按本人收件过滤）——组织管理员在工作台即可看到本人名下的不活跃提醒与挂起通知。
25. 组织 SHALL 可配置锁定工具集（`locked_tools`，需 `policy.manage`；为空即未锁定）：运行时门控的候选工具 SHALL 被裁剪为锁定集与请求集的交集（锁定优先于用户请求），交集为空时 SHALL 拒绝运行；未配置时行为不变；变更 SHALL 写审计。组织 SHALL 亦可配置运行模式上限（`max_runtime_mode`，未设即不限；枚举 `default` < `acceptEdits` < `bypassPermissions`）：运行时请求的模式超出上限 SHALL 被钳制到上限（上限只降不升）；未配置时行为不变；变更 SHALL 写审计；机器通道 SHALL 与锁定集一并下发。
26. 策略规则 SHALL 支持组织级与智能体级两级作用域（`agent_id` NULL=组织级）：评估带 `agent_id` 时 SHALL 先取该智能体专属规则，**有命中即完全覆盖组织级**（更 specific 的一票决定，不混排），无命中 SHALL 回退组织级；两级均无命中仍默认禁止。委托链式 enforce 的每一跳 SHALL 以该跳 agent 的作用域评估（链交集的 per-agent 区分就此生效）。创建智能体级规则 SHALL 校验 agent 属于本组织（跨组织 404）。
27. 审批超时 SHALL 通知申请人：`expire_due` 将 pending 置为 `expired` 的同时 SHALL 向 requester 投递 `approval.expired` 站内通知（title 含触发器与请求摘要、detail 含 `request_id`）；懒触发时机与 410 语义不变。前端审批卡片 SHALL 显示 `expires_at`，过期以「已超时」徽标标识。审批创建 SHALL 同步向该流的 approver_role 持有者投递 `approval.pending` 通知（detail 含 `request_id`/`trigger`）——审批人从收件箱即可发现待办，无需轮询审批中心。
28. 用户 SHALL 可在用户台为本人或本组织的配额策略发起提额申请（`POST /approvals`，trigger `quota.overflow`，payload 全字段——目标 scope 仅限本人/本组织）：申请 SHALL 走双人审批（approver 批准后执行 upsert 原始 payload 生效）；用户台 SHALL 仅对可自助的行提供入口（`role` 作用域提示联系管理员），表单 SHALL 预填现值（执行为全列覆盖、漏填即清空）。
29. 用户 SHALL 可自助管理本人 API key（程序化访问凭证）：签发 SHALL 产出 `usr_` 前缀一次性明文（库中仅存 SHA-256 摘要与尾 4 位提示）、TTL 默认 30 天且硬顶 90 天；持有有效 key 的请求 SHALL 等价于该用户的会话（`authenticated_user` 统一解析，权限为本人当前角色；用户被禁用或 key 被撤销/过期即失效）；用户 SHALL 可列出与撤销本人名下 key；签发与撤销 SHALL 写审计。
30. 持有 `users.manage` 的管理员 SHALL 可查看本组织全部用户 key（含属主用户名，无明文）并撤销任意 key（撤销即时生效，审计 actor 为执行管理员）；管理台审计页 SHALL 支持按当前过滤条件导出 CSV（复用控制面 `format=csv`）。
31. 本地账号密码 SHALL 满足最低强度（非空密码 ≥10 字符且同时含字母与数字；SSO 用户空密码不受限）——外部创建入口（API）SHALL 拒绝不达标密码（400 带原因）；本地登录 SHALL 实施失败锁定：连续 5 次密码错误 SHALL 锁定 15 分钟（锁定期间拒绝并明示剩余等待），成功登录 SHALL 清零计数；失败与锁定 SHALL 写审计。用户 SHALL 可凭旧密码自助修改密码（新密码同强度校验；旧密码错误 SHALL 计入同一失败锁定；SSO 无密码用户 SHALL 收到 400）；持有 `users.manage` 的管理员 SHALL 可重置任意用户密码（重置即解锁并清零失败计数；审计 actor 为管理员）。
32. 持有 `users.manage` 的管理员 SHALL 可发布组织公告（维护窗口、政策变更等）：一次发布 SHALL 以 `announcement` kind 通知送达本组织全体 **active** 用户（含发送者；disabled 用户不投递）；发布 SHALL 写审计（收件人数）；标题必填且有长度上限；前端 SHALL 以「公告」徽标展示该 kind。
33. 用户 SHALL 可查看本人名下活跃登录会话（会话 id、登录方式、创建与到期时间——**永不回显 token**）并撤销任意一场（撤销即时生效，后续请求 401；撤销他人会话返回 404）；`usr_` API key 持有者 SHALL 同等可管（同一身份）；用户台 SHALL 以 `/auth/me` 的会话 id 标记当前会话。
34. 用户台配额策略表 SHALL 对有限制的列按消耗比例预警——达到 80% 显示「接近上限」（琥珀），达到 100% 显示「已超限」（红）；管理台导航 SHALL 以徽标显示待审批数与未读通知数（登录后拉取并周期刷新，无权限时归零，零不显示）。
35. 上下文候选提交 SHALL 同步向该组织的 `context.review` 持有者投递 `candidate.pending` 通知（detail 含 `candidate_id`/`kind`/`scope`）——评审人从收件箱即可发现待评审队列，无需轮询；前端 SHALL 以「待评审」徽标展示该 kind。
36. 凭证签发端点（`POST /agents/{id}/tokens`、`POST /auth/keys`）SHALL 实施每操作者频控（默认 10 次/分钟）——超限 SHALL 返回 429 并提示稍后重试；频控 SHALL 不写审计（防护动作不产生治理事件）；本地登录端点 SHALL 不重复限流（W30 账户锁定已覆盖）。
27. 组织锁定工具集 SHALL 提供机器读通道（`GET /agents/self/locked-tools`，agt_/session 均可读）：运行时门控 SHALL 经该端点获取锁定集（`GET /managed-settings` 需 `policy.manage` 人的权限，机器 token 不可用）；锁读取失败时门控行为不变（不因读锁失败而放行额外工具）。
