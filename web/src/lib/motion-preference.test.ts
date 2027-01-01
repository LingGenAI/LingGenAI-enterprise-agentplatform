// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  MOTION_STORAGE_KEY,
  applyMotionPreference,
  initMotionPreference,
  isMotionPreference,
  readMotionPreference,
  resolveMotionEnabled,
  writeMotionPreference,
} from "./motion-preference";

function stubMatchMedia(matches: boolean) {
  const listeners: Array<() => void> = [];
  const media = {
    matches,
    addEventListener: (_: string, cb: () => void) => listeners.push(cb),
    removeEventListener: vi.fn(),
    addListener: (cb: () => void) => listeners.push(cb),
    removeListener: vi.fn(),
  };
  vi.stubGlobal("matchMedia", vi.fn(() => media));
  return {
    media,
    setMatches(next: boolean) {
      media.matches = next;
      listeners.forEach((cb) => cb());
    },
  };
}

describe("motion-preference", () => {
  beforeEach(() => {
    localStorage.clear();
    delete document.documentElement.dataset.motion;
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    localStorage.clear();
    delete document.documentElement.dataset.motion;
  });

  it("accepts only the three known preferences", () => {
    expect(isMotionPreference("system")).toBe(true);
    expect(isMotionPreference("on")).toBe(true);
    expect(isMotionPreference("off")).toBe(true);
    expect(isMotionPreference("maybe")).toBe(false);
    expect(isMotionPreference(null)).toBe(false);
  });

  it("defaults to system when nothing is stored", () => {
    expect(readMotionPreference()).toBe("system");
  });

  it("reads a stored preference and ignores invalid values", () => {
    localStorage.setItem(MOTION_STORAGE_KEY, "off");
    expect(readMotionPreference()).toBe("off");
    localStorage.setItem(MOTION_STORAGE_KEY, "bogus");
    expect(readMotionPreference()).toBe("system");
  });

  it("system reduced-motion wins over an explicit on", () => {
    expect(resolveMotionEnabled("on", true)).toBe(false);
    expect(resolveMotionEnabled("on", false)).toBe(true);
    expect(resolveMotionEnabled("off", false)).toBe(false);
    expect(resolveMotionEnabled("system", false)).toBe(true);
    expect(resolveMotionEnabled("system", true)).toBe(false);
  });

  it("publishes the resolved state on <html data-motion>", () => {
    localStorage.setItem(MOTION_STORAGE_KEY, "off");
    stubMatchMedia(false);
    applyMotionPreference();
    expect(document.documentElement.dataset.motion).toBe("off");

    localStorage.setItem(MOTION_STORAGE_KEY, "on");
    expect(applyMotionPreference()).toBe(true);
    expect(document.documentElement.dataset.motion).toBe("on");
  });

  it("writeMotionPreference persists and applies", () => {
    stubMatchMedia(false);
    writeMotionPreference("off");
    expect(localStorage.getItem(MOTION_STORAGE_KEY)).toBe("off");
    expect(document.documentElement.dataset.motion).toBe("off");
  });

  it("initMotionPreference follows live OS reduced-motion changes", () => {
    const { setMatches } = stubMatchMedia(false);
    const cleanup = initMotionPreference();
    expect(document.documentElement.dataset.motion).toBe("on");
    setMatches(true);
    expect(document.documentElement.dataset.motion).toBe("off");
    cleanup();
  });
});
