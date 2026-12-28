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
