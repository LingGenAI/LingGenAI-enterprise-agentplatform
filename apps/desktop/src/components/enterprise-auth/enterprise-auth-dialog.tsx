import { useStore } from '@nanostores/react'
import { type FormEvent, type ReactNode, useState } from 'react'

import { BrandMark } from '@/components/brand-mark'
import { Button } from '@/components/ui/button'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle
} from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Loader2 } from '@/lib/icons'
import {
  $enterpriseAuth,
  $enterpriseAuthDialogOpen,
  closeEnterpriseAuthDialog,
  ENTERPRISE_AUTH_ORG_STORAGE_KEY,
  ENTERPRISE_AUTH_URL_STORAGE_KEY,
  enterpriseAuthBridge,
  friendlyEnterpriseAuthError,
  loginEnterpriseAuth,
  logoutEnterpriseAuth,
  refreshEnterpriseAuth
} from '@/store/enterprise-auth'

import type { EnterpriseAuthState } from '../../../electron/enterprise-auth-types'

import { EnterpriseLicenseInfo } from './enterprise-license-info'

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

interface EnterpriseLoginPanelProps {
  controlPlaneUrl: string
  unavailableError: string | null
  expired: boolean
}

function EnterpriseLoginPanel({ controlPlaneUrl, unavailableError, expired }: EnterpriseLoginPanelProps): ReactNode {
  const [org, setOrg] = useState(() => readStorage(ENTERPRISE_AUTH_ORG_STORAGE_KEY) || '默认组织')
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
    closeEnterpriseAuthDialog()
  }

  return (
    <>
      <DialogHeader>
        <div className="flex items-start gap-4">
          <BrandMark className="size-11 shrink-0" />
          <div className="min-w-0">
            <DialogTitle className="text-xl font-semibold tracking-tight">登录 {productName()}</DialogTitle>
            <DialogDescription className="mt-1.5 text-sm text-muted-foreground">
              使用企业控制面账号登录
            </DialogDescription>
          </div>
        </div>
      </DialogHeader>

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
              placeholder="http://127.0.0.1:18080/api"
              value={serverUrl}
            />
          </div>
        </details>

        {error ? (
          <p className="text-sm text-destructive" role="alert">
            {error}
          </p>
        ) : null}

        <Button className="w-full" disabled={busy} size="lg" type="submit">
          {busy ? <Loader2 className="animate-spin" /> : null}
          登录
        </Button>
      </form>

      <p className="mt-5 text-center text-xs text-muted-foreground">没有账号？请联系企业管理员在管理台创建。</p>
    </>
  )
}

function EnterpriseAccountPanel({
  auth
}: {
  auth: Extract<EnterpriseAuthState, { state: 'authenticated' }>
}): ReactNode {
  const [busy, setBusy] = useState(false)

  const signOut = async (): Promise<void> => {
    if (busy) {
      return
    }

    setBusy(true)

    try {
      await logoutEnterpriseAuth()
      closeEnterpriseAuthDialog()
    } finally {
      setBusy(false)
    }
  }

  return (
    <>
      <DialogHeader>
        <div className="flex items-start gap-4">
          <BrandMark className="size-11 shrink-0" />
          <div className="min-w-0">
            <DialogTitle className="text-xl font-semibold tracking-tight">企业账号</DialogTitle>
            <DialogDescription className="mt-1.5 text-sm text-muted-foreground">
              已登录企业控制面
            </DialogDescription>
          </div>
        </div>
      </DialogHeader>

      <div className="mt-6 grid gap-2 rounded-lg border border-(--ui-stroke-secondary) p-4">
        <p className="truncate text-sm font-medium">{auth.user.username}</p>
        <p className="text-xs text-muted-foreground">
          {auth.user.roles.length > 0 ? auth.user.roles.join(' · ') : '普通用户'}
        </p>
        <p className="break-all text-xs text-muted-foreground">{auth.controlPlaneUrl}</p>
        <p className="text-xs text-muted-foreground">
          会话有效期至 {new Date(auth.expiresAt).toLocaleString()}
        </p>
      </div>

      <div className="mt-4">
        <EnterpriseLicenseInfo license={auth.license} />
      </div>

      <div className="mt-5 flex items-center justify-end gap-2">
        <Button onClick={closeEnterpriseAuthDialog} type="button" variant="text">
          关闭
        </Button>
        <Button disabled={busy} onClick={() => void signOut()} type="button">
          {busy ? <Loader2 className="animate-spin" /> : null}
          退出登录
        </Button>
      </div>
    </>
  )
}

/** Main-window host for the enterprise control-plane login/account dialog. */
export function EnterpriseAuthDialog(): ReactNode {
  const auth = useStore($enterpriseAuth)
  const open = useStore($enterpriseAuthDialogOpen)

  if (!enterpriseAuthBridge()) {
    return null
  }

  return (
    <Dialog
      onOpenChange={nextOpen => {
        if (!nextOpen) {
          closeEnterpriseAuthDialog()
        }
      }}
      open={open}
    >
      <DialogContent
        onOpenAutoFocus={event => {
          if (auth.state === 'authenticated') {
            event.preventDefault()
          }
        }}
      >
        {auth.state === 'authenticated' ? (
          <EnterpriseAccountPanel auth={auth} />
        ) : auth.state === 'checking' ? (
          <>
            <DialogHeader>
              <DialogTitle>企业账号</DialogTitle>
              <DialogDescription>正在验证企业登录状态…</DialogDescription>
            </DialogHeader>
            <div className="mt-6 flex items-center gap-2 text-sm text-muted-foreground" role="status">
              <Loader2 className="size-4 animate-spin" />
              正在验证企业登录状态…
            </div>
          </>
        ) : (
          <EnterpriseLoginPanel
            controlPlaneUrl={auth.state === 'disabled' ? '' : auth.controlPlaneUrl}
            expired={auth.state === 'signed-out' && auth.reason === 'session_expired'}
            unavailableError={auth.state === 'unavailable' ? auth.error : null}
          />
        )}
      </DialogContent>
    </Dialog>
  )
}
