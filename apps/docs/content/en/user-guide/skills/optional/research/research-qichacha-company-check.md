---
title: "Qichacha Company Check — 企查查开放平台：企业工商信息查询与背调整理。"
sidebar_label: "Qichacha Company Check"
description: "企查查开放平台：企业工商信息查询与背调整理。"
---

<!-- This page is auto-generated from the skill's SKILL.md by apps/docs/scripts/generate-skill-docs.py. Edit the source SKILL.md, not this page. -->

# Qichacha Company Check

企查查开放平台：企业工商信息查询与背调整理。

## Skill metadata

| | |
|---|---|
| Source | Optional — install with `hermes skills install official/research/qichacha-company-check` |
| Path | `optional-skills/research/qichacha-company-check` |
| Version | `0.1.0` |
| Author | LingGenAI |
| License | MIT |
| Platforms | linux, macos, windows |
| Tags | `企查查`, `qcc`, `企业背调`, `工商信息`, `供应商核查` |
| Related skills | [`competitor-news-monitor`](../../bundled/research/research-competitor-news-monitor.md), [`grounded-citations`](../../bundled/research/research-grounded-citations.md) |

## Reference: full SKILL.md

:::info
The following is the complete skill definition that Hermes loads when this skill is triggered. This is what the agent sees as instructions when the skill is active.
:::

# 企查查（QCC）企业背调

用企查查开放平台的付费接口查企业工商信息，整理成结构化的背调/供应商核查报告。

## When to Use

- 供应商/客户准入前要做工商与风险核查时。
- 需要核对统一社会信用代码、法定代表人、注册资本、经营状态时。
- 竞品或合作方背景调查、诉讼与经营异常快速摸排时。

## Prerequisites

- 在企查查开放平台（https://openapi.qcc.com）注册开发者账号，购买对应接口包，拿到 `Key` 与 `Secret`。
- 环境变量：`QCC_KEY`、`QCC_SECRET`。
- 接口按次计费：先明确要查的字段，不要为了「看一眼」批量跑。

## Quick Reference

| 步骤 | 说明 |
|---|---|
| 取令牌 | `GET https://openapi.qcc.com/dataapi/token?key=KEY&secret=SECRET`，返回结果中的 Token 有有效期，需缓存复用 |
| 调接口 | `GET https://openapi.qcc.com/dataapi/{ApiName}?key=KEY&token=TOKEN&<参数>` |
| 常见 ApiName | 工商基础信息 `GetBaseStockAll`、股东/主要人员、经营异常/司法风险等，**以控制台「API 文档」里的接口名为准**（不同接口包提供的 ApiName 不同） |

响应结构以开放平台文档为准：拿到 JSON 后先判断状态字段，再看 `Result` 主体；
脚本只负责取令牌、拼参数与转发，不做字段假设。

## Procedure

1. 确认 `QCC_KEY` / `QCC_SECRET` 已配置。
2. `python3 scripts/qcc_api.py token` 取令牌并缓存（`~/.cache/qcc_token.json`）。
3. 按控制台文档选 ApiName，例如：
   `python3 scripts/qcc_api.py call GetBaseStockAll --params searchKey=科大讯飞`
   （参数名同样以该接口文档为准）。
4. 把返回结果整理成背调表：企业名称 / 统一社会信用代码 / 法定代表人 / 注册资本 / 成立日期 /
   经营状态 / 注册地址 / 股东 / 主要人员 / 风险项（经营异常、行政处罚、司法案件）。
5. 每条结论标注数据来源「企查查开放平台」与查询时间；信息缺失写「未查到」，不要脑补。

## Pitfalls

- 接口按次计费且有 QPS 限制：先把待查企业去重，再逐个请求，失败先看返回码再重试。
- 不同 ApiName 的参数名不一样（`searchKey` / `keyNo` / `name` 等），按单个接口文档传。
- 个人信息（主要人员姓名、手机号等）使用要符合《个人信息保护法》，只取业务必要字段。
- 不要把完整原始响应整段贴进对外报告，做字段裁剪并脱敏。
- 查询结果不得转售或对外批量分发。

## Verification

- `call` 返回的 JSON 包含目标企业名称且与待查名称一致。
- 背调表每条字段都有来源与查询时间；风险项为空时明确写「未返回风险数据」。
