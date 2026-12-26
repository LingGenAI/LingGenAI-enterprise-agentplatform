import { useStore } from '@nanostores/react'
import { type ReactNode } from 'react'
import { useNavigate } from 'react-router'

import { SETTINGS_ROUTE } from '@/app/routes'
import { BrandMark } from '@/components/brand-mark'
import { Button } from '@/components/ui/button'
import { AlertTriangle, Loader2, LogIn, RefreshCw, Settings, ShieldCheck } from '@/lib/icons'
import {
  $enterpriseAuth,
  enterpriseAuthBridge,
  enterpriseLicenseAllowsChat,
  enterpriseLicenseDetail,
  openEnterpriseAuthDialog,
  refreshEnterpriseAuth
} from '@/store/enterprise-auth'

import { EnterpriseLicenseInfo } from './enterprise-license-info'

/**
 * Blocks the chat workspace until an enterprise session carries a usable license.
 * Settings, About and the login dialog stay reachable; only the conversation
 * surface (and its composer) is replaced, so the shell never becomes a dead end.
 * The renderer is the UX layer only — the control plane and quota proxy enforce
 * the same license on the server side.
 */
export function EnterpriseLicenseGate({ children }: { children: ReactNode }): ReactNode {
  const auth = useStore($enterpriseAuth)
  const navigate = useNavigate()

  if (!enterpriseAuthBridge()) {
    return <>{children}</>
  }

  if (auth.state === 'disabled') {
    return <>{children}</>
  }

  if (auth.state === 'authenticated' && enterpriseLicenseAllowsChat(auth.license)) {
    return <>{children}</>
  }

  const openSettings = (): void => {
    void navigate(SETTINGS_ROUTE)
  }

  let phase = 'unavailable'
  let title = '无法验证软件许可'
  let description = '暂时无法从企业控制面获取软件许可状态，请检查网络或稍后重试。'
  let icon = <AlertTriangle aria-hidden className="size-5" />
  let actions: ReactNode

  if (auth.state === 'checking') {
    phase = 'checking'
    title = '正在验证软件许可…'
    description = '正在向企业控制面确认当前账号与软件许可状态。'
    icon = <Loader2 aria-hidden className="size-5 animate-spin" />
    actions = null
  } else if (auth.state === 'signed-out') {
    phase = auth.reason === 'session_expired' ? 'session-expired' : 'signed-out'
    title = '需要登录企业账号'
    description =
      auth.reason === 'session_expired'
        ? '企业登录已过期，请重新登录以继续验证软件许可。'
        : '请先登录企业账号并验证软件许可，验证通过后即可开始对话。'
    icon = <LogIn aria-hidden className="size-5" />
    actions = (
      <>
        <Button onClick={() => openEnterpriseAuthDialog()} size="sm">
          <LogIn />
          登录企业账号
        </Button>
        <Button onClick={openSettings} size="sm" variant="secondary">
          <Settings />
          打开设置
        </Button>
      </>
    )
  } else if (auth.state === 'unavailable') {
    phase = 'unavailable'
    title = '无法验证软件许可'
    description = `未能连接企业控制面：${auth.error}`
    actions = (
      <>
        <Button onClick={() => void refreshEnterpriseAuth()} size="sm">
          <RefreshCw />
          重试
        </Button>
        <Button onClick={() => openEnterpriseAuthDialog()} size="sm" variant="secondary">
          <LogIn />
          登录企业账号
        </Button>
        <Button onClick={openSettings} size="sm" variant="text">
          打开设置
        </Button>
      </>
    )
  } else {
    phase = auth.license.phase
    title = auth.license.phase === 'expired' ? '软件许可已过期' : '软件许可不可用'
    description = enterpriseLicenseDetail(auth.license)
    icon = <ShieldCheck aria-hidden className="size-5" />
    actions = (
      <>
        <Button onClick={() => void refreshEnterpriseAuth()} size="sm">
          <RefreshCw />
          重新检查
        </Button>
        <Button onClick={() => openEnterpriseAuthDialog()} size="sm" variant="secondary">
          企业账号与许可
        </Button>
        <Button onClick={openSettings} size="sm" variant="text">
          打开设置
        </Button>
      </>
    )
  }

  return (
    <div
      className="flex h-full min-h-0 w-full items-center justify-center overflow-auto p-6"
      data-license-phase={auth.state === 'authenticated' ? auth.license.phase : undefined}
      data-slot="enterprise-license-gate"
      data-state={phase}
      data-testid="enterprise-license-gate"
    >
      <div className="w-full max-w-[520px] rounded-2xl border border-(--ui-stroke-secondary) bg-(--ui-bg-primary) p-6 shadow-sm">
        <div className="flex flex-col items-center gap-3 text-center">
          <div className="flex items-center gap-3">
            <BrandMark className="size-9 shrink-0" />
            <div className="flex size-9 items-center justify-center rounded-full border border-(--ui-stroke-secondary) bg-(--ui-bg-quaternary) text-muted-foreground">
              {icon}
            </div>
          </div>
          <div>
            <h1 className="text-lg font-semibold tracking-tight">{title}</h1>
            <p className="mt-2 text-sm break-words text-muted-foreground">{description}</p>
          </div>
        </div>

        {auth.state === 'authenticated' ? (
          <div className="mt-5">
            <EnterpriseLicenseInfo license={auth.license} />
          </div>
        ) : null}

        {actions ? <div className="mt-5 flex flex-wrap items-center justify-center gap-2">{actions}</div> : null}

        <p className="mt-4 text-center text-xs text-muted-foreground">
          {auth.state === 'checking'
            ? '请稍候'
            : '设置与账号页面仍可使用；对话功能需要有效的企业账号和软件许可。'}
        </p>
      </div>
    </div>
  )
}
