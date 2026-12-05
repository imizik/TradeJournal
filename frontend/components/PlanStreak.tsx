"use client";

import { useSyncExternalStore } from "react";
import { useAppAccess } from "@/components/AccessProvider";
import { apiUrl } from "@/lib/api";

/** The plan streak (GET /charts/captures/streak): the owner's latest entries planned before entry, newest first. */
export type PlanStreak = {
  show: boolean; since: number; tracking: boolean; current: number; best: number; pending: number;
  this_week: { planned: number; total: number; pending: number; start: number; entries: PlanStreakEntry[] };
  last_break: { contract: string; short: string; entry_time: number; reason: "no_plan" | "late" } | null;
};

/** One of this week's entries, oldest first: its trade, and the linked plan's capture when one is linked. */
export type PlanStreakEntry = {
  trade_id: string; contract: string; short: string; entry_time: number;
  state: "planned" | "late" | "unplanned" | "pending"; capture_id?: string;
};

export const REVIEW_WEEK = `/copilot-lab?${new URLSearchParams({ context: "Review my week" })}`;
const POLL_MS = 5 * 60_000;

// One shared read (the nav chip left the menu on December 5, 2026; the desk's This week still reads it): on mount, every five
// minutes while the tab is visible, and again when the window regains focus.
let streak: PlanStreak | null = null;
let timer: ReturnType<typeof setInterval> | null = null;
const listeners = new Set<() => void>();

async function refresh() {
  try {
    const response = await fetch(apiUrl("/charts/captures/streak"), { cache: "no-store" });
    if (!response.ok) return;
    streak = await response.json();
    listeners.forEach((listener) => listener());
  } catch { /* keep the last answer */ }
}

function onFocus() {
  if (!document.hidden) void refresh();
}

function subscribe(listener: () => void) {
  listeners.add(listener);
  if (listeners.size === 1) {
    void refresh();
    timer = setInterval(() => { if (!document.hidden) void refresh(); }, POLL_MS);
    window.addEventListener("focus", onFocus);
    document.addEventListener("visibilitychange", onFocus);
  }
  return () => {
    listeners.delete(listener);
    if (listeners.size === 0) {
      if (timer) clearInterval(timer);
      timer = null;
      window.removeEventListener("focus", onFocus);
      document.removeEventListener("visibilitychange", onFocus);
    }
  };
}

const noop = () => () => {};
const read = () => streak;
const none = () => null;

/** The shared plan streak read, the owner's only; null before the first answer. */
export function usePlanStreak(): PlanStreak | null {
  const { owner } = useAppAccess();
  return useSyncExternalStore(owner ? subscribe : noop, owner ? read : none, none);
}
