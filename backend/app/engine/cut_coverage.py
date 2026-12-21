"""Cut-cross evidence shared by the journal and provisional order monitors."""
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlmodel import Session, select

from app.engine.chart_math import ET
from app.models import CutUnpricedInterval

BAR_SECONDS = 180
MAX_PASS_GAP = timedelta(minutes=2)


@dataclass(frozen=True)
class Cross:
    source: str
    at: datetime  # naive UTC
    price: float  # dollars per contract


def _reason(quote, mark, opened_at, now):
    from app.engine.position_alerts import _fresh, after_entry
    if mark and mark["mark"] is not None:
        return None if after_entry(mark, opened_at) else "quote before buy"
    if quote is None or quote.bid is None:
        return "no quote"
    if quote.bid <= 0:
        return "zero bid"
    if quote.ask is None or quote.ask < quote.bid:
        return "missing or crossed ask"
    if not _fresh(quote.bid_date, now) or not _fresh(quote.ask_date, now):
        return "stale quote"
    return "wide spread"


def observe(db: Session, account_id, key, quote, mark, opened_at, now):
    """Close at recovery; never extrapolate through an overnight gap or monitor outage."""
    from app.engine.position_alerts import _utc
    reason = _reason(quote, mark, opened_at, now)
    at = _utc(now)
    previous = db.exec(select(CutUnpricedInterval).where(CutUnpricedInterval.account_id == account_id,
                       CutUnpricedInterval.source_key == key, CutUnpricedInterval.resolved.is_(False))
                       .order_by(CutUnpricedInterval.started_at.desc())).first()
    if previous:
        if at - previous.ended_at <= MAX_PASS_GAP:
            previous.ended_at = max(at, previous.ended_at)
            if reason:
                if reason not in previous.reason.split(", "):
                    previous.reason += ", " + reason
                return
        previous.resolved = True
    if reason:
        db.add(CutUnpricedInterval(account_id=account_id, source_key=key, started_at=at, ended_at=at, reason=reason))


def find_cross(trade, opened_at, cut, quote, mark, now, watch):
    """Prefer live evidence, then the earliest minute low. Persist the poll time even for an empty read."""
    from app.engine import leak_bill
    from app.engine.position_alerts import _utc, after_entry
    if mark and mark["mark"] is not None and mark["mark"] <= cut and after_entry(mark, opened_at):
        return Cross("quote", _utc(max(mark["quoted_at"], mark["ask_at"])), mark["mark"])
    # Trades strictly after the buy: a fill time with seconds (a Robinhood execution) is itself the bound; a whole-minute
    # email fill could have come at any second of its minute, so its trades count from the next minute.
    after = opened_at if opened_at.second or opened_at.microsecond else opened_at + timedelta(minutes=1)
    last, stamp = getattr(quote, "last", None), getattr(quote, "trade_date", None)
    today = datetime.fromtimestamp(now, ET).replace(hour=0, minute=0, second=0, microsecond=0)
    if stamp and max(after.replace(tzinfo=ET), today).timestamp() <= stamp / 1000 <= now and last and 0 < last * 100 <= cut + 1e-9:
        return Cross("last_trade", _utc(stamp / 1000), round(last * 100, 6))
    if watch.cut_bars_checked_at and _utc(now) - watch.cut_bars_checked_at < timedelta(seconds=BAR_SECONDS):
        return None
    watch.cut_bars_checked_at = _utc(now)
    end = datetime.fromtimestamp(now, ET).replace(tzinfo=None)
    bars = leak_bill._bars(trade, fast=True, through=end)
    # Bars after the buy's own minute (its low may predate the fill), and from today's session only: a dip in an earlier
    # session is not a ping now.
    first = max((opened_at + timedelta(minutes=1)).replace(second=0, microsecond=0), end.replace(hour=0, minute=0, second=0, microsecond=0))
    lows = [(at, low) for at, low in leak_bill.marks(bars, field="l") if first <= at <= end]
    watch.cut_bars_issue = None if lows else "No usable one-minute lows returned."
    for at, low in lows:
        if low <= cut + 1e-9:
            return Cross("minute_bar", at.replace(tzinfo=ET).astimezone(UTC).replace(tzinfo=None), low)
    return None


def week(db: Session, start: datetime, end: datetime) -> dict:
    from collections import Counter
    from app.engine import fill_interrupts
    from app.models import FillInterrupt, PhonePing, PositionAlert
    late, crosses = {}, {}
    for row in db.exec(select(FillInterrupt).where(FillInterrupt.kinds.contains("cut_line"), FillInterrupt.delivery == "sent",
                       FillInterrupt.delivered_at >= start, FillInterrupt.delivered_at < end)).all():
        sent = row.delivered_at.replace(tzinfo=UTC).timestamp()
        if fill_interrupts.late_cut_note(row.executed_at, sent):
            late[f"{row.account_id}:{row.fill_key}"] = row.late_reason or "Delivery took over 15 minutes"
    for alert in db.exec(select(PositionAlert).where(PositionAlert.kind == "cut_cross", PositionAlert.delivery == "sent",
                         PositionAlert.delivered_at >= start, PositionAlert.delivered_at < end)).all():
        crosses[f"{alert.account_id}:{alert.source_key}"] = alert.cross_source
    # Include buys still waiting for their email. An adopted ping has the same anchor as its journal row.
    for ping in db.exec(select(PhonePing).where(PhonePing.sender == "provisional_fills", PhonePing.decision == "sent",
                        PhonePing.delivered_at >= start, PhonePing.delivered_at < end)).all():
        details = ping.cut_details or {}
        if details.get("unconfirmed"):
            continue
        if ping.kind == "cut_cross" and details.get("cross_source"):
            crosses[ping.anchor] = details["cross_source"]
        if ping.kind == "cut_line" and details.get("late_reason"):
            late[ping.anchor] = details["late_reason"]
    intervals = db.exec(select(CutUnpricedInterval.started_at, CutUnpricedInterval.ended_at).where(
        CutUnpricedInterval.started_at < end, CutUnpricedInterval.ended_at > start)).all()
    seconds = sum((min(stop, end) - max(begin, start)).total_seconds() for begin, stop in intervals)
    sources = Counter(crosses.values())
    return {"late": len(late), "late_reasons": dict(Counter(late.values())), "last_trade": sources["last_trade"],
            "minute_bar": sources["minute_bar"], "unpriced_minutes": round(seconds / 60, 1)}
