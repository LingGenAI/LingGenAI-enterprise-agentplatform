import { useStore } from '@nanostores/react'
import { type FormEvent, type ReactNode, useEffect, useState } from 'react'

import { BrandMark } from '@/components/brand-mark'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Loader2 } from '@/lib/icons'
import {
  $enterpriseAuth,
  ENTERPRISE_AUTH_ORG_STORAGE_KEY,
  ENTERPRISE_AUTH_URL_STORAGE_KEY,
  enterpriseAuthBridge,
  friendlyEnterpriseAuthError,
  loginEnterpriseAuth,
  refreshEnterpriseAuth
} from '@/store/enterprise-auth'

const AUTH_REFRESH_INTERVAL_MS = 60 * 1000

function readStorage(key: string): string {
  try {
    return window.localStorage.getItem(key) ?? ''
  } catch {
    return ''
  }
}

function writeStorage(key: string, value: string): void {
  try {
    window.localStorage.setItem(key, value)
  } catch {
    // Private/restricted renderer storage only loses the convenience prefill.
  }
}

function productName(): string {
  return window.hermesDesktop?.productDisplayName || 'LingGen Agent'
}

function AuthSplash(): ReactNode {
  return (
    <div className="fixed inset-0 z-50 flex flex-col items-center justify-center gap-4 bg-background p-6">
      <BrandMark className="size-12" />
      <div className="flex items-center gap-2 text-sm text-muted-foreground">
        <Loader2 className="animate-spin" />
        正在验证企业登录状态…
      </div>
    </div>
  )
}

interface EnterpriseLoginFormProps {
  controlPlaneUrl: string
  unavailableError: string | null
  expired: boolean
}

function EnterpriseLoginForm({ controlPlaneUrl, unavailableError, expired }: EnterpriseLoginFormProps): ReactNode {
  const [org, setOrg] = useState(() => readStorage(ENTERPRISE_AUTH_ORG_STORAGE_KEY))
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [serverUrl, setServerUrl] = useState(() => readStorage(ENTERPRISE_AUTH_URL_STORAGE_KEY) || controlPlaneUrl)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const submit = async (event: FormEvent<HTMLFormElement>): Promise<void> => {
    event.preventDefault()

    if (busy) {
      return
    }

    setError(null)
    setBusy(true)

    const result = await loginEnterpriseAuth({
      org: org.trim(),
      username: username.trim(),
      password,
      controlPlaneUrl: serverUrl.trim()
    })

    setBusy(false)

    if (!result.ok) {
      setError(friendlyEnterpriseAuthError(result.error))
      return
    }

    writeStorage(ENTERPRISE_AUTH_URL_STORAGE_KEY, result.status.controlPlaneUrl)
    writeStorage(ENTERPRISE_AUTH_ORG_STORAGE_KEY, org.trim())
  }

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center overflow-auto bg-background p-6">
      <div className="w-full max-w-md rounded-xl border border-(--ui-stroke-secondary) bg-card p-8 shadow-nous">
        <div className="flex items-start gap-4">
          <BrandMark className="size-11 shrink-0" />
          <div className="min-w-0">
            <h1 className="text-xl font-semibold tracking-tight">登录 {productName()}</h1>
            <p className="mt-1.5 text-sm text-muted-foreground">使用企业控制面账号登录</p>
          </div>
        </div>

        {expired && !error ? (
          <p className="mt-5 rounded-md border border-(--ui-stroke-secondary) px-3 py-2 text-xs text-muted-foreground">
            登录已过期，请重新登录。
          </p>
        ) : null}

        {unavailableError ? (
          <div className="mt-5 rounded-md border border-destructive/30 px-3 py-2 text-sm text-destructive" role="alert">
            <p>{unavailableError}</p>
            <Button
              className="mt-2"
              onClick={() => void refreshEnterpriseAuth()}
              size="sm"
              type="button"
              variant="secondary"
            >
              重试
            </Button>
          </div>
        ) : null}

        <form className="mt-6 grid gap-4" onSubmit={event => void submit(event)}>
          <div className="grid gap-1.5">
            <label className="text-xs font-medium text-muted-foreground" htmlFor="enterprise-auth-org">
              组织
            </label>
            <Input
              autoFocus
              disabled={busy}
              id="enterprise-auth-org"
              onChange={event => setOrg(event.target.value)}
              placeholder="组织名称"
              value={org}
            />
          </div>

          <div className="grid gap-1.5">
            <label className="text-xs font-medium text-muted-foreground" htmlFor="enterprise-auth-username">
              用户名
            </label>
            <Input
              autoComplete="username"
              disabled={busy}
              id="enterprise-auth-username"
              onChange={event => setUsername(event.target.value)}
              value={username}
            />
          </div>

          <div className="grid gap-1.5">
            <label className="text-xs font-medium text-muted-foreground" htmlFor="enterprise-auth-password">
              密码
            </label>
            <Input
              autoComplete="current-password"
              disabled={busy}
              id="enterprise-auth-password"
              onChange={event => setPassword(event.target.value)}
              type="password"
              value={password}
            />
          </div>

          <details className="text-xs text-muted-foreground">
            <summary className="cursor-pointer select-none">控制面服务器</summary>
            <div className="mt-2 grid gap-1.5">
              <label className="text-xs font-medium text-muted-foreground" htmlFor="enterprise-auth-server">
                控制面 API 地址
              </label>
              <Input
                disabled={busy}
                id="enterprise-auth-server"
                onChange={event => setServerUrl(event.target.value)}
                value={serverUrl}
              />
            </div>
          </details>

          {error ? (
            <p className="text-sm text-destructive" role="alert">
              {error}
            </p>
          ) : null}

          <Button disabled={busy} size="lg" type="submit">
            {busy ? <Loader2 className="animate-spin" /> : null}
            登录
          </Button>
        </form>

        <p className="mt-5 text-center text-xs text-muted-foreground">没有账号？请联系企业管理员在管理台创建。</p>
      </div>
    </div>
  )
}

/** Blocks the desktop workspace until a control-plane user signs in. */
export function EnterpriseAuthGate({ children }: { children: ReactNode }): ReactNode {
  const state = useStore($enterpriseAuth)
  const bridgeAvailable = Boolean(enterpriseAuthBridge())

  useEffect(() => {
    if (!bridgeAvailable) {
      return
    }

    void refreshEnterpriseAuth()

    const timer = window.setInterval(() => {
      void refreshEnterpriseAuth()
    }, AUTH_REFRESH_INTERVAL_MS)

    const onFocus = (): void => {
      void refreshEnterpriseAuth()
    }

    window.addEventListener('focus', onFocus)

    return () => {
      window.clearInterval(timer)
      window.removeEventListener('focus', onFocus)
    }
  }, [bridgeAvailable])

  // The browser Webapp host has no main-process credential store; auxiliary
  // windows (HUD, browser) never mount this gate either.
  if (!bridgeAvailable) {
    return children
  }

  if (state.state === 'authenticated') {
    return children
  }

  if (state.state === 'checking' || state.state === 'disabled') {
    return <AuthSplash />
  }

  return (
    <EnterpriseLoginForm
      controlPlaneUrl={state.controlPlaneUrl}
      expired={state.state === 'signed-out' && state.reason === 'session_expired'}
      unavailableError={state.state === 'unavailable' ? state.error : null}
    />
  )
}
