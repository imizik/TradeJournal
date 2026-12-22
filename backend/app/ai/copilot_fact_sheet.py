"""One symbol's facts on one page, for a deep read (the copilot's ``get_fact_sheet``; docs/copilot-lab.md § Fact sheet).

A turn has four rounds and eight tool calls. Reading price, tape, options, catalysts, peers, the owner's record and his
position one tool at a time spends them before the model can think, so this reads them side by side and hands back
the numbers that decide a short-dated trade, each with where it came from:

- **price**: last, day change, open against the prior close (the gap), the day's range; off hours, the extended move;
- **volume**: the regular session's time-of-day relative volume, or before the open the pre-market's volume so far
  against the same minutes of the five sessions before (``copilot_extended.premarket_pace``);
- **tape**: VWAP and the distance to it, the nearest level each side, the ATR;
- **implied move**: the at-the-money straddle for the nearest expiration and the nearest Friday, with each leg's
  spread as a share of its mid (what a round trip costs before the stock moves);
- **catalysts**: ``get_catalysts`` counted, its newest primary item (filing or halt) and newest headline, its note;
- **peers and market**: how many peers are up, the leader and laggard, SPY and QQQ;
- **record**: the owner's closed trades in the symbol (win rate, P&L, cut-rule breaks, best setup, worst mistake);
- **like now**: his closed long calls and puts on every ticker whose first entry came at this time of day and on this
  side of VWAP (from the price at each fill, ``FillMarketContext``), split by days to expiry: his base rate for the
  entry he is weighing. Before the open and after the close it is his record at the open;
- **position**: each open position in the symbol with its mark and P&L, and for a short-dated long option the cut
  line (``fill_interrupts.cut_line``: 30% under the first entry) and how far the mark sits from it; a long option whose
  give-back watch has armed, its breakeven floor (``position_alerts.breakeven_floors``); and a long option under its cost,
  his record of adding below cost in that kind of spot (``add_check.add_view``, the same answer as the Check service's
  "should I add?" except over a holiday weekend, where only the desk counts the next session as short-dated; read from
  the journal itself);
- **day call**: today's latest risk-on or risk-off call (``day_call``) with its paper record, while that switch is on.
  It is on paper and unproven, so it is context, never a reason to hold past a cut line.

Every section stands alone: one that cannot be read says so in ``missing`` and never hides the rest. Numbers only; no
verdict, no model call, no write. It carries the owner's book, so it is offered on the desk and Telegram only, never to
a research job.
"""
from __future__ import annotations

import logging
import threading
import time
from datetime import UTC, date, datetime
from statistics import median
from typing import Callable

log = logging.getLogger(__name__)

STALE_CHAIN_MINUTES = 15  # an option chain older than this is said to be stale
MAX_POSITIONS_SHOWN = 6  # the sheet stays inside the tool result's 6,000 characters
READ_DEADLINE = 8.5  # every read, inside the copilot's 10 s tool timeout (get_catalysts keeps its own 7 s)
SHORT_DATED_DAYS = 3  # the cut-line rule's own window (fill_interrupts.BUILT_DAYS)
HISTORY_TTL = 30 * 60  # closed trades change at the end of a trade, not by the minute
ADD_HEADLINE_CHARS = 240  # a position's add answer stays inside the 6,000-character result with six positions shown
DAY_CALL_READ_CHARS = 200
DAY_CALL_NOTE = "Paper only and unproven: context for the session, never a reason to hold past a cut line."
MIN_LIKE = 8  # below this a group shows its count and dollars, never a win rate (pretrade_check.MIN_TRADES)
VWAP_AT_PCT = 0.5  # within this of VWAP is "at" it (pretrade_check._vwap_bucket)
DTE_ORDER = ("0dte", "1-3dte", "4-7dte", "8-21dte", "22+dte")
LIKE_NOTE = ("Your closed long calls and puts on every ticker whose first entry came at this time of day{vwap}, from "
             "the price at each fill; Webull left out. No win rate under 8 trades. A base rate, not a forecast.")
FIXTURE_NOTE = "SIMULATED demo fact sheet: the fixture's numbers, not live data."
FIXTURE_HISTORY = [{"side": side, "time_bucket": bucket, "vs_vwap_pct": vwap, "dte_bucket": dte, "pnl": pnl, "pct": pnl / 3}
                   for side, bucket, vwap, dte, pnl in (("call", "mid", 1.2, "0dte", -120.0), ("call", "mid", 0.9, "1-3dte", 85.0),
                                                       ("put", "mid", 1.5, "0dte", -60.0), ("call", "open", -1.0, "4-7dte", 40.0))]
REPLAY_REASON = "The fact sheet reads live quotes, chains, catalysts and the owner's book, so it is unavailable in replay."


def _num(value, digits: int = 2) -> float | None:
    return round(float(value), digits) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _pct(a, b) -> float | None:
    return round((a / b - 1) * 100, 2) if isinstance(a, (int, float)) and isinstance(b, (int, float)) and b else None


def _ok(d) -> bool:
    return isinstance(d, dict) and d.get("state") in ("ok", "ready", "partial")


# --------------------------------------------------------------------------- sections (pure)

def price(symbol: str, quotes: dict, chart: dict) -> dict | None:
    q = (quotes.get("quotes") or {}).get(symbol) if _ok(quotes) else None
    cq = chart.get("quote") if _ok(chart) else None
    fallback = (quotes.get("prices") or {}).get(symbol) if _ok(quotes) and not q else None
    if not q and not cq and fallback is None:
        return None
    if not q and not cq:  # the quote engine's price only (a Tradier outage): the price, with where it came from
        return {"last": _num(fallback), "source": quotes.get("source_note") or "quote engine, price only"}
    q, cq = q or {}, cq or {}
    last = q.get("last") if q.get("last") is not None else cq.get("last")
    prev = cq.get("previous_close") or q.get("prev_close")
    out = {"last": _num(last), "change_pct": _num(q.get("change_pct") if q.get("change_pct") is not None else cq.get("change_pct")),
           "prev_close": _num(prev), "open": _num(cq.get("open")), "gap_pct": _pct(cq.get("open"), prev),
           "day_high": _num(cq.get("day_high") or q.get("day_high")), "day_low": _num(cq.get("day_low") or q.get("day_low")),
           "volume": cq.get("volume") or q.get("volume"), "as_of": q.get("trade_time") or cq.get("trade_time")}
    ext = (quotes.get("extended") or {}) if _ok(quotes) else {}
    row = (ext.get("symbols") or {}).get(symbol)
    if row:
        out["extended"] = {"phase": ext.get("phase"), **row}
    return {k: v for k, v in out.items() if v is not None}


def tape(chart: dict) -> dict | None:
    if not _ok(chart):
        return None
    last = chart.get("last")
    vwap = (chart.get("vwap") or {}).get("vwap")
    levels = chart.get("levels") or {}

    def nearest(rows: list[dict], side: str) -> dict | None:
        if not rows:
            return None
        r = rows[0]
        edge = r.get("low") if side == "above" else r.get("high")
        return {"label": r.get("label"), "low": r.get("low"), "high": r.get("high"), "state": r.get("state"),
                "distance_pct": _pct(edge, last)}
    rvol = chart.get("rvol") or {}
    out = {"vwap": _num(vwap), "vs_vwap_pct": _pct(last, vwap), "atr": _num(levels.get("atr")),
           "level_above": nearest(levels.get("above") or [], "above"), "level_below": nearest(levels.get("below") or [], "below"),
           "at_level": [r.get("label") for r in levels.get("at") or []] or None,
           "rvol": _num(rvol.get("last_bar")) if rvol.get("state") == "ready" else None,
           "rvol_state": rvol.get("state") if rvol.get("state") != "ready" else None}
    return {k: v for k, v in out.items() if v is not None}


def implied(forecast: dict | None, now: datetime | None = None) -> dict | None:
    """The straddles ``options_feed.forecast`` priced, with each leg's spread over its mid and the chain's age: a failed
    refresh can serve an older same-day chain, which is marked ``stale`` past ``STALE_CHAIN_MINUTES``."""
    if not isinstance(forecast, dict) or not forecast.get("moves"):
        return None

    def spread(leg: dict | None) -> float | None:
        bid, ask = (leg or {}).get("bid"), (leg or {}).get("ask")
        if not isinstance(bid, (int, float)) or not isinstance(ask, (int, float)) or bid + ask <= 0:
            return None
        return round((ask - bid) / ((ask + bid) / 2) * 100, 1)
    rows = []
    for m in forecast["moves"]:
        row = {"expiration": m.get("expiration"), "days": m.get("days"), "tags": m.get("tags"), "state": m.get("state")}
        if m.get("state") == "ready":
            row.update(move=_num(m.get("move")), move_pct=_num((m.get("percent") or 0) * 100), strike=m.get("strike"),
                       call_spread_pct=spread(m.get("call")), put_spread_pct=spread(m.get("put")),
                       iv=_num((m.get("iv") or 0) * 100, 1) if m.get("iv") else None)
            fetched = m.get("fetched_at")
            if isinstance(fetched, (int, float)) and now is not None:
                age = max(0, int((now.timestamp() - fetched) // 60))
                row.update(chain_age_min=age, stale=True if age > STALE_CHAIN_MINUTES else None)
        elif m.get("reason"):
            row["reason"] = m["reason"]
        rows.append({k: v for k, v in row.items() if v is not None})
    return {"expirations": rows, "source": forecast.get("source")}


def catalysts(d: dict) -> dict | None:
    if not _ok(d):
        return None
    items = d.get("items") or []
    primary = next((i for i in items if i.get("type") in ("filing", "halt")), None)
    headline = next((i for i in items if i.get("type") == "headline"), None)
    out = {"since": d.get("since"),
           "counts": d.get("counts") or {t: sum(1 for i in items if i.get("type") == t) for t in ("filing", "halt", "headline")},
           "newest_primary": primary, "newest_headline": headline,
           "unexplained_moves": d.get("unexplained_moves") or None, "note": d.get("note"),
           "headlines_from": d.get("headlines_from"),  # only the newest page was read: the headline count is a floor
           "unbacked_headlines": d.get("unbacked_headlines"),  # no filing, halt or tape reaction behind them
           "unavailable": {k: v for k, v in (d.get("sources") or {}).items() if v != "ok"} or None}
    return {k: v for k, v in out.items() if v is not None}


def peers(d: dict, quotes: dict) -> dict | None:
    rows = [p for p in (d.get("peers") or []) if isinstance(p.get("change_pct"), (int, float))] if isinstance(d, dict) else []
    market = {s: q.get("change_pct") for s, q in ((quotes.get("quotes") or {}).items() if _ok(quotes) else ())
              if s in ("SPY", "QQQ")}
    if not rows and not market:
        return None
    out: dict = {"market": market or None}
    if rows:
        ranked = sorted(rows, key=lambda p: p["change_pct"])
        out.update(up=sum(1 for p in rows if p["change_pct"] > 0), of=len(rows), median_pct=round(median(p["change_pct"] for p in rows), 2),
                   leader={"symbol": ranked[-1]["symbol"], "change_pct": ranked[-1]["change_pct"]},
                   laggard={"symbol": ranked[0]["symbol"], "change_pct": ranked[0]["change_pct"]})
    return {k: v for k, v in out.items() if v is not None}


def record(d: dict) -> dict | None:
    if not _ok(d):
        return None
    setups = sorted(d.get("setups") or [], key=lambda s: -(s.get("total_pnl") or 0))
    mistakes = sorted(d.get("top_mistakes") or [], key=lambda m: m.get("total_pnl") or 0)
    tagged = d.get("tagged_trades")
    measured = tagged is None or tagged > 0  # with no tagged trade, cut-rule breaks and mistakes were never measured
    out = {"trades": d.get("trades"), "tagged_trades": tagged, "win_rate": d.get("win_rate"), "total_pnl": d.get("total_pnl"),
           "median_pnl": d.get("median_pnl"), "broke_cut_rule": d.get("broke_cut_rule") if measured else None,
           "small_sample": d.get("small_sample"),
           "best_setup": setups[0] if setups else None, "worst_mistake": mistakes[0] if mistakes else None,
           "note": d.get("note")}  # carries "broke_cut_rule covers tagged trades only" when some are untagged
    return {k: v for k, v in out.items() if v is not None}


def _vwap_side(pct) -> str | None:
    if not isinstance(pct, (int, float)):
        return None
    return "below" if pct < -VWAP_AT_PCT else "above" if pct > VWAP_AT_PCT else "at"


def _tally(rows: list[dict], returns: bool = True) -> dict:
    """Count and dollars; the win rate (and the median return) only from ``MIN_LIKE`` trades up."""
    pnl = [r["pnl"] for r in rows]
    out: dict = {"trades": len(rows), "total_pnl": round(sum(pnl))}
    if len(rows) >= MIN_LIKE:
        out["win_rate"] = round(sum(1 for v in pnl if v > 0) / len(pnl), 2)
        pct = [r["pct"] for r in rows if r["pct"] is not None]
        if returns and pct:
            out["median_return_pct"] = round(median(pct))
    return out


def like_now(history: list[dict] | None, as_of: datetime, vs_vwap, session: bool | None = None) -> dict | None:
    """His base rate for an entry now: closed long calls and puts whose first entry came in this time-of-day bucket (the
    fill contexts' own: open to 10:00, mid to 15:00, close to 16:00) and, in the session, on this side of VWAP; each side
    split by days to expiry. Off hours it is the open, without VWAP (a closed session's VWAP is no entry's). ``session``
    is the market calendar's word that the regular session is open (holidays and early closes); None reads the clock."""
    if history is None:
        return None
    et = as_of.astimezone(_et())
    minutes = et.hour * 60 + et.minute
    if session is None:
        session = et.weekday() < 5 and 570 <= minutes < 960
    when = ("open" if minutes < 600 else "mid" if minutes < 900 else "close") if session else "open"
    vwap = _vwap_side(vs_vwap) if session else None
    rows = [r for r in history if r["time_bucket"] == when and (vwap is None or _vwap_side(r["vs_vwap_pct"]) == vwap)]
    out: dict = {"entered": when, "vs_vwap": vwap, "for": "now" if session else "the next open"}
    for side, name in (("call", "calls"), ("put", "puts")):
        mine = [r for r in rows if r["side"] == side]
        part = _tally(mine)
        by = [{"dte": b, **_tally(group, returns=False)} for b in DTE_ORDER if (group := [r for r in mine if r["dte_bucket"] == b])]
        if by:
            part["by_dte"] = by
        part["all_" + name] = _tally([r for r in history if r["side"] == side], returns=False)  # his whole side, to set it against
        out[name] = part
    out["note"] = LIKE_NOTE.format(vwap=f" and {vwap} VWAP" if vwap else "")
    return {k: v for k, v in out.items() if v is not None}


def add_answer(symbol: str, p: dict, dte: int | None, short: bool, adds: list[dict] | None, now: datetime | None) -> dict | None:
    """``add_check.add_view`` for one long option under its cost, from a book row: the answer and its headline, and
    whether it sits in the audit's leak spot. None where the record does not apply (no quote, not under cost, no
    opening time, the record unread)."""
    from app.engine.add_check import add_view
    mark, entry, opened = p.get("mark"), p.get("avg_entry"), p.get("opened_at")
    if (adds is None or now is None or dte is None or p.get("direction") != "long" or not isinstance(mark, (int, float))
            or not isinstance(entry, (int, float)) or entry <= 0 or mark >= entry or not opened):
        return None
    try:
        held = max(0, round((now - datetime.fromisoformat(str(opened))).total_seconds() / 60))
    except (TypeError, ValueError):
        return None
    opt = p.get("option") or {}
    view = {"position": {"ticker": symbol, "instrument_type": "option", "option_type": opt.get("side"),
                         "avg_entry_premium": entry, "contracts": p.get("quantity"), "total_premium_paid": None},
            "option": {"mid": mark / 100}, "days_to_expiration": dte, "short_dated": short, "held_minutes": held,
            "mark": {"unrealized_pnl": p.get("unrealized_usd")}}
    answer = add_view(view, adds, now.astimezone(_et()).replace(tzinfo=None))
    out = {"answer": answer["answer"], "headline": answer["headline"][:ADD_HEADLINE_CHARS]}
    if (answer.get("leak_pattern") or {}).get("all_three"):
        out["leak_spot"] = True  # short-dated, down 20% or more, held over an hour: the audit's leak
    return out


def position(symbol: str, book: dict, today: date, adds: list[dict] | None = None,
             now: datetime | None = None) -> list[dict] | None:
    """The owner's open positions in ``symbol``; a long option within the cut-line window gets its cut line (dollars per
    contract, as marks are) and the mark's distance from it. A row's ``_cut`` is its own trade's cut line (``live_book``),
    so the same contract held twice never borrows the other's; ``_floor`` likewise its breakeven floor. With ``adds``
    (``add_history``) and ``now``, a long option under its cost carries ``add_check``."""
    if not _ok(book):
        return None
    from app.engine.fill_interrupts import short_dated
    out = []
    for p in book.get("positions") or []:
        if p.get("symbol") != symbol:
            continue
        row = {k: p.get(k) for k in ("instrument", "direction", "quantity", "avg_entry", "mark", "unrealized_usd", "unrealized_pct")}
        opt = p.get("option") or {}
        if opt:
            row["option"] = opt
            try:
                expiry = date.fromisoformat(str(opt.get("expiry")))
                dte = (expiry - today).days
                short = dte <= SHORT_DATED_DAYS or short_dated(today, expiry)
            except ValueError:
                dte, short = None, False
            row["days_to_expiry"] = dte
            cut = p.get("_cut")
            if cut is not None:
                row["cut_line"] = round(cut, 2)
                if isinstance(p.get("mark"), (int, float)):
                    row["mark_vs_cut_pct"] = _pct(p["mark"], cut)
                    row["past_cut"] = p["mark"] <= cut
            floor = p.get("_floor")
            if floor is not None and p.get("direction") == "long":
                row["breakeven_floor"] = round(floor, 2)  # his cost: the give-back watch armed, a stop here keeps it green
                if isinstance(p.get("mark"), (int, float)):
                    row["above_floor"] = p["mark"] > floor
            added = add_answer(symbol, p, dte, short, adds, now)
            if added is not None:
                row["add_check"] = added
            if (short and p.get("direction") == "long"
                    and isinstance(p.get("unrealized_pct"), (int, float)) and p["unrealized_pct"] < 0):
                row["short_dated_red"] = True  # the leak the edge audit measured: never answered with "hold"
        out.append({k: v for k, v in row.items() if v is not None})
    return out


def day_call_section(view: dict | None) -> dict | None:
    """Today's latest day call (``day_call.view``), short, with its paper record; None while the switch is off or
    before the first call."""
    if not isinstance(view, dict) or not view.get("enabled") or not view.get("calls"):
        return None
    last = view["calls"][-1]
    rec = view.get("record") or {}
    out = {"call": last.get("call"), "at_et": last.get("time_et"), "calls_today": len(view["calls"]),
           "read": str(last.get("read") or "")[:DAY_CALL_READ_CHARS],
           "paper_record": {"scored": rec.get("scored"), "right": rec.get("right"), "hit_rate": rec.get("hit_rate")},
           "note": DAY_CALL_NOTE}
    return {k: v for k, v in out.items() if v not in (None, "")}


def assemble(symbol: str, as_of: datetime, *, quotes: dict, chart: dict, forecast: dict | None, premarket: dict | None,
             catalyst: dict, peer: dict, mine: dict, book: dict, history: list[dict] | None = None,
             session: bool | None = None, adds: list[dict] | None = None, day_call: dict | None = None) -> dict:
    tp = tape(chart)
    rvol = tp.pop("rvol", None) if tp else None
    volume = premarket or ({"kind": "regular session, time-of-day relative volume against 20 sessions", "rvol": rvol}
                           if rvol is not None else None)
    held = position(symbol, book, as_of.astimezone(_et()).date(), adds, as_of)
    omitted = 0
    if held and len(held) > MAX_POSITIONS_SHOWN:  # the ones near or past their cut first; the count of the rest is said
        held.sort(key=lambda r: (not r.get("past_cut"), not r.get("short_dated_red"), r.get("mark_vs_cut_pct") or 999))
        held, omitted = held[:MAX_POSITIONS_SHOWN], len(held) - MAX_POSITIONS_SHOWN
    sections = {
        "price": price(symbol, quotes, chart),
        "position": held,  # second: the risk is never what a long result loses to the size cap
        "volume": volume,
        "tape": tp,
        "implied_move": implied(forecast, as_of),
        "catalysts": catalysts(catalyst),
        "peers": peers(peer, quotes),
        "my_record": record(mine),
        "like_now": like_now(history, as_of, (tp or {}).get("vs_vwap_pct"), session),
    }
    missing = [k for k, v in sections.items() if v is None]
    out: dict = {"symbol": symbol, "state": "ok" if not missing else "partial",
                 "as_of": as_of.astimezone(_et()).isoformat(timespec="minutes"), "missing": missing}
    if _ok(chart) and chart.get("delayed"):  # the chart's fallback: say so before any number it gave
        out["delayed"] = {"provider": chart.get("provider"),
                          "note": "The chart (tape, levels, VWAP, volume) is a delayed fallback, about 15 minutes behind; not live."}
    if held is not None and book.get("incomplete"):
        out["position_incomplete"] = book["incomplete"]
    if omitted:
        out["position_omitted"] = f"{omitted} more open position{'' if omitted == 1 else 's'} in {symbol} not shown"
    out.update({k: v for k, v in sections.items() if v is not None})
    if (call := day_call_section(day_call)) is not None:  # only while the switch is on: never counted as missing
        out["day_call"] = call
    return fit(out)


def fit(out: dict) -> dict:
    """The sheet inside the tool result (``copilot_tools.MAX_RESULT_CHARS``), so the result is never cut mid-JSON: the add
    record's headlines go first, from the last position shown (the safest, since the risky ones sort first), then the
    add answers themselves. Every other section is already sized to fit."""
    import json
    from app.ai.copilot_tools import MAX_RESULT_CHARS

    def size() -> int:
        return len(json.dumps(out, default=str, separators=(",", ":")))
    carried = [row for row in reversed(out.get("position") or []) if "add_check" in row]
    for row in carried:
        if size() <= MAX_RESULT_CHARS:
            return out
        row["add_check"] = {k: v for k, v in row["add_check"].items() if k != "headline"}
    for row in carried:
        if size() <= MAX_RESULT_CHARS:
            return out
        del row["add_check"]
    return out


def _et():
    from app.engine.chart_math import ET
    return ET


# --------------------------------------------------------------------------- reads

def _safe(name: str, read: Callable[[], dict | None]) -> dict | None:
    try:
        return read()
    except Exception as exc:  # noqa: BLE001 - one failed section never hides the others
        log.info("fact sheet: %s unavailable: %s", name, type(exc).__name__)
        return {"state": "unavailable"}


_history_lock = threading.Lock()
_history: tuple[float, list[dict]] | None = None


def entry_history(session=None) -> list[dict]:
    """Each closed long call or put (Webull left out) by its first entry: side, time-of-day bucket, distance from VWAP,
    days-to-expiry bucket and outcome. A fill context from an older calculation counts as no context. One read."""
    from contextlib import nullcontext
    from sqlmodel import Session, col, select
    from app.ai.copilot_book import _not_webull
    from app.database import engine
    from app.engine.metric_versions import CONTEXT_VERSION
    from app.models import Account, Fill, FillMarketContext, Trade, TradeFill
    with (Session(engine) if session is None else nullcontext(session)) as db:
        rows = db.exec(
            select(Trade.id, Trade.option_type, Trade.realized_pnl, Trade.pnl_pct, Fill.side,
                   FillMarketContext.calculation_version, FillMarketContext.entry_time_bucket,
                   FillMarketContext.entry_vs_vwap_pct, FillMarketContext.dte_bucket)
            .join(Account, Account.id == Trade.account_id)
            .join(TradeFill, TradeFill.trade_id == Trade.id)
            .join(Fill, Fill.id == TradeFill.fill_id)
            .outerjoin(FillMarketContext, FillMarketContext.fill_id == Fill.id)
            .where(Trade.instrument_type == "option", col(Trade.status).in_(("closed", "expired")),
                   Trade.realized_pnl.is_not(None), col(Trade.option_type).in_(("call", "put")),
                   TradeFill.role == "entry", _not_webull())
            .order_by(Trade.id, Fill.executed_at, Fill.raw_email_id)).all()
    seen, out = set(), []
    for trade_id, side, pnl, pct, fill_side, version, bucket, vs_vwap, dte in rows:
        if trade_id in seen:
            continue
        seen.add(trade_id)
        if fill_side != "buy_to_open":
            continue
        current = version == CONTEXT_VERSION
        out.append({"side": side, "time_bucket": bucket if current else None, "vs_vwap_pct": vs_vwap if current else None,
                    "dte_bucket": dte if current else None, "pnl": float(pnl),
                    "pct": float(pct) * 100 if pct is not None else None})
    return out


def add_history(session=None) -> list[dict]:
    """``add_check.add_history_rows`` from the journal itself: every fill of closed option positions entered more than
    once, in the reconstructor's order (time, opens before closes, fill id), Webull left out. The same rows the Check
    service publishes from its read-only view (deploy/check_scope.py ``ADDS``), keyed by trade instead of a hash."""
    from collections import defaultdict
    from contextlib import nullcontext
    from sqlmodel import Session, col, select
    from app.ai.copilot_book import _not_webull
    from app.database import engine
    from app.engine.add_check import add_history_rows
    from app.models import Account, Fill, Trade, TradeFill
    with (Session(engine) if session is None else nullcontext(session)) as db:
        rows = db.exec(
            select(Trade.id.label("trade_id"), Trade.ticker, Trade.option_type, Trade.expiration, Trade.status,
                   Trade.realized_pnl, Trade.closed_at, TradeFill.role, Fill.id.label("fill_id"), Fill.side,
                   Fill.contracts, Fill.price, Fill.executed_at)
            .join(Account, Account.id == Trade.account_id)
            .join(TradeFill, TradeFill.trade_id == Trade.id)
            .join(Fill, Fill.id == TradeFill.fill_id)
            .where(Trade.instrument_type == "option", col(Trade.status).in_(("closed", "expired")),
                   Trade.closed_at.is_not(None), _not_webull())).all()
    by_trade: dict = defaultdict(list)
    for r in rows:
        by_trade[r.trade_id].append(r)
    records = []
    for trade_id, fills in by_trade.items():
        if sum(1 for f in fills if f.role == "entry") < 2:
            continue  # entered once: no add to read
        fills.sort(key=lambda f: (f.executed_at, 0 if f.role == "entry" else 1, str(f.fill_id)))
        records += [{"trade_key": str(trade_id), "seq": n, "role": f.role, "side": f.side, "contracts": f.contracts,
                     "price": f.price, "executed_at": f.executed_at, "ticker": f.ticker, "option_type": f.option_type,
                     "expiration": f.expiration, "status": f.status, "realized_pnl": f.realized_pnl,
                     "closed_at": f.closed_at} for n, f in enumerate(fills, 1)]
    return add_history_rows(records)


_adds_lock = threading.Lock()
_adds: tuple[float, list[dict]] | None = None


def cached_adds() -> list[dict]:
    """``add_history`` at most once per ``HISTORY_TTL``, like ``cached_history``."""
    global _adds
    with _adds_lock:
        if _adds is None or time.monotonic() - _adds[0] >= HISTORY_TTL:
            _adds = (time.monotonic(), add_history())
        return _adds[1]


def live_day_call() -> dict | None:
    from app.engine import day_call
    return day_call.view() if day_call.enabled() else None


def cached_history() -> list[dict]:
    """``entry_history`` at most once per ``HISTORY_TTL``; callers that miss together share one read."""
    global _history
    with _history_lock:
        if _history is None or time.monotonic() - _history[0] >= HISTORY_TTL:
            _history = (time.monotonic(), entry_history())
        return _history[1]


def live_book(symbol: str) -> dict:
    """The owner's open positions in ``symbol``, read ahead of the book's limit (``first``), each long option with its own
    trade's cut line under ``_cut``: the cut joins by trade, never by contract, so two accounts holding the same contract
    at different entries keep their own lines."""
    from sqlmodel import Session
    from app.ai import copilot_book
    from app.database import engine
    from app.engine.fill_interrupts import cut_line
    from app.engine.position_alerts import breakeven_floors, open_positions
    with Session(engine) as db:
        live = copilot_book.live_or_unavailable(db)
        pairs, total = copilot_book.position_rows(db, first=symbol, live=live)
        cuts = {}
        mine = [p for p in open_positions(db) if p["trade"].ticker == symbol]
        for p in mine:
            if p.get("first_entry"):
                cut = cut_line({**p["first_entry"], "instrument_type": "option", "expiration": p["expiration"]}, [])
                if cut is not None:
                    cuts[str(p["trade"].id)] = cut
        floors = {str(k): v for k, v in breakeven_floors(db, mine).items()}
    rows = [{**row, "_cut": cuts.get(str(trade.id)), "_floor": floors.get(str(trade.id))}
            for trade, row in pairs if trade.ticker == symbol]
    rows += [r for r in (live or {}).get("new", []) if r.get("symbol") == symbol]
    out: dict = {"state": "ok", "positions": rows}
    if len(pairs) == copilot_book.MAX_POSITIONS < total and all(trade.ticker == symbol for trade, _ in pairs):
        out["incomplete"] = f"only the first {copilot_book.MAX_POSITIONS} of this symbol's open positions were read"
    return out


def live_sheet(evidence, symbol: str) -> dict:
    """Every read side by side under one deadline inside the tool's timeout: a section still reading then is missing,
    never a reason to lose the others. The implied move waits for the quote's price within the same deadline."""
    import time
    from concurrent.futures import ThreadPoolExecutor, wait
    from app.ai import copilot_extended
    from app.engine.options_feed import options_feed
    now = datetime.now(UTC)
    until = time.monotonic() + READ_DEADLINE
    pool = ThreadPoolExecutor(max_workers=13)
    jobs = {
        "quotes": pool.submit(_safe, "quotes", lambda: evidence.get_quotes([symbol, "SPY", "QQQ"])),
        "chart": pool.submit(_safe, "chart", lambda: evidence.get_chart_context(symbol, "5m")),
        "catalyst": pool.submit(_safe, "catalysts", lambda: evidence.get_catalysts(symbol)),
        "peer": pool.submit(_safe, "peers", lambda: evidence.get_peer_moves(symbol)),
        "mine": pool.submit(_safe, "record", lambda: evidence.get_my_record(symbol=symbol)),
        "book": pool.submit(_safe, "book", lambda: live_book(symbol)),
        "premarket": pool.submit(_safe, "premarket", lambda: copilot_extended.premarket_pace(symbol, now)),
        "history": pool.submit(_safe, "base rates", cached_history),
        "phase": pool.submit(_safe, "session", lambda: {"state": "ok", "phase": copilot_extended.phase(now)}),
        "adds": pool.submit(_safe, "add record", cached_adds),
        "day_call": pool.submit(_safe, "day call", live_day_call),
    }

    def forecast() -> dict | None:
        quotes = jobs["quotes"].result(timeout=max(0.0, until - time.monotonic()))
        spot = (((quotes or {}).get("quotes") or {}).get(symbol, {}).get("last")
                or ((quotes or {}).get("prices") or {}).get(symbol)) if _ok(quotes) else None  # the price-only fallback too
        return options_feed.forecast(symbol, spot, None) if spot else None
    jobs["forecast"] = pool.submit(_safe, "implied move", forecast)
    done, _ = wait(jobs.values(), timeout=READ_DEADLINE)
    pool.shutdown(wait=False, cancel_futures=True)  # a slow read finishes on its own
    got = {k: (f.result() if f in done else None) for k, f in jobs.items()}
    premarket = got["premarket"] if isinstance(got["premarket"], dict) and got["premarket"].get("state") == "ok" else None
    forecast_read = got["forecast"] if isinstance(got["forecast"], dict) and got["forecast"].get("moves") else None
    return assemble(symbol, now, quotes=got["quotes"] or {}, chart=got["chart"] or {}, forecast=forecast_read, premarket=premarket,
                    catalyst=got["catalyst"] or {}, peer=got["peer"] or {}, mine=got["mine"] or {}, book=got["book"] or {},
                    history=got["history"] if isinstance(got["history"], list) else None,
                    session=got["phase"]["phase"] == "regular" if (got["phase"] or {}).get("state") == "ok" else None,
                    adds=got["adds"] if isinstance(got["adds"], list) else None, day_call=got["day_call"])


def fixture_sheet(evidence, symbol: str, now: datetime) -> dict:
    forecast = {"source": "simulated", "moves": [
        {"tags": ["nearest", "friday"], "expiration": "2026-10-24", "days": 1, "state": "ready", "strike": 95.0, "move": 3.1,
         "percent": 0.0329, "iv": 0.84, "call": {"bid": 1.5, "ask": 1.65}, "put": {"bid": 1.4, "ask": 1.6}}]}
    out = assemble(symbol, now, quotes=evidence.get_quotes([symbol, "SPY", "QQQ"]), chart=evidence.get_chart_context(symbol, "5m"),
                   forecast=forecast, premarket=None, catalyst=evidence.get_catalysts(symbol), peer=evidence.get_peer_moves(symbol),
                   mine=evidence.get_my_record(symbol=symbol), book=evidence.get_positions(), history=FIXTURE_HISTORY)
    return {**out, "simulated": True, "note": FIXTURE_NOTE}
