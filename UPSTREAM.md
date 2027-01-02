# Upstream Tracking

## Baseline

- Upstream: `https://github.com/NousResearch/hermes-agent.git`
- Tag: `v1.0.2`
- Commit: `750c82d8c6ea29fe0d431cd71d4baef86692eb64`
- Local development branch: `main`
- Upstream remote name: `upstream`

The upstream repository is tracked for maintenance only. Product commits must
not be pushed to NousResearch/hermes-agent.

## Product Remotes

- Product name: `LingGen Agent`
- GitHub repository: `zhou-enterprise-agent` (full upstream history).
- Gitee repository: `LingGenAI-EAP` (slim product snapshot history).

- GitHub: `https://github.com/LingGenAI/LingGenAI-enterprise-agentplatform.git`
- Gitee: `https://gitee.com/zhoujiarongs/LingGenAI-EAP.git`

## Modification Layers

1. `.kiro/specs/linggenai-enterprise-agent-platform/`: approved product specifications.
2. `branding/`: source assets, brand configuration, replacement rules, and
   generated-brand asset inputs.
3. `control_plane/`: enterprise control plane.
4. `apps/console/`: standalone administration frontend.
   `apps/desktop/scripts/before-pack.mjs` checks macOS LingGen identity, launcher, build receipt and version before replacing output.
5. `tools/license_issuer/`: vendor-side license issuer and ledger (planned).
6. Upstream files: keep changes minimal; record every compatibility patch here.

## Tracked Upstream Patches

- `scripts/bundles/desktop.py`: verifies that committed brand text replacements
  are replayed, then runs `branding/build_assets.py` after upstream icon
  generation to overlay product icons before electron-builder packages the app.
- Product-visible desktop/web sources and their assertions: declarative
  `branding/replacements.json` substitutions for the approved product name and
  release repository. Internal compatibility identifiers and attribution remain.
- Nous commercial surfaces are gated off, not deleted: `apps/desktop/src/brand/
  product-features.ts` and `web/src/lib/product-features.ts` export the switches,
  and the Settings (Billing, Providers), gateway cloud-machine panel, onboarding
  and web System/Auth surfaces branch on them. Upstream code stays intact so an
  upgrade only re-applies the switch file; `?tab=billing` deep links redirect.
- `apps/desktop/product-identity.cjs`: the bundled variant display name is
  `LingGen Agent` (drives `productName`/executable/bundle display names), with
  `appId` `com.linggenai.agent`, internal `pascal` identity `LingGenAgent`,
  release filename prefix `LingGen-Agent`, and CLI alias `linggen`
  (`linggen-acp`, `linggen-agent`) so it never overwrites a host
  `~/.local/bin/hermes` link.
  Upstream variants (default/light/store layer) keep their upstream identifiers.
  The upstream release tooling under `scripts/releases/`, `scripts/bundles/release_artifacts.py`,
  `scripts/render-builds-table.py` and the upstream smoke workflow still reference
  `HermesBundled`; the enterprise release path does not use them (exempt by design).
  The bundled variant also sets `hermesHomeDir: '.linggen-agent'`; `apps/desktop/electron/
  product-identity.ts::applyProductHermesHomeIsolation` (called from `electron/entry.ts`
  before any home resolution) pins `HERMES_HOME` to `~/.linggen-agent` (Windows:
  `%LOCALAPPDATA%\\LingGenAgent`) so the enterprise app never reads a local Hermes
  Agent install's profiles, config or credentials. Upstream variants keep the default home.
  `electron-builder.config.cjs` also pins `package.json` `productName` to the display name for
  the bundled variant, keeping Electron's pre-main userData
  (`~/Library/Application Support/LingGen Agent`) and single-instance lock separate
  from an installed Hermes Desktop (which uses productName `Hermes`).
  The same isolation also scrubs environment variables inherited from a host Hermes session
  (`HERMES_*` except desktop launch knobs, `TERMINAL_*`/`AUXILIARY_*`, and keys declared in
  `~/.hermes/.env`). The v2 brand reset selectively removes host Bot metadata, agent sections,
  Profile/model preferences and queued outbox replays before the renderer loads, while preserving
  unrelated Chromium storage and product preferences; it runs once per white-label userData. The
  product display name is exposed to the renderer, with a separate Python bytecode cache
  (`~/.cache/linggen-agent-pycache`) and keychain service (`LingGen Agent vault key`).
  Brand text replacements also rebrand the default agent identity prompt (`You are
  LingGen Agent, developed by LingGenAI.`) and desktop platform hint.
- `apps/desktop/electron-builder.config.cjs`: the Windows target list gains
  `nsis` plus an `nsis` block (per-user, optional install directory) so the
  enterprise channel ships an NSIS installer without a code-signing cert;
  upstream MSIX/Store packaging is untouched. The DMG `contents[0]` now carries
  an explicit `.app` path.
- `apps/desktop/scripts/run-electron-builder.mjs` and
  `apps/desktop/scripts/prepare-packaging-tools.mjs`: `nsis` added to the
  admitted/supported format lists.
- `scripts/bundles/desktop.py`: the win32 target currently ships `zip` instead
  of `msix` while the NSIS makensis `unterminated string` failure is being
  root-caused (unsigned MSIX is not installable anyway).
- `.github/workflows/enterprise-release.yml`: product-owned release pipeline
  (manual dispatch only) — macOS DMG/zip, Windows x64 NSIS, Web Docker image to
  GHCR, SHA256SUMS and a GitHub Release via `gh`. Reuses
  `scripts/bundles/desktop.py` and `.github/actions/setup-pm`; none of the
  upstream R2/Azure/multi-channel infrastructure is used.
- `hermes_cli/plugins_cmd_install.py::cmd_install`: before any source resolution
  or network access, calls `control_plane.enterprise_gates.gate_plugin_install`.
  When `enterprise.control_plane` (url/token) is configured, plugin installs
  require an approved `plugin.install` control-plane request and refuse
  fail-closed otherwise; unconfigured homes keep stock upstream behaviour.
- Enterprise Hermes approval uses the stock plugin transport seam (no core
  change): `plugins/enterprise-approval/` registers the
  `enterprise-control-plane` transport through `ctx.register_approval_transport`,
  selected by `security.approval.transport`. It submits `tool.high_risk`
  approvals to the control plane and fails closed on error/timeout.
- Desktop enterprise login entry:
  `apps/desktop/electron/enterprise-auth.ts` (main-process `EnterpriseAuthService`,
  IPC `hermes:enterprise-auth:{status,login,logout}`, session file
  `<HERMES_HOME>/enterprise-auth.json` mode 0600, 1h-before-expiry refresh),
  `apps/desktop/electron/preload.ts` bridge, and
  `apps/desktop/src/components/enterprise-auth/*` + `apps/desktop/src/store/enterprise-auth.ts`.
  `apps/desktop/src/app/redesign/portal-enterprise-auth.tsx` replaces the
  free-tier sign-in row in the redesigned rail's foot (wired in
  `apps/desktop/src/app/contrib/wiring.tsx`), mirroring Nous Hermes' login
  entry: signed out it reads "登录" and opens `EnterpriseAuthDialog`; signed in
  it shows the username and opens the account/logout dialog.
  `MainWindowOverlays` mounts `EnterpriseAuthRuntime` (status polling and
  expiry reopening) and `EnterpriseAuthDialog`; `ContribController` no longer
  wraps the workspace in a login gate. "Settings → About → Enterprise account"
  also offers sign-in and sign-out. The default control-plane URL is
  `http://127.0.0.1:18080/api` or `LINGGEN_CONTROL_PLANE_URL`;
  auxiliary/browser windows and hosts without the preload bridge keep their
  existing behaviour.

- Bundled skill library trimmed for Chinese SMEs: `skills/` keeps the 10 preset skills
  (microsoft-office, pdf, document-to-action-items, meeting-action-items,
  weekly-review-planning, email-inbox-triage, grounded-citations, competitor-news-monitor,
  llm-wiki, enterprise-knowledge-intake) and `optional-skills/` the 31-skill curated set;
  the rest of the upstream library was removed. `tools/skills_sync.py` gains
  `RETIRED_BUNDLED_SKILLS` and `_retire_dropped_bundled_skills()` so an existing profile
  drops pristine copies of the trimmed bundled skills on its next sync (an edited copy is
  kept and reported). `apps/shared/src/catalog-curation.json` (`featured.skills`,
  `artwork.skills`) and `market/catalog/curated/skills.json` (+ generated
  `market/catalog/skills.json`) carry the LingGen Chinese copy for the 41 skills; the
  featured rotation is llm-wiki → enterprise-knowledge-intake → eap-mqw-analysis →
  spc-anomaly-triage.
- China-ecosystem skills gap filled: 8 optional skills added (`china-office/feishu`,
  `china-office/wecom`, `china-office/dingtalk`, `china-office/tencent-docs`,
  `china-office/wps-docs`, `china-services/amap-maps`,
  `research/qichacha-company-check`, `finance/e-invoice-triage`) with stdlib helper
  scripts for Feishu/WeCom/DingTalk/AMap/QCC and a Decimal invoice ledger; catalogue
  rows added to `market/catalog/curated/skills.json` (49 skills total) and the Market
  category labels `国产办公协同` / `国内服务 / 数据`.
- `apps/desktop/src/app/capabilities/catalog/catalog-discovery.css`: the developer panel
  artwork (`.catalog-developer-art`) is scaled to fit inside the card (26% width,
  aspect-ratio 1, centred right) instead of the upstream 42%×225% rotated bleed that
  clipped the LingGen symbol; narrow-container rule no longer pushes it off-edge.
- Stale upstream test suite cleaned after the skill trim: removed tests that only
  exercised deleted skills, replaced the deleted google-workspace SKILL.md fixture in
  `tests/terminal_backends/test_credential_files.py`, renamed the synthetic
  `google-workspace` fixture in `tests/tools/test_skills_sync.py` (a retired name),
  `tests/skills/test_authoring_standards.py` accepts a Chinese full stop, and
  `tests/fixtures/prompt_surface/` regenerated; `scripts/ci/prompt_surface.py` imports
  hermes_time before faking `sys.platform` so rendering works on macOS.
  `hermes_cli/scenario_packs.py::_find_optional_skill` also searches bundled `skills/`
  (llm-wiki moved there); the price-watch blueprint no longer names the retired
  product-price-monitor skill.
- The trim had also dropped `scripts/`, `references/`, `templates/` and `examples/` from
  13 kept optional skills (memento-flashcards, rss-feeds, excel-author, excalidraw,
  watchers, fastmcp, ast-grep, code-wiki, subagent-driven-development, baoyu-*,
  concept-diagrams, meme-generation); 121 files restored from the pre-trim tree, and
  dangling `related_skills` entries across 18 skills pruned. `apps/docs` skill pages and
  references regenerated against the 49 shipped skills.
- `apps/desktop/src/app/capabilities/index.tsx`: the Market page drops the Scenarios tab
  (`scenarios-tab.tsx`/`.css` and the client scenario API removed); Plugins · Skills only.

The patches above are the only upstream source changes introduced by the brand layer.

## Removed Upstream Automation

- `.github/workflows/`: the upstream CI matrix (56 workflows — CI, CodeQL, Nix,
  Docker publish, stable/canary releases, desktop release bundles, install-E2E,
  plugin catalog, PM bundle, lint autofix, etc.) has been removed. Those
  workflows depend on Nous R2/Azure/private-runner infrastructure and repo
  secrets the product does not have, so they failed on every push and notified
  the owner. Only `enterprise-release.yml` (manual dispatch, product-owned
  channels) remains. Re-adding any of them requires an explicit decision and the
  matching infrastructure.

## Upgrade Procedure

1. Fetch upstream tags and inspect the release notes and diff.
2. Create an upgrade branch from the product main branch.
3. Merge or rebase onto the selected upstream tag without discarding product
   commits.
4. Resolve compatibility adapters first, then replay branding generation.
5. Run upstream checks, enterprise tests, brand scans, and package smoke tests.
6. Update this file with the new tag, commit, and all changed upstream files.
7. Publish the same reviewed commit and tag to both product remotes.

## Remote Synchronization

Product remotes must be synchronized from the same local reviewed commit or by
a CI mirror job. Never force-push over commits that exist on only one product
remote. Before releasing, verify that both remotes expose identical commit and
tag object IDs.

- `branding/assets/svg/`, `branding/assets.py`, `branding/build_assets.py`: the approved
  LingGenAI app icon / symbol / wordmark SVGs replace the upstream Hermes artwork; the asset
  renderer emits the icon set, BrandMark uses the symbol, and the packaging overlay deletes
  upstream `hermes.png`, `hermes-sprite.png`, `hermes-frames/` and `nous-girl*.png` outputs.
- `apps/desktop/src/components/chat/wing.tsx`, `lib/boot-failure.ts`,
  `app/redesign/portal-shell.css`, `app/capabilities/catalog/catalog-discovery.css`: the
  upstream wing drawing (catalog-wing-retro.svg / wing-engraved.png) is replaced with the
  LingGenAI symbol, including the connecting overlay and boot-failure mark.
- User-visible Hermes / hermes copy across `apps/desktop/src`, `apps/desktop/electron`,
  `web/src` and `apps/bootstrap-installer/src` is renamed to LingGen (internal identifiers,
  IPC channels, protocols and upstream attribution stay intact). The default agent identity
  also states the LingGenAI company philosophy: 灵根 AI，让智能有根、提供持续生长的智慧。
