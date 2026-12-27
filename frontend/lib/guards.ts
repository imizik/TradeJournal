/**
 * The two guards of thesis v2 (Dec 2026), as the desk shows them on a held option. The phone pings come from the
 * backend (``fill_interrupts.next_day_size`` and the one-hour ``position_alerts`` alert); this is the same rule read from
 * the book row, so the strip and the book say what the ping says, before and after it fires. Facts only: no advice.
 *
 * - Size: more than the server's cap (``SIZE_GUARD_CAP``, else ``SIZE_CAP``) dollars of open cost in a long option that expires the next trading day,
 *   or in a short-dated one (3 calendar days or less to expiry, or expiring the next session) that was added to below cost
 *   (a lot bought under the average of the lots before it: "cut, don't add").
 * - Hour: a short-dated long option, bought today, one regular-session hour after the first
 *   buy (counted from 9:30 for a buy before the open), until the close; amber once the hour is up and it trades under its
 *   cut line. A position from an earlier session is past its hour: amber whenever it trades under its cut line (the
 *   phone's deep-red alert repeats then). The next trading day comes from the server's market calendar (``book.next_session``), so a holiday
 *   counts as the phone's ping counts it; the weekday count here is only a fallback.
 */
import { daysTo, type DeskBook } from "@/lib/desk";

export const SIZE_CAP = 1000;
const SHORT_DATED_DAYS = 3;
const OPEN_MINUTE = 9 * 60 + 30;
const HOUR = 60;
const CLOSE_MINUTE = 16 * 60;

/** The regular close on ``day`` (New York) as a minute of the day: the server's (``session_close``, early on a half day)
 * while the row was read that day, else the usual 16:00. A row from an earlier day has a next session that is here. */
export const closeOn = (book: DeskBook | undefined, day: string): number =>
  book?.next_session && book.next_session > day ? book.session_close ?? CLOSE_MINUTE : CLOSE_MINUTE;

/** New York wall-clock parts of an epoch-milliseconds moment. */
function nyParts(ms: number): { day: string; minute: number } {
  const parts = Object.fromEntries(new Intl.DateTimeFormat("en-US", {
    timeZone: "America/New_York", year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hourCycle: "h23",
  }).formatToParts(new Date(ms)).map(p => [p.type, p.value]));
  return { day: `${parts.year}-${parts.month}-${parts.day}`, minute: Number(parts.hour) * 60 + Number(parts.minute) };
}

/** Weekdays after ``day`` through ``expiry`` (holidays not known; the fallback without ``next_session``): 1 is the next trading day. */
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
  size: { cost: number; cap: number; open: number; sell: number; add?: boolean; when?: string } | null;
  /** The hour guard on a short-dated option bought today: ``waiting`` until ``at`` (New York, "10:34"; null when bought an earlier day), then ``up``;
   * ``under`` once the hour is up and it trades at or under its cut line. Null when the guard does not cover it. */
  hour: { state: "waiting" | "up" | "under"; at: string | null } | null;
};

/** Whole contracts to sell, oldest lots first, until what is left costs ``cap`` or less (``fill_interrupts.next_day_size``). */
export function fifoSell(lots: [number, number][], cost: number, cap: number): number {
  let sell = 0, left = cost;
  for (const [qty, price] of lots) {
    if (left - qty * price <= cap + 1e-9) {
      sell += price > 0 ? Math.min(Math.ceil((left - cap) / price - 1e-9), Math.ceil(qty - 1e-9)) : Math.ceil(qty - 1e-9);
      break;
    }
    sell += Math.ceil(qty - 1e-9);
    left -= qty * price;
  }
  return sell;
}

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
  // The server's next trading day knows holidays; the weekday count is the fallback for an older payload.
  const nextDay = book.next_session ? book.expiry === book.next_session : tradingDaysTo(book.expiry, now.day) === 1;
  if (book.size_cap != null && cap === SIZE_CAP) cap = book.size_cap;
  const days = daysTo(book.expiry, now.day);
  const short = days >= 0 && (days <= SHORT_DATED_DAYS || nextDay);  // ``fill_interrupts.short_dated``
  // First in, first out, as a sale closes them and the phone ping counts: the journal's lots when they still add up
  // to what is held (Robinhood may hold a size the journal has not seen yet), else one lot at the average cost.
  const whole = !!book.lots && !!terms && Math.abs(book.lots.reduce((n, [q]) => n + q, 0) - terms.quantity) < 1e-6;
  const added = whole && short && addedBelowCost(book.lots!);
  if (terms && terms.scale === 100 && (nextDay || added)) {
    const lots = whole ? book.lots! : [[terms.quantity, terms.cost] as [number, number]];
    const cost = lots.reduce((n, [q, p]) => n + q * p, 0);
    if (cost > cap + 1e-9 && terms.cost > 0) {
      const when = days === 0 ? "today's" : nextDay ? "tomorrow's"
        : `${new Date(`${book.expiry}T12:00:00Z`).toLocaleDateString("en-US", { weekday: "long", timeZone: "UTC" })}'s`;
      size = { cost, cap, open: terms.quantity, sell: fifoSell(lots, cost, cap), add: added, when };
    }
  }
  let hour: Guards["hour"] = null;
  const opened = book.opened_at ? Date.parse(book.opened_at) : NaN;
  if (Number.isFinite(opened) && short) {
    const first = nyParts(opened);
    if (first.day === now.day && now.minute < closeOn(book, now.day)) {  // after the close there is no hour left to watch
      const due = Math.max(first.minute, OPEN_MINUTE) + HOUR;
      hour = { state: now.minute < due ? "waiting" : pastCut ? "under" : "up", at: clock(due) };
    } else if (first.day < now.day && pastCut) {
      hour = { state: "under", at: null };  // held from an earlier session: long past the hour, under the cut
    }
  }
  return { held, size, hour };
}

/** Whether a later lot was bought under the average of the lots before it (``fill_interrupts.adds_to_loser``). Lots
 * are the open ones, oldest first: a lot already sold is gone, as the phone's rule judges what is still held. */
export function addedBelowCost(lots: [number, number][]): boolean {
  let qty = 0, cost = 0;
  for (const [q, p] of lots) {
    if (qty > 1e-9 && p < cost / qty - 1e-9) return true;
    qty += q;
    cost += q * p;
  }
  return false;
}

/** The size guard's words, as the ping says them. */
export function sizeWords(size: NonNullable<Guards["size"]>): string {
  const money = (v: number) => `$${Math.round(v).toLocaleString("en-US")}`;
  const sell = size.sell < size.open ? `sell ${size.sell} of ${size.open} to get under` : "sell it all to get under";
  return `${size.add ? "Cut, don't add: " : ""}${money(size.cost)} on ${size.when ?? "tomorrow's"} expiry, cap ${money(size.cap)}: ${sell}`;
}
