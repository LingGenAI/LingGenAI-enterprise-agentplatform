import fs from 'node:fs'
import os from 'node:os'
import path from 'node:path'

import { afterEach, describe, expect, it } from 'vitest'

import {
  EnterpriseAuthService,
  normalizeControlPlaneUrl,
  registerEnterpriseAuthIpc,
  SESSION_REFRESH_WINDOW_MS
} from './enterprise-auth'

const NOW = 1_800_000_000_000
const FUTURE = new Date(NOW + 8 * 60 * 60 * 1000).toISOString()
const DEFAULT_URL = 'http://127.0.0.1:18080/api'

interface RecordedCall {
  body: unknown
  headers: Record<string, string>
  method: string
  url: string
}

type Handler = (call: RecordedCall) => Response | Promise<Response>

const json = (status: number, body: unknown): Response =>
  new Response(JSON.stringify(body), { headers: { 'Content-Type': 'application/json' }, status })

const makeFetch = (handler: Handler) => {
  const calls: RecordedCall[] = []

  const impl = async (input: string, init?: RequestInit): Promise<Response> => {
    const headers = Object.fromEntries(
      Object.entries((init?.headers ?? {}) as Record<string, string>).map(([key, value]) => [key.toLowerCase(), value])
    )
    const call: RecordedCall = {
      body: typeof init?.body === 'string' ? JSON.parse(init.body) : undefined,
      headers,
      method: init?.method ?? 'GET',
      url: input
    }
    calls.push(call)

    return handler(call)
  }

  return { calls, impl }
}

const tempDirs: string[] = []

const makeService = (
  handler: Handler,
  options: { defaultControlPlaneUrl?: string } = {}
): { calls: RecordedCall[]; file: string; service: EnterpriseAuthService } => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'linggen-enterprise-auth-'))
  tempDirs.push(dir)
  const file = path.join(dir, 'enterprise-auth.json')
  const { calls, impl } = makeFetch(handler)
  const service = new EnterpriseAuthService({
    defaultControlPlaneUrl: options.defaultControlPlaneUrl ?? DEFAULT_URL,
    fetchImpl: impl,
    now: () => NOW,
    sessionFile: file
  })

  return { calls, file, service }
}

const license = {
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
}

const meBody = {
  license,
  org_id: 'org_1',
  roles: ['platform_admin'],
  session_id: 'session_1',
  user_id: 'user_1',
  username: 'admin',
  idp: 'local'
}

afterEach(() => {
  for (const dir of tempDirs.splice(0)) {
    fs.rmSync(dir, { force: true, recursive: true })
  }
})

describe('normalizeControlPlaneUrl', () => {
  it('normalizes trailing slashes and scheme-less host:port input', () => {
    expect(normalizeControlPlaneUrl(' http://127.0.0.1:18080/api/ ')).toBe(DEFAULT_URL)
    expect(normalizeControlPlaneUrl('127.0.0.1:18080/api')).toBe(DEFAULT_URL)
    expect(normalizeControlPlaneUrl('https://control.example.com/')).toBe('https://control.example.com')
  })

  it('rejects non-http schemes, credentials and query strings', () => {
    expect(() => normalizeControlPlaneUrl('ftp://control.example.com')).toThrow('http')
    expect(() => normalizeControlPlaneUrl('http://user:pass@control.example.com')).toThrow('用户名')
    expect(() => normalizeControlPlaneUrl('http://control.example.com?x=1')).toThrow('查询参数')
  })
})

describe('EnterpriseAuthService', () => {
  it('logs in with a control-plane user, persists the session owner-only and never exposes the token', async () => {
    const { calls, file, service } = makeService(call => {
      if (call.url === `${DEFAULT_URL}/auth/local/login`) {
        return json(200, { token: 'tok-secret-1', token_type: 'Bearer', expires_at: FUTURE, user_id: 'user_1' })
      }
      if (call.url === `${DEFAULT_URL}/auth/me`) {
        return json(200, meBody)
      }
      throw new Error(`unexpected ${call.url}`)
    })

    const login = await service.login({
      org: ' 默认组织 ',
      username: ' admin ',
      password: 'secret-with-space ',
      controlPlaneUrl: `${DEFAULT_URL}/`
    })

    expect(login.ok).toBe(true)
    expect(calls[0]).toMatchObject({
      body: { org: '默认组织', username: 'admin', password: 'secret-with-space ' },
      method: 'POST',
      url: `${DEFAULT_URL}/auth/local/login`
    })
    expect(calls[1]).toMatchObject({
      headers: { authorization: 'Bearer tok-secret-1' },
      method: 'GET',
      url: `${DEFAULT_URL}/auth/me`
    })

    if (!login.ok) {
      throw new Error('login failed')
    }

    expect(login.status).toEqual({
      controlPlaneUrl: DEFAULT_URL,
      expiresAt: FUTURE,
      license,
      state: 'authenticated',
      user: { idp: 'local', org_id: 'org_1', roles: ['platform_admin'], user_id: 'user_1', username: 'admin' }
    })

    const stored = JSON.parse(fs.readFileSync(file, 'utf8')) as Record<string, unknown>
    expect(stored.token).toBe('tok-secret-1')
    expect(stored.license).toEqual(license)
    expect(fs.statSync(file).mode & 0o777).toBe(0o600)

    const status = await service.status()
    expect(status.state).toBe('authenticated')
    expect(status.state === 'authenticated' && status.license.phase).toBe('trial')
    expect(JSON.stringify(status)).not.toContain('tok-secret-1')
  })

  it('maps a rejected password without writing a session', async () => {
    const { file, service } = makeService(() => json(401, { detail: 'invalid organization, username or password' }))

    expect(await service.login({ org: '默认组织', username: 'admin', password: 'wrong' })).toEqual({
      error: 'invalid organization, username or password',
      ok: false
    })
    expect(fs.existsSync(file)).toBe(false)
  })

  it('validates input before calling the control plane', async () => {
    const { calls, service } = makeService(() => json(200, {}))

    expect(await service.login({ org: ' ', username: 'admin', password: 'x' })).toEqual({
      error: '请填写组织、用户名和密码',
      ok: false
    })
    expect(
      await service.login({ org: '默认组织', username: 'admin', password: 'x', controlPlaneUrl: 'ftp://host' })
    ).toEqual({ error: '控制面地址必须以 http:// 或 https:// 开头', ok: false })
    expect(calls).toHaveLength(0)
  })

  it('drops an expired or revoked local session on the next status check', async () => {
    const { file, service } = makeService(() => json(401, { detail: 'unknown or expired session' }))
    fs.writeFileSync(
      file,
      JSON.stringify({
        control_plane_url: DEFAULT_URL,
        expires_at: FUTURE,
        token: 'tok-old',
        user: { idp: 'local', org_id: 'org_1', roles: [], user_id: 'user_1', username: 'admin' },
        version: 1
      }),
      { mode: 0o600 }
    )

    expect(await service.status()).toEqual({
      controlPlaneUrl: DEFAULT_URL,
      reason: 'session_expired',
      state: 'signed-out'
    })
    expect(fs.existsSync(file)).toBe(false)
  })

  it('reports an unreachable control plane and keeps the session for retry', async () => {
    const { file, service } = makeService(() => {
      throw new Error('connect ECONNREFUSED')
    })
    const session = {
      control_plane_url: DEFAULT_URL,
      expires_at: FUTURE,
      token: 'tok-1',
      user: { idp: 'local', org_id: 'org_1', roles: [], user_id: 'user_1', username: 'admin' },
      version: 1
    }
    fs.writeFileSync(file, JSON.stringify(session), { mode: 0o600 })

    const status = await service.status()

    expect(status.state).toBe('unavailable')
    expect(status.state === 'unavailable' && status.error).toContain('无法连接控制面')
    expect(fs.existsSync(file)).toBe(true)
  })

  it('rotates a session that is inside the refresh window', async () => {
    const nearExpiry = new Date(NOW + SESSION_REFRESH_WINDOW_MS - 1000).toISOString()
    const refreshedExpiry = new Date(NOW + 8 * 60 * 60 * 1000).toISOString()
    const { calls, file, service } = makeService(call => {
      if (call.url.endsWith('/auth/me')) {
        return json(200, meBody)
      }
      if (call.url.endsWith('/auth/refresh')) {
        return json(200, { token: 'tok-2', token_type: 'Bearer', expires_at: refreshedExpiry, user_id: 'user_1' })
      }
      throw new Error(`unexpected ${call.url}`)
    })
    fs.writeFileSync(
      file,
      JSON.stringify({
        control_plane_url: DEFAULT_URL,
        expires_at: nearExpiry,
        token: 'tok-1',
        user: { idp: 'local', org_id: 'org_1', roles: [], user_id: 'user_1', username: 'admin' },
        version: 1
      }),
      { mode: 0o600 }
    )

    const status = await service.status()

    expect(status.state).toBe('authenticated')
    expect(status.state === 'authenticated' && status.expiresAt).toBe(refreshedExpiry)
    expect(calls.map(call => call.url)).toEqual([`${DEFAULT_URL}/auth/me`, `${DEFAULT_URL}/auth/refresh`])
    expect((JSON.parse(fs.readFileSync(file, 'utf8')) as { token: string }).token).toBe('tok-2')
  })

  it('exposes an expired license for the gate without refreshing it', async () => {
    const nearExpiry = new Date(NOW + SESSION_REFRESH_WINDOW_MS - 1000).toISOString()
    const expiredLicense = {
      ...license,
      detail: '许可已过宽限期，登录与开通已停用',
      phase: 'expired',
      usable: false
    }
    const { calls, file, service } = makeService(call => {
      if (call.url.endsWith('/auth/me')) {
        return json(200, { ...meBody, license: expiredLicense })
      }
      throw new Error(`unexpected ${call.url}`)
    })
    fs.writeFileSync(
      file,
      JSON.stringify({
        control_plane_url: DEFAULT_URL,
        expires_at: nearExpiry,
        license,
        token: 'tok-1',
        user: { idp: 'local', org_id: 'org_1', roles: [], user_id: 'user_1', username: 'admin' },
        version: 1
      }),
      { mode: 0o600 }
    )

    const status = await service.status()

    expect(status.state).toBe('authenticated')
    expect(status.state === 'authenticated' && status.license).toEqual(expiredLicense)
    expect(calls.map(call => call.url)).toEqual([`${DEFAULT_URL}/auth/me`])
    expect((JSON.parse(fs.readFileSync(file, 'utf8')) as { license: { phase: string } }).license.phase).toBe(
      'expired'
    )
  })

  it('reports a control plane that does not return license information as unavailable', async () => {
    const { service, file } = makeService(call => {
      if (call.url.endsWith('/auth/me')) {
        return json(200, {
          org_id: 'org_1',
          roles: [],
          session_id: 'session_1',
          user_id: 'user_1',
          username: 'admin',
          idp: 'local'
        })
      }
      throw new Error(`unexpected ${call.url}`)
    })
    fs.writeFileSync(
      file,
      JSON.stringify({
        control_plane_url: DEFAULT_URL,
        expires_at: FUTURE,
        token: 'tok-1',
        user: { idp: 'local', org_id: 'org_1', roles: [], user_id: 'user_1', username: 'admin' },
        version: 1
      }),
      { mode: 0o600 }
    )

    const status = await service.status()

    expect(status.state).toBe('unavailable')
    expect(status.state === 'unavailable' && status.error).toContain('软件许可信息')
  })

  it('logs out locally even when the control plane is offline', async () => {
    const { calls, file, service } = makeService(call => {
      expect(call.url).toBe(`${DEFAULT_URL}/auth/logout`)
      throw new Error('offline')
    })
    fs.writeFileSync(
      file,
      JSON.stringify({
        control_plane_url: DEFAULT_URL,
        expires_at: FUTURE,
        token: 'tok-1',
        user: { idp: 'local', org_id: 'org_1', roles: [], user_id: 'user_1', username: 'admin' },
        version: 1
      }),
      { mode: 0o600 }
    )

    expect(await service.logout()).toEqual({ ok: true })
    expect(calls).toHaveLength(1)
    expect(fs.existsSync(file)).toBe(false)
  })

  it('registers status/login/logout IPC channels', () => {
    const { service } = makeService(() => json(200, {}))
    const channels: string[] = []
    const ipc = {
      handle: (channel: string) => {
        channels.push(channel)
      }
    }

    registerEnterpriseAuthIpc(ipc as never, service)
    expect(channels).toEqual([
      'hermes:enterprise-auth:status',
      'hermes:enterprise-auth:login',
      'hermes:enterprise-auth:logout'
    ])
  })

  it('runs the post-login hook only on success and keeps a failing hook from failing login', async () => {
    const { service } = makeService(call => {
      if (call.url === `${DEFAULT_URL}/auth/local/login`) {
        return json(200, { expires_at: FUTURE, token: 'tok-hook', token_type: 'Bearer', user_id: 'user_1' })
      }
      if (call.url === `${DEFAULT_URL}/auth/me`) {
        return json(200, meBody)
      }
      throw new Error(`unexpected ${call.url}`)
    })
    const handlers = new Map<string, (...args: never[]) => Promise<unknown>>()
    const ipc = {
      handle: (channel: string, handler: (...args: never[]) => Promise<unknown>) => {
        handlers.set(channel, handler)
      }
    }
    let hookCalls = 0
    registerEnterpriseAuthIpc(ipc as never, service, {
      afterLogin: async () => {
        hookCalls += 1
        throw new Error('model sync unavailable')
      }
    })
    const login = handlers.get('hermes:enterprise-auth:login') as never as (
      event: unknown,
      payload: Record<string, string>
    ) => Promise<{ ok: boolean }>

    expect(await login({}, { org: '默认组织', password: 'pw', username: 'admin' })).toMatchObject({ ok: true })
    expect(hookCalls).toBe(1)
    expect(await login({}, { org: '默认组织', password: '', username: 'admin' })).toMatchObject({ ok: false })
    expect(hookCalls).toBe(1)
  })
})
