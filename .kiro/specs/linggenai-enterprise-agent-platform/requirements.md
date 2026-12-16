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
