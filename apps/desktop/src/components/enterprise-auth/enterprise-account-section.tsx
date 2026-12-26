import { useStore } from '@nanostores/react'
import { type ReactElement, useState } from 'react'

import { Button } from '@/components/ui/button'
import { Loader2 } from '@/lib/icons'
import {
  $enterpriseAuth,
  enterpriseAuthBridge,
  logoutEnterpriseAuth,
  openEnterpriseAuthDialog
} from '@/store/enterprise-auth'

import { EnterpriseLicenseInfo } from './enterprise-license-info'

/** Settings → About: the signed-in control-plane user and a way to switch accounts. */
export function EnterpriseAccountSection(): ReactElement | null {
  const auth = useStore($enterpriseAuth)
  const [busy, setBusy] = useState(false)

  if (!enterpriseAuthBridge() || auth.state === 'checking' || auth.state === 'disabled') {
    return null
  }

  if (auth.state !== 'authenticated') {
    return (
      <div className="mt-4 grid gap-3">
        <h2 className="text-sm font-semibold">企业账号与许可</h2>
        <div className="flex flex-wrap items-center justify-between gap-4 rounded-lg border border-(--ui-stroke-secondary) p-4">
          <div className="min-w-0">
            <p className="text-sm font-medium">未登录</p>
            <p className="mt-1 text-xs text-muted-foreground">
              登录企业账号并验证软件许可后可使用对话等功能。
            </p>
          </div>
          <Button onClick={() => openEnterpriseAuthDialog()} size="sm" variant="secondary">
            登录
          </Button>
        </div>
      </div>
    )
  }

  const signOut = async (): Promise<void> => {
    if (busy) {
      return
    }

    setBusy(true)

    try {
      await logoutEnterpriseAuth()
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="mt-4 grid gap-3">
      <h2 className="text-sm font-semibold">企业账号与许可</h2>
      <div className="flex flex-wrap items-center justify-between gap-4 rounded-lg border border-(--ui-stroke-secondary) p-4">
        <div className="min-w-0">
          <p className="truncate text-sm font-medium">{auth.user.username}</p>
          <p className="mt-1 text-xs text-muted-foreground">
            {auth.user.roles.length > 0 ? auth.user.roles.join(' · ') : '普通用户'} · {auth.controlPlaneUrl}
          </p>
        </div>
        <Button disabled={busy} onClick={() => void signOut()} size="sm" variant="secondary">
          {busy ? <Loader2 className="animate-spin" /> : null}
          退出登录
        </Button>
      </div>
      <EnterpriseLicenseInfo license={auth.license} />
    </div>
  )
}
