# LingGen Market scenario packs

A scenario pack is a curated, installable bundle of skills, market dependencies,
plugins, connectors, prompts and evaluation cases for one industry workflow.

Directory layout:

```text
market/scenarios/<id>/
  scenario.yaml
  README.md
  prompt.md
  skills/<skill-name>/SKILL.md
  evals/golden-cases.jsonl
```

Installing a pack copies its bundled skills (and locally available `market_skills`)
into the active profile's `skills/` tree and records provenance in
`$HERMES_HOME/scenarios.json`. Market plugins/connectors listed in the manifest are
shown as linked dependencies and can be installed from LingGen Market / Connections.
