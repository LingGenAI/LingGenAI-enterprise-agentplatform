// The desktop product identity — THE single source for every name-shaped
// value a variant owns. HERMES_DESKTOP_VARIANT=light builds "Hermes
// Light", the remote-only client; everything else is full "Hermes".
//
// Consumed at build time by electron-builder.config.cjs (packaging
// identity). electron/product-identity.ts is the typed runtime accessor.
// @ts-check
/// <reference types="node" />
'use strict'

const variants = {
  '': { display: 'Hermes', kebab: 'hermes', pascal: 'Hermes' },
  light: {
    display: 'Hermes Light',
    kebab: 'hermes-light',
    pascal: 'HermesLight'
  },
  bundled: {
    display: 'LingGenAI-enterprise-agent-platform',
    kebab: 'hermes-bundled',
    pascal: 'LingGenBundled',
    // 企业版独立 Hermes 数据目录后缀：不共享用户本机的 ~/.hermes（本机 Hermes CLI
    // 的 profile/凭据），实际目录为 ~/.hermes-linggenai-eap（Windows 为 %LOCALAPPDATA%\\hermes-linggenai-eap）。
    hermesHomeSuffix: '-linggenai-eap',
    // 面向客户的下载文件名前缀（LingGenAI-EAP-Bundled-x.y.z-…）独立于内部
    // 兼容标识：appNamePascal/artifactNamePascal 驱动 appId、userData 与 MSIX
    // 身份，改动会破坏既有安装的隔离，故只换发布产物名（白标原则）。
    releaseArtifactPascal: 'LingGenAI-EAP-Bundled'
  }
}

const variant = process.env.HERMES_DESKTOP_VARIANT || ''
if (!['', 'light', 'bundled', 'store'].includes(variant)) {
  throw new Error(`Unknown HERMES_DESKTOP_VARIANT ${variant}. expected one of (empty), light, bundled, store`)
}

// 'store' is a Store-submission packaging identity layered on the bundled
// variant: same Electron app (displayName/appId/appNamePascal -> shared
// userData + single-instance lock with the out-of-store install), different
// MSIX package identity. The Store re-signs on submission.
const store = variant === 'store'
const light = variant === 'light'
const name = variants[store ? 'bundled' : (variant || '')]

// The electron-updater feed channel this build PUBLISHES to. A canary
// tag (canary.YYYYMMDDTHHMMSSZ-vX.Y.Z) writes canary.yml / light-canary.yml;
// stable tags write latest.yml / light.yml. Keyed on the payload tag so
// the one release workflow serves both channels — a canary build can
// never overwrite the stable feed file, and vice versa.
const canary = /^canary\.20\d{6}T\d{6}Z-v\d+\.\d+\.\d+$/.test(process.env.HERMES_PAYLOAD_TAG || '')

// Nonstable installs own their package family and local desktop state. The
// seven-character commit suffix also names the CLI and fits MSIX's name cap.
const buildCommitEnv = process.env.HERMES_BUILD_COMMIT || ''
const buildCommit = /^[a-f0-9]{40}$/.test(buildCommitEnv) ? buildCommitEnv.slice(0, 7) : null
// A commit build's claim tag (commit.YYYYMMDDTHHMMSSZ-vX.Y.Z) names a commit build: it must carry the
// commit identity, never fall through to the stable identity and its `latest` feed.
if (/^commit\./.test(process.env.HERMES_PAYLOAD_TAG || '') && !buildCommit) {
  throw new Error('A commit build tag requires HERMES_BUILD_COMMIT (the commit identity)')
}
const displayName = buildCommit
  ? `${name.display} ${buildCommit}`
  : canary
    ? `${name.display} Canary`
    : name.display

const kebabSuffix = buildCommit ? `-${buildCommit}` : canary ? '-canary' : ''
const pascalSuffix = buildCommit ? `Commit${buildCommit}` : canary ? 'Canary' : ''
const cliName = `${light ? 'hermes-light' : 'hermes'}${kebabSuffix}`
// A canary builds the Store package too (the canary runs every stable lane), but only stable
// releases ever submit one: canary publication never reaches the Store job.
if (store && buildCommit) {
  throw new Error('Store packaging is only eligible for release tags')
}

/** @typedef {import("./product-identity.d.cts")} ProductIdentity */

/** @type {ProductIdentity} */
const identity = {
  store,
  light,
  displayName,
  // 产品发布变体使用独立安装标识，避免与上游 Hermes 共存冲突（任务 7 决策）；
  // kebab/pascal/cliName 等内部兼容标识保持上游值（白标原则）。
  appId: name === variants.bundled ? `com.linggenai.eap${kebabSuffix}` : `com.nousresearch.${name.kebab}${kebabSuffix}`,
  // Store and commit builds do not publish a release feed.
  channel: store || buildCommit ? null : light ? (canary ? 'light-canary' : 'light') : (canary ? 'canary' : 'latest'),
  appNamePascal: `${name.pascal}${pascalSuffix}`,
  artifactNamePascal: name.pascal,
  // Release download filenames only; internal identity fields stay upstream-compatible.
  releaseArtifactPascal: name.releaseArtifactPascal || name.pascal,
  windowsExecutableName: kebabSuffix ? cliName : displayName,
  cliName,
  hermesHomeSuffix: name.hermesHomeSuffix,
  msixAppIdWithOrg: `NousResearch.${name.pascal}${pascalSuffix}`,
  ...(store
    ? {
        storeMsix: {
          // Partner Center publisher identity (the account's publisher ID) —
          // validated + re-signed by the Store on submission. Canary builds use
          // a distinct non-production identity name so a staged canary bundle
          // can never pass for a stable Partner Center submission.
          identityName: canary ? 'NousResearchInc.HermesAgentCanary' : 'NousResearchInc.HermesAgent',
          publisher: 'CN=EE6D86E4-606F-4E38-B940-AD7248C9D519',
          publisherDisplayName: 'Nous Research Inc.'
        }
      }
    : {})
}

const { channelBuildRequest } = require('../../scripts/msix-shared.mjs')
const request = channelBuildRequest()

// A channel created with --branding stable copies stable's identity, so it IS
// the regular app. It must also run like one: a token would make the runtime
// pin a userData dir and single-instance lock that installed stable doesn't use.
// The updater reads the token from the stamped request, not from this export.
const officialChannel =
  request !== null &&
  ['appId', 'displayName', 'appNamePascal', 'artifactNamePascal', 'windowsExecutableName', 'cliName', 'msixAppIdWithOrg'].every(
    key => request.identity[key] === identity[key]
  )

module.exports = !request
  ? identity
  : Object.freeze(
      officialChannel
        ? { ...identity, channel: request.channel }
        : { ...request.identity, store: false, light: false, channel: request.channel }
    )
