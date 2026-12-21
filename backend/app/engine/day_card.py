"""The day card and the morning glance: the two summaries the phone gets without asking (November 26, 2026 UI pass).

``card`` is the after-close headline, read by the 4:30 evening ping (``engine/evening_review.py``) and the desk's day
report (``GET /copilot/desk/day-report``): today's realized P&L over the trades closed today, whether the cut pings were
followed today and what each cost (``review``: the Sunday leak bill's own ``week_bill`` over one day, so the cut-line
crosses, the held-an-hour and 1 PM pings and the leak-rule dollars mean the same thing in both; November 29, 2026), and
what expires the next trading day. The cut-line part reads each pinged trade's minute bars (``leak_bill._bars``, held
``BARS_SECONDS`` here; the day report reads them ``fast_bars``: one try each, no waits, ``FAST_BUDGET_SECONDS`` in all);
a trade with none is left out of the rows, never priced as zero. ``holdings`` is what the 9:25 morning glance lists (``MorningGlance``): each open long
option with its expiry and, where the owner's cut-line rule applies (``fill_interrupts.cut_line``: a short-dated first
buy), the line itself.

Read-only: nothing here writes a trade, fill or stored money value, and nothing changes when a ping fires.

``MorningGlance`` is off unless ``MORNING_GLANCE_PINGS=true`` (the owner's switch). On a trading day at ``AT`` (09:25 New
York) and for ``WINDOW_MINUTES`` after, when at least one long option is open, one silent ping goes through the
notification policy (kind ``morning_glance``, once a day by ``new_only`` on the day's date, never held by the quiet
window or a budget). Nothing open, no ping. A failed send is never retried (it may have arrived).
"""
from __future__ import annotations

import asyncio
import logging
import os
import time
from datetime import date, datetime, timedelta
from typing import Callable

from sqlmodel import Session

from app.engine.chart_math import ET

log = logging.getLogger(__name__)

KIND = "morning_glance"
AT = 9 * 60 + 25
WINDOW_MINUTES = 30
LOOP_SECONDS = 60


def _calendar():
    try:
        from app.engine.chart_calendar import chart_calendar
        return chart_calendar
    except Exception:  # noqa: BLE001 - weekdays stand in for the calendar
        return None


def _money(value: float) -> str:
    return f"{'-' if value < -0.005 else '+' if value > 0.005 else ''}${abs(value):,.0f}"


def _premium(per_contract: float) -> str:
    """As the broker quotes it: fills (and so the cut line) store dollars per contract."""
    return f"${per_contract / 100:,.2f}"


def _short(expiration: date, today: date) -> str:
    days = (expiration - today).days
    if days == 0:
        return "expires today"
    if days == 1:
        return "expires tomorrow"
    if 1 < days < 7:
        return f"expires {expiration.strftime('%a')}"
    return f"expires {expiration.strftime('%b %-d')}"


def holdings(db: Session) -> list[dict]:
    """Each open long option (``position_alerts.open_positions``), soonest expiry first: ``contract``, ``contracts``,
    ``expiration``, ``cut`` (the cut-line price in dollars per contract, as fills store it; None where the rule does not apply)
    and ``breakeven`` (the cost a contract once the give-back watch has armed, ``position_alerts.breakeven_floors``; else None)."""
    from app.engine.fill_interrupts import cut_line
    from app.engine.position_alerts import breakeven_floors, open_positions
    out = []
    positions = open_positions(db)
    floors = breakeven_floors(db, positions)
    for p in positions:
        first = p.get("first_entry")
        cut = cut_line({**first, "instrument_type": "option", "expiration": p["expiration"]}, []) if first else None
        out.append({"contract": p["contract"], "contracts": p["contracts"], "expiration": p["expiration"], "cut": cut,
                    "breakeven": floors.get(p["trade"].id), "trade_id": p["trade"].id})
    return sorted(out, key=lambda h: (h["expiration"], h["contract"]))


REVIEW_ROWS = 5  # the ping's per-ping lines; the rest are counted
BARS_SECONDS = 600  # a trade's minute bars are reused this long (the provider cache keeps a closed day only after 20:05)
FAST_BUDGET_SECONDS = 5.0  # the day report's whole provider budget; trades past it are left unpriced
_bars_memo: dict = {}


def _bars(trade, fast: bool = False) -> list[dict] | None:
    """``leak_bill._bars`` held ``BARS_SECONDS`` per trade, so the 4:30 ping's read serves the desk after it. ``fast`` (the
    day report's request path) tries once with no waits; a miss is not kept, so the next read tries again."""
    from app.engine.leak_bill import _bars as fetch
    key, now = (trade.id, trade.closed_at), time.time()
    hit = _bars_memo.get(key)
    if hit is not None and now - hit[0] <= BARS_SECONDS:
        return hit[1]
    for stale in [k for k, (at, _) in _bars_memo.items() if now - at > BARS_SECONDS]:
        del _bars_memo[stale]
    bars = fetch(trade, fast=fast)
    if bars is not None or not fast:
        _bars_memo[key] = (now, bars)
    return bars


def fast_bars() -> Callable:
    """The day report's bars: ``_bars`` with ``fast``, and none at all once ``FAST_BUDGET_SECONDS`` are spent."""
    deadline = time.monotonic() + FAST_BUDGET_SECONDS

    def read(trade):
        hit = _bars_memo.get((trade.id, trade.closed_at))
        if hit is not None and time.time() - hit[0] <= BARS_SECONDS:
            return hit[1]
        return _bars(trade, fast=True) if time.monotonic() < deadline else None
    return read


def _epoch(moment) -> float | None:
    """A row's moment as an epoch: the cut line's cross is a naive New York minute, a ping's already an epoch."""
    if moment is None:
        return None
    return moment.replace(tzinfo=ET).timestamp() if isinstance(moment, datetime) else float(moment)


def _clock(at: float | None, day: date) -> str | None:
    """The New York clock, with the weekday when it is not ``day`` (a cut line crossed before an overnight hold)."""
    if at is None:
        return None
    local = datetime.fromtimestamp(at, ET)
    return local.strftime("%H:%M") if local.date() == day else local.strftime("%a %H:%M")


def review(db: Session, day: date, bars_for: Callable | None = None) -> dict:
    """The day's review of the cut pings: ``leak_bill.week_bill`` over one day, so every number is the Sunday bill's own.
    ``rows``, oldest first: each size-guard ping on a trade closed today (``leak_bill.size_follow``), each cut-line ping traded through on a trade closed today (``follow``: sold within
    ``ACT_MINUTES`` or ignored, and what holding past it did) and each held-an-hour or 1 PM ping sent today
    (``alert_scorecard.week_by_kind``: acted, ignored once closed, or still ``open``); ``usd`` is what ignoring it cost
    against selling at the ping or cross (negative: holding paid), None when not priced. ``ignored_cost`` counts each
    position once, from its earliest priced ignored ping (several pings on one position price the same contracts, so
    their dollars are alternatives, never added; as ``alert_scorecard`` reads them; a position's size guards are one
    valuation, each sold contract once, as ``leak_bill.week_bill`` adds them); ``ignored_priced`` is those
    positions; ``leak`` is the day's leak-rule bill (``trades`` judged, ``broke``, ``saved``, ``unpriced``)."""
    from app.engine import leak_bill
    bill = leak_bill.week_bill(db, day, day, bars_for or _bars)
    rows = [{"kind": "cut_line", "label": "Cut line", "position": r["position"], "contract": r["contract"], "at": _epoch(r["at"]),
             "state": r["state"], "usd": r["usd"], "unmeasured_contracts": r.get("unmeasured_contracts", 0)} for r in bill["cut_line"]["rows"] if r["state"] in ("acted", "ignored", "same_minute", "not_measured")]
    rows += [{"kind": k["kind"], "label": k["kind_label"], "position": r["position"], "contract": r["contract"], "at": _epoch(r["at"]),
              "state": r["state"], "usd": r["usd"], "unmeasured_contracts": r.get("unmeasured_contracts", 0)} for k in bill["pings"] for r in k["rows"]]
    # The size guard (thesis v2): did he sell down to the cap within the window, and what holding the rest did.
    rows += [{"kind": "size_guard", "label": "Size guard", "position": r["position"], "contract": r["contract"], "at": _epoch(r["at"]),
              "state": r["state"], "usd": r["usd"], "unmeasured_contracts": 0} for r in bill.get("size_guard", {}).get("rows", [])
             if r["state"] in ("acted", "ignored")]
    for r in rows:
        # In words he reads on the phone: a cut-line row that could not be measured is a holding that did not
        # reconcile; a ping row is an ignored ping whose cost could not be priced.
        if r["state"] == "not_measured":
            r["state"] = "unreconciled" if r["kind"] == "cut_line" else "ignored"
    rows.sort(key=lambda r: r["at"] if r["at"] is not None else float("inf"))  # the full moment: a cross can be days back
    for r in rows:
        r["time"] = _clock(r["at"], day)
    # A position's size guards are about the contracts each sold first in, first out: together they are one valuation
    # (each contract once, as the weekly bill counts them), set against the position's other pings as an alternative.
    sized: dict = {}
    for r in bill.get("size_guard", {}).get("rows", []):
        if r["state"] == "ignored" and r.get("billed") is not None:
            sized[r["position"]] = sized.get(r["position"], 0.0) + r["billed"]
    once: dict = {}
    for r in rows:  # oldest first
        if r["state"] == "ignored" and r["usd"] is not None:
            once.setdefault(r["position"], sized.get(r["position"], r["usd"]) if r["kind"] == "size_guard" else r["usd"])
    return {"rows": rows, "unpriced_cut_lines": bill["cut_line"].get("unpriced", 0), "ignored_cost": round(sum(once.values()), 2), "ignored_priced": len(once),
            "leak": {**{k: bill[k] for k in ("trades", "broke", "saved", "unpriced")},
                     "unmeasured_contracts": bill.get("unmeasured_contracts", 0)}}


def card(db: Session, now: float, calendar=None, bars_for: Callable | None = None) -> dict:
    """Today's card (New York day of ``now``): ``pnl`` and ``closed`` (realized over the trades closed today, Webull left
    out as on the desk), ``review`` (``review``: each cut ping today, followed or not, and what it cost), ``cut``
    ({pings, acted} over those rows; zero pings when none fired) and ``expiring`` (the holdings that expire the next
    trading day: contract, contracts, cut)."""
    from app.engine.position_alerts import trading_days_after
    from app.routers.copilot_desk import _realized_today
    day = datetime.fromtimestamp(now, ET).date()
    closed = _closed_today(db, day)
    realized = _realized_today(db, day)["usd"]
    looked = review(db, day, bars_for)
    nxt = trading_days_after(calendar if calendar is not None else _calendar(), day, 1)
    expiring = [{"contract": h["contract"], "contracts": h["contracts"], "cut": h["cut"]}
                for h in holdings(db) if nxt and h["expiration"] == nxt[0]]
    return {"day": day.isoformat(), "pnl": realized, "closed": closed,
            "cut": {"pings": len(looked["rows"]), "acted": sum(r["state"] == "acted" for r in looked["rows"])},
            "review": looked, "expiring": expiring, "next_day": nxt[0].isoformat() if nxt else None}


def _closed_today(db: Session, day: date) -> int:
    from sqlmodel import func, select
    from app.ai.copilot_book import _not_webull
    from app.models import Account, Trade
    start = datetime(day.year, day.month, day.day)
    return int(db.exec(select(func.count()).select_from(Trade).join(Account, Account.id == Trade.account_id).where(_not_webull())
                       .where(Trade.closed_at >= start, Trade.closed_at < start + timedelta(days=1))).one())


def _count(n: float) -> str:
    return f"×{n:g}"


def next_label(day: str, next_day: str | None) -> str:
    """"tomorrow" only when the next session is the next calendar day; else its weekday (a Friday card says Mon)."""
    if next_day is None or date.fromisoformat(next_day) == date.fromisoformat(day) + timedelta(days=1):
        return "tomorrow"
    return date.fromisoformat(next_day).strftime("%a")


def _what(row: dict) -> str:
    """One review row's outcome in words."""
    if row["state"] == "acted":
        return "acted"
    if row["state"] == "open":
        return "ignored, still open"
    if row["state"] == "same_minute":
        return "same-minute sale, order unknown"
    if row["state"] == "unreconciled":
        return "fills don't match the ping, unscored"
    if row["state"] != "ignored":
        return "unmeasured"
    if row["usd"] is None:
        return "ignored, cost unmeasured"
    usd = row["usd"]
    return f"ignored, cost ${usd:,.0f}" if usd > 0.5 else f"ignored, paid ${-usd:,.0f}" if usd < -0.5 else "ignored, came out even"


def review_lines(c: dict) -> list[str]:
    """The card's cut-ping lines: the tally, one line per ping (``REVIEW_ROWS`` at most), what ignoring them cost, and
    the day's leak-rule bill when a rule was broken."""
    looked = c.get("review") or {"rows": [], "ignored_priced": 0, "ignored_cost": 0.0, "leak": {"broke": 0}}
    lines = []
    if c["cut"]["pings"]:
        lines.append(f"Cut pings: acted on {c['cut']['acted']} of {c['cut']['pings']}.")
        for row in looked["rows"][:REVIEW_ROWS]:
            label = row["label"][:1].lower() + row["label"][1:]
            lines.append("· " + (f"{row['time']} " if row["time"] else "") + f"{row['contract']}, {label}: {_what(row)}.")
        if len(looked["rows"]) > REVIEW_ROWS:
            lines.append(f"· and {len(looked['rows']) - REVIEW_ROWS} more.")
        if looked["ignored_priced"]:
            total = looked["ignored_cost"]
            lines.append(f"Ignoring them cost ${total:,.0f} today." if total > 0.5 else
                         f"Ignoring them paid ${-total:,.0f} today." if total < -0.5 else "Ignoring them came out even today.")
    leak = looked["leak"]
    if leak["broke"]:
        saved = leak["saved"]
        what = "unmeasured" if saved is None else f"cost ${saved:,.0f}" if saved > 0.5 else f"paid ${-saved:,.0f}" if saved < -0.5 else "came out even"
        lines.append(f"Leak rules: {leak['broke']} of {leak['trades']} option trades broke one, {what} (in Sunday's bill).")
    if leak.get("unpriced"):
        n = leak["unpriced"]
        lines.append(f"{n} short-dated trade{'' if n == 1 else 's'} held past an hour had no minute prices: not in the leak number.")
    return lines


def card_lines(c: dict) -> tuple[str, str] | None:
    """The evening ping's (title, body) for a card; None when the day has nothing to say (no close, no cut ping, nothing
    expiring next session)."""
    if not c["closed"] and not c["cut"]["pings"] and not c["expiring"]:
        return None
    title = f"Today {_money(c['pnl'])}" if c["closed"] else "Today: nothing closed"
    lines = []
    if c["closed"]:
        lines.append(f"{c['closed']} trade{'' if c['closed'] == 1 else 's'} closed, {_money(c['pnl'])} realized.")
    lines += review_lines(c)
    if c["expiring"]:
        lines.append(f"Expires {next_label(c['day'], c['next_day'])}: " + "; ".join(
            f"{e['contract']} {_count(e['contracts'])}" + (f", cut line {_premium(e['cut'])}" if e["cut"] is not None else "")
            for e in c["expiring"]) + ".")
    return title, "\n".join(lines)


def glance_lines(held: list[dict], today: date) -> tuple[str, str] | None:
    """The morning glance's (title, body); None with nothing held."""
    if not held:
        return None
    title = f"You hold {len(held)}"
    lines = [f"{h['contract']} {_count(h['contracts'])} · {_short(h['expiration'], today)}"
             + (f" · cut line {_premium(h['cut'])}" if h["cut"] is not None else "") for h in held]
    return title, "\n".join(lines)


def glance_enabled() -> bool:
    return os.environ.get("MORNING_GLANCE_PINGS", "false").strip().lower() == "true"


class MorningGlance:
    def __init__(self, engine, calendar=None, *, clock: Callable[[], float] = time.time, send=None):
        self.engine, self.calendar, self.clock, self._send = engine, calendar, clock, send
        self._claimed: str | None = None  # the day handled here, so the policy is not asked every pass

    def due(self, now: float) -> bool:
        from app.engine.premarket_prep import _trading_day
        local = datetime.fromtimestamp(now, ET)
        minute = local.hour * 60 + local.minute
        return (AT <= minute < AT + WINDOW_MINUTES and self._claimed != local.date().isoformat()
                and _trading_day(self.calendar, local.date()))

    def run(self) -> str:
        """Send today's glance once; what happened, for the log and tests."""
        from app.engine import notification_policy, phone
        now = self.clock()
        today = datetime.fromtimestamp(now, ET).date()
        self._claimed = today.isoformat()
        if self._send is None and not phone.configured():
            return "off: phone pings are not set up"
        try:
            with Session(self.engine) as db:
                built = glance_lines(holdings(db), today)
                if built is None:
                    return "nothing: no option held"
                title, body = built
                ticket = notification_policy.decide(db, sender=KIND, source_id=today.isoformat(), kind=KIND, title=title, body=body,
                                                    now=now, new_only=True)
                if ticket.held:
                    return f"held: {ticket.reason}"
                path = "/copilot-lab"
                if self._send is not None:
                    self._send(title, body, path=path)
                else:
                    phone.send(title, body, kind=KIND, path=path, priority=2, direct_click=True)
                notification_policy.delivered(db, ticket, now)
                db.commit()
            return "sent"
        except Exception as exc:  # noqa: BLE001 - recorded, never retried (a failed send may still have arrived)
            log.exception("Morning glance failed")
            return f"failed: {type(exc).__name__}"

    async def loop(self) -> None:
        while True:
            try:
                if self.due(self.clock()):
                    log.info("Morning glance: %s", await asyncio.to_thread(self.run))
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001
                log.exception("Morning glance pass failed")
            await asyncio.sleep(LOOP_SECONDS)
