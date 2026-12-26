// product-identity.cjs is the single derivation of the desktop product
// identity; electron/product-identity.ts re-exports it. These tests hold
// the identity contract: the TS accessor resolves to the .cjs object, and
// the two variants disagree on every OS-visible marker (side-by-side
// installs must not collide).
import assert from 'node:assert/strict'
import { execFileSync } from 'node:child_process'
import fs from 'node:fs'
import { createRequire } from 'node:module'
import os from 'node:os'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

import type { AppInfo as BuilderAppInfo, Configuration, Metadata, Packager, Protocol } from 'app-builder-lib'
import { build, type BuildResult } from 'esbuild'
import { afterEach, beforeEach, test, vi } from 'vitest'

import type { applyDesktopIdentity, ProductIdentity } from './product-identity'

type PackagingConfiguration = Omit<Configuration, 'extraMetadata' | 'mac' | 'msix' | 'protocols' | 'win'> & {
  extraMetadata: Metadata
  mac: Omit<NonNullable<Configuration['mac']>, 'extendInfo'> & { extendInfo: { CFBundleExecutable: string } }
  msix: NonNullable<Configuration['msix']>
  protocols: Protocol[]
  win: NonNullable<Configuration['win']>
}

const require: NodeJS.Require = createRequire(import.meta.url)

beforeEach((): void => {
  vi.resetModules()
})

afterEach((): void => {
  delete process.env.HERMES_DESKTOP_VARIANT
  delete process.env.HERMES_PAYLOAD_TAG
  delete process.env.HERMES_BUILD_COMMIT
  delete process.env.HERMES_PAYLOAD_VERSION
  vi.resetModules()
})

async function identityForVariant(variant: string | undefined): Promise<ProductIdentity> {
  if (variant === undefined) {
    delete process.env.HERMES_DESKTOP_VARIANT
  } else {
    process.env.HERMES_DESKTOP_VARIANT = variant
  }

  delete require.cache[require.resolve('../product-identity.cjs')]
  vi.resetModules()

  return (await import('./product-identity')).PRODUCT_IDENTITY
}

test('baked runtime identity never evaluates ambient build selectors', async (): Promise<void> => {
  const dir: string = fs.mkdtempSync(path.join(os.tmpdir(), 'baked-identity-'))

  try {
    const identity: ProductIdentity = await identityForVariant('bundled')

    const result: BuildResult<{ write: false }> = await build({
      stdin: {
        contents: "import {PRODUCT_IDENTITY} from './product-identity'; console.log(JSON.stringify(PRODUCT_IDENTITY))",
        resolveDir: import.meta.dirname
      },
      bundle: true,
      platform: 'node',
      format: 'esm',
      write: false,
      define: { __HERMES_PRODUCT_IDENTITY__: JSON.stringify(identity) }
    })

    const file: string = path.join(dir, 'identity.mjs')
    fs.writeFileSync(file, result.outputFiles[0].text)

    const actual: unknown = JSON.parse(
      execFileSync(process.execPath, [file], {
        encoding: 'utf8',
        env: { ...process.env, HERMES_DESKTOP_VARIANT: 'store', HERMES_BUILD_COMMIT: 'a'.repeat(40) }
      })
    )

    assert.deepEqual(actual, identity)
  } finally {
    fs.rmSync(dir, { recursive: true, force: true })
  }
})

test('nonstable runtime pins userData before the app name can change', async (): Promise<void> => {
  const stable: ProductIdentity = await identityForVariant('bundled')
  process.env.HERMES_PAYLOAD_TAG = 'canary.20260818T000000Z-v0.28.0'
  const canary: ProductIdentity = await identityForVariant('bundled')
  const runtime: { applyDesktopIdentity: typeof applyDesktopIdentity } = await import('./product-identity')
  const root: string = fs.mkdtempSync(path.join(os.tmpdir(), 'identity-userdata-'))
  const paths: Record<string, string> = { appData: root, userData: path.join(root, 'Hermes') }
  let name: string = 'Hermes'

  const app: Parameters<typeof applyDesktopIdentity>[0] = {
    getPath: (key: string): string => paths[key],
    setPath: (key: string, value: string): void => {
      assert.ok(fs.statSync(value).isDirectory())
      paths[key] = value
    },
    setName: (value: string): void => {
      name = value
    }
  }

  try {
    assert.equal(runtime.applyDesktopIdentity(app, stable), null)
    assert.equal(paths.userData, path.join(root, 'Hermes'))
    assert.equal(runtime.applyDesktopIdentity(app, canary), canary.displayName)
    assert.equal(paths.userData, path.join(paths.appData, canary.appNamePascal))
    assert.equal(name, canary.displayName)
  } finally {
    fs.rmSync(root, { recursive: true, force: true })
  }
})

test.each([
  [undefined, 'Hermes', 'hermes', 'latest', 'canary'],
  ['bundled', 'LingGen Agent', 'linggen', 'latest', 'canary'],
  ['light', 'Hermes Light', 'hermes-light', 'light', 'light-canary']
] as const)(
  '%s separates stable, canary and independent commits',
  async (
    variant: string | undefined,
    display: string,
    cli: string,
    channel: string,
    canaryChannel: string
  ): Promise<void> => {
    const stable: ProductIdentity = await identityForVariant(variant)
    assert.equal(stable.displayName, display)
    assert.equal(stable.channel, channel)
    assert.equal(stable.light, variant === 'light')
    assert.equal(stable.storeMsix, undefined)
    const identities: ProductIdentity[] = [stable]

    for (const [tag, commit, expectedCli, expectedChannel] of [
      ['canary.20260818T000000Z-v1.2.3', '', `${cli}-canary`, canaryChannel],
      ['', 'abcdef1234567890abcdef1234567890abcdef12', `${cli}-abcdef1`, null],
      ['', '1234567890abcdef1234567890abcdef12345678', `${cli}-1234567`, null]
    ] as const) {
      process.env.HERMES_PAYLOAD_TAG = tag
      process.env.HERMES_BUILD_COMMIT = commit
      const current: ProductIdentity = await identityForVariant(variant)
      assert.equal(current.channel, expectedChannel)
      assert.equal(current.cliName, expectedCli)
      assert.equal(current.windowsExecutableName, expectedCli)
      assert.equal(current.artifactNamePascal, stable.artifactNamePascal)
      assert.deepEqual(current, await identityForVariant(variant))

      if (commit) {
        assert.equal(current.displayName, `${display} ${commit.slice(0, 7)}`)
      }

      for (const previous of identities) {
        for (const field of [
          'displayName',
          'appId',
          'appNamePascal',
          'msixAppIdWithOrg',
          'windowsExecutableName',
          'cliName'
        ] as const) {
          assert.notEqual(current[field], previous[field], `${field} must isolate installations`)

          if (commit) {
            assert.ok(current[field].includes(commit.slice(0, 7)))
          }
        }
      }

      identities.push(current)
    }

    process.env.HERMES_BUILD_COMMIT = 'not-a-sha'
    process.env.HERMES_PAYLOAD_TAG = 'v1.2.3'
    assert.deepEqual(await identityForVariant(variant), stable)
  }
)

test('light and bundled retain distinct OS markers from the full client', async (): Promise<void> => {
  const full: ProductIdentity = await identityForVariant(undefined)

  for (const variant of ['bundled', 'light']) {
    const other: ProductIdentity = await identityForVariant(variant)

    for (const field of ['displayName', 'appId', 'appNamePascal'] as const) {
      assert.notEqual(other[field], full[field])
    }

    if (variant === 'light') {
      assert.notEqual(other.msixAppIdWithOrg, full.msixAppIdWithOrg)
      assert.notEqual(other.channel, full.channel)
    }
  }
})

test('packaging isolates boot metadata and executable names without renaming release artifacts', async (): Promise<void> => {
  const pkg: { name: string; productName: string; version: string; description: string } = require('../package.json')

  const load: () => PackagingConfiguration = (): PackagingConfiguration => {
    delete require.cache[require.resolve('../electron-builder.config.cjs')]

    return require('../electron-builder.config.cjs')
  }

  const stableIdentity: ProductIdentity = await identityForVariant('bundled')
  const stable: PackagingConfiguration = load()
  // Release filenames carry the product prefix without touching boot metadata:
  // `artifactNamePascal` still drives appId/userData/MSIX identity.
  assert.equal(stableIdentity.artifactNamePascal, 'LingGenAgent')
  assert.equal(stableIdentity.releaseArtifactPascal, 'LingGen-Agent')
  assert.equal(stable.artifactName?.startsWith('LingGen-Agent-'), true)
  assert.equal(stable.extraMetadata.productName, stableIdentity.displayName)

  process.env.HERMES_PAYLOAD_TAG = 'v0.28.0'
  process.env.HERMES_PAYLOAD_VERSION = '0.28.0+canary.20260818T000000Z'
  process.env.HERMES_BUILD_COMMIT = ''
  const stableTagConfig: PackagingConfiguration = load()
  assert.equal(stableTagConfig.msix.customManifestPath, 'build/msix-manifest.xml')
  assert.equal(stableTagConfig.artifactName, stable.artifactName)
  delete process.env.HERMES_PAYLOAD_VERSION

  for (const build of ['canary', 'abcdef1234567890abcdef1234567890abcdef12']) {
    process.env.HERMES_PAYLOAD_TAG = build === 'canary' ? 'canary.20260818T000000Z-v0.28.0' : ''
    process.env.HERMES_BUILD_COMMIT = build === 'canary' ? '' : build
    const identity: ProductIdentity = await identityForVariant('bundled')
    const config: PackagingConfiguration = load()
    // Electron bootstrap gives productName precedence over name. appId alone
    // changes neither its early userData lookup nor its single-instance lock.
    assert.equal(config.extraMetadata.productName, identity.displayName)
    assert.equal(config.extraMetadata.name, identity.appNamePascal)
    assert.notEqual(config.extraMetadata.name, stableIdentity.appNamePascal)
    assert.equal(config.win.executableName, identity.windowsExecutableName)

    const {
      AppInfo
    }: { AppInfo: typeof BuilderAppInfo } = require('app-builder-lib')

    const appInfo: BuilderAppInfo = new AppInfo(
      { config, metadata: { ...pkg, ...config.extraMetadata } } as Packager,
      null,
      config.win
    )

    // Windows packaging, afterPack, rollback preservation and final signing
    // all consume this resolved name, not the display name.
    assert.equal(appInfo.productFilename, identity.windowsExecutableName)
    assert.equal(config.mac.extendInfo.CFBundleExecutable, config.executableName)
    assert.equal(
      config.artifactName,
      build === 'canary'
        ? 'LingGen-Agent-0.28.0_canary.20260818T000000Z-${os}-${arch}.${ext}'
        : stable.artifactName
    )
    assert.equal(config.msix.customManifestPath, 'build/msix-manifest.xml')

    const {
      appIdentity
    }: {
      appIdentity: (desktopDir: string) => { name: string; identity: ProductIdentity }
    } = require('../../../scripts/msix-shared.mjs')

    process.env.HERMES_PAYLOAD_VERSION = '0.28.0'
    const artifact: ReturnType<typeof appIdentity> = appIdentity(fileURLToPath(new URL('../', import.meta.url)))
    assert.equal(artifact.name, identity.artifactNamePascal)
    assert.equal(artifact.identity.msixAppIdWithOrg, config.msix.identityName)
    assert.deepEqual(config.protocols[0].schemes, ['hermes'])

    if (build !== 'canary') {
      assert.equal(config.publish, null)
      assert.equal(config.mac.publish, null)
    }
  }

  // Claimed commit tags keep the product prefix while replacing `+` with `_` in filenames.
  process.env.HERMES_PAYLOAD_TAG = 'commit.20260818T000000Z-v0.28.0'
  process.env.HERMES_BUILD_COMMIT = 'abcdef1234567890abcdef1234567890abcdef12'
  process.env.HERMES_PAYLOAD_VERSION = '0.28.0+commit.20260818T000000Z'
  assert.equal(load().artifactName, 'LingGen-Agent-0.28.0_commit.20260818T000000Z-${os}-${arch}.${ext}')
})

test('store inherits the bundled app identity (shared userData) but swaps the MSIX packaging identity', async (): Promise<void> => {
  const bundled: ProductIdentity = await identityForVariant('bundled')
  const store: ProductIdentity = await identityForVariant('store')

  // Same Electron app: displayName/appNamePascal (-> shared userData dir),
  // appId, and the out-of-store org-prefixed name are all inherited.
  assert.equal(store.store, true)
  assert.equal(store.light, false)
  assert.equal(store.displayName, bundled.displayName)
  assert.equal(store.appNamePascal, bundled.appNamePascal)
  assert.equal(store.appId, bundled.appId)
  assert.equal(store.msixAppIdWithOrg, bundled.msixAppIdWithOrg)
  // The store build never publishes to a feed.
  assert.equal(store.channel, null)
})

test('commit builds cannot claim the official Store package; a canary builds one it never submits', async (): Promise<void> => {
  process.env.HERMES_PAYLOAD_TAG = 'canary.20260818T000000Z-v0.28.0'
  const canary: ProductIdentity = await identityForVariant('store')
  // The canary runs every stable lane, so it packages the Store bundle too; it keeps its
  // canary app name so the staged package can never pass for a stable one.
  assert.equal(canary.store, true)
  assert.equal(canary.channel, null)
  assert.match(canary.displayName, /Canary$/)
  assert.equal(canary.storeMsix?.identityName, 'NousResearchInc.HermesAgentCanary')
  assert.notEqual(canary.storeMsix?.identityName, 'NousResearchInc.HermesAgent')
  delete process.env.HERMES_PAYLOAD_TAG
  process.env.HERMES_BUILD_COMMIT = 'abcdef1234567890abcdef1234567890abcdef12'
  await assert.rejects(identityForVariant('store'), /Store.*release tags/)
})

test('store carries the Partner Center MSIX identity and no other variant does', async (): Promise<void> => {
  const store: ProductIdentity = await identityForVariant('store')
  assert.deepEqual(store.storeMsix, {
    identityName: 'NousResearchInc.HermesAgent',
    publisher: 'CN=EE6D86E4-606F-4E38-B940-AD7248C9D519',
    publisherDisplayName: 'Nous Research Inc.'
  })

  for (const v of [undefined, 'bundled', 'light'] as const) {
    assert.equal((await identityForVariant(v)).storeMsix, undefined, `variant ${v} must carry no storeMsix`)
  }
})

test('bundled builds pin their own Hermes home away from the shared ~/.hermes', async (): Promise<void> => {
  const full: ProductIdentity = await identityForVariant(undefined)
  assert.equal(full.hermesHomeDir, undefined)
  const bundled: ProductIdentity = await identityForVariant('bundled')
  assert.equal(bundled.hermesHomeDir, '.linggen-agent')
  const runtime = await import('./product-identity')
  const linuxEnv: NodeJS.ProcessEnv = {}
  assert.equal(
    runtime.applyProductHermesHomeIsolation(linuxEnv, '/home/tester', 'linux'),
    '/home/tester/.linggen-agent'
  )
  assert.equal(linuxEnv.HERMES_HOME, '/home/tester/.linggen-agent')
  const windowsEnv: NodeJS.ProcessEnv = { LOCALAPPDATA: 'C:\\Users\\tester\\AppData\\Local' }
  assert.equal(
    runtime.applyProductHermesHomeIsolation(windowsEnv, 'C:\\Users\\tester', 'win32'),
    'C:\\Users\\tester\\AppData\\Local\\LingGenAgent'
  )
  assert.equal(windowsEnv.HERMES_HOME, 'C:\\Users\\tester\\AppData\\Local\\LingGenAgent')
})

test('bundled builds drop environment state inherited from a host Hermes session', async (): Promise<void> => {
  await identityForVariant('bundled')
  const runtime = await import('./product-identity')
  const home: string = fs.mkdtempSync(path.join(os.tmpdir(), 'hermes-host-env-'))
  try {
    fs.mkdirSync(path.join(home, '.hermes'), { recursive: true })
    fs.writeFileSync(
      path.join(home, '.hermes', '.env'),
      'WIKI_PATH=/host/wiki\nYUNWU_API_KEY=secret\n',
      'utf8'
    )
    const env: NodeJS.ProcessEnv = {
      HERMES_HOME: path.join(home, '.hermes', 'profiles', 'zhanlu'),
      HERMES_GATEWAY_PROFILE_PIN: '1',
      HERMES_CODEX_TTFB_TIMEOUT_SECONDS: '180',
      PYTHONPYCACHEPREFIX: '/host/.cache/hermes-pycache',
      PYTHONPATH: '/host/hermes-agent',
      PYTHONHOME: '/host/python',
      VIRTUAL_ENV: '/host/venv',
      HERMES_DESKTOP_VARIANT: 'bundled',
      HERMES_DESKTOP_IS_PACKAGED: '1',
      TERMINAL_TIMEOUT: '180',
      AUXILIARY_VISION_PROVIDER: 'custom',
      paste_collapse_char_threshold: '2000',
      WIKI_PATH: '/host/wiki',
      YUNWU_API_KEY: 'secret',
      PATH: '/usr/bin'
    }
    runtime.applyProductHermesHomeIsolation(env, home, 'linux')
    assert.equal(env.HERMES_HOME, path.join(home, '.linggen-agent'))
    assert.equal(env.PYTHONPYCACHEPREFIX, path.join(home, '.cache', 'linggen-agent-pycache'))
    assert.equal(env.PYTHONPATH, undefined)
    assert.equal(env.PYTHONHOME, undefined)
    assert.equal(env.VIRTUAL_ENV, undefined)
    assert.equal(env.HERMES_GATEWAY_PROFILE_PIN, undefined)
    assert.equal(env.HERMES_CODEX_TTFB_TIMEOUT_SECONDS, undefined)
    assert.equal(env.TERMINAL_TIMEOUT, undefined)
    assert.equal(env.AUXILIARY_VISION_PROVIDER, undefined)
    assert.equal(env.paste_collapse_char_threshold, undefined)
    assert.equal(env.WIKI_PATH, undefined)
    assert.equal(env.YUNWU_API_KEY, undefined)
    assert.equal(env.HERMES_DESKTOP_VARIANT, 'bundled')
    assert.equal(env.HERMES_DESKTOP_IS_PACKAGED, '1')
    assert.equal(env.PATH, '/usr/bin')
  } finally {
    fs.rmSync(home, { recursive: true, force: true })
  }
})

test('bundled builds selectively reset stale host UI state once before reading preferences', async (): Promise<void> => {
  const bundled: ProductIdentity = await identityForVariant('bundled')
  const runtime = await import('./product-identity')
  const root: string = fs.mkdtempSync(path.join(os.tmpdir(), 'hermes-brand-reset-'))
  try {
    const userDataDir: string = path.join(root, 'LingGen Agent')
    const hermesHome: string = path.join(root, '.linggen-agent')
    const localStorage: string = path.join(userDataDir, 'Local Storage')
    const sessionStorage: string = path.join(userDataDir, 'Session Storage')
    const preferencesFile: string = path.join(hermesHome, 'ui-preferences.json')
    fs.mkdirSync(localStorage, { recursive: true })
    fs.mkdirSync(sessionStorage, { recursive: true })
    fs.mkdirSync(hermesHome, { recursive: true })
    // v1 already ran on affected installs; v2 must still perform its selective cleanup.
    fs.writeFileSync(path.join(userDataDir, '.brand-ui-reset-v1'), 'done', 'utf8')
    fs.writeFileSync(path.join(localStorage, 'draft.ldb'), 'keep', 'utf8')
    fs.writeFileSync(
      preferencesFile,
      JSON.stringify({
        version: 1,
        generation: 'host-generation',
        revision: 24,
        values: {
          'hermes-desktop-theme-v2': 'portal',
          'hermes.desktop.profileColors': '{"zhanlu":"gold"}',
          'hermes.desktop.visible-models': '["host-model"]',
          'hermes.desktop.known-models': '["host-model"]',
          'hermes.desktop.model-presets': '{"host-model":{}}'
        }
      }),
      'utf8'
    )

    assert.equal(runtime.resetBrandUserDataOnce({ userDataDir, hermesHome, home: root, identity: bundled }), true)
    assert.equal(fs.readFileSync(path.join(localStorage, 'draft.ldb'), 'utf8'), 'keep')
    assert.equal(fs.existsSync(sessionStorage), true)
    assert.deepEqual(JSON.parse(fs.readFileSync(preferencesFile, 'utf8')).values, {
      'hermes-desktop-theme-v2': 'portal'
    })
    assert.equal(fs.existsSync(path.join(userDataDir, runtime.BRAND_USER_DATA_RESET_MARKER)), true)

    // A later launch keeps whatever the user has since stored.
    const current = JSON.parse(fs.readFileSync(preferencesFile, 'utf8'))
    current.values['hermes.desktop.profileColors'] = '{"default":"violet"}'
    fs.writeFileSync(preferencesFile, JSON.stringify(current), 'utf8')
    assert.equal(runtime.resetBrandUserDataOnce({ userDataDir, hermesHome, home: root, identity: bundled }), false)
    assert.equal(JSON.parse(fs.readFileSync(preferencesFile, 'utf8')).values['hermes.desktop.profileColors'], '{"default":"violet"}')
  } finally {
    fs.rmSync(root, { recursive: true, force: true })
  }
})
