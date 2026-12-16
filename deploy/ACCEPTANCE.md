# 合规验收记录（任务 8.3）

日期：2026-12-15。本文件记录发布前合规检查的实际证据，不是计划。

## 1. 品牌合规（R1.x、R10.x）

- `python3 -m branding.compliance` → **0 unresolved finding(s)**（2026-12-15 复跑）。
- 品牌替换全部经 `branding/replacements.json` 声明式规则可重放；打包期
  `python3 -m branding.build_text` 校验已提交替换通过。
- 回调页（`hermes_cli/oauth_callback_page.py`）已替换为产品品牌与
  `linggenai-mark-light/dark.png`，测试含「渲染结果不含 Nous」反向断言（13 项通过）。
- 图标派生经 `branding/assets.py` + `scripts/bundles/desktop.py` 打包期覆盖，
  上游补丁已在 `UPSTREAM.md` 登记。

## 2. Nous 商业面与 Portal 入口

- `apps/desktop/src/brand/product-features.ts` 与 `web/src/lib/product-features.ts`：
  Nous Portal 登录 / 计费 / 云机 / Portal 入口开关全部关闭。
- 企业版本地模型入口在 Nous 过滤后保持可达（`noUsableOauth` 修复 + 88 项 onboarding 测试）。

## 3. OAuth

- 客户端配置化：上游既有 `dashboard.oauth.client_id` / `HERMES_DASHBOARD_OAUTH_CLIENT_ID`
  与 `HERMES_DASHBOARD_PORTAL_URL`，指向企业 IdP 即可，无需改动。
- 回调页严格 CSP、`no-store`、`no-referrer` 保持不变（无脚本、无参数外泄）。

## 4. 更新与遥测端点（1.4）

- `hermes_cli/source_releases.py`：`OFFICIAL_REPOSITORY = LingGenAI/LingGenAI-enterprise-agentplatform`，
  `_PUBLIC_BASE = None`（不连上游 CDN），`tests/hermes_cli/test_source_release_channels.py` 通过。
- 桌面更新 feed 与遥测发送端点默认均为空；遥测本地收集与发送分离，未配置不发送
  （`test_shared_metrics_send_config.py`、`test_setup_telemetry.py` 通过）。

## 5. MIT 与上游归属（R2.4）

- `LICENSE`（MIT，含 Nous 版权）、`NOTICE`、`UPSTREAM.md` 均在仓库根且持续维护；
  上游补丁（品牌覆盖、Profile 入口、插件安装 gate、nsis target）逐项登记于 UPSTREAM.md。
- 发布只推送产品仓库（GitHub `LingGenAI/LingGenAI-enterprise-agentplatform` / Gitee
  `zhoujiarongs/LingGenAI-EAP`），`upstream` 仅用于维护跟踪，不向 NousResearch 推送。

## 6. 测试与 E2E 证据

- 控制面 16+ 文件、70+ 行为测试全绿（RBAC/认证/配额/计量/审批/审计/License/权限矩阵/故障注入）。
- 用户台与管理台 vitest 全绿；管理台 Playwright 浏览器验证通过。
- 关键路径 E2E（`scripts/e2e/acceptance.mjs`）：登录 → 开通用户（独立 Profile）→ 配额策略 →
  审批流 → 凭证签发（202→批准→执行→入库）→ License 激活 → 审计哈希链完整 → 报表渲染，
  **9 步全部通过、零控制台错误**（2026-12-15，仓库内脚本可复跑）。

## 待办（发布门禁）

- 真实 DMG/NSIS CI 首跑与安装验收（任务 7 管道已就位）。
- 仓库保持私有；功能/安全/安装包/发布流程验收完成并经项目负责人明确批准后再公开，
  公开后按 `deploy/RELEASE.md` 做匿名下载验证。
