import { expect, test } from "@playwright/test";
import { closeOn, guardsFor, heldClock, sizeWords, tradingDaysTo } from "../lib/guards";
import type { DeskBook } from "../lib/desk";

// The two guards of thesis v2 as the desk reads them from a book row (lib/guards.ts): the size guard (over $1,000 of
// open cost on tomorrow's expiry) and the hour guard (a 0-3 DTE option bought today, one regular-session hour after the
// first buy). Pure: every number is invented.

const ny = (iso: string) => Date.parse(`${iso}-05:00`); // New York in December
const BOOK = (over: Partial<DeskBook>): DeskBook => ({
  usd: -820, pct: -34, expiry: "2026-12-08", days_held: 0, track: null, state: "no_plan", stop_pct: null,
  opened_at: "2026-12-07T10:12:00-05:00", tick: { quote: "NVDA261208C00190000", scale: 100, cost: 200, quantity: 12, sign: 1 },
  option: { side: "call", strike: 190, expiry: "2026-12-08", direction: "long", quantity: 12, multiplier: 100, cost: 200, greeks: null },
  ...over,
} as DeskBook);

test("trading days skip the weekend; held clock reads hours and minutes under a day", () => {
  expect(tradingDaysTo("2026-12-08", "2026-12-07")).toBe(1); // Monday to Tuesday
  expect(tradingDaysTo("2026-12-14", "2026-12-11")).toBe(1); // Friday to Monday
  expect(tradingDaysTo("2026-12-07", "2026-12-07")).toBe(0);
  expect(heldClock("2026-12-07T10:12:00-05:00", ny("2026-12-07T11:16:00"))).toBe("1h 04m");
  expect(heldClock("2026-12-07T10:12:00-05:00", ny("2026-12-07T10:30:00"))).toBe("18m");
  expect(heldClock("2026-12-05T10:12:00-05:00", ny("2026-12-07T10:30:00"))).toBeNull();
});

test("size guard: over the cap on tomorrow's expiry says how many to sell", () => {
  const g = guardsFor(BOOK({}), "NVDA 12/08/26 190C", ny("2026-12-07T10:20:00"), false);
  expect(g.size).toMatchObject({ cost: 2400, cap: 1000, open: 12, sell: 7 });
  expect(sizeWords(g.size!)).toBe("$2,400 on tomorrow's expiry, cap $1,000: sell 7 of 12 to get under");
  // Under the cap, a later expiry, or a stock: quiet.
  expect(guardsFor(BOOK({ tick: { quote: "x", scale: 100, cost: 200, quantity: 4, sign: 1 } }), "x", ny("2026-12-07T10:20:00"), false).size).toBeNull();
  expect(guardsFor(BOOK({ expiry: "2026-12-11" }), "x", ny("2026-12-07T10:20:00"), false).size).toBeNull();
  expect(guardsFor(BOOK({}), "stock", ny("2026-12-07T10:20:00"), false).size).toBeNull();
});

test("the server's next trading day and cap stand over the weekday count: a holiday between, and a $2,000 cap", () => {
  const at = ny("2026-12-07T10:20:00");
  // Wednesday's expiry from Monday, with Tuesday a holiday: the next session, so it is guarded.
  expect(guardsFor(BOOK({ expiry: "2026-12-09", next_session: "2026-12-09" }), "x", at, false).size).toMatchObject({ cost: 2400, cap: 1000, open: 12, sell: 7 });
  // Tomorrow's expiry when tomorrow is a holiday: not the next session, so quiet.
  expect(guardsFor(BOOK({ next_session: "2026-12-09" }), "x", at, false).size).toBeNull();
  expect(guardsFor(BOOK({ size_cap: 2000 }), "x", at, false).size).toMatchObject({ cost: 2400, cap: 2000, open: 12, sell: 2 });
});

test("size guard sells the oldest lots first, as a sale closes them, not by the average cost", () => {
  // $200 then $1,400: the average says sell 1, but FIFO sells the $200 lot first and leaves $1,400 open.
  const tick = { quote: "x", scale: 100, cost: 800, quantity: 2, sign: 1 as const };
  const at = ny("2026-12-07T10:20:00");
  expect(guardsFor(BOOK({ tick, lots: [[1, 200], [1, 1400]] }), "x", at, false).size).toMatchObject({ cost: 1600, cap: 1000, open: 2, sell: 2 });
  // Lots that no longer add up to what is held (Robinhood holds a size the journal has not seen): the average stands.
  expect(guardsFor(BOOK({ tick, lots: [[1, 200], [2, 1400]] }), "x", at, false).size).toMatchObject({ cost: 1600, cap: 1000, open: 2, sell: 1 });
});

test("hour guard: waiting until the hour mark, then up, amber under the cut line", () => {
  const book = BOOK({});
  expect(guardsFor(book, "x", ny("2026-12-07T10:40:00"), false).hour).toEqual({ state: "waiting", at: "11:12" });
  expect(guardsFor(book, "x", ny("2026-12-07T11:13:00"), false).hour).toEqual({ state: "up", at: "11:12" });
  expect(guardsFor(book, "x", ny("2026-12-07T11:13:00"), true).hour).toEqual({ state: "under", at: "11:12" });
  // Bought before the open: the hour counts from 9:30.
  expect(guardsFor(BOOK({ opened_at: "2026-12-07T09:05:00-05:00" }), "x", ny("2026-12-07T10:00:00"), false).hour?.at).toBe("10:30");
  // Bought another day: past the hour, so amber only under the cut line (the phone's deep-red alert repeats then).
  expect(guardsFor(BOOK({ opened_at: "2026-12-04T10:00:00-05:00" }), "x", ny("2026-12-07T11:13:00"), false).hour).toBeNull();
  expect(guardsFor(BOOK({ opened_at: "2026-12-04T10:00:00-05:00" }), "x", ny("2026-12-07T09:45:00"), true).hour).toEqual({ state: "under", at: "9:30" });
  // 4+ days to expiry: no hour guard.
  expect(guardsFor(BOOK({ expiry: "2026-12-18" }), "x", ny("2026-12-07T11:13:00"), false).hour).toBeNull();
  // Four days away but the next session (Thursday December 24 to Monday the 28th): it has the cut line, so the hour too.
  const holiday = BOOK({ opened_at: "2026-12-24T10:12:00-05:00", expiry: "2026-12-28", next_session: "2026-12-28", session_close: 780 });
  expect(guardsFor(holiday, "x", ny("2026-12-24T11:13:00"), true).hour).toEqual({ state: "under", at: "11:12" });
  expect(guardsFor({ ...holiday, expiry: "2026-12-29" }, "x", ny("2026-12-24T11:13:00"), true).hour).toBeNull();
  // After the close there is no hour left to watch.
  expect(guardsFor(book, "x", ny("2026-12-07T16:05:00"), true).hour).toBeNull();
  // A half day ends at the server's close: 13:05 is after it. A row still held from that day says nothing about the next.
  const half = BOOK({ session_close: 780, next_session: "2026-12-08" });
  expect(guardsFor(half, "x", ny("2026-12-07T13:05:00"), true).hour).toBeNull();
  expect([closeOn(half, "2026-12-07"), closeOn(half, "2026-12-08"), closeOn(BOOK({}), "2026-12-07")]).toEqual([780, 960, 960]);
});

test("cut, don't add: an add below cost on a 0-3 DTE option over the cap is guarded, whatever the expiry", () => {
  const at = ny("2026-12-07T10:20:00");
  // Today's expiry: $300 x4 then $150 x4 = $1,800 open, the second lot under the first's price.
  const tick = { quote: "x", scale: 100, cost: 225, quantity: 8, sign: 1 as const };
  const zero = BOOK({ expiry: "2026-12-07", tick, lots: [[4, 300], [4, 150]] });
  const g = guardsFor(zero, "x", at, false);
  expect(g.size).toEqual({ cost: 1800, cap: 1000, open: 8, sell: 3, add: true, when: "today's" });
  expect(sizeWords(g.size!)).toBe("Cut, don't add: $1,800 on today's expiry, cap $1,000: sell 3 of 8 to get under");
  // Thursday's expiry from Monday (3 days): named by its weekday.
  expect(guardsFor(BOOK({ expiry: "2026-12-10", tick, lots: [[4, 300], [4, 150]] }), "x", at, false).size?.when).toBe("Thursday's");
  // A big first buy on today's expiry, or adds at or above cost: not this rule.
  expect(guardsFor(BOOK({ expiry: "2026-12-07", tick, lots: [[8, 225]] }), "x", at, false).size).toBeNull();
  expect(guardsFor(BOOK({ expiry: "2026-12-07", tick, lots: [[4, 150], [4, 300]] }), "x", at, false).size).toBeNull();
  // Four days out: not short-dated.
  expect(guardsFor(BOOK({ expiry: "2026-12-11", tick, lots: [[4, 300], [4, 150]] }), "x", at, false).size).toBeNull();
});

test("a short option is never told to sell, even with no option terms on the row", () => {
  const short = BOOK({ option: null, tick: { quote: "x", scale: 100, cost: 200, quantity: 12, sign: -1 } });
  expect(guardsFor(short, "x", ny("2026-12-07T11:13:00"), true)).toMatchObject({ size: null, hour: null });
});
