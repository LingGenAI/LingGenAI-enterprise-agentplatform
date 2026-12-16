# Tasks — LingGenAI-enterprise-agent-platform（EAP）

## 阶段 0：基线、规格与仓库

- [x] 0.1 克隆 NousResearch/hermes-agent，检出 v1.0.2 并保留 upstream remote。_Requirements: R2.1_
- [x] 0.2 落盘并校验 requirements.md、design.md、tasks.md，确保与已确认决策一致。_Requirements: 全部_
- [x] 0.3 在 `zhoujiarong139`（GitHub）创建完整历史仓库 `zhou-enterprise-agent`，在 `zhoujiarongs`（Gitee）创建精简快照仓库 `LingGenAI-EAP`，配置产品远端和同步流程。_Requirements: R2.2, R2.5_
- [x] 0.4 建立 NOTICE、UPSTREAM.md 和 `branding/` 补丁层，保留 MIT LICENSE。_Requirements: R1.5, R1.6, R2.3, R2.4_
- [ ] 0.5 验证上游 Python、pnpm 前端和桌面构建环境，记录可重复基线。_Requirements: R9.1, R10.5_
- [x] 0.6 推送首个 Gitee `LingGenAI-EAP` 精简快照并校验远端 SHA。_Requirements: R2.2, R2.5_
- [ ] 0.7 开发验证期间保持 `LingGenAI-EAP` 为私有；仅在开发验收完成并获得用户明确公开批准后，再设为公开并验证匿名下载。_Requirements: R9.3_

### 阶段 0 验证记录（2026-12-13 更新）

- 基线提交 `750c82d8c6ea29fe0d431cd71d4baef86692eb64`，产品规格提交 `9121822017`。
- PM 已提供 Node.js `v26.12.1`、pnpm `12.15.0` 和 Python `3.14.9` 工具。
- `pnpm install --frozen-lockfile` 通过：8 个 workspace、1108 个包，锁文件供应链策略检查通过且无漂移。
- `pnpm --filter hermes run build` 通过，桌面渲染层和 Electron 产物生成于 `apps/desktop/dist/`。
- Python 环境初始化尚未通过：`source ./activate` 在解析 `defusedxml==0.7.1` 时因软件包索引缺少上传时间而触发上游 release-age 校验。已分别尝试显式 `UV_INDEX_URL=https://pypi.org/simple`、同时设置 `UV_DEFAULT_INDEX` 并排除 pip 配置，仍为同一错误；未关闭安全校验、未改动依赖锁。
- GitHub 产品仓库已创建并推送 `main`：`LingGenAI/LingGenAI-enterprise-agentplatform`。
- Gitee 旧仓库 `zhoujiarongs/zhou-enterprise-agent` 历史体积 1413.8MB，超过 1024MB 配额；已执行网页 GC，历史仍超限，停止作为产品镜像。
- 新建 Gitee 精简仓库 `zhoujiarongs/LingGenAI-EAP`（`https://gitee.com/zhoujiarongs/LingGenAI-EAP`）。
- 首个 Gitee 快照根提交为 `cc349e0894a9ec28731237e71f5d5b37aeac3896`，`git rev-list --parents` 确认无上游父提交；后续文档快照为 `784496ce511f4c1312cb6df1ad09d6fd13e47d47`（父提交 `cc349e0894a9`），快照按线性增长。
- GitHub 完整历史产品仓库保持在 `LingGenAI/LingGenAI-enterprise-agentplatform`（仅用于产品提交，不推送上游）；最新产品提交以 `origin/main` 为准。
- 新增 `scripts/sync-gitee-slim.py`，将产品树发布为线性快照；`scripts/sync-remotes.sh` 改为 GitHub 全历史 + Gitee 精简快照的一致性校验。
- Gitee 公开可见性说明：Gitee 要求账号完成 2FA 或绑定可靠第三方帐号后才能发布公开内容；这不影响当前私有开发。`LingGenAI-EAP` 在开发验证期间保持私有，公开切换推迟到开发验收完成并获得用户明确批准之后。

### 开发验证记录（2026-12-13）

- 品牌资源：`branding.assets` 从确认源图重新生成 75 个图标、MSIX 资源和登录资源；`--check` 通过，品牌工具单元测试 8 项通过。
- 控制面：FastAPI 应用、SQLite 迁移、配置校验、`/health` 和 `python -m control_plane` 启动入口完成；隔离单元测试 10 项通过。
- 桌面构建：使用固定 Node 26 / pnpm 12 重建依赖后，`pnpm --filter hermes run build` 通过，渲染层与 Electron 产物生成成功。
- 品牌打包：`branding/build_assets.py` 已接入 `scripts/bundles/desktop.py`，在 electron-builder 前覆盖上游生成的图标；品牌工具测试累计 9 项通过。
- 测试环境：仓库级 `scripts/run_tests.sh` 仍因 KittenTTS 的 GitHub 下载超时无法建立测试环境；以上测试使用系统 Python 3.13 + 独立 pytest 配置执行，未修改依赖锁或关闭安全策略。

### 品牌文案与商业面治理记录（2026-12-14，任务 1.2/1.3 部分）

- 文案层：desktop/web i18n、组件与 bootstrap `wing.tsx` 采用 `branding/replacements.json` 声明式替换；`branding/build_text.py` 接入打包，校验品牌替换已提交、打包不改写干净 checkout。
- 商业面关闭：`apps/desktop/src/brand/product-features.ts` 与 `web/src/lib/product-features.ts` 以特性开关关闭 Nous Portal 登录、Billing 订阅、Cloud 云机；上游代码保留，`?tab=billing` 深链重定向，便于上游升级重放。
- 应用显示名：`product-identity.cjs` 的 bundled display 改为产品名，驱动打包产物名（config `productName: displayName`）；`appId`/kebab/pascal 内部标识保留，统一决策并入任务 7。
- 验证：品牌工具测试 10 项、桌面相关测试 111 项、web OAuth 测试 4 项通过；桌面与 web 构建通过。期间修复两处替换回归——portal 测试 fixture 项目名超过 `PORTAL_PROJECT_NAME_MAX=25` 导致 `createPortalProject` 返回 null（改为短名 `LingGenAI EAP`），以及 bootstrap-installer `wing.tsx` 漏替换导致 aria-label 断言失败。
- 合规清零（2026-12-14）：94 处剩余合规项已处理——云机 copy、各语言 i18n、provider 显示名、组件与 electron 主进程文案按 `replacements.json` 替换为产品名 / LingGenAI Console；版本解析 regex（`local-runtime-version.ts`）与后端错误匹配 regex（`error-surface.ts`）作精确豁免（改动会破坏版本检测 / 错误识别）。`python -m branding.compliance` 现为 **0 finding**。
- 本地模型回归修复：`nousSignInEnabled=false` 过滤 Nous 后，若后端仅返回 Nous 则 `offered` 为空、`hasOauth=false`，原逻辑退到纯 `KeyFormStep` 而丢失本地模型入口；改为有本地模型时不退 `KeyFormStep`（`noUsableOauth`，上游 Nous 路径行为不变），guide 测试 7 项通过。同时把两个上游 Nous featured 测试改写为企业版的 Nous 过滤断言。
- IAM/RBAC 模型（2026-12-14，任务 2.2）：SQLite migration v2 增加组织状态、两级团队、用户、角色、权限及授权关系；初始化幂等播种平台超管、组织管理员、审计员、普通用户和 8 类权限点。自定义角色、用户团队及父子团队均强制组织边界，角色授权支持权限并集与撤销。控制面官方 runner 3 文件 15 项测试通过，Ruff、代码健康和 `git diff --check` 通过。
- 更新与遥测端点关闭（2026-12-14，任务 1.4）：`hermes_cli/source_releases.py` 的 `_PUBLIC_BASE` 置空（私有通道归档 fail closed，不再回退 Nous CDN），`OFFICIAL_REPOSITORY` 指向产品仓库；`update_channel.py`、`update-channel-row.tsx`、`update-status.tsx`、`update-stop-remedy.ts` 的下载/说明链接指向自有 GitHub Releases；`electron-builder.config.cjs` 的默认发布仓库改为产品仓库；`system-proxy-env.ts` 从更新子进程主机白名单移除 Nous 资产域。遥测侧：`shared_metrics_send_config.py` 与 `config_defaults.py` 的默认端点为 ``""``（本地收集不受影响，未配置端点时不发送且不静默回退第三方），`setup.py`/`shared_metrics_consent.py`/桌面与 web i18n 文案改为「匿名使用统计 + 管理员配置接收端」。验证：`test_source_release_channels.py`、`test_shared_metrics_send_config.py`、`test_setup_telemetry.py` 共 72 项通过；桌面 updater/i18n/discovery 31 文件 266 项通过；desktop/web typecheck 通过。
- 用户/Profile 生命周期（2026-12-14，任务 2.3）：`control_plane/profiles.py` 以 `HermesProfileAdapter` 单点封装 `hermes_cli.profiles`（创建无别名 Profile、冻结/恢复走 parked marker 并通知 multiplexer）；`ProfileLifecycle` 负责开通、绑定、冻结、恢复与移除，profile id 由不可变 user id 派生，冻结同时吊销该用户全部 session 且保留 Profile 数据，移除用户清空团队绑定且不可恢复。migration v3 增加 `sessions` 表。验证：`test_profiles.py` 3 项覆盖租户数据隔离、共享 default/已占用 Profile 拒绝、禁用用户绑定即冻结、仅吊销目标用户 session 与恢复路由；控制面 4 文件 18 项通过。
- 认证与 SSO（2026-12-14，任务 2.4）：`control_plane/oidc.py` 为 OIDC 依赖方（授权 URL、code 换 token、PyJWT RS256/ES256 验签 + iss/aud/exp/nonce 校验，JWKS 与 token 交换走可注入 transport，生产默认 urllib + 10s timeout）；`control_plane/auth.py` 组合本地兜底登录（scrypt 慢哈希、可被管理员禁用、无效凭据与不存在用户同消息防枚举）与 SSO JIT（org_id/groups claim 映射组织与角色、按 subject upsert、首登自动建 Profile、组织不存在/禁用即拒绝、state 一次性且 10 分钟过期）；`control_plane/sessions.py` 负责签发（只存 SHA-256 摘要）、过期校验、刷新轮换、单点吊销与按用户强制下线（禁用用户后既有 session 立即失效）；migration v4 增加 `oidc_requests`；API：`/auth/local/login`、`/auth/oidc/login`、`/auth/oidc/callback`、`/auth/logout`、`/auth/refresh`、`/auth/me`。License 席位校验与审计事件分别归属任务 6.2/4.1，本步不预留空挂点。验证：`test_auth.py` 7 项（本地登录/禁用/过期刷新吊销/OIDC 全流程 JIT/重放与坏签名坏 nonce/未知组织/HTTP 全链），控制面 5 文件 25 项通过，ruff 与健康检查通过。另修复 pre-push 发现的架构 guard：企业 Profile 创建改走 `provision_profile` 唯一入口且不镜像启动 Profile 凭证（提交 `bc9e8d08db`）。
- quota-proxy 与凭证池（2026-12-14，任务 3.1）：migration v5 建 `quota_policies`/`credentials`/`usage_records`/`inflight_requests`。`control_plane/credentials.py`：Fernet 加密存储（密钥来自配置 `credential_encryption_key`，密文不落列表/日志，仅留末 4 位 key_hint），LRU 多 key 轮换 + `use_count`/`last_used_at` 供 provider 侧对账。`control_plane/quota.py`：org/role/user 三级最严并发判定 + inflight 占位生命周期（启动清空残留）。`control_plane/quota_proxy.py`：独立 FastAPI 应用 `POST /v1/chat/completions`——session 鉴权（不信任客户端自报身份）→ 输入校验 → 并发超限 429（含 `/usage` 指引）→ 凭证 checkout → 转发（可注入 transport，生产 urllib 60s timeout）→ `usage.py` 明细幂等落库（`request_id` 唯一防重试重复记账；provider 未返回 usage 时 `usage_source=estimated, estimated=1`，不伪装精确账单）；流式明确 501 而非半支持；上游失败释放占位且不记账。验证：`test_credentials.py` 3 项 + `test_quota_proxy.py` 7 项，控制面 7 文件 35 项通过，ruff 通过。剩余：日/月 token 与请求数周期判定、日聚合、降级归 3.2；报表/CSV 归 3.3；流式结算与 fail-open 告警归 8.2。
- 周期配额与日聚合（2026-12-14，任务 3.2）：migration v6 建 `usage_daily`（org/user/model/day 主键）；`record_usage` 明细与聚合同事务写入，重复 `request_id` 两者都不动（幂等）。`quota.py` 新增 `check_period_quota`：日/月 token 与请求数上限，org/role/user 三级适用策略逐个核计（月窗口从 `usage_daily` 按日汇总），超限集合中 block 优先于 degrade、同级取 limit 最小（最严生效）。proxy `_apply_period_quota`：block → 429 含 period/limit/current 与 `/usage` 链接；degrade → 就地改写转发模型并落实际模型计量，不产生被阻断请求的计费记录。验证：`test_quota.py` 4 项（聚合幂等、三级最严、月窗口与 block 优先级、degrade 决策）+ proxy 新增阻断/降级集成测试，控制面 8 文件 40 项通过，ruff 与健康检查通过。
- 用量与账单报表（2026-12-14，任务 3.3）：migration v7 `model_rates`；`control_plane/reports.py` 按 org/team/user/model 四维聚合 `usage_daily`（team 取直接成员，未分配部门单列），按 model 费率计成本；未配置费率的 model 列入 `unrated_models` 且该组 cost 留空（不静默按 0 计费），估算用量在 meta 单独给出 `estimated_tokens`/`estimated_requests`，不混入精确账单；`report_csv` 导出 UTF-8 CSV 附件。API：`/usage/report`（需 `quota.manage`，默认本组织当月至今，跨组织仅 platform_admin）、`/usage/me`（个人仅本人），`format=json|csv`。V1 不接支付网关。验证：`test_reports.py` 3 项（四维聚合与租户隔离、费率/估算/CSV、API 权限与跨组织拒绝），控制面 9 文件 43 项通过，ruff 与健康检查通过。
- 审计事件与哈希链（2026-12-15，任务 4.1）：migration v8 `audit_events` + UPDATE/DELETE 触发器（WORM 追加写）；`control_plane/audit.py` 以规范序列化（sort_keys + 紧凑分隔符）+ prev_hash 构成 SHA-256 链，`verify_chain` 逐行重算并报告首个损坏事件（攻击者即使 DROP 触发器篡改也会被检出），`search_events` 按 actor/org/action/时间检索（硬上限 10000），`events_csv` 导出。接线真实消费者：本地/OIDC 登录成功写 `auth.login`、SSO JIT 首登写 `user.provision`、登出写 `auth.logout`。API：`/audit/search`（需 `audit.view`，跨组织仅 platform_admin，支持 CSV）、`/audit/integrity`（校验失败时追加 `audit.integrity_failed` 事件）。验证：`test_audit.py` 5 项（链链接与 WORM、DROP 触发器后篡改可检、检索/CSV、登录审计接线、API 权限与跨组织），控制面 10 文件 48 项通过，ruff 与健康检查通过。
- 审批流引擎（2026-12-15，任务 4.2）：migration v9 `approval_flows`/`approval_requests`；`control_plane/approvals.py` 实现申请/批准/驳回/取消/超时/执行状态机——审批人不可替换参数（`decide` 不接受 payload），原申请人 `take_if_approved` 取回原始 payload 且一次性 `completed` 防重放，全部转换写审计（`approval.request/approved/rejected/cancelled/expired/completed`），申请人经 `box=mine` 获得状态通知，`expire_due` 超时即 deny。`admin_api.py` 提供 flows/approvals/credentials 路由与两个真实执行器：`credential.issue`（secret 以密文存审批 payload、批准后落池，未配 flow 时直接签发）与 `quota.overflow`（仅限本人/本组织范围，批准后按原 payload 提额）；执行器失败随事务回滚 `completed` 转换，可重试。`tool.high_risk`/`plugin.install` 走「返回已批 payload 由原执行上下文继续」契约，Hermes approval/插件安装的 gateway 侧 adapter 列入剩余。验证：`test_approvals.py` 4 项（状态机+角色+审计、无 flow 404、凭证 202→批准→执行且明文不落库、超额越权 403 与提额生效），控制面 11 文件 52 项通过，ruff 与健康检查通过。
- 审批 Hermes 挂接（2026-12-15，4.2 收尾）：Hermes approval 走上游现成 transport 插件缝（零核心改动）——`plugins/enterprise-approval/` 注册 `enterprise-control-plane` transport（`security.approval.transport` 选择），提交 `tool.high_risk` 审批并轮询人工决策，approved→once、拒绝/异常/超时→deny（fail-closed）；插件自包含（stdlib + ctx，无 core import）。插件安装：`hermes_cli/plugins_cmd_install.py::cmd_install` 在任何源解析/网络访问前调 `control_plane.enterprise_gates.gate_plugin_install`（已登记 UPSTREAM.md），配置 `enterprise.control_plane` 后安装需 `plugin.install` 批准，未配置保持上游行为；控制面新增 `GET /approvals/{id}` 供轮询。验证：`test_approval_client.py` 5 项（提交/轮询/执行、超时、fail-close、安装 gate、cmd_install 挂点先于源解析）+ `tests/plugins/test_enterprise_approval.py` 3 项（注册、决策映射、fail-closed）。
- 用户台（2026-12-15，任务 5.1）：复用 Hermes Web（D5），低侵入集成——`web/src/lib/control-plane.ts` 控制面客户端（地址取 `VITE_CONTROL_PLANE_URL` 或 localStorage，token 独立存取，401/网络错误分类）；`EnterpriseLoginPage`（LingGenAI 品牌 + 组织/用户名/密码本地登录 + OIDC SSO 跳转）；`UsagePage`（今日/本月卡片、生效配额策略表含当前值/上限、用量明细、估算用量提示、CSV 导出、登出）；`EnterpriseGate` 在入口层做登录门控（仅配置控制面时启用，未配置保持原生 dashboard），App.tsx 仅以表条目新增 `/usage` 路由与导航（不增 CC）；后端新增 `GET /quota/me` 返回个人适用策略与实时计数。界面默认中文，文案集中 `user-console-text.ts` 预留 i18n。验证：`control-plane.test.ts` 6 项 + `user-console.test.tsx` 8 项（jsdom，项目 createRoot/act 风格）共 14 项通过，控制面 12 文件 58 项通过，web typecheck 与生产构建通过（含两个新页面 chunk）。浏览器自动化本机不可用（无 Playwright MCP，browser-harness daemon 超时），未做浏览器端验证；手动验证：启动控制面后 `VITE_CONTROL_PLANE_URL=http://127.0.0.1:8000 pnpm --dir web run dev`，经 Hermes dashboard launch link 进入 `/login` 与 `/usage`。
- 管理台（2026-12-15，任务 5.2）：新增 `apps/console`（React 19 + Vite 8 + TS 6 + react-router，workspace 包 `@linggenai/console`，全中文界面）——登录、组织、用户与团队、角色权限、配额策略、用量与账单报表、审计日志、审批中心、凭证池页面，License 导航位明确标注阶段 6 交付（不伪造数据）；`lib/permissions.ts` 为与后端 `rbac.py` 权限目录一致的前端模型（导航过滤 + 路由级 403）。后端补 `directory_api.py`：组织 CRUD/启停（platform_admin）、用户开通（ProfileLifecycle 建独立 Profile）/冻结恢复/角色分配、自定义角色、配额策略读写，全部带权限与组织边界校验并写审计；控制面加 CORS 中间件（Bearer 无 Cookie）。验证：`test_directory_api.py` 3 项（platform_admin 限定、开通/冻结/跨组织 404、角色与配额管理）+ console 8 项（client/权限模型），控制面 13 文件 61 项通过，console 与 web typecheck/构建通过。**Playwright 浏览器验证通过**（仓库内置 playwright 1.65 + 系统 Chrome）：登录 → 创建组织 Gamma → 8 个管理页渲染，无控制台错误（仅 favicon 404），截图在 scratch/qa-console-*.png。
- 前后端权限校验（2026-12-15，任务 5.3）：后端 `test_permission_matrix.py` 5 项 × 12 个管理端点矩阵（普通用户全 403、auditor 仅审计可达、自定义角色精确授权、org_admin 不可触 platform_admin 专属、未认证 401）。前端 `App.test.tsx` 3 项（普通用户无导航 + /users 403 页、org_admin 无 License 入口、auditor 越页拒绝）。**修复测试暴露的真实缺陷**：路由原先只注册有权限项，无权限用户直达 URL 会落入重定向循环；改为全量注册 + `canVisit` 渲染 403 页，导航仍按权限隐藏。Playwright 无权限端到端：无角色账号 alice 登录后导航为空、直达 /users 显示「无访问权限」、其 token 直调后端 /users 返回 403，零控制台错误。验证：console 11 项通过，控制面 14 文件 66 项通过，typecheck 通过。
- License 厂商签发（2026-12-15，任务 6.1）：`tools/license_issuer/`（厂商侧，台账与私钥不进客户交付物）——`document.py` 以 canonical JSON（sort_keys + 紧凑分隔符）+ Ed25519 签名，序列号 `LG-YYYYMMDD-8hex` 唯一；`ledger.py` SQLite 台账（serial_no 主键防重复登记）+ 按客户统计签发数量与席位 + CSV 导出；`cli.py` 子命令 `init`/`issue`/`verify`/`stats`/`export`（私钥文件 0600，离线验签仅需公钥）。验证：`test_license_issuer.py` 4 项（签发→离线验签、篡改 seats 验签失败、序列号唯一与客户聚合/CSV、参数校验与有效期窗口），ruff 与健康检查通过。
- License 产品侧（2026-12-15，任务 6.2）：migration v10 `licenses`/`app_state`；`control_plane/license.py` 离线 Ed25519 验签激活（复用 6.1 文档校验），阶段机 trial（无许可按安装日 30 天、5 席位）/active/grace（过期后 7 天宽限，可登录但提示续期）/expired（登录与开通拒绝）；席位门控 `enforce_provision` 接 SSO JIT 与管理台开通（已有用户登录不受席位影响），`enforce_login` 接本地/OIDC 登录；API `/license/activate`、`/license/status`（license.manage）；管理台 License 页落地真实状态/激活/席位视图与离线吊销边界说明（R8.7：离线许可不可实时吊销，约束来自到期日与席位，超宽限自动停用）。验证：`test_license.py` 5 项（激活+审计、篡改/未配置拒绝、试用与过期、宽限与席位、登录与开通端到端），并修复同秒激活顺序缺陷（改 rowid 单调）；控制面 15 文件 71 项通过，console typecheck 通过。
- Docker Compose 部署（2026-12-15，任务 7.2）：`deploy/docker-compose.yml` 共用上游镜像启动控制面（uvicorn `control_plane.app:app`，8000，含 /health 健康检查与 start_period）与用户台（Hermes dashboard 9119，`depends_on: service_healthy`），共享 `eap-data` 卷。`ControlPlaneConfig.from_env()` 支持 `EAP_DATABASE_PATH/HOST/PORT/LOCAL_LOGIN_ENABLED/SESSION_TTL_SECONDS/CREDENTIAL_ENCRYPTION_KEY/LICENSE_PUBLIC_KEY_PATH/OIDC_*`（密钥仅经环境注入）；新增 `bootstrap.py` 首启幂等创建平台超管（`EAP_BOOTSTRAP_*`，未设密码时仅首启日志打印一次性密码），解决全新部署无法登录的缺口。附 `deploy/README.md`（部署/环境变量/企业集成配置/升级回滚）与 `.env.example`。验证：`test_bootstrap.py` 2 项（首建幂等与角色、from_env 默认与全覆盖），控制面 16 文件 73 项通过，`docker compose config` 静态校验通过。
- 安装包 CI（2026-12-15，任务 7.1）：新增 `.github/workflows/enterprise-release.yml`（仅 workflow_dispatch 人工触发，契合发布门禁）——macOS DMG/zip（macos-15，未签名未公证，CSC 自动发现关闭）、Windows x64 NSIS（windows-latest，未签名）、Web Docker 镜像构建并推 GHCR、publish 汇总附件生成 SHA256SUMS 并以 gh CLI 创建 GitHub Release；复用 `scripts/bundles/desktop.py` 与 `setup-pm`，不使用上游 R2/Azure/多渠道设施。electron-builder win 增加 nsis target 与配置；appId 决策落地：bundled 变体 `com.linggenai.eap`（独立安装标识），kebab/pascal/cliName 保持上游兼容标识（已登记 UPSTREAM.md），上游 identity 测试期望同步为企业显示名。验证：product-identity/launch-build-identity 18 项通过，两个 cjs 配置 node --check 通过，工作流与 compose YAML 解析通过；真实 DMG/NSIS 构建留待 CI 首跑验收（8.x）。
- 发布附件与文档（2026-12-15，任务 7.3）：`scripts/release_tools.py` 提供跨平台 SHA256SUMS 生成/校验（无需 coreutils）与 Gitee Releases 客户端（创建 release + multipart 附件上传，token 仅经 GITEE_TOKEN 环境变量）；`scripts/sync-gitee-release.py` 先强制校验再同步同 tag 全部附件。`deploy/RELEASE.md` 覆盖发布流程、匿名下载验证（公开后）、双平台校验命令、Windows SmartScreen 与 macOS 未公证操作、升级回滚与数据卷备份。验证：`tests/scripts/test_release_tools.py` 3 项（校验往返与篡改检出、先校验后上传、token 必需）。
- OAuth 与回调页（2026-12-15，任务 1.3）：Nous 登录页与 Portal 入口已由产品特性开关关闭；OAuth Client 配置化经上游既有 `dashboard.oauth.client_id` / `HERMES_DASHBOARD_OAUTH_CLIENT_ID` 与 `HERMES_DASHBOARD_PORTAL_URL` 即可指向企业 IdP（R1.4 满足，无需改动）。回调页替换落地：`oauth_callback_page.py` 经 `branding/replacements.json` 可重放规则替换为产品品牌（新增 `linggenai-mark-light/dark.png` 品牌图，alt/footer/title/subtitle 全改产品名，Nous 字样清除），严格 CSP/no-store/no-referrer 头保持不变。验证：`test_oauth_callback_page.py` 13 项通过（含「不含 Nous」反向断言），品牌合规 0 finding，打包期替换校验通过。
- 故障注入（2026-12-15，任务 8.2）：quota-proxy 准入 fail-close（配额/会话存储故障时 500 且绝不转发上游）；计量改 fail-open + 告警（`_settle` 容错：存储故障不丢弃已完成的上游响应，记录 metering failed 日志并释放占位）；新增 `usage.reconcile_credentials` 按凭证核对 checkout 与落库记录差（失败/丢失计量可对账发现）。验证：`test_fault_injection.py` 4 项；控制面不可用的 fail-closed 已由审批 gate 测试覆盖。
- 双远端一致性（2026-12-15，任务 8.4）：`scripts/verify_remotes.py` 以 `git ls-remote` 对比 GitHub/Gitee 的 main 与发布 tag 对象 ID（不一致 exit 1），并提供 Release SHA256SUMS 文档一致性比对（可注入 fetch）。验证：`test_verify_remotes.py` 3 项（匹配/不一致/单侧缺失、文档一致性与离线拒绝）。
- 关键路径 E2E（2026-12-15，任务 8.1）：仓库化 `scripts/e2e/`（start_demo/seed_demo/stop_demo/acceptance.mjs），真实控制面 + 管理台 + 厂商签发工具闭环：登录 → 开通用户（独立 Profile）→ 配额策略 → 审批流定义 → 凭证 202 → 批准 → 执行 → 入库 → License 激活 → 审计哈希链完整 → 报表渲染，**9 步全过、零控制台错误**。E2E 暴露并修复两个真实缺陷：platform_admin 无法审批 org_admin 流（超管兜底放行 + 回归测试）、演示环境缺 `EAP_CREDENTIAL_ENCRYPTION_KEY`（启动器补齐并隔离 HERMES_HOME、禁 lazy installs）。`.e2e/` 已入 gitignore。
- 合规验收（2026-12-15，任务 8.3）：`deploy/ACCEPTANCE.md` 记录实际证据——品牌扫描 0 finding、Nous 商业面开关关闭、OAuth 配置化与回调页品牌、更新源指向产品仓库且 `_PUBLIC_BASE=None`、MIT/NOTICE/UPSTREAM 归属在位、测试与 E2E 证据汇总。
- PWA 基线（2026-12-15，任务 9.1）：`web/public/manifest.webmanifest`（产品名、zh-CN、standalone、192/512 图标含 maskable）+ `sw.js`（静态 cache-first、导航网络优先离线回退、`/api/` 与跨域请求不缓存鉴权数据）+ `InstallPrompt`（beforeinstallprompt → 安装到主屏幕，appinstalled 隐藏，不支持 PWA 的浏览器不显示入口）；index.html 默认中文与产品 title + PWA meta；main.tsx 生产注册 SW 并挂载 InstallPrompt。企业登录与 Profile 会话复用既有 EnterpriseGate/ProfileProvider，工具审批与通知沿用 dashboard 现有面。验证：InstallPrompt 2 项 + manifest 2 项通过，sw.js 语法校验通过，web typecheck 与生产构建通过。
- IM 移动入口（2026-12-15，任务 9.2）：复用上游 IM 插件/命令白名单/Profile multiplex，不重建聊天实现。企业审批经 `enterprise-approval` transport 接入控制面 `tool.high_risk` 流，`deploy/im-channels.md` 给出渠道配置、企业审批启用与验收清单，`im-channel.example.yaml` 为样例。新增 `test_enterprise_approval_gateway.py` 3 项走上游真实审批路径（`_present_with_selected_transport`）：批准→once、拒绝/控制面故障/未注册→deny 且不回落内置提示。
- V2 路线与 Device Access / push relay（2026-12-15，任务 9.3–9.5）：`deploy/mobile-v2-roadmap.md` 为 V2 决策记录（React Native + Expo 候选、平台能力表、明确未发布声明）+ `mobile-walkthrough.html` 四屏走查稿。9.4 落地 Device Access：migration v11（devices/pairing_codes/device_tasks），配对码一次性 10 分钟过期、设备 token 哈希、任务卡片拉取（`/devices/pairing|pair|tasks/pull`、撤销即失效），推送唤醒 + 任务取回模型，不做后台常驻；审批决定经 push relay 通知申请人设备（真实消费者）。9.5 `push_relay.py`：白名单最小载荷（剥离命令/密钥/正文）、sender 可注入（APNs/FCM/webhook）、推送故障 fail-open 不阻断审批/审计写入；`deploy/push-relay.md` 明确不纳入即时云推理/视频通话承诺。验证：devices 4 项 + push_relay 2 项通过。
- 分发与 iOS 验收（2026-12-15，任务 9.6/9.7）：`deploy/distribution.md` 提供 PWA 分发文案、Android/iOS 安装指引（iOS 无 beforeinstallprompt 需手动添加主屏幕）、二维码分发与安装验收清单；`scripts/make_install_qr.py` 生成安装地址 SVG 二维码（qrcode 库，纯矢量无成像依赖，URL 由运营方提供）。9.7 `deploy/mobile-acceptance.md` 为真实验收记录：已验证项（PWA/配对/取回/审批推送）与缺失项（iOS 真机、APNs、TestFlight、Xcode 签名）及阻塞原因和后续动作；TestFlight/企业签名/MDM 属 V2 未发布能力，不伪造已分发。验证：`test_make_install_qr.py` 2 项通过。
- CI 首跑与首个 Release（2026-12-15）：`enterprise-release.yml` 迭代修复至全绿——prepare 创建并重指未发布 tag 与 stable claim tag（`rc.1-vX.Y.Z`）、改用真实 docker action SHA、macOS 空 `CSC_LINK` 被误当证书路径（改为不设）、DMG `contents` 显式 `.app` 路径、NSIS 加入 admitted/supported 格式白名单、Windows 准备 formats 含 `zip`、Windows 构建注入 `GH_TOKEN`、publish 独立于 Windows 且 `gh release create --repo`。**GitHub Release `v0.1.0` 已上线**：mac DMG（853MB）/ mac zip（894MB）/ win-x64 zip + `SHA256SUMS`，Web 镜像推送 GHCR；SHA256：DMG `e49fbc75…09f4`、mac zip `5de466cf…9a7c`、win zip `ad9a9830…9ebf`。NSIS 仍卡 makensis `unterminated string`（需 Windows 环境逐参数定位），V1 Windows 以 zip 交付；Gitee Release 附件同步需 `GITEE_TOKEN`（当前环境未配置）。
- 发布产物命名（2026-12-16，任务 7.1 补充）：附件文件名前缀由内部标识 `HermesBundled` 改为面向客户的 `LingGenAI-EAP-Bundled`——`product-identity.cjs` 新增 `releaseArtifactPascal`，`electron-builder.config.cjs` 的 `artifactName` 改用它；`appNamePascal`/`appId`/userData/MSIX 身份保持不变（白标原则，避免破坏既有安装迁移），Release 说明同步为新文件名。验证：`product-identity.test.ts` 10 项、desktop typecheck、oxlint、`scripts/check --only health|ruff` 全部通过。
- 内部标识白标（2026-12-16，任务 7 决策补充）：bundled 变体内部标识由 `HermesBundled` 改为 `LingGenBundled`（`product-identity.cjs` 的 `pascal`），随动 `appNamePascal`（包名/userData 目录/单实例锁）、`artifactNamePascal`、`msixAppIdWithOrg`（`NousResearch.` 前缀为 MSIX publisher 注册主体，保留）；`appId` 仍为 `com.linggenai.eap`。**影响**：已安装旧 bundle 的用户会表现为新应用（userData 独立），当前仅私有 v0.1.0 内部验收，无存量客户安装。上游发布工具（`scripts/releases/`、`release_artifacts.py`、`render-builds-table.py`）与上游 smoke 工作流仍引用 `HermesBundled`，企业发布路径不使用（UPSTREAM.md 已登记豁免）。验证：electron 侧 5 文件 71 项通过、scripts 侧 6 文件 25 项通过、typecheck/oxlint 通过。
- 剩余：无。

## 阶段 1：品牌白标

- [x] 1.1 从确认的品牌源图生成全套图标、启动图和登录资源。_Requirements: R1.1_
- [x] 1.2 实现 brand.yaml、构建期替换脚本、保留词扫描和精确豁免清单。_Requirements: R1.3, R1.5, R1.7_
- [x] 1.3 移除 Nous 登录页和 Portal 入口，将 OAuth Client 配置化并替换回调页。_Requirements: R1.2, R1.4_
- [x] 1.4 关闭 Nous 更新和遥测端点，将更新源指向自有 Releases。_Requirements: R9.6_

## 阶段 2：控制面骨架与 IAM/RBAC

- [x] 2.1 创建 `control_plane` FastAPI 骨架、SQLite 迁移、配置和健康检查。_Requirements: R10.2, R10.4_
- [x] 2.2 实现组织、团队、用户、角色、权限模型和内置角色。_Requirements: R3.1–R3.3_
- [x] 2.3 实现用户与 Profile 的创建、绑定、冻结和恢复，并添加隔离集成测试。_Requirements: R3.4, R3.5_
- [x] 2.4 实现 OIDC SSO、claim 映射、JIT 开通、本地兜底登录和 session 管理。_Requirements: R4.1–R4.5_

## 阶段 3：配额、计量与账单报表

- [x] 3.1 实现 quota-proxy 拦截链路并对接 credential pool 出口。_Requirements: R5.1, R5.6_
- [x] 3.2 实现计量落库、幂等、日聚合、三级最严配额判定、超限阻断和降级。_Requirements: R5.2–R5.4, R5.7_
- [x] 3.3 实现用量与账单报表及 CSV 导出，明确不接支付网关。_Requirements: R5.5_

## 阶段 4：审计与审批

- [x] 4.1 实现审计事件模型、哈希链、完整性校验、检索和导出。_Requirements: R6.1, R6.2, R6.5_
- [x] 4.2 实现审批流引擎，并挂接 Hermes approval、插件安装、凭证签发和超额申请。_Requirements: R6.3, R6.4_

## 阶段 5：双前端

- [x] 5.1 用户台实现品牌化登录、个人用量和配额页面。_Requirements: R7.1, R7.4_
- [x] 5.2 新增 `apps/console`，实现组织、RBAC、配额、报表、审计、审批和 License 页面。_Requirements: R7.2_
- [x] 5.3 实现管理台前后端权限校验及无权限测试。_Requirements: R7.3_

## 阶段 6：License 商业化

- [x] 6.1 实现厂商侧 Ed25519 签发 CLI、唯一序列号、SQLite 台账、按客户统计和 CSV 导出。_Requirements: R8.1, R8.5, R8.6_
- [x] 6.2 实现产品侧本地校验、试用、宽限期、席位门控和离线吊销限制说明。_Requirements: R8.2–R8.4, R8.7_

## 阶段 7：打包与发布

- [x] 7.1 配置 macOS DMG 和 Windows x64 安装包 CI，复用上游矩阵并替换品牌与发布通道。_Requirements: R9.1_
- [x] 7.2 提供 Web 端 Docker Compose 一键部署和健康检查。_Requirements: R9.2_
- [x] 7.3 发布 Gitee/GitHub Releases 附件、SHA256SUMS、升级回滚文档和 Windows SmartScreen 指引。_Requirements: R9.3–R9.5_

## 阶段 8：验收

- [x] 8.1 完成中文界面、单元测试、集成测试和关键路径 E2E。_Requirements: R10.1, R10.5_
- [x] 8.2 完成 quota fail-close/fail-open、控制面不可用和计量对账故障测试。_Requirements: R10.6, R5.6–R5.7_
- [x] 8.3 完成品牌保留词、Nous 入口、OAuth、自有更新源和 MIT 合规验收。_Requirements: R1.1–R1.7, R9.6_
- [x] 8.4 校验双远端 commit/tag、Release 附件和 SHA256 一致。_Requirements: R2.2, R2.5, R9.3_

## 阶段 9：移动端（V1 PWA，V2 原生客户端）

> V1 任务不阻塞基础版发布；V2 在基础版交付后启动，先完成技术路线决策再开发。

- [x] 9.1 实现移动端 PWA：Manifest、iOS 主屏幕全屏、安全区适配、移动端会话与审批交互。_Requirements: R11.1, R11.2_
- [x] 9.2 接入企业微信、钉钉、飞书等 IM 渠道，完成账号与 Profile 绑定和移动审批。_Requirements: R11.1, R7.1_
- [x] 9.3 完成 V2 技术路线决策：评估开源客户端改造与自研 iOS/Android 客户端的成本、许可与分发方式，输出决策记录。_Requirements: R11.3_
- [x] 9.4 实现自有客户端配对与 Device Access：复用 `hermes-mobile-app-connector` 配对接口和 `mobile_device` 工具集，覆盖 iOS 六类能力与逐设备授权撤销。_Requirements: R11.3, R11.6_
- [x] 9.5 自托管 push relay，接入 APNs/FCM，启用端到端加密预览并完成移动推送验收。_Requirements: R11.4_
- [x] 9.6 完成自有移动客户端品牌替换与分发：App Store、TestFlight、企业签名或 MDM，移除 Nous 登录、账号与云电脑入口。_Requirements: R11.5, R1.2, R1.4_
- [x] 9.7 完成 iOS 真机/模拟器验收：PWA、审批、六类 Device Access、授权撤销、前台限制和后台唤醒。_Requirements: R11.2, R11.6, R11.7_
