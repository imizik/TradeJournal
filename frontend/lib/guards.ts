/**
 * The two guards of thesis v2 (Dec 2026), as the desk shows them on a held option. The phone pings come from the
 * backend (``fill_interrupts.next_day_size`` and the one-hour ``position_alerts`` alert); this is the same rule read from
 * the book row, so the strip and the book say what the ping says, before and after it fires. Facts only: no advice.
 *
 * - Size: more than ``SIZE_CAP`` dollars of open cost in a long option that expires the next trading day.
 * - Hour: a long option with 3 calendar days or less to expiry, bought today, one regular-session hour after the first
 *   buy (counted from 9:30 for a buy before the open), until the close; amber once the hour is up and it trades under its
 *   cut line. Market holidays are not known here (the backend's ping uses the calendar), so the size guard can miss a
 *   next trading day across a holiday on the desk while the phone still gets it.
 */
import { daysTo, type DeskBook } from "@/lib/desk";

export const SIZE_CAP = 1000;
const SHORT_DATED_DAYS = 3;
const OPEN_MINUTE = 9 * 60 + 30;
const HOUR = 60;
const CLOSE_MINUTE = 16 * 60;

/** New York wall-clock parts of an epoch-milliseconds moment. */
function nyParts(ms: number): { day: string; minute: number } {
  const parts = Object.fromEntries(new Intl.DateTimeFormat("en-US", {
    timeZone: "America/New_York", year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hourCycle: "h23",
  }).formatToParts(new Date(ms)).map(p => [p.type, p.value]));
  return { day: `${parts.year}-${parts.month}-${parts.day}`, minute: Number(parts.hour) * 60 + Number(parts.minute) };
}

/** Weekdays after ``day`` through ``expiry`` (holidays not known here): 1 is the next trading day. */
export function tradingDaysTo(expiry: string, day: string): number {
  const total = daysTo(expiry, day);
  if (total <= 0) return total;
  let count = 0;
  const start = Date.parse(`${day}T12:00:00Z`);
  for (let i = 1; i <= total; i++) {
    const weekday = new Date(start + i * 86_400_000).getUTCDay();
    if (weekday !== 0 && weekday !== 6) count++;
  }
  return count;
}

const clock = (minute: number) => {
  const h = Math.floor(minute / 60), m = minute % 60;
  return `${h > 12 ? h - 12 : h}:${String(m).padStart(2, "0")}`;
};

/** "1h 04m" or "12m": time since the first buy, under a day; null for a day or more (the row says days). */
export function heldClock(openedAt: string | null | undefined, nowMs: number): string | null {
  const at = openedAt ? Date.parse(openedAt) : NaN;
  if (!Number.isFinite(at) || nowMs < at) return null;
  const minutes = Math.floor((nowMs - at) / 60_000);
  if (minutes >= 24 * 60) return null;
  return minutes >= 60 ? `${Math.floor(minutes / 60)}h ${String(minutes % 60).padStart(2, "0")}m` : `${minutes}m`;
}

export type Guards = {
  /** Time since the first buy, under a day ("1h 04m"). */
  held: string | null;
  /** The size guard, when it is over the cap: open cost, the cap, open contracts and how many to sell to get under. */
  size: { cost: number; cap: number; open: number; sell: number } | null;
  /** The hour guard on a short-dated option bought today: ``waiting`` until ``at`` (New York, "10:34"), then ``up``;
   * ``under`` once the hour is up and it trades at or under its cut line. Null when the guard does not cover it. */
  hour: { state: "waiting" | "up" | "under"; at: string } | null;
};

/** What the two guards say about one held row now. ``pastCut`` is the row's cut-line test at the live price. */
export function guardsFor(book: DeskBook | undefined, instrument: string | null, nowMs: number, pastCut: boolean,
  cap: number = SIZE_CAP): Guards {
  const none: Guards = { held: null, size: null, hour: null };
  if (!book) return none;
  const held = heldClock(book.opened_at, nowMs);
  const option = instrument !== "stock" && !!book.expiry && book.option?.direction !== "short" && book.tick?.sign !== -1;
  if (!option || !book.expiry) return { ...none, held };
  const now = nyParts(nowMs);
  let size: Guards["size"] = null;
  const terms = book.tick;
  if (terms && terms.scale === 100 && tradingDaysTo(book.expiry, now.day) === 1) {
    const cost = terms.cost * terms.quantity;
    if (cost > cap + 1e-9 && terms.cost > 0) {
      const sell = Math.min(Math.ceil((cost - cap) / terms.cost - 1e-9), Math.ceil(terms.quantity - 1e-9));
      size = { cost, cap, open: terms.quantity, sell };
    }
  }
  let hour: Guards["hour"] = null;
  const opened = book.opened_at ? Date.parse(book.opened_at) : NaN;
  const days = daysTo(book.expiry, now.day);
  if (Number.isFinite(opened) && days >= 0 && days <= SHORT_DATED_DAYS) {
    const first = nyParts(opened);
    if (first.day === now.day && now.minute < CLOSE_MINUTE) {  // after the close there is no hour left to watch
      const due = Math.max(first.minute, OPEN_MINUTE) + HOUR;
      hour = { state: now.minute < due ? "waiting" : pastCut ? "under" : "up", at: clock(due) };
    }
  }
  return { held, size, hour };
}

/** The size guard's words, as the ping says them. */
export function sizeWords(size: NonNullable<Guards["size"]>): string {
  const money = (v: number) => `$${Math.round(v).toLocaleString("en-US")}`;
  const sell = size.sell < size.open ? `sell ${size.sell} of ${size.open} to get under` : "sell it all to get under";
  return `${money(size.cost)} on tomorrow's expiry, cap ${money(size.cap)}: ${sell}`;
}
