// @vitest-environment jsdom
import { afterEach, expect, it } from 'vitest'

import { bootRenderer } from './boot'
import type { UiPreferencesBridge, UiPreferencesSnapshot } from './sync'

afterEach(() => {
  window.localStorage.clear()
  window.sessionStorage.clear()
  Reflect.deleteProperty(window, 'hermesDesktop')
})

it('selectively removes stale host bot metadata before any store module loads', async () => {
  const snapshot: UiPreferencesSnapshot = {
    exists: true,
    generation: 'linggen-v2',
    revision: 2,
    values: { 'hermes-desktop-theme-v2': 'portal' }
  }
  window.hermesDesktop = {
    brandUiResetVersion: 2,
    uiPreferences: { snapshot } as UiPreferencesBridge
  } as unknown as typeof window.hermesDesktop
  const stale: Record<string, string> = {
    'hermes.plugin.hermes-bots.bot-meta': '{"local::zhanlu":{"title":"zhanlu"}}',
    'hermes.plugin.hermes-bots.bot-meta-v2': '{"local::zhanlu":{"title":"zhanlu"}}',
    'hermes.plugin.hermes-bots.bot-meta-v2-migrated': 'true',
    'hermes.plugin.hermes-bots.bot-sections-v1': '[{"id":"sec-host","name":"科技研发部"}]',
    'hermes.plugin.hermes-bots.selected-roster-bot-v1': 'local::zhanlu',
    'hermes.desktop.profileColors': '{"zhanlu":"gold"}',
    'hermes.desktop.visible-models': '["host-model"]',
    'hermes.desktop.known-models': '["host-model"]',
    'hermes.desktop.model-presets': '{"host-model":{}}'
  }
  for (const [key, value] of Object.entries(stale)) {
    window.localStorage.setItem(key, value)
  }
  window.localStorage.setItem('hermes-desktop-theme-v2', 'portal')
  window.localStorage.setItem('linggen.chat.draft', 'preserve this draft')
  window.localStorage.setItem(
    'hermes:ui-preferences:outbox:old-window',
    JSON.stringify({
      bases: { 'hermes.desktop.profileColors': null },
      values: {
        'hermes.desktop.profileColors': '{"zhanlu":"gold"}',
        'hermes-desktop-theme-v2': 'portal'
      }
    })
  )

  await bootRenderer(async () => {
    // The app module graph must already see a clean storage namespace.
    expect(window.localStorage.getItem('hermes.plugin.hermes-bots.bot-meta-v2')).toBeNull()
    expect(window.localStorage.getItem('hermes.desktop.visible-models')).toBeNull()
  })

  for (const key of Object.keys(stale)) {
    expect(window.localStorage.getItem(key), key).toBeNull()
  }
  expect(window.localStorage.getItem('hermes-desktop-theme-v2')).toBe('portal')
  expect(window.localStorage.getItem('linggen.chat.draft')).toBe('preserve this draft')
  const outboxes: string[] = []
  for (let index = 0; index < window.localStorage.length; index += 1) {
    const key = window.localStorage.key(index)
    if (key?.startsWith('hermes:ui-preferences:outbox:')) {
      outboxes.push(window.localStorage.getItem(key) || '')
    }
  }
  expect(outboxes.join('\n')).not.toContain('zhanlu')
  expect(outboxes.join('\n')).not.toContain('host-model')

  // The one-time marker prevents later product edits from being erased.
  window.localStorage.setItem('hermes.plugin.hermes-bots.bot-meta-v2', '{"local::default":{"title":"Mine"}}')
  await bootRenderer(async () => undefined)
  expect(window.localStorage.getItem('hermes.plugin.hermes-bots.bot-meta-v2')).toBe('{"local::default":{"title":"Mine"}}')
})
