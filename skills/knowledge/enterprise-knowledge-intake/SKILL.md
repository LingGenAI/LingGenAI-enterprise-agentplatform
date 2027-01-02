---
name: enterprise-knowledge-intake
description: "把企业原始资料提炼成可追溯的结构化知识条目。"
version: 0.1.0
author: LingGenAI
license: MIT
platforms: [linux, macos, windows]
metadata:
  hermes:
    tags: [knowledge, wiki, intake, enterprise, graphiti]
    category: knowledge
---

# 企业知识入库

把 PDF、PPTX、DOCX、会议纪要或网页资料提炼为结构化知识条目，便于进入
LLM Wiki 或长期记忆。

## When to Use

- 用户提供原始资料，要求整理成知识库条目或长期记忆时。
- 需要把政策、流程、产品资料沉淀成可检索知识时。

## Procedure

1. 读取原始资料，提取标题、来源、日期、适用范围。
2. 提炼事实、定义、流程步骤、约束条件、责任人和待确认问题。
3. 每条结论标注来源位置与可信度；区分事实、推断、待确认。
4. 生成适合 LLM Wiki 的 Markdown 条目，或 Graphiti 的实体/关系记录。
5. 写入前请用户确认数据边界与是否允许长期记忆。

## Pitfalls

- 不要把推测写成事实。
- 不要遗漏来源和日期。
- 不要在未确认时写入长期记忆。

## Verification

- 每个知识条目都有来源、日期、适用范围。
- 事实/推断/待确认分类清晰。
