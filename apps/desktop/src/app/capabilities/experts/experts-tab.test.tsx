// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import type * as HermesApi from '@/hermes'
import type * as ProfileStore from '@/store/profile'

const createProfile = vi.fn()
const newSessionInProfile = vi.fn()
const notify = vi.fn()
const notifyError = vi.fn()

vi.mock('@/hermes', async importOriginal => ({
  ...(await importOriginal<typeof HermesApi>()),
  createProfile: (...args: unknown[]) => createProfile(...args)
}))

vi.mock('@/store/profile', async importOriginal => ({
  ...(await importOriginal<typeof ProfileStore>()),
  newSessionInProfile: (name: string) => newSessionInProfile(name)
}))

vi.mock('@/store/notifications', () => ({
  notify: (...args: unknown[]) => notify(...args),
  notifyError: (...args: unknown[]) => notifyError(...args)
}))

import { expertProfileName, MARKET_EXPERTS, searchMarketExperts } from './experts-data'
import { ExpertsTab } from './experts-tab'

afterEach(() => {
  cleanup()
  createProfile.mockReset()
  newSessionInProfile.mockReset()
  notify.mockReset()
  notifyError.mockReset()
})

describe('market experts', () => {
  it('ports five distinct experts with profiles and search terms', () => {
    expect(MARKET_EXPERTS).toHaveLength(5)
    expect(new Set(MARKET_EXPERTS.map(expert => expert.id)).size).toBe(5)
    expect(MARKET_EXPERTS.map(expertProfileName)).toEqual([
      'expert-document',
      'expert-data',
      'expert-slides',
      'expert-research',
      'expert-coding'
    ])
    expect(searchMarketExperts('PPT').map(expert => expert.id)).toContain('slides')
    expect(searchMarketExperts('不存在的关键词')).toEqual([])
  })
})

describe('ExpertsTab', () => {
  it('summons an expert by creating its profile and opening a fresh session there', async () => {
    createProfile.mockResolvedValueOnce({ name: 'expert-document', ok: true, path: '/p', soul_set: true })
    render(<ExpertsTab query="" />)

    fireEvent.click(screen.getAllByRole('button', { name: '召唤专家' })[0])

    await waitFor(() =>
      expect(createProfile).toHaveBeenCalledWith(
        expect.objectContaining({ name: 'expert-document', clone_from: 'default' })
      )
    )
    expect(newSessionInProfile).toHaveBeenCalledWith('expert-document')
    expect(notify).toHaveBeenCalledWith(expect.objectContaining({ kind: 'success' }))
  })

  it('opens the existing expert profile when creation reports it already exists', async () => {
    createProfile.mockRejectedValueOnce(new Error("Profile 'expert-document' already exists"))
    render(<ExpertsTab query="" />)

    fireEvent.click(screen.getAllByRole('button', { name: '召唤专家' })[0])

    await waitFor(() => expect(newSessionInProfile).toHaveBeenCalledWith('expert-document'))
    expect(notifyError).not.toHaveBeenCalled()
  })

  it('reports a creation failure without switching profiles', async () => {
    createProfile.mockRejectedValueOnce(new Error('gateway offline'))
    render(<ExpertsTab query="" />)

    fireEvent.click(screen.getAllByRole('button', { name: '召唤专家' })[0])

    await waitFor(() => expect(notifyError).toHaveBeenCalled())
    expect(newSessionInProfile).not.toHaveBeenCalled()
  })
})
