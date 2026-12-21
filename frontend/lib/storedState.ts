"use client";

import { useCallback, useEffect, useState } from "react";

/**
 * A small layout choice kept in this browser's localStorage (the desk's seat, the folded copilot, Practice and lab).
 * Never account data: DeskMemory keeps that in memory only. The first render uses ``initial`` (the server cannot know
 * the stored value), then the stored one.
 */
export function useStoredState<T>(key: string, initial: T, allowed?: readonly T[]): [T, (value: T) => void] {
  const [value, setValue] = useState<T>(initial);
  useEffect(() => {
    let next = initial;
    try {
      const raw = window.localStorage.getItem(key);
      const parsed: unknown = raw != null ? JSON.parse(raw) : initial;
      // A value of another type, or one no longer offered (an old seat name), is the default.
      if (typeof parsed === typeof initial && parsed !== null && (!allowed || allowed.includes(parsed as T))) next = parsed as T;
    } catch { /* unreadable: keep the default */ }
    setValue(next); // eslint-disable-line react-hooks/set-state-in-effect -- read after hydration
  }, [key]); // eslint-disable-line react-hooks/exhaustive-deps -- initial and allowed are constants at each call
  const set = useCallback((next: T) => {
    setValue(next);
    try { window.localStorage.setItem(key, JSON.stringify(next)); } catch { /* storage off: this page only */ }
  }, [key]);
  return [value, set];
}
