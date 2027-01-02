import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'

import { $enterpriseAuth, $enterpriseAuthDialogOpen } from '@/store/enterprise-auth'

import type { EnterpriseAuthBridge, EnterpriseAuthState } from '../../../electron/enterprise-auth-types'

import { EnterpriseAccountSection } from './enterprise-account-section'
import { EnterpriseAuthDialog } from './enterprise-auth-dialog'
import { EnterpriseAuthRuntime } from './enterprise-auth-runtime'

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
  user
}

const signedOut: Extract<EnterpriseAuthState, { state: 'signed-out' }> = {
  controlPlaneUrl: API,
  reason: 'signed_out',
  state: 'signed-out'
}

function installBridge(overrides: Partial<EnterpriseAuthBridge> = {}) {
  const bridge: EnterpriseAuthBridge = {
    login: vi.fn(async () => ({ ok: true as const, status: authenticated })),
    logout: vi.fn(async () => ({ ok: true })),
    status: vi.fn(async () => signedOut),
    ...overrides
  }
  window.hermesDesktop = { ...original, enterpriseAuth: bridge } as typeof window.hermesDesktop

  return bridge
}

beforeEach(() => {
  $enterpriseAuth.set({ state: 'checking' })
  $enterpriseAuthDialogOpen.set(false)
  window.localStorage.clear()
})

afterEach(() => {
  cleanup()
  $enterpriseAuth.set({ state: 'checking' })
  $enterpriseAuthDialogOpen.set(false)
  window.hermesDesktop = original
  window.localStorage.clear()
  vi.clearAllMocks()
})

test('the dialog host renders nothing without a bridge', () => {
  delete (window as { hermesDesktop?: typeof window.hermesDesktop }).hermesDesktop
  $enterpriseAuthDialogOpen.set(true)

  render(<EnterpriseAuthDialog />)

  expect(screen.queryByRole('dialog')).toBeNull()
})

test('signs in from the dialog and closes it after success', async () => {
  const bridge = installBridge()
  $enterpriseAuth.set(signedOut)
  $enterpriseAuthDialogOpen.set(true)

  render(<EnterpriseAuthDialog />)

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
  await waitFor(() => expect($enterpriseAuthDialogOpen.get()).toBe(false))
  expect(window.localStorage.getItem('linggen.enterprise.org')).toBe('默认组织')
  expect(window.localStorage.getItem('linggen.enterprise.controlPlaneUrl')).toBe(API)
})

test('shows the control-plane error in Chinese and keeps the dialog open', async () => {
  installBridge({
    login: vi.fn(async () => ({ error: 'invalid organization, username or password', ok: false as const }))
  })
  $enterpriseAuth.set(signedOut)
  $enterpriseAuthDialogOpen.set(true)

  render(<EnterpriseAuthDialog />)

  fireEvent.change(await screen.findByLabelText('组织'), { target: { value: '默认组织' } })
  fireEvent.change(screen.getByLabelText('用户名'), { target: { value: 'admin' } })
  fireEvent.change(screen.getByLabelText('密码'), { target: { value: 'bad' } })
  fireEvent.click(screen.getByRole('button', { name: '登录' }))

  await screen.findByText('组织、用户名或密码错误')
  expect($enterpriseAuthDialogOpen.get()).toBe(true)
  expect(screen.getByLabelText('密码')).toBeTruthy()
})

test('shows an unavailable control plane and retries from the dialog', async () => {
  const status = vi.fn<EnterpriseAuthBridge['status']>().mockResolvedValue(signedOut)
  installBridge({ status })
  $enterpriseAuth.set({ state: 'unavailable', controlPlaneUrl: API, error: '无法连接控制面：connect ECONNREFUSED' })
  $enterpriseAuthDialogOpen.set(true)

  render(<EnterpriseAuthDialog />)

  await screen.findByText('无法连接控制面：connect ECONNREFUSED')
  fireEvent.click(screen.getByRole('button', { name: '重试' }))

  await waitFor(() => expect(status).toHaveBeenCalledTimes(1))
  await waitFor(() => expect($enterpriseAuth.get().state).toBe('signed-out'))
  expect(screen.queryByText('无法连接控制面：connect ECONNREFUSED')).toBeNull()
  expect(screen.getByLabelText('组织')).toBeTruthy()
})

test('shows the signed-in account in the dialog and logs out', async () => {
  const bridge = installBridge({ status: vi.fn(async () => signedOut) })
  $enterpriseAuth.set(authenticated)
  $enterpriseAuthDialogOpen.set(true)

  render(<EnterpriseAuthDialog />)

  expect(screen.getByText('admin')).toBeTruthy()
  expect(screen.getByText('platform_admin')).toBeTruthy()
  expect(screen.getByText(API)).toBeTruthy()
  expect(screen.getByText('软件许可')).toBeTruthy()
  expect(screen.getByText('试用版')).toBeTruthy()
  expect(screen.getByText('1 / 5')).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: '退出登录' }))

  await waitFor(() => expect(bridge.logout).toHaveBeenCalledTimes(1))
  await waitFor(() => expect($enterpriseAuthDialogOpen.get()).toBe(false))
  await waitFor(() => expect($enterpriseAuth.get().state).toBe('signed-out'))
})

test('reopens the login dialog when an authenticated session expires', async () => {
  const status = vi.fn<EnterpriseAuthBridge['status']>().mockResolvedValue(authenticated)
  installBridge({ status })
  $enterpriseAuth.set(authenticated)

  render(<EnterpriseAuthRuntime />)

  await waitFor(() => expect(status).toHaveBeenCalled())
  await waitFor(() => expect($enterpriseAuth.get().state).toBe('authenticated'))
  act(() => {
    $enterpriseAuth.set({ controlPlaneUrl: API, reason: 'session_expired', state: 'signed-out' })
  })
  expect($enterpriseAuthDialogOpen.get()).toBe(true)
})

test('account section offers sign in while signed out and opens the dialog', () => {
  installBridge()
  $enterpriseAuth.set(signedOut)

  render(<EnterpriseAccountSection />)

  expect(screen.getByText('未登录')).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: '登录' }))
  expect($enterpriseAuthDialogOpen.get()).toBe(true)
  expect($enterpriseAuth.get()).toEqual(signedOut)
})
