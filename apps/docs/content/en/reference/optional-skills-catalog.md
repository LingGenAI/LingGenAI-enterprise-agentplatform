---
sidebar_position: 9
title: "Optional Skills Catalog"
description: "Official optional skills shipped with hermes-agent — install via hermes skills install official/<category>/<skill>"
---

# Optional Skills Catalog

Optional skills ship with hermes-agent under `optional-skills/` but are **not active by default**. Install them explicitly:

```bash
hermes skills install official/<category>/<skill>
```

For example:

```bash
hermes skills install official/blockchain/solana
hermes skills install official/mlops/flash-attention
```

Each skill below links to a dedicated page with its full definition, setup, and usage.

To uninstall:

```bash
hermes skills uninstall <skill-name>
```

## china-office

| Skill | Description |
|-------|-------------|
| [**dingtalk**](../user-guide/skills/optional/china-office/china-office-dingtalk.md) | 钉钉：工作通知、群机器人与新版开放接口接入。 |
| [**feishu**](../user-guide/skills/optional/china-office/china-office-feishu.md) | 飞书开放平台：发消息、读云文档、查多维表格记录。 |
| [**tencent-docs**](../user-guide/skills/optional/china-office/china-office-tencent-docs.md) | 腾讯文档：链接识别、开放平台 OAuth 接入与导出处理。 |
| [**wecom**](../user-guide/skills/optional/china-office/china-office-wecom.md) | 企业微信：应用消息、通讯录查询与群机器人通知。 |
| [**wps-docs**](../user-guide/skills/optional/china-office/china-office-wps-docs.md) | WPS / 金山文档：格式兼容处理与云文档接入要点。 |

## china-services

| Skill | Description |
|-------|-------------|
| [**amap-maps**](../user-guide/skills/optional/china-services/china-services-amap-maps.md) | 高德地图 Web 服务：地理编码、POI 搜索、路径规划、天气。 |

## creative

| Skill | Description |
|-------|-------------|
| [**baoyu-article-illustrator**](../user-guide/skills/optional/creative/creative-baoyu-article-illustrator.md) | Article illustrations: type × style × palette consistency. |
| [**baoyu-comic**](../user-guide/skills/optional/creative/creative-baoyu-comic.md) | Knowledge comics (知识漫画): educational, biography, tutorial. |
| [**concept-diagrams**](../user-guide/skills/optional/creative/creative-concept-diagrams.md) | Generate flat, minimal educational SVG visuals as HTML. |
| [**excalidraw**](../user-guide/skills/optional/creative/creative-excalidraw.md) | Hand-drawn Excalidraw JSON diagrams (arch, flow, seq). |
| [**meme-generation**](../user-guide/skills/optional/creative/creative-meme-generation.md) | Create meme PNGs from templates with Pillow text overlay. |
| [**sketch**](../user-guide/skills/optional/creative/creative-sketch.md) | Throwaway HTML mockups: 2-3 design variants to compare. |

## data-science

| Skill | Description |
|-------|-------------|
| [**jupyter-notebook**](../user-guide/skills/optional/data-science/data-science-jupyter-notebook.md) | Iterative Python via live Jupyter kernel (hamelnb). |

## devops

| Skill | Description |
|-------|-------------|
| [**docker-management**](../user-guide/skills/optional/devops/devops-docker-management.md) | Manage Docker containers, images, volumes, and Compose. |
| [**watchers**](../user-guide/skills/optional/devops/devops-watchers.md) | Poll RSS, JSON APIs, and GitHub with watermark dedup. |

## finance

| Skill | Description |
|-------|-------------|
| [**e-invoice-triage**](../user-guide/skills/optional/finance/finance-e-invoice-triage.md) | 电子发票整理：字段提取、查重台账与报销清单汇总。 |
| [**excel-author**](../user-guide/skills/optional/finance/finance-excel-author.md) | Build auditable financial workbooks headless via openpyxl. |
| [**pptx-author**](../user-guide/skills/optional/finance/finance-pptx-author.md) | Build PowerPoint decks headless with python-pptx. |

## mcp

| Skill | Description |
|-------|-------------|
| [**fastmcp**](../user-guide/skills/optional/mcp/mcp-fastmcp.md) | Build, test, and deploy Python MCP servers. |
| [**mcporter**](../user-guide/skills/optional/mcp/mcp-mcporter.md) | List, auth, and call MCP servers/tools from the terminal. |

## note-taking

| Skill | Description |
|-------|-------------|
| [**obsidian**](../user-guide/skills/optional/note-taking/note-taking-obsidian.md) | Read, search, create, and edit notes in the Obsidian vault. |

## productivity

| Skill | Description |
|-------|-------------|
| [**decision-questionnaire**](../user-guide/skills/optional/productivity/productivity-decision-questionnaire.md) | Turn an unanswerable decision into a questionnaire doc. |
| [**live-dashboard**](../user-guide/skills/optional/productivity/productivity-live-dashboard.md) | Build self-updating dashboards from live sources. |
| [**memento-flashcards**](../user-guide/skills/optional/productivity/productivity-memento-flashcards.md) | Spaced-repetition flashcards: create, review, quiz, export. |
| [**siyuan**](../user-guide/skills/optional/productivity/productivity-siyuan.md) | Query and edit a SiYuan knowledge base via its API. |

## quality

| Skill | Description |
|-------|-------------|
| [**spc-anomaly-triage**](../user-guide/skills/optional/quality/quality-spc-anomaly-triage.md) | 对 SPC 异常做初筛、候选原因排序和升级建议。 |

## research

| Skill | Description |
|-------|-------------|
| [**blogwatcher**](../user-guide/skills/optional/research/research-blogwatcher.md) | Monitor blogs and RSS/Atom feeds via blogwatcher-cli tool. |
| [**qichacha-company-check**](../user-guide/skills/optional/research/research-qichacha-company-check.md) | 企查查开放平台：企业工商信息查询与背调整理。 |
| [**rss-feeds**](../user-guide/skills/optional/research/research-rss-feeds.md) | Read RSS, Atom, JSON feeds; discover feeds behind a page. |

## semiconductor

| Skill | Description |
|-------|-------------|
| [**eap-mqw-analysis**](../user-guide/skills/optional/semiconductor/semiconductor-eap-mqw-analysis.md) | 分析 MQW 外延工艺参数与波长/良率波动的关联。 |

## software-development

| Skill | Description |
|-------|-------------|
| [**ast-grep**](../user-guide/skills/optional/software-development/software-development-ast-grep.md) | AST-aware structural code search and rewrite via ast-grep. |
| [**code-wiki**](../user-guide/skills/optional/software-development/software-development-code-wiki.md) | Generate wiki docs + Mermaid diagrams for any codebase. |
| [**codebase-inspection**](../user-guide/skills/optional/software-development/software-development-codebase-inspection.md) | Inspect codebases w/ pygount: LOC, languages, ratios. |
| [**python-debugpy**](../user-guide/skills/optional/software-development/software-development-python-debugpy.md) | Debug Python: pdb REPL + debugpy remote (DAP). |
| [**requesting-code-review**](../user-guide/skills/optional/software-development/software-development-requesting-code-review.md) | Pre-commit review: security scan, quality gates, auto-fix. |
| [**subagent-driven-development**](../user-guide/skills/optional/software-development/software-development-subagent-driven-development.md) | Execute plans via delegate_task subagents (2-stage review). |
| [**systematic-debugging**](../user-guide/skills/optional/software-development/software-development-systematic-debugging.md) | 4-phase root cause debugging: understand bugs before fixing. |
| [**test-driven-development**](../user-guide/skills/optional/software-development/software-development-test-driven-development.md) | TDD: enforce RED-GREEN-REFACTOR, tests before code. |

## web-development

| Skill | Description |
|-------|-------------|
| [**publish-site**](../user-guide/skills/optional/web-development/web-development-publish-site.md) | Versioned site deploys to GitHub/Cloudflare/Netlify Pages. |

---

## Contributing Optional Skills

To add a new optional skill to the repository:

1. Create a directory under `optional-skills/<category>/<skill-name>/`
2. Add a `SKILL.md` with standard frontmatter (name, description, version, author)
3. Include any supporting files in `references/`, `templates/`, or `scripts/` subdirectories
4. Submit a pull request — the skill will appear in this catalog and get its own docs page once merged
