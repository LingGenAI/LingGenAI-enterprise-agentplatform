import { atom } from 'nanostores'

import type {
  EnterpriseAuthLoginPayload,
  EnterpriseAuthLoginResult,
  EnterpriseAuthState
} from '../../electron/enterprise-auth-types'

export type EnterpriseAuthUiState = { state: 'checking' } | { state: 'disabled' } | EnterpriseAuthState

/** Renderer-side mirror of the main-process control-plane session. Never holds a token. */
export const $enterpriseAuth = atom<EnterpriseAuthUiState>({ state: 'checking' })

/** Whether the enterprise login/account dialog is open. */
export const $enterpriseAuthDialogOpen = atom(false)

export function openEnterpriseAuthDialog(): void {
  $enterpriseAuthDialogOpen.set(true)
}

export function closeEnterpriseAuthDialog(): void {
  $enterpriseAuthDialogOpen.set(false)
}

export const ENTERPRISE_AUTH_URL_STORAGE_KEY = 'linggen.enterprise.controlPlaneUrl'
export const ENTERPRISE_AUTH_ORG_STORAGE_KEY = 'linggen.enterprise.org'

export function enterpriseAuthBridge() {
  return typeof window === 'undefined' ? undefined : window.hermesDesktop?.enterpriseAuth
}

let inflight: Promise<void> | null = null

function errorMessage(error: unknown): string {
  return error instanceof Error ? error.message : String(error)
}

/** Push the local credential file's state to the login gate and account page. */
export function refreshEnterpriseAuth(): Promise<void> {
  const bridge = enterpriseAuthBridge()

  if (!bridge) {
    $enterpriseAuth.set({ state: 'disabled' })
    return Promise.resolve()
  }

  if (inflight) {
    return inflight
  }

  inflight = (async () => {
    try {
      const next = await bridge.status()
      const previous = $enterpriseAuth.get()

      // A transient control-plane outage while already signed in must not
      // unmount the workspace. A genuinely expired local session still
      // falls through to the gate.
      if (
        next.state === 'unavailable' &&
        previous.state === 'authenticated' &&
        Date.parse(previous.expiresAt) > Date.now()
      ) {
        return
      }

      $enterpriseAuth.set(next)
    } catch (error) {
      const previous = $enterpriseAuth.get()
      $enterpriseAuth.set({
        state: 'unavailable',
        controlPlaneUrl: previous.state === 'authenticated' ? previous.controlPlaneUrl : '',
        error: `无法验证企业登录状态：${errorMessage(error)}`
      })
    } finally {
      inflight = null
    }
  })()

  return inflight
}

export async function loginEnterpriseAuth(payload: EnterpriseAuthLoginPayload): Promise<EnterpriseAuthLoginResult> {
  const bridge = enterpriseAuthBridge()

  if (!bridge) {
    return { ok: false, error: '当前环境不支持企业控制面登录' }
  }

  try {
    const result = await bridge.login(payload)

    if (result.ok) {
      $enterpriseAuth.set(result.status)
    }

    return result
  } catch (error) {
    return { ok: false, error: `登录请求失败：${errorMessage(error)}` }
  }
}

export async function logoutEnterpriseAuth(): Promise<void> {
  const bridge = enterpriseAuthBridge()

  if (!bridge) {
    return
  }

  try {
    await bridge.logout()
  } catch {
    // The main process removes the local credential file even when the
    // control plane is offline; re-read status so the gate reflects that.
  }

  $enterpriseAuth.set({ state: 'checking' })
  await refreshEnterpriseAuth()
}

const FRIENDLY_AUTH_ERRORS: Record<string, string> = {
  'invalid organization, username or password': '组织、用户名或密码错误',
  'local password login is disabled by the administrator': '管理员已禁用本地密码登录',
  'user is not active': '用户已被禁用'
}

export function friendlyEnterpriseAuthError(error: string): string {
  return FRIENDLY_AUTH_ERRORS[error] ?? error
}
