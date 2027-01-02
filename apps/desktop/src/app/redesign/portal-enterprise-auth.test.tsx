import { act, cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'

import { en } from '@/i18n/en'
import { $enterpriseAuth, $enterpriseAuthDialogOpen } from '@/store/enterprise-auth'
import { $globalNavCollapsed, $globalNavDragWidth } from '@/store/global-nav'
import { setInterfaceMode } from '@/store/interface-mode'

import type { EnterpriseAuthBridge, EnterpriseAuthState } from '../../../electron/enterprise-auth-types'

import { $widthClass } from './breakpoints'
import { PortalEnterpriseAuth } from './portal-enterprise-auth'

const original = window.hermesDesktop
const API = 'http://cp.example/api'

const signedOut: Extract<EnterpriseAuthState, { state: 'signed-out' }> = {
  controlPlaneUrl: API,
  reason: 'signed_out',
  state: 'signed-out'
}

function installBridge(): EnterpriseAuthBridge {
  const bridge: EnterpriseAuthBridge = {
    login: vi.fn(async () => ({ error: 'unused', ok: false as const })),
    logout: vi.fn(async () => ({ ok: true })),
    status: vi.fn(async () => signedOut)
  }
  window.hermesDesktop = { ...original, enterpriseAuth: bridge } as typeof window.hermesDesktop

  return bridge
}

beforeEach(() => {
  $enterpriseAuth.set(signedOut)
  $enterpriseAuthDialogOpen.set(false)
  $globalNavCollapsed.set(false)
  $globalNavDragWidth.set(null)
  $widthClass.set('wide')
})

afterEach(() => {
  cleanup()
  $enterpriseAuth.set({ state: 'checking' })
  $enterpriseAuthDialogOpen.set(false)
  $globalNavCollapsed.set(false)
  $globalNavDragWidth.set(null)
  $widthClass.set('wide')
  setInterfaceMode('advanced')
  window.hermesDesktop = original
  vi.clearAllMocks()
})

test('renders nothing without the desktop enterprise-auth bridge', () => {
  delete (window as { hermesDesktop?: typeof window.hermesDesktop }).hermesDesktop
  render(<PortalEnterpriseAuth />)
  expect(screen.queryByRole('button')).toBeNull()
})

test('shows the standalone Sign in row while signed out and opens the enterprise dialog', () => {
  installBridge()
  render(<PortalEnterpriseAuth />)

  const button = screen.getByRole('button', { name: en.freeTier.signIn })
  expect(button.classList.contains('portal-nav-row')).toBe(true)
  expect(button.getAttribute('data-slot')).toBe('global-nav-enterprise-auth')
  expect(button.querySelector('.portal-nav-row-icon .codicon-account')).not.toBeNull()
  expect(screen.getByText(en.freeTier.signIn).classList.contains('portal-nav-row-label')).toBe(true)

  fireEvent.click(button)
  expect($enterpriseAuthDialogOpen.get()).toBe(true)
  expect($enterpriseAuth.get()).toEqual(signedOut)
})

test('keeps one accessible row in collapsed and compact rails', () => {
  installBridge()
  render(<PortalEnterpriseAuth />)

  act(() => $globalNavCollapsed.set(true))
  expect(screen.getByRole('button', { name: en.freeTier.signIn }).classList.contains('portal-nav-row')).toBe(true)
  act(() => $widthClass.set('compact'))
  expect(screen.getByRole('button', { name: en.freeTier.signIn }).querySelector('.codicon-account')).not.toBeNull()
})

test('shows the account name once signed in and still opens the account dialog', () => {
  installBridge()
  $enterpriseAuth.set({
    controlPlaneUrl: API,
    expiresAt: new Date(Date.now() + 60 * 60 * 1000).toISOString(),
    license: {
      active_users: 1,
      customer: null,
      detail: '试用版：5 席位，试用期至 2027-01-25',
      edition: null,
      expires_at: '2026-12-26',
      grace_until: '2027-01-25',
      phase: 'trial',
      seats: 5,
      serial_no: null,
      usable: true,
      valid_until: '2027-01-25'
    },
    state: 'authenticated',
    user: {
      idp: 'local',
      org_id: 'org_1',
      roles: ['platform_admin'],
      user_id: 'user_1',
      username: 'admin'
    }
  })
  render(<PortalEnterpriseAuth />)

  expect(screen.getByText('admin')).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: '企业账号：admin' }))
  expect($enterpriseAuthDialogOpen.get()).toBe(true)
})
