/**
 * Motion preference for the LingGenAI shell (inspired by OpenBot's
 * Settings → Appearance → Motion): users can match the system, force motion
 * on, or turn decorative motion off. The OS `prefers-reduced-motion` signal
 * always wins, and the resolved value is published as `<html data-motion>` so
 * CSS can gate every animated icon/loading bar on one attribute.
 */

export type MotionPreference = "system" | "on" | "off";

export const MOTION_STORAGE_KEY = "linggen-motion";

const REDUCED_MOTION_QUERY = "(prefers-reduced-motion: reduce)";

export function isMotionPreference(value: unknown): value is MotionPreference {
  return value === "system" || value === "on" || value === "off";
}

/** Stored preference, defaulting to "system" when unavailable or invalid. */
export function readMotionPreference(): MotionPreference {
  try {
    const raw = localStorage.getItem(MOTION_STORAGE_KEY);
    if (isMotionPreference(raw)) return raw;
  } catch {
    /* localStorage may be unavailable (private browsing, SSR) */
  }
  return "system";
}

/** True when the OS asks for reduced motion. Never throws. */
export function systemPrefersReducedMotion(): boolean {
  try {
    if (typeof window === "undefined" || typeof window.matchMedia !== "function") {
      return false;
    }
    return window.matchMedia(REDUCED_MOTION_QUERY).matches;
  } catch {
    return false;
  }
}

/**
 * Resolve whether decorative motion may run. `system` reduced-motion wins over
 * an explicit "on" so accessibility is never overridden by a stored setting.
 */
export function resolveMotionEnabled(
  preference: MotionPreference,
  systemReduced: boolean,
): boolean {
  if (preference === "off") return false;
  if (systemReduced) return false;
  return true;
}

/** Publish the resolved state onto `<html data-motion="on|off">`. */
export function applyMotionPreference(
  preference: MotionPreference = readMotionPreference(),
): boolean {
  const enabled = resolveMotionEnabled(preference, systemPrefersReducedMotion());
  if (typeof document !== "undefined") {
    document.documentElement.dataset.motion = enabled ? "on" : "off";
  }
  return enabled;
}

/** Persist a preference and apply it immediately. */
export function writeMotionPreference(preference: MotionPreference): void {
  try {
    localStorage.setItem(MOTION_STORAGE_KEY, preference);
  } catch {
    /* storage unavailable — apply for this session only */
  }
  applyMotionPreference(preference);
}

/**
 * Apply the stored preference and follow live OS changes while `system` is
 * selected. Returns a cleanup that detaches the media-query listener.
 */
export function initMotionPreference(): () => void {
  applyMotionPreference();
  if (typeof window === "undefined" || typeof window.matchMedia !== "function") {
    return () => {};
  }
  const media = window.matchMedia(REDUCED_MOTION_QUERY);
  const onChange = () => applyMotionPreference();
  try {
    media.addEventListener("change", onChange);
    return () => media.removeEventListener("change", onChange);
  } catch {
    // Older engines only expose addListener/removeListener.
    media.addListener(onChange);
    return () => media.removeListener(onChange);
  }
}
