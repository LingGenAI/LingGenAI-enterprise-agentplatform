// product-identity.ts — the typed build-time product identity.
//
// product-identity.cjs is the single derivation of every name-shaped
// value a variant owns (product name, appId, channel). Dev bundles and
// test runs import the .cjs itself so the derivation exists in exactly
// one place.

import fs from 'node:fs'
// without this rename it breaks due to some bundler injection of the same name
import { createRequire as nodeCreateRequire } from 'node:module'
import os from 'node:os'
import path from 'node:path'

import { BRAND_UI_RESET_VERSION, pruneHostUiPreferences } from '../../shared/src/brand-ui-reset'
import type devIdentity from '../product-identity.cjs'

export { BRAND_UI_RESET_VERSION } from '../../shared/src/brand-ui-reset'

/** Mirrors product-identity.cjs (see product-identity.d.cts). */
export type ProductIdentity = typeof devIdentity

declare const __HERMES_PRODUCT_IDENTITY__: ProductIdentity

/** The baked identity of this artifact (dev bundles derive it live). */
export const PRODUCT_IDENTITY: Readonly<ProductIdentity> =
  typeof __HERMES_PRODUCT_IDENTITY__ === 'undefined'
    ? Object.freeze(nodeCreateRequire(import.meta.url)('../product-identity.cjs') as ProductIdentity)
    : Object.freeze(__HERMES_PRODUCT_IDENTITY__)

/** Pin before the first userData lookup and single-instance lock. Electron's
 * later display-name changes must not redirect an installed build's state.
 * Stable keeps its historical userData and runtime naming behavior.
 */
export function applyDesktopIdentity(
  app: {
    getPath(name: 'appData'): string
    setPath(name: 'userData', value: string): void
    setName(name: string): void
  },
  identity: Readonly<ProductIdentity> = PRODUCT_IDENTITY
): string | null {
  if (!identity.token && identity.appNamePascal === identity.artifactNamePascal) {
    return null
  }

  const userData: string = path.join(app.getPath('appData'), identity.appNamePascal)
  fs.mkdirSync(userData, { recursive: true })
  app.setPath('userData', userData)
  app.setName(identity.displayName)

  return identity.displayName
}

/**
 * Keep a white-label build out of the user's shared `~/.hermes` (which holds
 * Hermes CLI/agent profiles, config and credentials). The bundled variant
 * declares a product suffix; pin HERMES_HOME before any home resolution so
 * main, backend env and child processes all agree. Upstream variants without
 * a suffix keep the stock default. Returns the pinned path or null.
 */
// Hermes-owned desktop launch knobs that belong to THIS build and must survive
// the inherited-env scrub below.
const KEPT_HERMES_ENV_PREFIXES = [
  'HERMES_BUILD_',
  'HERMES_CHANNEL_',
  'HERMES_DESKTOP_',
  'HERMES_PAYLOAD_',
  'HERMES_UPDATE_'
]
const KEPT_HERMES_ENV_NAMES = new Set([
  'HERMES_DATA_DIR_SUFFIX',
  'HERMES_INSTALL_ROOT',
  'HERMES_PYTHON',
  'HERMES_RUNTIME_DIR',
  'HERMES_SITE'
])
// Non-HERMES names a host Hermes CLI/gateway bridges from its config.yaml and
// .env into the process that launched this app. They describe the host's
// install, not this isolated product.
const HOST_CONFIG_ENV_PREFIXES = ['TERMINAL_', 'AUXILIARY_']
const HOST_CONFIG_ENV_NAMES = new Set([
  'FILE_READ_MAX_CHARS',
  'HOOKS_AUTO_ACCEPT',
  'PASTE_COLLAPSE_CHAR_THRESHOLD',
  'PASTE_COLLAPSE_THRESHOLD',
  'PASTE_COLLAPSE_THRESHOLD_FALLBACK',
  'TIMEZONE'
])
const HOST_DOTENV_FILES = ['.env', '.op.env']
const HOST_PYTHON_ENV_NAMES = new Set([
  'PYTHONPATH',
  'PYTHONHOME',
  'PYTHONPYCACHEPREFIX',
  'PYTHONSTARTUP',
  'VIRTUAL_ENV',
  'CONDA_PREFIX'
])

function dotenvKeyNames(contents: string): string[] {
  const keys: string[] = []
  for (const line of contents.replace(/^\uFEFF/, '').split(/\r?\n/)) {
    const match = line.match(/^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=/)
    if (match) {
      keys.push(match[1].toUpperCase())
    }
  }
  return keys
}

/**
 * Drop environment variables this process inherited from a host Hermes
 * install (its shell session, config.yaml bridge and ~/.hermes/.env). A
 * white-label build launched from a host Hermes terminal/session must not
 * carry the host's profiles, API keys, terminal/auxiliary settings or gateway
 * markers into its own backend. Desktop launch knobs for this build stay.
 */
export function stripInheritedHostHermesEnv(
  env: NodeJS.ProcessEnv = process.env,
  home: string = os.homedir()
): string[] {
  const hostDotenvKeys = new Set<string>()
  for (const file of HOST_DOTENV_FILES) {
    try {
      for (const key of dotenvKeyNames(fs.readFileSync(path.join(home, '.hermes', file), 'utf8'))) {
        hostDotenvKeys.add(key)
      }
    } catch {
      // No host dotenv on this machine (or unreadable) — nothing to remove.
    }
  }

  const removed: string[] = []
  for (const key of Object.keys(env)) {
    const upper = key.toUpperCase()
    const hermesOwned = upper.startsWith('HERMES_') || upper.startsWith('_HERMES_')
    const kept = KEPT_HERMES_ENV_PREFIXES.some(prefix => upper.startsWith(prefix)) || KEPT_HERMES_ENV_NAMES.has(upper)
    const hostConfig =
      HOST_CONFIG_ENV_PREFIXES.some(prefix => upper.startsWith(prefix)) ||
      HOST_CONFIG_ENV_NAMES.has(upper) ||
      hostDotenvKeys.has(upper)
    const hostPython = HOST_PYTHON_ENV_NAMES.has(upper)

    if ((hermesOwned && !kept) || (!hermesOwned && (hostConfig || hostPython))) {
      delete env[key]
      removed.push(key)
    }
  }
  return removed
}

export function applyProductHermesHomeIsolation(
  env: NodeJS.ProcessEnv = process.env,
  home: string = os.homedir(),
  platform: NodeJS.Platform = process.platform
): string | null {
  const dirName: string | undefined = PRODUCT_IDENTITY.hermesHomeDir

  if (!dirName) {
    return null
  }

  stripInheritedHostHermesEnv(env, home)

  const isolated =
    platform === 'win32'
      ? path.win32.join(
          (env.LOCALAPPDATA || '').trim() || path.win32.join(home, 'AppData', 'Local'),
          PRODUCT_IDENTITY.displayName.replace(/\s+/g, '')
        )
      : path.posix.join(home, dirName)
  env.HERMES_HOME = isolated
  const cacheBase =
    platform === 'win32'
      ? (env.LOCALAPPDATA || '').trim() || path.win32.join(home, 'AppData', 'Local')
      : (env.XDG_CACHE_HOME || '').trim() || path.posix.join(home, '.cache')
  env.PYTHONPYCACHEPREFIX =
    platform === 'win32'
      ? path.win32.join(cacheBase, PRODUCT_IDENTITY.displayName.replace(/\s+/g, ''), 'pycache')
      : path.posix.join(cacheBase, 'linggen-agent-pycache')
  return isolated
}

export const BRAND_USER_DATA_RESET_MARKER = `.brand-ui-reset-v${BRAND_UI_RESET_VERSION}`

/** Selectively prune host Profile/model choices without resetting the product's
 * theme, guidance, layout or other machine preferences. The renderer performs
 * the matching localStorage cleanup before its module graph loads. */
function scrubHostUiPreferenceFile(file: string): void {
  let document: Record<string, unknown>
  try {
    document = JSON.parse(fs.readFileSync(file, 'utf8')) as Record<string, unknown>
  } catch {
    return
  }

  if (!document || typeof document !== 'object' || !document.values || typeof document.values !== 'object') {
    return
  }

  const { values, removed } = pruneHostUiPreferences(document.values as Record<string, string>)
  if (removed.length === 0) {
    return
  }

  const temporary = `${file}.${process.pid}.brand-reset.tmp`
  fs.writeFileSync(temporary, `${JSON.stringify({ ...document, values }, null, 2)}\n`, { mode: 0o600 })
  fs.renameSync(temporary, file)
}

/**
 * One-time cleanup for an installed white-label build whose UI state was
 * seeded from a host Hermes install. v2 preserves unrelated Chromium storage
 * and preferences; later launches keep the marker and leave user state alone.
 */
export function resetBrandUserDataOnce({
  userDataDir,
  hermesHome,
  home = os.homedir(),
  identity = PRODUCT_IDENTITY
}: {
  userDataDir: string
  hermesHome: string
  home?: string
  identity?: Readonly<ProductIdentity>
}): boolean {
  if (!identity.hermesHomeDir) {
    return false
  }
  const marker = path.join(userDataDir, BRAND_USER_DATA_RESET_MARKER)
  if (fs.existsSync(marker)) {
    return false
  }
  if (path.resolve(hermesHome) !== path.resolve(path.join(home, '.hermes'))) {
    scrubHostUiPreferenceFile(path.join(hermesHome, 'ui-preferences.json'))
  }
  fs.mkdirSync(userDataDir, { recursive: true })
  fs.writeFileSync(marker, new Date().toISOString(), 'utf8')
  return true
}
