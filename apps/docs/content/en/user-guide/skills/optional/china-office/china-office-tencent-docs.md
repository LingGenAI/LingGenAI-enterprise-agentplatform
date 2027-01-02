---
title: "Tencent Docs — 腾讯文档：链接识别、开放平台 OAuth 接入与导出处理。"
sidebar_label: "Tencent Docs"
description: "腾讯文档：链接识别、开放平台 OAuth 接入与导出处理。"
---

<!-- This page is auto-generated from the skill's SKILL.md by apps/docs/scripts/generate-skill-docs.py. Edit the source SKILL.md, not this page. -->

# Tencent Docs

腾讯文档：链接识别、开放平台 OAuth 接入与导出处理。

## Skill metadata

| | |
|---|---|
| Source | Optional — install with `hermes skills install official/china-office/tencent-docs` |
| Path | `optional-skills/china-office/tencent-docs` |
| Version | `0.1.0` |
| Author | LingGenAI |
| License | MIT |
| Platforms | linux, macos, windows |
| Tags | `腾讯文档`, `tencent-docs`, `在线文档`, `表格`, `协作` |
| Related skills | [`feishu`](../../optional/china-office/china-office-feishu.md), [`wps-docs`](../../optional/china-office/china-office-wps-docs.md), [`microsoft-office`](../../bundled/productivity/productivity-microsoft-office.md) |

## Reference: full SKILL.md

:::info
The following is the complete skill definition that Hermes loads when this skill is triggered. This is what the agent sees as instructions when the skill is active.
:::

# 腾讯文档（Tencent Docs）接入

腾讯文档的在线内容主要通过「开放平台 OAuth 应用」或「导出为本地文件」两条路径取到，
本技能给出链接识别、授权步骤与无 API 时的替代处理方式。

## When to Use

- 用户给出 `docs.qq.com` 链接，需要读取或汇总里面的文档 / 表格内容时。
- 企业已开通腾讯文档开放平台，需要申请并接入 OAuth 应用时。
- 需要把本地生成的 xlsx / docx 导入腾讯文档协作时。

## Prerequisites

- 链接识别：`docs.qq.com/doc/<id>` 文档，`/sheet/<id>` 在线表格，`/slide/<id>` 幻灯片，
  `/smartsheet/<id>` 智能表格；`<id>` 是文档 ID。
- 开放平台应用：到腾讯文档开放平台注册应用，拿到 `client_id` / `client_secret`，
  并登记 `redirect_uri`（回调地址）。
- 环境变量：`TENCENT_DOCS_CLIENT_ID`、`TENCENT_DOCS_CLIENT_SECRET`。

## Quick Reference

| 步骤 | 说明 |
|---|---|
| 授权页 | 浏览器打开 `https://docs.qq.com/oauth/v2/authorize?client_id=ID&redirect_uri=URI&response_type=code&scope=all&state=xxx`，用户同意后回调带 `code` |
| 换令牌 | `POST https://docs.qq.com/oauth/v2/token`，`grant_type=authorization_code` + `code` + `client_id` + `client_secret` + `redirect_uri` |
| 刷新令牌 | 同上，`grant_type=refresh_token&refresh_token=...` |
| 调用 API | 带 `Authorization: Bearer <access_token>`，具体接口路径（文档 / 表格 / 智能表格分属不同 API 族）以开放平台控制台文档为准 |

上面两个 OAuth 地址是腾讯文档开放平台的授权码模式入口；**接口路径与字段请以控制台「API 文档」为准**
（不同批次开通的 scope 与可选接口不同），不要凭记忆拼接未在文档里出现的路径。

## Procedure

1. 判断路径：
   - **有开放平台权限**：按上表完成 OAuth 取 `access_token`，再按控制台文档调用读/写接口。
   - **没有 API 权限（最常见）**：请文档所有者在腾讯文档内「文件 → 导出为 → 本地 Excel / Word / PDF」
     导出到本地，再用 `microsoft-office` / `excel-author` / `pdf` 技能处理。
2. 处理导出的表格时，确认表头行、合并单元格与公式列；写回前先另存副本。
3. 把结果回传时，优先上传本地文件到腾讯文档并分享链接，避免直接在共享表格里覆盖他人数据。
4. 每次调用后记录文档 ID 与访问时间，便于回溯。

## Pitfalls

- `redirect_uri` 必须与开放平台登记的完全一致（含协议与端口），否则授权页报错。
- `code` 一次性且短时有效，拿到后立即换令牌；`refresh_token` 也会过期。
- 企业文档受「文档所有者授权 / 企业管理员开关」限制，个人开发者未必能读到企业文档。
- 智能表格（smartsheet）与在线表格（sheet）API 不通用，先确认链接类型。
- 不要在聊天或日志里打印 `client_secret` 与 `access_token`。

## Verification

- 授权回调成功拿到 `code`，换取令牌返回 `access_token`。
- 导出的本地文件可被 `microsoft-office` 技能正常读取，行列数与在线文档一致。
