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

- Product name: `LingGenAI-enterprise-agent-platform`
- GitHub repository: `zhou-enterprise-agent` (full upstream history).
- Gitee repository: `LingGenAI-EAP` (slim product snapshot history).

- GitHub: `https://github.com/zhoujiarong139/zhou-enterprise-agent.git`
- Gitee: `https://gitee.com/zhoujiarongs/LingGenAI-EAP.git`

## Modification Layers

1. `.kiro/specs/linggenai-enterprise-agent-platform/`: approved product specifications.
2. `branding/`: source assets, brand configuration, replacement rules, and
   generated-brand asset inputs.
3. `control_plane/`: enterprise control plane (planned).
4. `apps/console/`: administration frontend (planned).
5. `tools/license_issuer/`: vendor-side license issuer and ledger (planned).
6. Upstream files: keep changes minimal; record every compatibility patch here.

## Tracked Upstream Patches

- `scripts/bundles/desktop.py`: after upstream icon generation, runs
  `branding/build_assets.py` to overlay product icons before electron-builder
  packages the desktop app.

The patch above is the only upstream source change introduced by the brand layer.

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
