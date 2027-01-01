import { useCallback, useEffect, useState } from "react";
import {
  applyMotionPreference,
  readMotionPreference,
  writeMotionPreference,
  type MotionPreference,
} from "@/lib/motion-preference";

/**
 * React binding for the motion preference. Keeps one component local state in
 * sync with `<html data-motion>` so a toggle re-renders the picker and CSS
 * immediately gates animated icons/loading bars.
 */
export function useMotionPreference(): {
  preference: MotionPreference;
  setPreference: (next: MotionPreference) => void;
  enabled: boolean;
} {
  const [preference, setPreferenceState] = useState<MotionPreference>(readMotionPreference);
  const [enabled, setEnabled] = useState<boolean>(() => applyMotionPreference());

  useEffect(() => {
    const sync = () => {
      setPreferenceState(readMotionPreference());
      setEnabled(applyMotionPreference());
    };
    window.addEventListener("linggen:motion-change", sync);
    return () => window.removeEventListener("linggen:motion-change", sync);
  }, []);

  const setPreference = useCallback((next: MotionPreference) => {
    writeMotionPreference(next);
    setPreferenceState(next);
    setEnabled(applyMotionPreference(next));
    window.dispatchEvent(new Event("linggen:motion-change"));
  }, []);

  return { preference, setPreference, enabled };
}
