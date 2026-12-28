---
title: "Wps Docs — WPS / 金山文档：格式兼容处理与云文档接入要点。"
sidebar_label: "Wps Docs"
description: "WPS / 金山文档：格式兼容处理与云文档接入要点。"
---

<!-- This page is auto-generated from the skill's SKILL.md by apps/docs/scripts/generate-skill-docs.py. Edit the source SKILL.md, not this page. -->

# Wps Docs

WPS / 金山文档：格式兼容处理与云文档接入要点。

## Skill metadata

| | |
|---|---|
| Source | Optional — install with `hermes skills install official/china-office/wps-docs` |
| Path | `optional-skills/china-office/wps-docs` |
| Version | `0.1.0` |
| Author | LingGenAI |
| License | MIT |
| Platforms | linux, macos, windows |
| Tags | `WPS`, `金山文档`, `kdocs`, `办公文档`, `国产化` |
| Related skills | [`microsoft-office`](../../bundled/productivity/productivity-microsoft-office.md), [`tencent-docs`](../../optional/china-office/china-office-tencent-docs.md), [`pdf`](../../bundled/productivity/productivity-pdf.md) |

## Reference: full SKILL.md

:::info
The following is the complete skill definition that Hermes loads when this skill is triggered. This is what the agent sees as instructions when the skill is active.
:::

# WPS / 金山文档处理

WPS 的新格式与 Microsoft Office 完全通用（OOXML），旧格式与云文档走不同路径：
本地文件直接用 `microsoft-office` 系列技能，云文档需开放平台授权或导出后处理。

## When to Use

- 用户给出 `.wps` / `.et` / `.dps` 或 `.docx` / `.xlsx` / `.pptx` 文件需要读写时。
- 需要从金山文档（`kdocs.cn`）或 WPS 365 云文档取数据、回写结果时。
- 企业评估 WPS 开放平台接入方案时。

## Prerequisites

- 格式对照：
  - `.docx` / `.xlsx` / `.pptx` —— OOXML，**与 Microsoft Office 通用**，`microsoft-office`、
    `excel-author`、`pptx-author` 技能可直接处理。
  - `.wps`（文字）/ `.et`（表格）/ `.dps`（演示）—— WPS 旧二进制格式，脚本无法直接解析。
- 云文档：金山文档（https://www.kdocs.cn）与 WPS 365 的开放接口需要企业管理员在
  WPS 开放平台注册应用并开通对应 scope。

## Procedure

1. **识别格式**：看扩展名。OOXML 直接进入第 2 步；旧格式 `.wps/.et/.dps` 先请用户在 WPS 里
   「另存为」`.docx/.xlsx/.pptx`（或 `soffice --headless --convert-to` 转换后检查版式）。
2. **本地处理**：交给 `microsoft-office` / `excel-author` / `pptx-author` / `pdf` 技能；WPS 保存的
   OOXML 与 Office 保存的完全兼容，无需特殊处理。
3. **云文档取数**：没有开放平台授权时，请用户在金山文档「文件 → 下载 → 本地 Excel/Word」导出，
   拿到本地文件后再按第 2 步处理。有授权时按 WPS 开放平台控制台文档走 OAuth 授权后调用云文档接口
   （接口地址与字段以控制台文档为准）。
4. **回写**：本地生成结果文件后由用户上传回金山文档，或（有 API 时）按开放平台上传接口写回，
   覆盖前保留原件副本。

## Pitfalls

- `.wps/.et/.dps` 不是 ZIP 容器，不能按 OOXML 解包。
- 金山文档链接有多种形态（在线表格、智能表格、表单），导出格式策略不同，先确认。
- WPS 的「轻维表 / 智能表格」API 与在线表格 API 不通用。
- 无授权时不要尝试用浏览器 cookie 抓取云文档，既不稳定也常违反企业安全策略。

## Verification

- 转换后的 OOXML 能被 `microsoft-office` 技能正常读取，页数/行列数一致。
- 导出文件与在线文档内容对得上（抽验首尾行）。
