/** Local desktop session for the enterprise control plane.
 *
 * Login uses the control plane's local-password endpoint so an employee can
 * sign in with the same organization / username / password as the management
 * console. The bearer token lives only in the main process and in an
 * owner-only file inside HERMES_HOME; the renderer sees public user details
 * and never the token.
 */
import fs from 'node:fs'
import path from 'node:path'

import type { IpcMain } from 'electron'

import type {
  EnterpriseAuthLoginPayload,
  EnterpriseAuthLoginResult,
  EnterpriseAuthState,
  EnterpriseAuthUser,
  EnterpriseLicense
} from './enterprise-auth-types'

/** Refresh the session when less than this much lifetime remains. */
export const SESSION_REFRESH_WINDOW_MS = 60 * 60 * 1000
const REQUEST_TIMEOUT_MS = 10_000
const SESSION_VERSION = 1

type FetchLike = (input: string, init?: RequestInit) => Promise<Response>

interface StoredSession {
  version: number
  control_plane_url: string
  token: string
  expires_at: string
  user: EnterpriseAuthUser
  /** Null only for sessions written before 0.3.4; status() fills it on the next poll. */
  license?: EnterpriseLicense | null
}

interface ServiceOptions {
  sessionFile: string
  defaultControlPlaneUrl: string
  fetchImpl?: FetchLike
  now?: () => number
  timeoutMs?: number
}

class ControlPlaneUnavailable extends Error {}

const isRecord = (value: unknown): value is Record<string, unknown> =>
  Boolean(value) && typeof value === 'object' && !Array.isArray(value)

const errorText = (error: unknown): string => (error instanceof Error ? error.message : String(error))

/** Accepts http(s) origins with an optional base path (e.g. Caddy's /api). */
export function normalizeControlPlaneUrl(raw: string): string {
  const trimmed = raw.trim()

  if (!trimmed) {
    throw new Error('请填写控制面地址')
  }

  const withScheme = /^[a-z][a-z0-9+.-]*:\/\//i.test(trimmed) ? trimmed : `http://${trimmed}`

  let parsed: URL

  try {
    parsed = new URL(withScheme)
  } catch {
    throw new Error('控制面地址格式不正确')
  }

  if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') {
    throw new Error('控制面地址必须以 http:// 或 https:// 开头')
  }

  if (!parsed.hostname) {
    throw new Error('控制面地址缺少主机名')
  }

  if (parsed.username || parsed.password) {
    throw new Error('控制面地址不能包含用户名或密码')
  }

  if (parsed.search || parsed.hash) {
    throw new Error('控制面地址不能包含查询参数或锚点')
  }

  const basePath = parsed.pathname.replace(/\/+$/, '')

  return `${parsed.origin}${basePath}`
}

function detailFrom(status: number, body: unknown): string {
  if (isRecord(body)) {
    const detail = body.detail
    if (typeof detail === 'string' && detail.trim()) {
      return detail
    }
    if (Array.isArray(detail) && detail.length > 0) {
      const first = detail[0]
      if (isRecord(first) && typeof first.msg === 'string') {
        return first.msg
      }
    }
  }

  return `控制面返回 HTTP ${status}`
}

function parseUser(body: unknown): EnterpriseAuthUser | null {
  if (!isRecord(body)) {
    return null
  }

  const { user_id, username, org_id, idp, roles } = body

  if (typeof user_id !== 'string' || typeof username !== 'string' || typeof org_id !== 'string') {
    return null
  }

  return {
    user_id,
    username,
    org_id,
    idp: typeof idp === 'string' ? idp : '',
    roles: Array.isArray(roles) ? roles.filter((role): role is string => typeof role === 'string') : []
  }
}

const LICENSE_PHASES = new Set(['trial', 'active', 'grace', 'expired'])

const stringOrNull = (value: unknown): string | null => (typeof value === 'string' ? value : null)

function parseLicense(value: unknown): EnterpriseLicense | null {
  if (!isRecord(value) || typeof value.phase !== 'string' || !LICENSE_PHASES.has(value.phase)) {
    return null
  }

  const phase = value.phase as EnterpriseLicense['phase']
  const seats = typeof value.seats === 'number' ? value.seats : null
  const activeUsers = typeof value.active_users === 'number' ? value.active_users : null

  if (seats === null || activeUsers === null) {
    return null
  }

  return {
    phase,
    seats,
    active_users: activeUsers,
    serial_no: stringOrNull(value.serial_no),
    customer: stringOrNull(value.customer),
    edition: stringOrNull(value.edition),
    expires_at: stringOrNull(value.expires_at),
    grace_until: stringOrNull(value.grace_until),
    valid_until: stringOrNull(value.valid_until),
    detail: typeof value.detail === 'string' ? value.detail : '',
    usable: typeof value.usable === 'boolean' ? value.usable : phase !== 'expired'
  }
}

function parseStoredSession(raw: string): StoredSession | null {
  let doc: unknown

  try {
    doc = JSON.parse(raw) as unknown
  } catch {
    return null
  }

  if (!isRecord(doc) || doc.version !== SESSION_VERSION) {
    return null
  }

  const token = doc.token
  const controlPlaneUrl = doc.control_plane_url
  const expiresAt = doc.expires_at
  const user = isRecord(doc.user) ? parseUser({ ...doc.user, idp: doc.user.idp }) : null
  const license = isRecord(doc.license) ? parseLicense(doc.license) : null

  if (
    typeof token !== 'string' ||
    !token ||
    typeof controlPlaneUrl !== 'string' ||
    typeof expiresAt !== 'string' ||
    !user
  ) {
    return null
  }

  return {
    version: SESSION_VERSION,
    control_plane_url: controlPlaneUrl,
    token,
    expires_at: expiresAt,
    user,
    license
  }
}

export class EnterpriseAuthService {
  private readonly sessionFile: string
  private readonly defaultControlPlaneUrl: string
  private readonly fetchImpl: FetchLike
  private readonly now: () => number
  private readonly timeoutMs: number

  constructor(options: ServiceOptions) {
    this.sessionFile = options.sessionFile
    this.defaultControlPlaneUrl = options.defaultControlPlaneUrl
    this.fetchImpl = options.fetchImpl ?? ((input, init) => fetch(input, init))
    this.now = options.now ?? (() => Date.now())
    this.timeoutMs = options.timeoutMs ?? REQUEST_TIMEOUT_MS
  }

  async login(payload: EnterpriseAuthLoginPayload): Promise<EnterpriseAuthLoginResult> {
    const org = typeof payload?.org === 'string' ? payload.org.trim() : ''
    const username = typeof payload?.username === 'string' ? payload.username.trim() : ''
    const password = typeof payload?.password === 'string' ? payload.password : ''

    if (!org || !username || !password) {
      return { ok: false, error: '请填写组织、用户名和密码' }
    }

    let base: string

    try {
      base = normalizeControlPlaneUrl(payload.controlPlaneUrl || this.defaultControlPlaneUrl)
    } catch (error) {
      return { ok: false, error: errorText(error) }
    }

    let issued: { status: number; body: unknown }

    try {
      issued = await this.request(base, 'POST', '/auth/local/login', { body: { org, username, password } })
    } catch (error) {
      return { ok: false, error: errorText(error) }
    }

    if (issued.status !== 200) {
      return { ok: false, error: detailFrom(issued.status, issued.body) }
    }

    const issuedBody = isRecord(issued.body) ? issued.body : null
    const token = issuedBody?.token
    const expiresAt = issuedBody?.expires_at

    if (typeof token !== 'string' || !token || typeof expiresAt !== 'string') {
      return { ok: false, error: '控制面返回了无效的登录响应' }
    }

    let me: { status: number; body: unknown }

    try {
      me = await this.request(base, 'GET', '/auth/me', { token })
    } catch (error) {
      return { ok: false, error: errorText(error) }
    }

    if (me.status !== 200) {
      return { ok: false, error: detailFrom(me.status, me.body) }
    }

    const user = parseUser(me.body)
    const license = parseLicense(isRecord(me.body) ? me.body.license : null)

    if (!user) {
      return { ok: false, error: '控制面返回了无效的用户信息' }
    }

    if (!license) {
      return { ok: false, error: '控制面未返回软件许可信息，请升级控制面' }
    }

    const session: StoredSession = {
      version: SESSION_VERSION,
      control_plane_url: base,
      token,
      expires_at: expiresAt,
      user,
      license
    }

    try {
      this.writeSession(session)
    } catch (error) {
      return { ok: false, error: `保存登录状态失败：${errorText(error)}` }
    }

    return {
      ok: true,
      status: {
        state: 'authenticated',
        controlPlaneUrl: base,
        expiresAt,
        user,
        license
      }
    }
  }

  async status(): Promise<EnterpriseAuthState> {
    const session = this.readSession()

    if (!session) {
      return { state: 'signed-out', controlPlaneUrl: this.defaultControlPlaneUrl, reason: 'signed_out' }
    }

    let response: { status: number; body: unknown }

    try {
      response = await this.request(session.control_plane_url, 'GET', '/auth/me', { token: session.token })
    } catch (error) {
      return {
        state: 'unavailable',
        controlPlaneUrl: session.control_plane_url,
        error: errorText(error)
      }
    }

    if (response.status === 401) {
      this.deleteSession()
      return {
        state: 'signed-out',
        controlPlaneUrl: session.control_plane_url,
        reason: 'session_expired'
      }
    }

    if (response.status !== 200) {
      return {
        state: 'unavailable',
        controlPlaneUrl: session.control_plane_url,
        error: detailFrom(response.status, response.body)
      }
    }

    const user = parseUser(response.body)

    if (!user) {
      return {
        state: 'unavailable',
        controlPlaneUrl: session.control_plane_url,
        error: '控制面返回了无效的用户信息'
      }
    }

    const license = parseLicense(isRecord(response.body) ? response.body.license : null)

    if (!license) {
      return {
        state: 'unavailable',
        controlPlaneUrl: session.control_plane_url,
        error: '控制面未返回软件许可信息，请升级控制面'
      }
    }

    let next: StoredSession = { ...session, user, license }

    // An expired license neither refreshes nor unlocks: keep the identity so the
    // desktop can explain the block, and let the backend reject the next refresh.
    if (license.phase !== 'expired' && this.shouldRefresh(session.expires_at)) {
      const refreshed = await this.refresh(session)

      if (refreshed === 'expired') {
        return {
          state: 'signed-out',
          controlPlaneUrl: session.control_plane_url,
          reason: 'session_expired'
        }
      }

      if (refreshed) {
        next = { ...next, token: refreshed.token, expires_at: refreshed.expiresAt }
      }
    }

    if (JSON.stringify(next) !== JSON.stringify(session)) {
      try {
        this.writeSession(next)
      } catch {
        // A failed best-effort update must not sign an otherwise valid user
        // out; the old file still holds a live token.
      }
    }

    return {
      state: 'authenticated',
      controlPlaneUrl: next.control_plane_url,
      expiresAt: next.expires_at,
      user: next.user,
      license: next.license ?? license
    }
  }

  async logout(): Promise<{ ok: boolean }> {
    const session = this.readSession()

    if (session) {
      try {
        await this.request(session.control_plane_url, 'POST', '/auth/logout', { token: session.token })
      } catch {
        // Local logout always succeeds: the local token is removed below even
        // when the control plane is offline; its session will expire on TTL.
      }
    }

    this.deleteSession()

    return { ok: true }
  }

  private shouldRefresh(expiresAt: string): boolean {
    const expiresMs = Date.parse(expiresAt)

    return Number.isFinite(expiresMs) && expiresMs - this.now() <= SESSION_REFRESH_WINDOW_MS
  }

  private async refresh(session: StoredSession): Promise<{ token: string; expiresAt: string } | 'expired' | null> {
    let response: { status: number; body: unknown }

    try {
      response = await this.request(session.control_plane_url, 'POST', '/auth/refresh', {
        token: session.token
      })
    } catch {
      return null
    }

    if (response.status === 401) {
      this.deleteSession()
      return 'expired'
    }

    if (response.status !== 200 || !isRecord(response.body)) {
      return null
    }

    const { token, expires_at } = response.body

    if (typeof token !== 'string' || !token || typeof expires_at !== 'string') {
      return null
    }

    return { token, expiresAt: expires_at }
  }

  private async request(
    base: string,
    method: 'GET' | 'POST',
    endpoint: string,
    options: { body?: unknown; token?: string } = {}
  ): Promise<{ status: number; body: unknown }> {
    const headers: Record<string, string> = { Accept: 'application/json' }

    if (options.token) {
      headers.Authorization = `Bearer ${options.token}`
    }

    let response: Response

    try {
      response = await this.fetchImpl(`${base}${endpoint}`, {
        method,
        headers: options.body === undefined ? headers : { ...headers, 'Content-Type': 'application/json' },
        body: options.body === undefined ? undefined : JSON.stringify(options.body),
        signal: AbortSignal.timeout(this.timeoutMs)
      })
    } catch (error) {
      throw new ControlPlaneUnavailable(`无法连接控制面：${errorText(error)}`)
    }

    let body: unknown = null

    try {
      const text = await response.text()
      body = text ? (JSON.parse(text) as unknown) : null
    } catch {
      body = null
    }

    return { status: response.status, body }
  }

  private readSession(): StoredSession | null {
    let raw: string

    try {
      raw = fs.readFileSync(this.sessionFile, 'utf8')
    } catch (error) {
      if ((error as NodeJS.ErrnoException).code === 'ENOENT') {
        return null
      }

      return null
    }

    return parseStoredSession(raw)
  }

  private writeSession(session: StoredSession): void {
    const dir = path.dirname(this.sessionFile)
    fs.mkdirSync(dir, { recursive: true, mode: 0o700 })

    const temp = `${this.sessionFile}.${process.pid}.${Date.now()}.tmp`

    try {
      fs.writeFileSync(temp, `${JSON.stringify(session)}\n`, { encoding: 'utf8', mode: 0o600 })
      fs.renameSync(temp, this.sessionFile)
      fs.chmodSync(this.sessionFile, 0o600)
    } catch (error) {
      try {
        fs.rmSync(temp, { force: true })
      } catch {
        // Ignore cleanup failure; the original error is the useful one.
      }
      throw error
    }
  }

  private deleteSession(): void {
    try {
      fs.rmSync(this.sessionFile, { force: true })
    } catch {
      // A session file the OS refuses to delete will fail the next status
      // check against the revoked token, so logout still ends in a gate.
    }
  }
}

export interface EnterpriseAuthIpcHooks {
  /** Runs after a successful login; failures never fail the login. */
  afterLogin?: () => Promise<unknown>
  /** Runs after logout; failures never fail the logout. */
  afterLogout?: () => Promise<unknown>
}

export function registerEnterpriseAuthIpc(
  ipc: Pick<IpcMain, 'handle'>,
  service: EnterpriseAuthService,
  hooks: EnterpriseAuthIpcHooks = {}
): void {
  ipc.handle('hermes:enterprise-auth:status', () => service.status())
  ipc.handle('hermes:enterprise-auth:login', async (_event, payload: EnterpriseAuthLoginPayload) => {
    const result = await service.login(payload)

    if (result.ok && hooks.afterLogin) {
      try {
        await hooks.afterLogin()
      } catch {
        // The signed-in session is already saved; a follow-up (model wiring)
        // that fails must not turn a good login into an error.
      }
    }

    return result
  })
  ipc.handle('hermes:enterprise-auth:logout', async () => {
    const result = await service.logout()

    if (hooks.afterLogout) {
      try {
        await hooks.afterLogout()
      } catch {
        // Logout already succeeded locally.
      }
    }

    return result
  })
}
