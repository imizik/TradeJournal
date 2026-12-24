/**
 * His own paper book (backend ``app/engine/paper_book.py``, docs/copilot-lab.md § Paper): the read, the orders and the
 * live P&L of a paper position from the desk's ticks. Paper only: nothing here places an order anywhere.
 */

import { apiUrl } from "@/lib/api";
import { tickFor, type DeskTicks } from "@/lib/deskTicks";
import type { Rule, RuleOutcome, RuleResult, RulesSplit } from "@/lib/tradingRules";
import type { GoalProgress, WeeklyGoals } from "@/lib/weeklyGoals";

export const PAPER_EVENT = "tradejournal:paper-changed";

/** Whose idea a paper order was: his own ticket, or Paper it on the copilot's, Radar's or the scanner's idea. */
export type PaperSource = "mine" | "copilot" | "radar" | "scanner";
export const PAPER_SOURCES: readonly PaperSource[] = ["mine", "copilot", "radar", "scanner"];
export const SOURCE_WORD: Record<PaperSource, string> = { mine: "Mine", copilot: "Copilot", radar: "Radar", scanner: "Scanner" };
export type PaperLeg = { quote: string; action: "buy" | "sell"; strike: number | null };
export type PaperMark = { per_share: number; value: number; pnl: number; pct: number | null; at: number } | null;
/** ``auto``: the switch closed it at the stop or target, not his own hand. */
export type PaperVerdict = { kind: "target" | "stop" | "early" | "expiry" | "none" | "unknown"; text: string; auto?: boolean };
export type PaperPosition = {
  id: string; symbol: string; instrument: "stock" | "option" | "spread"; option_type: "call" | "put" | null; expiry: string | null;
  label: string; bias: "long" | "short"; credit: boolean; width: number | null; multiplier: number; quantity: number; remaining: number;
  per_share: number; cash: number; basis: number; stock: number | null; note: string | null; stop: number | null; target: number | null;
  opened_at: number; status: "open" | "closed" | "expired"; closed_at: number | null; realized: number; legs: PaperLeg[];
  awaiting_close: boolean; mark?: PaperMark; verdict?: PaperVerdict;
  /** Open positions: the cut line per share of a call or put bought short-dated (``paper_cut_line.cut_of``), else null. */
  cut?: number | null;
  /** The option's own price at which it sells by itself (set before the buy), and whether it waits out the first hour. */
  exit_price?: number | null; exit_after_hour?: boolean | null;
  /** Whose idea it was (``mine`` for one recorded before sources) and the idea's id, if any. */
  source?: PaperSource; idea_id?: string | null;
  /** His own rules at the entry (null: entered before they were checked) and the outcome: followed, broken or unclear. */
  rules?: RuleResult[] | null; rules_outcome?: RuleOutcome | null;
  /** Open positions: the "Close automatically at stop/target" switch, when each level was touched, an automatic exit
   *  waiting for a fresh bid, and how many a working sell limit holds. */
  auto?: boolean; touched?: { stop?: number; target?: number }; exiting?: boolean; held?: number;
  exits?: { kind: "close" | "expire"; at: number; quantity: number; per_share: number; cash: number; pnl: number; stock: number | null }[];
};
export type PaperStats = {
  trades: number; pnl: number; win_rate: number | null; avg_win: number | null; avg_loss: number | null; largest_loss: number | null;
  curve: { day: string; pnl: number }[]; open_pnl?: number | null;
  /** Paper only: closed trades split by whose idea they were, in ``PAPER_SOURCES`` order. */
  by_source?: { source: PaperSource; trades: number; pnl: number; win_rate: number | null }[];
  /** Paper only: closed trades by whether his rules were followed at the entry. */
  rules?: RulesSplit;
};
/** A working day limit order: ``check`` is the minute's last look (its quote's time, the natural price then, or why
 *  it could not fill on it). */
export type PaperWorkingOrder = {
  id: string; side: "open" | "close"; symbol: string; instrument: "stock" | "option" | "spread"; label: string; multiplier: number;
  quantity: number; limit: number; pays: boolean; reserve: number; placed_at: number; expires_at: number; position: string | null;
  source?: PaperSource;
  check: { at: number; quoted_at: number | null; natural: number | null; issue: string | null } | null;
};
/** The paper challenge on the current run (backend engine/paper_challenge.py): equity at the backend's last fresh read,
 *  today's start, the limits, and a lock (opens refused until ``until``) or the run's result. */
export type PaperChallenge = {
  rules: { target_pct: number; daily_pct: number; max_dd_pct: number };
  starting_cash: number; target_equity: number; equity: number | null; prices_at: number | null; fresh: boolean; open_positions: number;
  start_of_day: number | null; today_pnl: number | null; daily_limit: number | null; peak: number; floor: number;
  to_target: number | null; to_floor: number | null;
  lock: null | { day: string; pnl: number; limit: number; until: number; equity: number; start_of_day: number };
  result: null | { kind: "pass" | "fail"; at: number; equity: number; pct: number; reason: string; next_run_at: number | null };
};
export type ChallengeRecord = { result: "passed" | "failed" | "abandoned" | "running"; at: number | null; pct: number | null };
export type PaperBook = {
  run: null | { id: string; number: number; starting_cash: number; started_at: number };
  default_cash?: number;
  account?: { cash: number; collateral: number; reserved?: number; buying_power: number; equity: number | null; pnl: number | null; unpriced: number; prices_at: number | null };
  positions?: PaperPosition[]; closed?: PaperPosition[]; orders?: PaperWorkingOrder[];
  score?: { paper: PaperStats; real: PaperStats; real_rules?: RulesSplit | null;
    /** This week (from Monday, New York; a weekend reads the week just ended): closed paper and real trades side by side. */
    week?: { monday: string; paper: PaperStats; real: PaperStats } };
  /** His own trading rules now. */
  my_rules?: Rule[];
  earlier: { number: number; started_at: number; ended_at: number; starting_cash: number; realized: number; trades: number; left_open: number;
    challenge?: ChallengeRecord | null }[];
  /** The paper challenge on this run, or null when it is a plain run. */
  challenge?: PaperChallenge | null;
  /** After a failed challenge: no new run of any kind until then. */
  cooldown_until?: number | null;
  market_open: boolean;
  /** The newest Friday paper review (backend engine/paper_review.py), shown until the next one. */
  review?: PaperReview | null;
  /** His weekly goals and this week's progress (backend engine/weekly_goals.py). */
  goals?: WeeklyGoals;
};
/** The paper account's value over time (backend ``engine/paper_equity.py``, ``GET /copilot/paper/equity``): one point a
 *  minute in the regular session. ``equity`` null: a held leg had no price (a gap, never a zero); ``stale``: its prices
 *  were older than the challenge's two minutes (drawn grey). ``base`` is what the range's change is measured from. */
export type EquityRange = "1D" | "1W" | "1M" | "ALL";
export type EquityPoint = { at: number; equity: number | null; prices_at: number | null; stale: boolean };
export type EquitySeries = { range: EquityRange; run: { id: string; started_at: number } | null; starting_cash: number | null;
  points: EquityPoint[];
  /** Always a point on live prices; ``exact`` false when it is not the range's natural start (label it with its time). */
  base: { value: number; at: number; exact: boolean } | null;
  /** 1D only: the New York day shown (the newest with points) and whether it is today. */
  day?: string; today?: boolean };
/** The copilot's weekly paper review: ``day`` the Friday it was written, ``monday`` its week. */
export type PaperReview = { day: string; monday: string; at: number; text: string; goals?: GoalProgress[] };

/** What the Paper button opens: shares, one call or put, or a vertical (the leg bought and the leg sold). */
export type PaperOrder =
  | { instrument: "stock"; symbol: string }
  | { instrument: "option"; symbol: string; option_type: "call" | "put"; expiry: string; strike: number }
  | { instrument: "spread"; symbol: string; option_type: "call" | "put"; expiry: string; long_strike: number; short_strike: number };
export type PaperFill = {
  label: string; quantity: number; per_share: number; cash: number; quoted_at: number; stock: number | null;
  legs: Record<string, { action: "buy" | "sell"; bid: number; ask: number; price: number }>;
  buying_power_after?: number; buying_power?: number; need_each?: number; pnl?: number; all?: boolean; position_id?: string;
  /** Buying a call or put under the ticket's rules: his cap on one contract and what he already has in it. */
  ticket?: PaperTicket | null;
};
export type PaperTicket = { cap: number; held: number };

/** The size cap on a buy costing ``each`` a contract: whether ``quantity`` goes over it, and the most that fits. */
export function overCap(ticket: PaperTicket | null | undefined, each: number | null | undefined, quantity: number): { over: boolean; most: number } {
  if (!ticket || !each || !(each > 0)) return { over: false, most: Infinity };
  return { over: ticket.held + each * quantity > ticket.cap + 0.005, most: Math.max(0, Math.floor((ticket.cap - ticket.held) / each + 1e-9)) };
}

/** The copilot's paper order card (backend ``app/ai/copilot_paper_draft.py``): drafted from his words, never filled until
 *  his tap. ``preview`` is the paper book's own preview at the draft (null with ``issue`` when there was no live price);
 *  ``picked`` says each part of the contract that was matched to a nearer listed one. */
export type PaperDraftPreview = {
  per_share: number; cash: number; quoted_at: number; stock: number | null; price?: number; side?: "ask" | "bid";
  buying_power?: number; buying_power_after?: number; pnl?: number; ticket?: PaperTicket | null;
};
export type PaperDraft = { symbol: string; label: string; multiplier: number; picked: string[]; preview: PaperDraftPreview | null; issue: string | null; made_at: number } & (
  | { action: "open"; instrument: "stock" | "option"; quantity: number; option_type?: "call" | "put"; expiry?: string; strike?: number;
      stop?: number; target?: number; idea: "mine" | "copilot" }
  | { action: "close" | "trim"; position_id: string; instrument: "stock" | "option" | "spread"; credit: boolean; held: number; quantity: number;
      remains: number; half?: boolean });

/** A draft's opening order as the Paper confirm takes it, or null for a close or trim. */
export function draftOrder(draft: PaperDraft): PaperOrder | null {
  if (draft.action !== "open") return null;
  if (draft.instrument === "stock") return { instrument: "stock", symbol: draft.symbol };
  return { instrument: "option", symbol: draft.symbol, option_type: draft.option_type!, expiry: draft.expiry!, strike: draft.strike! };
}

/** A preview read now, in the card's own shape. */
export function draftPreview(fill: PaperFill, closing: boolean): PaperDraftPreview {
  const legs = Object.values(fill.legs);
  return { per_share: fill.per_share, cash: fill.cash, quoted_at: fill.quoted_at, stock: fill.stock,
    ...(legs.length === 1 ? { price: legs[0].price, side: legs[0].action === "buy" ? "ask" as const : "bid" as const } : {}),
    ...(closing ? { pnl: fill.pnl } : { buying_power: fill.buying_power, buying_power_after: fill.buying_power_after, ticket: fill.ticket }) };
}

export class PaperRefused extends Error {
  constructor(message: string, readonly status: number) { super(message); }
}

async function post<T>(path: string, body: object, method: "POST" | "PATCH" = "POST"): Promise<T> {
  const response = await fetch(apiUrl(path), { method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  const reply = await response.json().catch(() => null);
  if (!response.ok) throw new PaperRefused(typeof reply?.detail === "string" ? reply.detail : `Request failed (${response.status}).`, response.status);
  return reply as T;
}

const changed = () => window.dispatchEvent(new Event(PAPER_EVENT));
/** One key per confirm: a retry of the same Fill on paper reuses it, so the server records one fill. */
export const orderKey = () => (crypto.randomUUID?.() ?? `${Date.now()}-${Math.random().toString(36).slice(2)}`).replace(/[^A-Za-z0-9_-]/g, "");

export async function startPaper(startingCash: number, reset = false, challenge = false): Promise<PaperBook> {
  const book = await post<PaperBook>("/copilot/paper/runs", { starting_cash: startingCash, reset, challenge });
  changed();
  return book;
}

type Levels = { note?: string | null; stop?: number | null; target?: number | null; exit_price?: number | null; exit_after_hour?: boolean; source?: PaperSource; idea_id?: string | null;
  rule_answers?: Record<string, boolean> };
export function previewOpen(order: PaperOrder, quantity: number) {
  return post<{ preview: PaperFill }>("/copilot/paper/orders", { action: "open", preview: true, ...order, quantity }).then(r => r.preview);
}
export async function fillOpen(order: PaperOrder, quantity: number, levels: Levels, key: string) {
  const reply = await post<{ filled: PaperFill | null }>("/copilot/paper/orders", { action: "open", ...order, quantity, ...levels, order_key: key });
  changed();
  return reply.filled;
}
export function previewClose(positionId: string, quantity: number) {
  return post<{ preview: PaperFill }>("/copilot/paper/orders", { action: "close", preview: true, position_id: positionId, quantity }).then(r => r.preview);
}
export async function fillClose(positionId: string, quantity: number, key: string) {
  const reply = await post<{ filled: PaperFill | null }>("/copilot/paper/orders", { action: "close", position_id: positionId, quantity, order_key: key });
  changed();
  return reply.filled;
}

/** A day limit order: it works until a fresh quote crosses it, the close or a cancel; ``filled`` when it crossed at once. */
export type PaperPlaced = { working: (PaperWorkingOrder & { buying_power_after: number }) | null; filled: PaperFill | null; duplicate?: boolean };
export async function placeLimitOpen(order: PaperOrder, quantity: number, limit: number, levels: Levels, key: string) {
  const reply = await post<PaperPlaced>("/copilot/paper/orders", { action: "open", order_type: "limit", limit_price: limit, ...order, quantity, ...levels, order_key: key });
  changed();
  return reply;
}
export async function placeLimitClose(positionId: string, quantity: number, limit: number, key: string) {
  const reply = await post<PaperPlaced>("/copilot/paper/orders", { action: "close", order_type: "limit", limit_price: limit, position_id: positionId, quantity, order_key: key });
  changed();
  return reply;
}
export async function cancelPaperOrder(orderId: string) {
  await post<{ canceled: string }>("/copilot/paper/orders/cancel", { order_id: orderId });
  changed();
}
export async function setPaperAuto(positionId: string, on: boolean) {
  await post<{ auto: boolean }>("/copilot/paper/auto", { position_id: positionId, on, order_key: orderKey() });
  changed();
}
/** Change an open paper position's stop, target (stock prices) or note after entry: only the fields named change, null
 *  clears one. Never a fill or a close by itself: the position's close-automatically switch still decides. */
export async function setPaperLevels(positionId: string, change: { stop?: number | null; target?: number | null; note?: string | null }) {
  const saved = await post<{ stop: number | null; target: number | null; note: string | null }>(
    `/copilot/paper/positions/${encodeURIComponent(positionId)}`, { ...change, order_key: orderKey() }, "PATCH");
  changed();
  return saved;
}

/** Whether a spread takes in a credit to open: a call spread buying the higher strike, a put spread buying the lower. */
export const isCredit = (order: PaperOrder) => order.instrument === "spread"
  && (order.option_type === "call" ? order.long_strike > order.short_strike : order.long_strike < order.short_strike);

/** A paper position's P&L at the desk's live prices (each leg's tick; a spread is the bought leg less the sold), by the
 *  server's own formula: worth × multiplier × held, plus the opening cash left (negative for a debit). The server's
 *  kept mark (greyed with its time) when a leg has no live tick; null when there is no price at all, never a zero. */
export function paperPnl(p: PaperPosition, ticks: DeskTicks, now = Date.now() / 1000):
  { pnl: number; pct: number | null; at: number; live: boolean; stale: boolean } | null {
  const live = p.legs.map(leg => tickFor(ticks, leg.quote, now));
  if (live.every(t => t)) {
    const per = p.legs.reduce((sum, leg, i) => sum + (leg.action === "buy" ? 1 : -1) * live[i]!.last, 0);
    const pnl = Math.round((per * p.multiplier * p.remaining + p.basis) * 100) / 100;
    return { pnl, pct: p.basis ? Math.round(pnl / Math.abs(p.basis) * 1000) / 10 : null, at: Math.min(...live.map(t => t!.at)), live: true,
      stale: live.some(t => t!.stale) };
  }
  if (!p.mark) return null;
  return { pnl: p.mark.pnl, pct: p.mark.pct, at: p.mark.at, live: false, stale: true };
}

/** The symbols the desk's ticker should price for these positions: each leg's quote and the underlying. */
export const paperSymbols = (positions: PaperPosition[] | undefined) => (positions ?? []).flatMap(p => [...p.legs.map(l => l.quote), p.symbol]);

/** The account's value at the desk's live prices: cash plus what each open position is worth (its P&L less the opening
 *  cash left), with the oldest price's time; the server's value (and its prices' time) when a position has no live
 *  price. Null when a position has no price at all. */
export function paperValue(book: PaperBook, ticks: DeskTicks, now = Date.now() / 1000): { value: number; at: number | null; stale: boolean } | null {
  const acct = book.account!;
  const each = (book.positions ?? []).map(p => ({ p, pnl: paperPnl(p, ticks, now) }));
  if (each.every(e => e.pnl?.live)) {
    const value = Math.round((acct.cash + each.reduce((sum, e) => sum + e.pnl!.pnl - e.p.basis, 0)) * 100) / 100;
    return { value, at: each.length ? Math.min(...each.map(e => e.pnl!.at)) : null, stale: each.some(e => e.pnl!.stale) };
  }
  return acct.equity == null ? null : { value: acct.equity, at: acct.prices_at, stale: true };
}

/** An idea's candidate contract (Radar's or the scanner's, ``paper_book.idea_contract``) as a paper order, or null. */
export function contractOrder(symbol: string, contract: { option_type: "call" | "put"; expiry: string; strike: number } | null | undefined): PaperOrder | null {
  return contract ? { instrument: "option", symbol, option_type: contract.option_type, expiry: contract.expiry, strike: contract.strike } : null;
}

const MONTHS = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"];
const iso = (y: number, m: number, d: number) => `${y}-${String(m).padStart(2, "0")}-${String(d).padStart(2, "0")}`;

/** The expiry a contract's words name ("2026-11-20", "11/20/26", "11/20", "Nov 20 '26", "Nov 20, 2026", "Nov 20"); a
 *  date with no year is its next one from ``today`` (YYYY-MM-DD, New York). With the words it was read from, or null when
 *  none (or not a real date). */
function expiryIn(text: string, today: string): { date: string; words: string } | null {
  const [ty, tm, td] = today.split("-").map(Number);
  const fill = (m: number, d: number, y: number | null) => {
    const year = y == null ? (m < tm || (m === tm && d < td) ? ty + 1 : ty) : y < 100 ? 2000 + y : y;
    const date = new Date(Date.UTC(year, m - 1, d));
    return date.getUTCMonth() === m - 1 && date.getUTCDate() === d ? iso(year, m, d) : null;
  };
  const found = (hit: RegExpMatchArray, date: string | null) => date ? { date, words: hit[0] } : null;
  let hit = text.match(/\b(\d{4})-(\d{2})-(\d{2})\b/);
  if (hit) return found(hit, fill(Number(hit[2]), Number(hit[3]), Number(hit[1])));
  hit = text.match(/\b(\d{1,2})\/(\d{1,2})(?:\/(\d{2}|\d{4}))?\b/);
  if (hit) return found(hit, fill(Number(hit[1]), Number(hit[2]), hit[3] ? Number(hit[3]) : null));
  // A year after the day only as '26 or 2026 (a bare "Nov 20 95 call" names the strike, not 2095).
  hit = text.match(/\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+(\d{1,2})(?:st|nd|rd|th)?\b(?:,?\s*(?:['’](\d{2})|(20\d{2}))\b)?/i);
  if (hit) { const year = hit[3] ?? hit[4]; return found(hit, fill(MONTHS.indexOf(hit[1].toLowerCase()) + 1, Number(hit[2]), year ? Number(year) : null)); }
  return null;
}

/**
 * A copilot plan's contract words as a paper order: one call or put, by strike ("95C", "$100 call") and expiry ("Nov 20
 * '26", "11/20"); the plan's own instrument decides call or put. Strict on purpose: words that could name a different
 * contract (a spread "95/100", a count "2 calls", any other number left over such as "at 100" or a delta) are refused
 * with the reason, so the button is never enabled on a guess. Returns the order, or why there is not enough to place one.
 */
export function planOrder(symbol: string, instrument: "stock" | "calls" | "puts", direction: "long" | "short", contract: string,
  today: string): { order: PaperOrder; why?: undefined } | { order: null; why: string } {
  if (instrument === "stock") {
    return direction === "long" ? { order: { instrument: "stock", symbol } }
      : { order: null, why: "Paper buys shares; it cannot short them." };
  }
  const words = contract.trim();
  if (!words) return { order: null, why: "No contract named: pick one from the Contract list to paper it." };
  const unclear = { order: null, why: `"${words}" does not name one strike and an expiry plainly: pick a contract from the Contract list to paper it.` } as const;
  const expiry = expiryIn(words, today);
  if (!expiry) return unclear;
  const rest = words.replace(expiry.words, " ");
  if (expiryIn(rest, today)) return unclear; // two dates ("Nov 21 5/10 C"): one may be a spread's strikes
  if (/\d\s*[cp]?\s*\/\s*\$?\d/i.test(rest)) return { order: null, why: `"${words}" names a spread: paper it from the Ticket or the Chain.` };
  // One strike, written "95C", "95 C", "$95 call" or "95 put" (a plural "2 calls" is a count, not a strike).
  const strikes = [...rest.matchAll(/(?<![\w.$])\$?(\d+(?:\.\d+)?)\s*(c|p|call|put)\b/gi)];
  if (strikes.length !== 1) return unclear;
  const [hit] = strikes;
  if (/\d/.test(rest.replace(hit[0], " "))) return unclear; // another number could be the strike
  const kind = hit[2].toLowerCase().startsWith("c") ? "call" : "put";
  const want = instrument === "calls" ? "call" : "put";
  if (kind !== want) return { order: null, why: `${words} is a ${kind}, but this plan buys ${instrument}.` };
  return { order: { instrument: "option", symbol, option_type: kind, expiry: expiry.date, strike: Number(hit[1]) } };
}

/** An order in his words for the confirm: "NBIS $100 Call 11/20/26", "NBIS 100/110 call spread 12/18/26", "NBIS shares". */
export function orderWords(order: PaperOrder): string {
  if (order.instrument === "stock") return `${order.symbol} shares`;
  const [y, m, d] = order.expiry.split("-").map(Number);
  const day = `${m}/${d}/${String(y % 100).padStart(2, "0")}`;
  if (order.instrument === "option") return `${order.symbol} $${order.strike} ${order.option_type === "call" ? "Call" : "Put"} ${day}`;
  return `${order.symbol} ${order.long_strike}/${order.short_strike} ${order.option_type} spread ${day}`;
}
