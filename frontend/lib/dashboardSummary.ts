import type { Trade } from "@/lib/api";

/** Journal timestamps are timezone-free ET wall clocks; compare their dates
 * directly, never reinterpret them in the browser or server's timezone. */
export function weekStart(today: string): string {
  const day = new Date(`${today}T12:00:00Z`);
  day.setUTCDate(day.getUTCDate() - (day.getUTCDay() + 6) % 7);
  return day.toISOString().slice(0, 10);
}

export function closedInPeriod(trades: Trade[], start: string, end: string) {
  const closed = trades.filter((trade) => trade.status !== "open" && trade.closed_at
    && trade.closed_at.slice(0, 10) >= start && trade.closed_at.slice(0, 10) <= end);
  const complete = closed.every((trade) => trade.realized_pnl != null && Number.isFinite(trade.realized_pnl));
  return { count: closed.length, pnl: complete ? closed.reduce((sum, trade) => sum + (trade.realized_pnl ?? 0), 0) : null };
}

export type Period = "1D" | "1W" | "1M" | "3M" | "YTD" | "1Y" | "ALL";

/** The first New York date a period ending ``today`` covers, null for all time. 1W is seven dates with today; 1M, 3M
 * and 1Y start the day after the same date back, held to that month's last day (Mar 31 back a month is Feb 28). */
export function periodStart(period: Period, today: string): string | null {
  if (period === "ALL") return null;
  if (period === "1D") return today;
  if (period === "YTD") return `${today.slice(0, 4)}-01-01`;
  const [year, month, day] = today.split("-").map(Number);
  if (period === "1W") return new Date(Date.UTC(year, month - 1, day - 6)).toISOString().slice(0, 10);
  const back = month - 1 - { "1M": 1, "3M": 3, "1Y": 12 }[period];
  const lastDay = new Date(Date.UTC(year, back + 1, 0)).getUTCDate();
  return new Date(Date.UTC(year, back, Math.min(day, lastDay) + 1)).toISOString().slice(0, 10);
}

/** What ``trade`` adds to ``day``'s realized P&L: all of it on the day it closed, nothing on the day it opened or
 * while it is open, as the dashboard and the review calendar count it. */
export function realizedOn(trade: Trade, day: string | null): number | null {
  return day != null && trade.status !== "open" && trade.closed_at?.slice(0, 10) === day ? trade.realized_pnl : null;
}

export function recentCloses(trades: Trade[]) {
  return trades.filter((trade) => trade.status !== "open")
    .sort((a, b) => (b.closed_at ?? "").localeCompare(a.closed_at ?? "") || a.id.localeCompare(b.id))
    .slice(0, 5);
}
