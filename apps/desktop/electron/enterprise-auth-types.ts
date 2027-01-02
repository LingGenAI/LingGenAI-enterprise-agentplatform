/** Shared types for the enterprise control-plane login gate.
 *
 * The main process owns the bearer token; the renderer only ever receives
 * the public status shapes below. Keep these free of Node imports so both
 * preload and renderer type-checkers can import them.
 */

export interface EnterpriseAuthUser {
  user_id: string
  username: string
  org_id: string
  roles: string[]
  idp: string
}

export type EnterpriseAuthSignedOutReason = 'session_expired' | 'signed_out'

export type EnterpriseLicensePhase = 'trial' | 'active' | 'grace' | 'expired'

/** Non-secret license snapshot returned by the control plane for this account. */
export interface EnterpriseLicense {
  phase: EnterpriseLicensePhase
  seats: number
  active_users: number
  serial_no: string | null
  customer: string | null
  edition: string | null
  expires_at: string | null
  grace_until: string | null
  valid_until: string | null
  detail: string
  usable: boolean
}

export type EnterpriseAuthState =
  | {
      state: 'authenticated'
      controlPlaneUrl: string
      expiresAt: string
      user: EnterpriseAuthUser
      license: EnterpriseLicense
    }
  | {
      state: 'signed-out'
      controlPlaneUrl: string
      reason?: EnterpriseAuthSignedOutReason
    }
  | {
      state: 'unavailable'
      controlPlaneUrl: string
      error: string
    }

export interface EnterpriseAuthLoginPayload {
  org: string
  username: string
  password: string
  controlPlaneUrl?: string
}

export type EnterpriseAuthLoginResult =
  | { ok: true; status: Extract<EnterpriseAuthState, { state: 'authenticated' }> }
  | { ok: false; error: string }

export interface EnterpriseAuthBridge {
  status: () => Promise<EnterpriseAuthState>
  login: (payload: EnterpriseAuthLoginPayload) => Promise<EnterpriseAuthLoginResult>
  logout: () => Promise<{ ok: boolean }>
}
