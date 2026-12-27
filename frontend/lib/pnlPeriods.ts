import type { Trade } from "@/lib/api";
import { mondayOf } from "@/lib/format";

/** One New York day's closed trades: ``[day, account, usd, closed, green]``, as ``GET /copilot/desk/pnl`` sends it. */
export type PnlDay = [day: string, account: string | null, usd: number, closed: number, green: number];
export const PNL_PERIODS = ["day", "week", "month", "year", "all"] as const;
export type PnlPeriod = (typeof PNL_PERIODS)[number];
export const PNL_LABEL: Record<PnlPeriod, string> = { day: "Today", week: "Week", month: "Month", year: "Year", all: "All" };

/** The calendar period's first New York date: this week from Monday, this month, this year. Empty for all time. */
export function pnlStart(period: PnlPeriod, today: string): string {
  if (period === "day") return today;
  if (period === "week") return mondayOf(today);
  if (period === "month") return `${today.slice(0, 7)}-01`;
  return period === "year" ? `${today.slice(0, 4)}-01-01` : "";
}

export function pnlSum(days: PnlDay[], period: PnlPeriod, today: string, account: string | null = null) {
  const start = pnlStart(period, today);
  const rows = days.filter(([day, who]) => day >= start && day <= today && (!account || who === account));
  return { usd: rows.reduce((sum, r) => sum + r[2], 0), closed: rows.reduce((sum, r) => sum + r[3], 0), green: rows.reduce((sum, r) => sum + r[4], 0) };
}

export type ClosedTrade = Trade & { realized_pnl: number; closed_at: string };
/** The trades that closed with a result, whole on the day they closed. */
export const closedTrades = (trades: Trade[]) => trades.filter((t): t is ClosedTrade => t.status !== "open" && t.closed_at != null && t.realized_pnl != null);

export type PnlBar = { key: string; label: string; title: string; usd: number; closed: number; href: string | null };
const utc = (day: string) => new Date(`${day}T12:00:00Z`);
const words = (day: string, options: Intl.DateTimeFormatOptions) => utc(day).toLocaleDateString("en-US", { timeZone: "UTC", ...options });

/** The period's bars: a bar a weekday for the week and month (days ahead stay empty), a bar a month for the year and all time. */
export function pnlBars(trades: ClosedTrade[], period: PnlPeriod, today: string): PnlBar[] {
  if (period === "day") return [];
  const byMonth = period === "year" || period === "all";
  const sums = new Map<string, { usd: number; closed: number }>();
  for (const trade of trades) {
    const key = trade.closed_at.slice(0, byMonth ? 7 : 10);
    const sum = sums.get(key) ?? { usd: 0, closed: 0 };
    sums.set(key, { usd: sum.usd + trade.realized_pnl, closed: sum.closed + 1 });
  }
  const keys: string[] = [];
  if (byMonth) {
    const first = period === "year" ? `${today.slice(0, 4)}-01` : [...sums.keys()].sort()[0] ?? today.slice(0, 7);
    const last = period === "year" ? `${today.slice(0, 4)}-12` : today.slice(0, 7);
    for (let [year, month] = first.split("-").map(Number); ; month += 1) {
      if (month > 12) { month = 1; year += 1; }
      const key = `${year}-${String(month).padStart(2, "0")}`;
      if (key > last) break;
      keys.push(key);
    }
  } else {
    const day = utc(pnlStart(period, today));
    const end = new Date(day);
    if (period === "week") end.setUTCDate(end.getUTCDate() + 6);
    else end.setUTCMonth(end.getUTCMonth() + 1, 0);
    for (; day <= end; day.setUTCDate(day.getUTCDate() + 1)) {
      const key = day.toISOString().slice(0, 10);
      if (day.getUTCDay() % 6 || sums.has(key)) keys.push(key);
    }
  }
  return keys.map(key => {
    const sum = sums.get(key) ?? { usd: 0, closed: 0 };
    return byMonth
      ? { key, ...sum, label: words(`${key}-01`, { month: "short" }), title: words(`${key}-01`, { month: "long", year: "numeric" }), href: null }
      : { key, ...sum, label: period === "week" ? words(key, { weekday: "short" }) : String(Number(key.slice(8))), title: words(key, { weekday: "short", month: "short", day: "numeric" }), href: sum.closed ? `/daily/${key}` : null };
  });
}

/** Win rate, average green and red trade, and profit factor (null without a red trade: nothing to divide by). */
export function pnlStats(trades: ClosedTrade[]) {
  const total = (list: ClosedTrade[]) => list.reduce((sum, t) => sum + t.realized_pnl, 0);
  const green = trades.filter(t => t.realized_pnl > 0), red = trades.filter(t => t.realized_pnl < 0);
  return { usd: total(trades), closed: trades.length, green: green.length, winRate: trades.length ? 100 * green.length / trades.length : null,
    avgGreen: green.length ? total(green) / green.length : null, avgRed: red.length ? total(red) / red.length : null,
    factor: red.length ? total(green) / -total(red) : null };
}
