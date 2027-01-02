/** One-time, selective cleanup for white-label installs that inherited a host
 * Hermes desktop's UI state. Kept free of Node/DOM dependencies so Electron
 * main and the renderer apply the same v2 policy before any store loads. */

export const BRAND_UI_RESET_VERSION = 2
export const BRAND_UI_RESET_STORAGE_KEY = 'linggen.desktop.brand-ui-reset-version'

const HOST_UI_PREFERENCE_KEYS = [
  'hermes-desktop-profile-modes-v1',
  'hermes-desktop-profile-themes-v1',
  'hermes.desktop.favorite-models',
  'hermes.desktop.known-models',
  'hermes.desktop.model-presets',
  'hermes.desktop.profileColors',
  'hermes.desktop.profileOrder',
  'hermes.desktop.visible-models'
] as const

const STALE_BOT_STORAGE_KEYS = [
  'hermes.plugin.hermes-bots.bot-meta',
  'hermes.plugin.hermes-bots.bot-meta-v2',
  'hermes.plugin.hermes-bots.bot-meta-v2-migrated',
  'hermes.plugin.hermes-bots.bot-sections-v1',
  'hermes.plugin.hermes-bots.selected-roster-bot-v1'
] as const

const OUTBOX_PREFIX = 'hermes:ui-preferences:outbox:'
const PROVISIONAL_KEY = 'hermes:ui-preferences:provisional'

export interface BrandStorageLike {
  readonly length: number
  key(index: number): string | null
  getItem(key: string): string | null
  removeItem(key: string): void
  setItem(key: string, value: string): void
}

/** Remove only host-scoped values; unrelated product preferences stay intact. */
export function pruneHostUiPreferences<T>(values: Record<string, T>): {
  values: Record<string, T>
  removed: string[]
} {
  const next = { ...values }
  const removed: string[] = []

  for (const key of HOST_UI_PREFERENCE_KEYS) {
    if (Object.hasOwn(next, key)) {
      delete next[key]
      removed.push(key)
    }
  }

  return { values: next, removed }
}

function scrubOutbox(storage: BrandStorageLike, key: string): void {
  const raw = storage.getItem(key)
  if (!raw) {
    return
  }

  try {
    const outbox = JSON.parse(raw) as { bases?: Record<string, unknown>; values?: Record<string, unknown> }
    const bases = pruneHostUiPreferences(outbox.bases || {})
    const values = pruneHostUiPreferences(outbox.values || {})
    if (bases.removed.length + values.removed.length > 0) {
      storage.setItem(key, JSON.stringify({ ...outbox, bases: bases.values, values: values.values }))
    }
  } catch {
    // The normal outbox reader already treats malformed JSON as no pending write.
  }
}

function scrubProvisionalKeys(storage: BrandStorageLike): void {
  const raw = storage.getItem(PROVISIONAL_KEY)
  if (!raw) {
    return
  }

  try {
    const keys = JSON.parse(raw) as unknown
    if (Array.isArray(keys)) {
      const kept = keys.filter(
        key => typeof key === 'string' && !HOST_UI_PREFERENCE_KEYS.some(hostKey => hostKey === key)
      )
      storage.setItem(PROVISIONAL_KEY, JSON.stringify(kept))
    }
  } catch {
    // A malformed provisional list is rebuilt by the ordinary preference writer.
  }
}

/** Clear stale renderer state once, including queued writes that could replay it. */
export function resetBrandRendererStorage(storage: BrandStorageLike, version: number): boolean {
  const previous = Number.parseInt(storage.getItem(BRAND_UI_RESET_STORAGE_KEY) || '0', 10)
  if (Number.isFinite(previous) && previous >= version) {
    return false
  }

  for (const key of [...STALE_BOT_STORAGE_KEYS, ...HOST_UI_PREFERENCE_KEYS]) {
    storage.removeItem(key)
  }

  const outboxes: string[] = []
  for (let index = 0; index < storage.length; index += 1) {
    const key = storage.key(index)
    if (key?.startsWith(OUTBOX_PREFIX)) {
      outboxes.push(key)
    }
  }
  for (const key of outboxes) {
    scrubOutbox(storage, key)
  }
  scrubProvisionalKeys(storage)

  storage.setItem(BRAND_UI_RESET_STORAGE_KEY, String(version))
  return true
}
