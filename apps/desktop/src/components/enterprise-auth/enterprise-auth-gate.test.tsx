import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'

import { $enterpriseAuth } from '@/store/enterprise-auth'

import type { EnterpriseAuthBridge, EnterpriseAuthState } from '../../../electron/enterprise-auth-types'

import { EnterpriseAccountSection } from './enterprise-account-section'
import { EnterpriseAuthGate } from './enterprise-auth-gate'

const original = window.hermesDesktop
const FUTURE = new Date(Date.now() + 8 * 60 * 60 * 1000).toISOString()
const API = 'http://cp.example/api'

const user = {
  idp: 'local',
  org_id: 'org_1',
  roles: ['platform_admin'],
  user_id: 'user_1',
  username: 'admin'
}

const authenticated: Extract<EnterpriseAuthState, { state: 'authenticated' }> = {
  controlPlaneUrl: API,
  expiresAt: FUTURE,
  state: 'authenticated',
  user
}

function installBridge(overrides: Partial<EnterpriseAuthBridge> = {}) {
  const bridge: EnterpriseAuthBridge = {
    login: vi.fn(async () => ({ ok: true as const, status: authenticated })),
    logout: vi.fn(async () => ({ ok: true })),
    status: vi.fn(async () => ({ controlPlaneUrl: API, reason: 'signed_out' as const, state: 'signed-out' as const })),
    ...overrides
  }
  window.hermesDesktop = { ...original, enterpriseAuth: bridge } as typeof window.hermesDesktop

  return bridge
}

beforeEach(() => {
  $enterpriseAuth.set({ state: 'checking' })
  window.localStorage.clear()
})

afterEach(() => {
  cleanup()
  $enterpriseAuth.set({ state: 'checking' })
  window.hermesDesktop = original
  window.localStorage.clear()
  vi.clearAllMocks()
})

test('renders children without a bridge (browser Webapp and test hosts)', () => {
  delete (window as { hermesDesktop?: typeof window.hermesDesktop }).hermesDesktop

  render(
    <EnterpriseAuthGate>
      <p>workspace</p>
    </EnterpriseAuthGate>
  )

  expect(screen.getByText('workspace')).toBeTruthy()
})

test('blocks the workspace behind a control-plane login and reveals it after success', async () => {
  const bridge = installBridge()

  render(
    <EnterpriseAuthGate>
      <p>workspace</p>
    </EnterpriseAuthGate>
  )

  const org = await screen.findByLabelText('组织')
  fireEvent.change(org, { target: { value: ' 默认组织 ' } })
  fireEvent.change(screen.getByLabelText('用户名'), { target: { value: 'admin' } })
  fireEvent.change(screen.getByLabelText('密码'), { target: { value: 'pass-1' } })
  fireEvent.click(screen.getByRole('button', { name: '登录' }))

  await waitFor(() =>
    expect(bridge.login).toHaveBeenCalledWith({
      controlPlaneUrl: API,
      org: '默认组织',
      password: 'pass-1',
      username: 'admin'
    })
  )
  await screen.findByText('workspace')
  expect(window.localStorage.getItem('linggen.enterprise.org')).toBe('默认组织')
  expect(window.localStorage.getItem('linggen.enterprise.controlPlaneUrl')).toBe(API)
})

test('shows the control-plane error in Chinese and keeps the login form', async () => {
  installBridge({
    login: vi.fn(async () => ({ error: 'invalid organization, username or password', ok: false as const }))
  })

  render(
    <EnterpriseAuthGate>
      <p>workspace</p>
    </EnterpriseAuthGate>
  )

  fireEvent.change(await screen.findByLabelText('组织'), { target: { value: '默认组织' } })
  fireEvent.change(screen.getByLabelText('用户名'), { target: { value: 'admin' } })
  fireEvent.change(screen.getByLabelText('密码'), { target: { value: 'bad' } })
  fireEvent.click(screen.getByRole('button', { name: '登录' }))

  await screen.findByText('组织、用户名或密码错误')
  expect(screen.queryByText('workspace')).toBeNull()
})

test('shows an unavailable control plane with a working retry', async () => {
  const status = vi
    .fn<EnterpriseAuthBridge['status']>()
    .mockResolvedValueOnce({
      controlPlaneUrl: API,
      error: '无法连接控制面：connect ECONNREFUSED',
      state: 'unavailable'
    })
    .mockResolvedValueOnce({ controlPlaneUrl: API, reason: 'signed_out', state: 'signed-out' })
  installBridge({ status })

  render(
    <EnterpriseAuthGate>
      <p>workspace</p>
    </EnterpriseAuthGate>
  )

  await screen.findByText('无法连接控制面：connect ECONNREFUSED')
  fireEvent.click(screen.getByRole('button', { name: '重试' }))

  await waitFor(() => expect(status).toHaveBeenCalledTimes(2))
  await screen.findByLabelText('组织')
})

test('signs in immediately with a stored session and hides the form', async () => {
  installBridge({ status: vi.fn(async () => authenticated) })

  render(
    <EnterpriseAuthGate>
      <p>workspace</p>
    </EnterpriseAuthGate>
  )

  await screen.findByText('workspace')
  expect(screen.queryByLabelText('组织')).toBeNull()
})

test('account section shows the signed-in user and logs out', async () => {
  const status = vi
    .fn<EnterpriseAuthBridge['status']>()
    .mockResolvedValueOnce({ controlPlaneUrl: API, reason: 'signed_out', state: 'signed-out' })
  const bridge = installBridge({ status })
  $enterpriseAuth.set(authenticated)

  render(<EnterpriseAccountSection />)

  expect(screen.getByText('admin')).toBeTruthy()
  expect(screen.getByText(`platform_admin · ${API}`)).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: '退出登录' }))

  await waitFor(() => expect(bridge.logout).toHaveBeenCalledTimes(1))
  await waitFor(() => expect(screen.queryByText('admin')).toBeNull())
})
