/**
 * Product-layer capability switches for the web dashboard.
 *
 * Mirrors `apps/desktop/src/brand/product-features.ts`: the enterprise build
 * runs on Hermes' data plane but does not sign people in to Nous Portal or sell
 * Nous subscriptions. Each flag turns one upstream surface off without deleting
 * the upstream code, so an upgrade only re-applies this file.
 */
export const PRODUCT_FEATURES = Object.freeze({
  /** The Nous Portal status and subscription card on the System page. */
  nousPortal: false
} as const)

export type ProductFeature = keyof typeof PRODUCT_FEATURES

/** True when this build shows Nous Portal account and subscription surfaces. */
export const nousPortalEnabled = PRODUCT_FEATURES.nousPortal
