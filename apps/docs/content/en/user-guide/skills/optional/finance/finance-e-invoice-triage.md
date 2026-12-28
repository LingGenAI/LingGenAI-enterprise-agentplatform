---
title: "E Invoice Triage — 电子发票整理：字段提取、查重台账与报销清单汇总。"
sidebar_label: "E Invoice Triage"
description: "电子发票整理：字段提取、查重台账与报销清单汇总。"
---

<!-- This page is auto-generated from the skill's SKILL.md by apps/docs/scripts/generate-skill-docs.py. Edit the source SKILL.md, not this page. -->

# E Invoice Triage

电子发票整理：字段提取、查重台账与报销清单汇总。

## Skill metadata

| | |
|---|---|
| Source | Optional — install with `hermes skills install official/finance/e-invoice-triage` |
| Path | `optional-skills/finance/e-invoice-triage` |
| Version | `0.1.0` |
| Author | LingGenAI |
| License | MIT |
| Platforms | linux, macos, windows |
| Tags | `电子发票`, `数电票`, `报销`, `查重`, `台账`, `财务` |
| Related skills | [`pdf`](../../bundled/productivity/productivity-pdf.md), [`microsoft-office`](../../bundled/productivity/productivity-microsoft-office.md), [`excel-author`](../../optional/finance/finance-excel-author.md) |

## Reference: full SKILL.md

:::info
The following is the complete skill definition that Hermes loads when this skill is triggered. This is what the agent sees as instructions when the skill is active.
:::

# 电子发票整理与报销清单

把一批 PDF / OFD 电子发票（数电票、增值税电子普通/专用发票）整理成可查重、可汇总的台账。

## When to Use

- 收到一批电子发票文件，需要生成报销清单、按供应商/月份汇总时。
- 需要检查有没有重复报销的发票时。
- 需要把发票信息转成 Excel 台账交给财务时。

## Prerequisites

- 文件为 PDF（有文本层，或扫描件需 OCR）或 OFD（ZIP 容器，内含 XML 文本）。
- 文本提取用 `pdf` 技能（pymupdf / pdftotext / OCR 流程）；台账用
  `scripts/invoice_ledger.py`（仅标准库）。

## Procedure

1. **清点文件**：列出全部 `.pdf` / `.ofd`，记录文件名与来源。
2. **提取文本**：
   - PDF：用 `pdf` 技能的文本提取（`pymupdf` 或 `pdftotext -layout`）；无文本层走 OCR。
   - OFD：是 ZIP 容器，解压后读取其中的 XML / 文本内容（`unzip -o 文件.ofd -d out/` 后读 out 下文本）；
     取不到文本时请用户在开票平台重新下载 PDF 版。
3. **抽取字段**（逐张核对后再入账）：发票号码、开票日期、购买方名称、销售方名称、项目名称、
   金额（不含税）、税额、价税合计。
4. **记台账**（自动按发票号码查重）：
   `python3 scripts/invoice_ledger.py add --ledger 发票台账.csv --number 24312000000123456789 --date 2026-12-01 --seller "某某公司" --amount 100.00 --tax 13.00 --file 发票1.pdf`
5. **汇总**：`python3 scripts/invoice_ledger.py summary --ledger 发票台账.csv`
   输出按销售方与月份的小计、重复记录列表。
6. **真伪查验**（可选）：到全国增值税发票查验平台 https://inv-veri.chinatax.gov.cn/ 输入
   发票号码、开票日期、金额与验证码人工查验；本技能不自动提交查验（平台有图形验证码与频控）。

## Pitfalls

- 数电票只有 20 位发票号码、没有发票代码；旧版电子普票是 12 位代码 + 8 位号码，查重键要区分。
- 金额一律按十进制字符串记账（脚本用 `Decimal`），不要用浮点累加。
- 扫描件 OCR 出的号码可能错位，入账前必须人工核对号码与价税合计。
- 发票原件含购销方税号等信息，不要上传公网；台账只保留报销所需字段。
- 同一张发票改过文件名也会重复，查重键只用发票号码，不用文件名。

## Verification

- `summary` 中「重复发票号码」为空（或已人工剔除）。
- 汇总的价税合计 = 逐张价税合计之和；抽查 3 张与原文一致。
