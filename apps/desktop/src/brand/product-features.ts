/**
 * Product-layer capability switches.
 *
 * The enterprise build runs on Hermes' data plane but does not sign people in
 * to Nous Portal, rent Nous cloud machines, or sell Nous subscriptions. Each
 * flag turns one upstream surface off; upstream source stays intact, so an
 * upgrade only re-applies this file. `branding/brand.yaml` is the human
 * inventory of these decisions — keep the two in sync.
 */
export const PRODUCT_FEATURES = Object.freeze({
  /** Featured "Nous Portal" sign-in row in onboarding and Settings → Providers. */
  nousPortalSignIn: false,
  /** Settings → Billing (Nous subscription plans and payment). */
  nousBilling: false,
  /** Gateway settings → Nous cloud machines. */
  nousCloudMachines: false
} as const)

export type ProductFeature = keyof typeof PRODUCT_FEATURES

/** True when this build offers Nous' own sign-in surface. */
export const nousSignInEnabled = PRODUCT_FEATURES.nousPortalSignIn

/** True when this build sells Nous subscription plans (Settings → Billing). */
export const nousBillingEnabled = PRODUCT_FEATURES.nousBilling

/** True when this build offers Nous-hosted cloud machines. */
export const nousCloudMachinesEnabled = PRODUCT_FEATURES.nousCloudMachines
