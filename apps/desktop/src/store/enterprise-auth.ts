import { atom } from 'nanostores'

import type {
  EnterpriseAuthLoginPayload,
  EnterpriseAuthLoginResult,
  EnterpriseAuthState,
  EnterpriseLicense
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

/** Phases that may open the chat workspace. Trial is an evaluation license, grace is
 *  still inside its renewal window; expired (and absent/unknown) data is blocked. */
export function enterpriseLicenseAllowsChat(license: EnterpriseLicense | null | undefined): boolean {
  if (!license || license.usable === false) {
    return false
  }

  return license.phase === 'trial' || license.phase === 'active' || license.phase === 'grace'
}

export function enterpriseLicenseLabel(license: EnterpriseLicense | null | undefined): string {
  switch (license?.phase) {
    case 'trial':
      return '试用版'
    case 'active':
      return '已授权'
    case 'grace':
      return '宽限期'
    case 'expired':
      return '许可已过期'
    default:
      return '许可状态未知'
  }
}

export function enterpriseLicenseDetail(license: EnterpriseLicense | null | undefined): string {
  if (!license) {
    return '未获取到软件许可状态'
  }

  if (license.detail.trim()) {
    return license.detail
  }

  return license.phase === 'expired' ? '软件许可不可用' : enterpriseLicenseLabel(license)
}

/** One-line account/license summary used by Settings rows and account cards. */
export function enterpriseLicenseSummary(license: EnterpriseLicense | null | undefined): string {
  if (!license) {
    return '未获取许可状态'
  }

  const label = enterpriseLicenseLabel(license)
  const expiry = license.phase === 'grace' ? license.grace_until : license.valid_until ?? license.grace_until
  const seats = `${license.active_users}/${license.seats} 席位`

  return expiry ? `${label} · 至 ${expiry} · ${seats}` : `${label} · ${seats}`
}
