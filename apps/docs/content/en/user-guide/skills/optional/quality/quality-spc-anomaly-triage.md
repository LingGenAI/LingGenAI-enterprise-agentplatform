---
title: "Spc Anomaly Triage — 对 SPC 异常做初筛、候选原因排序和升级建议。"
sidebar_label: "Spc Anomaly Triage"
description: "对 SPC 异常做初筛、候选原因排序和升级建议。"
---

<!-- This page is auto-generated from the skill's SKILL.md by apps/docs/scripts/generate-skill-docs.py. Edit the source SKILL.md, not this page. -->

# Spc Anomaly Triage

对 SPC 异常做初筛、候选原因排序和升级建议。

## Skill metadata

| | |
|---|---|
| Source | Optional — install with `hermes skills install official/quality/spc-anomaly-triage` |
| Path | `optional-skills/quality/spc-anomaly-triage` |
| Version | `0.1.0` |
| Author | LingGenAI |
| License | MIT |
| Platforms | linux, macos, windows |
| Tags | `spc`, `quality`, `anomaly`, `manufacturing`, `triage` |

## Reference: full SKILL.md

:::info
The following is the complete skill definition that Hermes loads when this skill is triggered. This is what the agent sees as instructions when the skill is active.
:::

# SPC 异常初筛

对控制图异常、良率波动或质量告警做结构化初筛：先分级，再给候选原因，
最后输出可执行的复核/升级路径。

## When to Use

- 用户提供 SPC 控制图规则告警、良率趋势或质量异常记录时。
- 需要判断异常属于设备、材料、工艺参数还是测量系统问题时。

## Procedure

1. 读取异常时间、规则类型、涉及设备/腔体/批次、影响范围。
2. 按“安全/良率/交付”影响分级：P0/P1/P2。
3. 列出候选原因并给出证据字段与置信度。
4. 给出隔离、复测、升级到工艺/设备工程师的建议动作。
5. 明确需要人工确认的结论和缺失数据。

## Pitfalls

- 不要把统计异常直接归因于单一设备。
- 缺少时间窗口或样本量时不要给出高置信度结论。

## Verification

- 输出包含分级、证据、候选原因、升级路径和人工确认项。
