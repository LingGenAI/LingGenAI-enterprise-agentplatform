import { useStore } from '@nanostores/react'

import { Codicon } from '@/components/ui/codicon'
import { Tip } from '@/components/ui/tooltip'
import { useI18n } from '@/i18n'
import {
  $enterpriseAuth,
  enterpriseAuthBridge,
  openEnterpriseAuthDialog
} from '@/store/enterprise-auth'
import { $globalNavEffectiveWidth, globalNavProgress } from '@/store/global-nav'

import { $widthClass } from './breakpoints'

/**
 * The enterprise control-plane account row in the redesigned rail's foot.
 * Mirrors Hermes' standing Sign in row: signed out it reads "登录" and opens
 * the control-plane login dialog; signed in it shows the account name and
 * opens the account/logout dialog.
 */
export function PortalEnterpriseAuth() {
  const { t } = useI18n()
  const auth = useStore($enterpriseAuth)
  const width = useStore($globalNavEffectiveWidth)
  const compact = useStore($widthClass) === 'compact'
  const collapsed = globalNavProgress(width) === 0 || compact

  if (!enterpriseAuthBridge() || auth.state === 'checking' || auth.state === 'disabled') {
    return null
  }

  const signedIn = auth.state === 'authenticated'
  const label = signedIn ? auth.user.username : t.freeTier.signIn
  const ariaLabel = signedIn ? `企业账号：${auth.user.username}` : t.freeTier.signIn
  const tipLabel = signedIn ? `${auth.user.username} · 企业账号` : t.freeTier.signIn

  return (
    <Tip disabled={!collapsed} label={tipLabel} placement="left-rail">
      <button
        aria-label={ariaLabel}
        className="portal-nav-row"
        data-slot="global-nav-enterprise-auth"
        onClick={() => openEnterpriseAuthDialog()}
        type="button"
      >
        <span aria-hidden className="portal-nav-row-icon">
          <Codicon name="account" />
        </span>
        <span className="portal-nav-row-label">{label}</span>
      </button>
    </Tip>
  )
}
