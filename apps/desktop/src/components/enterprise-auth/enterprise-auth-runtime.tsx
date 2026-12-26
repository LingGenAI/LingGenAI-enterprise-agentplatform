import { useEffect } from 'react'

import {
  $enterpriseAuth,
  enterpriseAuthBridge,
  openEnterpriseAuthDialog,
  refreshEnterpriseAuth
} from '@/store/enterprise-auth'

const AUTH_REFRESH_INTERVAL_MS = 60 * 1000

/**
 * Keeps the renderer's session mirror in sync with the main-process credential
 * store and reopens the login dialog when a previously signed-in session expires.
 * Renders nothing.
 */
export function EnterpriseAuthRuntime(): null {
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

  useEffect(() => {
    if (!bridgeAvailable) {
      return
    }

    let previous = $enterpriseAuth.get()
    const stop = $enterpriseAuth.subscribe(next => {
      if (
        previous.state === 'authenticated' &&
        next.state === 'signed-out' &&
        next.reason === 'session_expired'
      ) {
        openEnterpriseAuthDialog()
      }

      previous = next
    })

    return stop
  }, [bridgeAvailable])

  return null
}
