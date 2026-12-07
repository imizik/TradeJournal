"use client";

import { useCallback, useEffect, useState } from "react";

/**
 * A small layout choice kept in this browser's localStorage (the desk's seat, the folded copilot, Practice and lab).
 * Never account data: DeskMemory keeps that in memory only. The first render uses ``initial`` (the server cannot know
 * the stored value), then the stored one.
 */
export function useStoredState<T>(key: string, initial: T): [T, (value: T) => void] {
  const [value, setValue] = useState<T>(initial);
  useEffect(() => {
    try {
      const raw = window.localStorage.getItem(key);
      if (raw != null) setValue(JSON.parse(raw) as T); // eslint-disable-line react-hooks/set-state-in-effect -- read after hydration
    } catch { /* unreadable: keep the default */ }
  }, [key]);
  const set = useCallback((next: T) => {
    setValue(next);
    try { window.localStorage.setItem(key, JSON.stringify(next)); } catch { /* storage off: this page only */ }
  }, [key]);
  return [value, set];
}
