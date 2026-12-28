---
title: "Eap Mqw Analysis — 分析 MQW 外延工艺参数与波长/良率波动的关联。"
sidebar_label: "Eap Mqw Analysis"
description: "分析 MQW 外延工艺参数与波长/良率波动的关联。"
---

<!-- This page is auto-generated from the skill's SKILL.md by apps/docs/scripts/generate-skill-docs.py. Edit the source SKILL.md, not this page. -->

# Eap Mqw Analysis

分析 MQW 外延工艺参数与波长/良率波动的关联。

## Skill metadata

| | |
|---|---|
| Source | Optional — install with `hermes skills install official/semiconductor/eap-mqw-analysis` |
| Path | `optional-skills/semiconductor/eap-mqw-analysis` |
| Version | `0.1.0` |
| Author | LingGenAI |
| License | MIT |
| Platforms | linux, macos, windows |
| Tags | `semiconductor`, `eap`, `mqw`, `process`, `yield` |

## Reference: full SKILL.md

:::info
The following is the complete skill definition that Hermes loads when this skill is triggered. This is what the agent sees as instructions when the skill is active.
:::

# EAP / MQW 工艺分析

用于分析 MQW 外延工艺参数（温度、厚度、组分、掺杂、生长速率等）与波长、良率、
设备状态波动之间的关系。给出候选原因排序、证据字段和人工确认项。

## When to Use

- 用户提供 MQW 批次数据、工艺参数、波长/良率异常或设备日志时。
- 需要对比正常批次与异常批次，定位可能相关的工艺步骤或参数漂移时。
- 需要把分析结论沉淀为工艺知识或长期记忆时。

## Prerequisites

- 可用的 EAP/MES 连接器或用户上传的 CSV/Excel 数据。
- 需要长期沉淀时启用 Graphiti 插件；需要文档知识库时启用 LLM Wiki。

## Quick Reference

输入：批次号、时间窗口、工艺步骤、参数表、波长/良率指标、设备/腔体信息。
输出：结论、证据表、候选原因（含置信度）、建议验证动作、需人工确认项。

## Procedure

1. 确认数据口径：批次范围、样本量、缺失字段、单位与时间窗口。
2. 对正常/异常批次做描述统计，找出显著偏移的参数与腔体/设备维度。
3. 按工艺机理给出候选原因排序，明确相关性与因果边界。
4. 建议最小验证实验或复核动作，标注需人工确认项。
5. 将可复用结论写入 LLM Wiki 或 Graphiti 记忆（需用户确认数据边界）。

## Pitfalls

- 不要把相关性直接写成因果结论。
- 不要用单个样本或缺失字段推导工艺结论。
- 不要建议未经工程师确认的参数修改。

## Verification

- 检查结论是否包含数据范围、样本量、证据字段和置信度。
- 检查所有工艺参数调整建议是否标记“需人工确认”。
