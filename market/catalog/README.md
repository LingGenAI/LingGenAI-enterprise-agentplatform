# LingGen Market catalog

The bundled catalog the LingGen Agent desktop app ships with its Market page
(`apps/desktop/src/app/capabilities/catalog/catalog-data.ts` imports these files
through Vite). It replaces the upstream public feed, so the Market lists a small
curated set and works on an intranet with no internet access.

```text
market/catalog/
  plugins.json         ← generated: what the desktop reads
  skills.json          ← generated: what the desktop reads
  curated/plugins.json ← LingGen-curated plugin rows (hand-written)
  curated/skills.json  ← LingGen-curated skill rows (hand-written)
  build_catalog.py     ← regenerates the two generated files
market/plugins/        ← the five ported WorkBuddy-alike plugin packages (Agent Plugins v1:
                         plugin.json + skills/<name>/SKILL.md)
```

## What gets listed

| Kind | Source | Rule |
| --- | --- | --- |
| Plugins | `plugin-catalog/*.yaml` | `tier` is `official` or `verified` (the reviewed tiers); the upstream `community` long tail is left out |
| Plugins | `curated/plugins.json` | LingGen-curated rows, listed first (they lead the default order) |
| Skills | `curated/skills.json` | LingGen-curated rows; official optional skills come from the desktop's local `optional-skills/` scan |

Curated rows win over an upstream row with the same `name` (the upstream row is
dropped, the curated row takes its slot).

## Regenerate

Run from the repo root after editing a curated row or an upstream plugin entry:

```bash
python3 market/catalog/build_catalog.py
```

Requires `ruamel.yaml` (the docs extractor's dependency, `hermes_yaml`).

## WorkBuddy-alike plugin packages (`market/plugins/`)

The five `workbuddy-*` rows in `curated/plugins.json` point at `market/plugins/<name>/`
in this repository. Each package is an Agent Plugins v1 (portable) plugin: `plugin.json`
plus `skills/<name>/SKILL.md`, no Python. The catalog row's `sha` is a 40-hex commit pin
to the commit that adds the package directory; it is pinned together with a matching
`plugin-catalog/<name>.yaml` entry (the installer resolves a Market row's `catalog_name`
against `plugin-catalog/`). Bumping a package means re-pinning both the yaml and the
curated row's `sha` to the new commit, then re-running the build.
