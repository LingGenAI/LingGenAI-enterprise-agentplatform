import { type ReactElement } from 'react'

import { enterpriseLicenseDetail, enterpriseLicenseLabel } from '@/store/enterprise-auth'

import type { EnterpriseLicense } from '../../../electron/enterprise-auth-types'

function badgeClass(license: EnterpriseLicense): string {
  if (license.phase === 'expired' || !license.usable) {
    return 'border-destructive/40 text-destructive'
  }

  if (license.phase === 'active') {
    return 'border-emerald-500/40 text-emerald-600 dark:text-emerald-400'
  }

  return 'border-amber-500/40 text-amber-600 dark:text-amber-400'
}

function expiryLine(license: EnterpriseLicense): string {
  if (license.phase === 'grace' || license.phase === 'expired') {
    const expired = license.expires_at ?? license.valid_until
    const grace = license.grace_until

    if (expired && grace && expired !== grace) {
      return `到期 ${expired} · 宽限期至 ${grace}`
    }
  }

  const validUntil = license.valid_until ?? license.grace_until

  return validUntil ? `有效期至 ${validUntil}` : '有效期未标注'
}

/** Read-only license summary shared by the account dialog and Settings → About. */
export function EnterpriseLicenseInfo({ license }: { license: EnterpriseLicense }): ReactElement {
  const edition = license.edition ?? null

  return (
    <div
      className="grid gap-3 rounded-lg border border-(--ui-stroke-secondary) p-4 text-left"
      data-license-phase={license.phase}
      data-slot="enterprise-license-info"
    >
      <div className="flex items-center justify-between gap-3">
        <div className="flex min-w-0 items-center gap-2">
          <span className="text-sm font-medium">软件许可</span>
          {edition ? <span className="truncate text-xs text-muted-foreground">{edition}</span> : null}
        </div>
        <span
          className={`shrink-0 rounded-full border px-2 py-0.5 text-[0.6875rem] font-medium ${badgeClass(license)}`}
        >
          {enterpriseLicenseLabel(license)}
        </span>
      </div>

      <p className="text-xs text-muted-foreground">{enterpriseLicenseDetail(license)}</p>

      <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 text-xs">
        <dt className="text-muted-foreground">有效期</dt>
        <dd>{expiryLine(license)}</dd>
        <dt className="text-muted-foreground">席位</dt>
        <dd>
          {license.active_users} / {license.seats}
        </dd>
        {license.customer ? (
          <>
            <dt className="text-muted-foreground">客户</dt>
            <dd className="break-all">{license.customer}</dd>
          </>
        ) : null}
        {license.serial_no ? (
          <>
            <dt className="text-muted-foreground">许可编号</dt>
            <dd className="break-all font-mono text-[0.6875rem]">{license.serial_no}</dd>
          </>
        ) : null}
      </dl>
    </div>
  )
}
