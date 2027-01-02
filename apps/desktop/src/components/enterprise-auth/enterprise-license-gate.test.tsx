import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'

import {
  $enterpriseAuth,
  $enterpriseAuthDialogOpen,
  enterpriseLicenseAllowsChat,
  refreshEnterpriseAuth
} from '@/store/enterprise-auth'

import type {
  EnterpriseAuthBridge,
  EnterpriseAuthState,
  EnterpriseLicense
} from '../../../electron/enterprise-auth-types'

import { EnterpriseLicenseGate } from './enterprise-license-gate'

const original = window.hermesDesktop
const FUTURE = new Date(Date.now() + 8 * 60 * 60 * 1000).toISOString()
const API = 'http://cp.example/api'

const trialLicense: EnterpriseLicense = {
  active_users: 2,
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
}

const user = {
  idp: 'local',
  org_id: 'org_1',
  roles: ['platform_admin'],
  user_id: 'user_1',
  username: 'admin'
}

function authenticated(license: EnterpriseLicense): Extract<EnterpriseAuthState, { state: 'authenticated' }> {
  return { controlPlaneUrl: API, expiresAt: FUTURE, license, state: 'authenticated', user }
}

function installBridge(status?: EnterpriseAuthBridge['status']) {
  const statusMock =
    status ?? vi.fn<EnterpriseAuthBridge['status']>(async () => ({ state: 'signed-out' as const, controlPlaneUrl: API }))
  const bridge: EnterpriseAuthBridge = {
    login: vi.fn(async () => ({ ok: true as const, status: authenticated(trialLicense) })),
    logout: vi.fn(async () => ({ ok: true })),
    status: statusMock
  }
  window.hermesDesktop = { ...original, enterpriseAuth: bridge } as typeof window.hermesDesktop

  return bridge
}

function renderGate(tag = 'chat') {
  return render(
    <MemoryRouter initialEntries={['/']}>
      <EnterpriseLicenseGate>
        <div data-testid="chat">{tag}</div>
      </EnterpriseLicenseGate>
    </MemoryRouter>
  )
}

beforeEach(() => {
  $enterpriseAuth.set({ state: 'checking' })
  $enterpriseAuthDialogOpen.set(false)
})

afterEach(() => {
  cleanup()
  $enterpriseAuth.set({ state: 'checking' })
  $enterpriseAuthDialogOpen.set(false)
  window.hermesDesktop = original
  vi.clearAllMocks()
})

test('leaves non-enterprise surfaces untouched when no bridge exists', () => {
  delete (window as { hermesDesktop?: typeof window.hermesDesktop }).hermesDesktop
  $enterpriseAuth.set({ state: 'disabled' })

  renderGate()

  expect(screen.getByTestId('chat')).toBeTruthy()
  expect(screen.queryByTestId('enterprise-license-gate')).toBeNull()
})

test('blocks chat while checking instead of flashing the composer', () => {
  installBridge()
  $enterpriseAuth.set({ state: 'checking' })

  renderGate()

  expect(screen.queryByTestId('chat')).toBeNull()
  expect(screen.getByTestId('enterprise-license-gate').getAttribute('data-state')).toBe('checking')
  expect(screen.getByText('正在验证软件许可…')).toBeTruthy()
})

test('blocks a signed-out workspace and opens the login dialog from the prompt', () => {
  installBridge()
  $enterpriseAuth.set({ controlPlaneUrl: API, reason: 'signed_out', state: 'signed-out' })

  renderGate()

  expect(screen.queryByTestId('chat')).toBeNull()
  expect(screen.getByText('需要登录企业账号')).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: '登录企业账号' }))
  expect($enterpriseAuthDialogOpen.get()).toBe(true)
})

test('blocks an unavailable control plane with the backend license error and a retry action', () => {
  const status = vi.fn<EnterpriseAuthBridge['status']>(async () => ({
    controlPlaneUrl: API,
    error: 'connect ECONNREFUSED',
    state: 'unavailable' as const
  }))
  installBridge(status)
  $enterpriseAuth.set({ controlPlaneUrl: API, error: '无法连接控制面：connect ECONNREFUSED', state: 'unavailable' })

  renderGate()

  expect(screen.queryByTestId('chat')).toBeNull()
  expect(screen.getByText('无法验证软件许可')).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: '重试' }))

  return waitFor(() => expect(status).toHaveBeenCalled())
})

test('blocks an expired license and shows the license card', () => {
  installBridge()
  $enterpriseAuth.set(
    authenticated({
      ...trialLicense,
      detail: '许可已过宽限期，登录与开通已停用',
      expires_at: '2026-01-01',
      grace_until: '2026-01-08',
      phase: 'expired',
      usable: false,
      valid_until: '2026-01-01'
    })
  )

  renderGate()

  expect(screen.queryByTestId('chat')).toBeNull()
  const gate = screen.getByTestId('enterprise-license-gate')
  expect(gate.getAttribute('data-state')).toBe('expired')
  expect(screen.getByText('软件许可已过期')).toBeTruthy()
  expect(screen.getAllByText('许可已过宽限期，登录与开通已停用').length).toBeGreaterThan(0)
  expect(screen.getByText('到期 2026-01-01 · 宽限期至 2026-01-08')).toBeTruthy()
})

test.each<[EnterpriseLicense['phase']]>([['trial'], ['active'], ['grace']])(
  'renders chat for usable %s licenses',
  phase => {
    installBridge()
    $enterpriseAuth.set(authenticated({ ...trialLicense, phase }))

    renderGate()

    expect(screen.getByTestId('chat')).toBeTruthy()
    expect(screen.queryByTestId('enterprise-license-gate')).toBeNull()
  }
)

test('license policy blocks expired data even if a server forgot usable=false', () => {
  expect(enterpriseLicenseAllowsChat({ ...trialLicense, phase: 'expired', usable: true })).toBe(false)
  expect(enterpriseLicenseAllowsChat({ ...trialLicense, phase: 'active', usable: false })).toBe(false)
  expect(enterpriseLicenseAllowsChat(null)).toBe(false)
  expect(refreshEnterpriseAuth).toBeTypeOf('function')
})
