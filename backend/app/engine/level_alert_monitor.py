"""The level alert monitor (Charts C5.1): judges every active alert whether or
not a chart is open, records each firing once and delivers it to the phone.

It runs in the API process beside the one Tradier market stream
(``chart_stream.py``) and adds the alerted symbols to that stream's single
subscription while any session could trade (04:00-20:00 New York). Three
things happen in order on each pass of one loop, at least every
``SWEEP_SECONDS`` and at once when a trade fires an alert or an alert changes:

1. **Record.** A firing found on the stream waits in memory only until this
   pass writes it. The event row's unique (alert, generation) is the
   deduplication: a reconnect, a restart or the sweep finding the same firing
   again cannot record a second one.
2. **Deliver.** Pending events are claimed one at a time (an update that only
   one process can win), sent through ntfy and marked sent, or put back with a
   backoff. Delivery is at-least-once; a claim older than two minutes (a crash
   mid-send) is put back. An event not delivered within six hours expires.
3. **Sweep.** For each alerted symbol, today's 1-minute bars through the chart
   feed's shared, cached and budgeted read (the same request an open chart
   makes, so a charted symbol costs nothing extra). "Closes beyond" alerts are
   judged on its closed candles. Touch and cross alerts are judged on minutes
   the stream did not cover: a restart, a reconnect or an outage.
"""

import asyncio
from datetime import UTC, date, datetime
import logging
import time
from typing import Callable
import uuid

from sqlalchemy import update
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, select

from app.engine import day_call, day_lock, day_plan, hold_check_ins, expression_recorder, fill_interrupts, intraday_momentum_book, level_alerts, notification_policy, overnight_book, phone, ping_images, practice_goal, provisional_alerts
from app.engine import position_alerts
from app.engine.chart_feed import ChartFeedError
from app.engine.chart_math import ET, chart_bars, normalize_bars, session_windows
from app.models import LevelAlert, LevelAlertEvent

log = logging.getLogger(__name__)

SWEEP_SECONDS = 20
CLAIM_SECONDS = 120
EXPIRE_SECONDS = 6 * 3600
BACKOFF = (30, 60, 120, 300, 900)
UNCONFIGURED_RETRY = 300
STREAM_HOURS = (4 * 60 - 5, 20 * 60 + 5)  # New York minutes when trades can print, with a margin
EXPIRY_REBUILD_SECONDS = 5 * 60  # how often an option left open past its expiration is looked for


def _utc(stamp: float) -> datetime:
    return datetime.fromtimestamp(stamp, UTC).replace(tzinfo=None)


def _epoch(moment: datetime) -> float:
    return moment.replace(tzinfo=UTC).timestamp()


def _span(day: date, windows: list[tuple[str, int, int]], session: str) -> tuple[float, float]:
    """When an alert's session runs on ``day``: the regular hours, or premarket through postmarket."""
    parts = [w for w in windows if session == "extended" or w[0] == "regular"]
    start, end = min(w[1] for w in parts), max(w[2] for w in parts)
    return tuple(datetime(day.year, day.month, day.day, m // 60, m % 60, tzinfo=ET).timestamp() for m in (start, end))


class LevelAlertMonitor:
    def __init__(self, engine, stream=None, *, feed=None, calendar=None, splits=None,
                 clock: Callable[[], float] = time.time, sweep_seconds: float = SWEEP_SECONDS, paper=None, scanner=None,
                 positions=None, nudges=None, time_stops=None, prep=None, week_review=None, day_replay=None, evening_review=None,
                 follow_ups=None, interrupts=None, expressions=None, paper_review=None, overnight=None, momentum=None,
                 day_locks=None, day_plans=None, check_ins=None, day_calls=None, provisional=None):
        self.engine = engine
        self.paper = paper  # Practice paper plans (A2), judged on the same pass and the same feed
        self.scanner = scanner  # Paper S1 and/or stock-only awareness; each retains its own enable flag.
        self.positions = positions  # Open-trade give-back and expiry alerts, when POSITION_ALERTS_ENABLED
        self.nudges = nudges  # Unplanned-entry plan nudges, when PLAN_NUDGE_ENABLED
        self.time_stops = time_stops  # Copilot plans' time stops, when PLAN_TIME_STOPS_ENABLED
        if interrupts is None and fill_interrupts.active():
            interrupts = fill_interrupts.FillInterrupts(engine, calendar, clock=clock)
        self.interrupts = interrupts  # Fill-time pattern interrupts and the size guard, when FILL_INTERRUPTS_ENABLED or SIZE_GUARD_ENABLED
        if day_locks is None and day_lock.enabled():
            day_locks = day_lock.DayLock(engine, calendar, clock=clock)
        self.day_locks = day_locks  # The real-money daily loss lock and green walk-away pings, when DAY_LOCK_ALERTS
        if day_plans is None and day_plan.enabled():
            day_plans = day_plan.DayPlanPings(engine, calendar, clock=clock)
        self.day_plans = day_plans  # The pre-market plan's max-size and exit-time pings, when DAY_PLAN_ALERTS
        if day_calls is None and day_call.enabled():
            day_calls = day_call.DayCalls(calendar, feed, clock=clock)
        self.day_calls = day_calls  # Claude's risk-on/off day call and its flip checks, when DAY_CALL_ENABLED
        if check_ins is None and hold_check_ins.enabled():
            check_ins = hold_check_ins.HoldCheckIns(engine, calendar, clock=clock)
        self.check_ins = check_ins  # The ping card's Keep holding check-in pings, when HOLD_CHECK_IN_PINGS
        if provisional is None and provisional_alerts.enabled():
            provisional = provisional_alerts.ProvisionalAlerts(engine, calendar, clock=clock)
        self.provisional = provisional  # Cut-line, cross and no-exit pings from Robinhood's order history, when PROVISIONAL_FILL_ALERTS
        if expressions is None and expression_recorder.enabled():
            try:
                expressions = expression_recorder.ExpressionRecorder(engine, calendar, clock=clock)
            except Exception:  # an unusable EXPRESSION_RECORDER_PATH turns off this stage, not the monitor
                log.exception("Expression recorder could not open its file; it stays off")
        self.expressions = expressions  # Alternative expressions quoted at each option fill, when EXPRESSION_RECORDER_ENABLED
        if overnight is None and overnight_book.enabled():
            try:
                overnight = overnight_book.OvernightBook(calendar, clock=clock)
            except Exception:  # an unusable OVERNIGHT_BOOK_PATH turns off this stage, not the monitor
                log.exception("Overnight book could not open its file; it stays off")
        self.overnight = overnight  # The QQQ overnight paper book, when OVERNIGHT_BOOK_ENABLED
        if momentum is None and intraday_momentum_book.enabled():
            try:
                momentum = intraday_momentum_book.IntradayMomentumBook(calendar, feed, clock=clock)
            except Exception:  # an unusable INTRADAY_MOMENTUM_BOOK_PATH turns off this stage, not the monitor
                log.exception("Intraday momentum book could not open its file; it stays off")
        self.momentum = momentum  # The QQQ intraday momentum paper book, when INTRADAY_MOMENTUM_BOOK_ENABLED
        self.follow_ups = follow_ups  # notification_policy.FollowUps: what the owner did after each ping
        self.prep = prep  # The copilot's pre-market prep ping, when PREMARKET_PREP_ENABLED
        self.week_review = week_review  # The automatic week review ping, when WEEK_REVIEW_AUTO_ENABLED
        self.day_replay = day_replay  # Watch your day's clips and ping at the close, when DAY_REPLAY_ENABLED
        self.evening_review = evening_review  # The evening review ping, when EVENING_REVIEW_PING_ENABLED
        self.paper_review = paper_review  # The Friday paper review and its ping, while the copilot lab is on
        self.stream = stream
        self.feed = feed
        self.calendar = calendar
        self.splits = splits
        self.clock = clock
        self.sweep_seconds = sweep_seconds
        # Read on the event loop by the stream's tick hook; replaced whole by each reload.
        self._watched: dict[uuid.UUID, dict] = {}
        self._firing: set[tuple[uuid.UUID, int]] = set()
        self._found: list[dict] = []
        self._loop: asyncio.AbstractEventLoop | None = None
        self._wake: asyncio.Event | None = None
        self._task: asyncio.Task | None = None
        self._expiry_checked = 0.0

    # ------------------------------------------------------------ lifecycle

    async def start(self) -> None:
        self._loop = asyncio.get_running_loop()
        self._wake = asyncio.Event()
        self._task = asyncio.create_task(self._run())

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None

    def changed(self) -> None:
        """An alert was added, removed or re-armed: reload now. Safe from any thread."""
        if self._loop is not None and self._wake is not None:
            self._loop.call_soon_threadsafe(self._wake.set)

    async def _run(self) -> None:
        while True:
            try:
                await self.run_once()
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("Level alert pass failed")
            try:
                await asyncio.wait_for(self._wake.wait(), timeout=self.sweep_seconds)
            except asyncio.TimeoutError:
                pass
            self._wake.clear()

    async def run_once(self) -> None:
        try:
            await self._run_alerts()
        finally:
            # Paper plans are judged even when a level-alert stage failed this pass.
            try:
                if self.paper is not None:
                    try:
                        await asyncio.to_thread(self.paper.run)
                    finally:
                        await asyncio.to_thread(self.paper.deliver)
            finally:
                try:
                    if self.scanner is not None:
                        await asyncio.to_thread(self.scanner.run)
                finally:
                    cut_first = self.interrupts is not None and fill_interrupts.cut_line_enabled() and position_alerts.cut_cross_enabled()
                    try:
                        try:
                            # Send the entry line before a recovered cross can hold it in the quiet window.
                            if cut_first:
                                await self._run_interrupts()
                        finally:
                            if self.positions is not None:
                                try:
                                    await asyncio.to_thread(self.positions.run)
                                finally:
                                    await asyncio.to_thread(self.positions.deliver)
                    finally:
                        try:
                            if self.nudges is not None:
                                try:
                                    await asyncio.to_thread(self.nudges.run)
                                finally:
                                    await asyncio.to_thread(self.nudges.deliver)
                        finally:
                            try:
                                if self.time_stops is not None:
                                    try:
                                        await asyncio.to_thread(self.time_stops.run)
                                    finally:
                                        await asyncio.to_thread(self.time_stops.deliver)
                            finally:
                                try:
                                    if self.prep is not None:
                                        try:
                                            await asyncio.to_thread(self.prep.run)  # claims only; the prep runs on its own thread
                                        finally:
                                            await asyncio.to_thread(self.prep.deliver)
                                finally:
                                    try:
                                        if self.week_review is not None:
                                            try:
                                                await asyncio.to_thread(self.week_review.run)  # claims only, as the prep
                                            finally:
                                                await asyncio.to_thread(self.week_review.deliver)
                                    finally:
                                        try:
                                            if self.day_replay is not None:
                                                try:
                                                    await asyncio.to_thread(self.day_replay.run)  # claims only; builds on its own thread
                                                finally:
                                                    await asyncio.to_thread(self.day_replay.deliver)
                                        finally:
                                            try:
                                                try:
                                                    if self.evening_review is not None:
                                                        try:
                                                            await asyncio.to_thread(self.evening_review.run)
                                                        finally:
                                                            await asyncio.to_thread(self.evening_review.deliver)
                                                finally:
                                                    if self.paper_review is not None:
                                                        try:
                                                            await asyncio.to_thread(self.paper_review.run)  # writes on its own thread
                                                        finally:
                                                            await asyncio.to_thread(self.paper_review.deliver)
                                            finally:
                                                try:
                                                    if self.interrupts is not None and not cut_first:
                                                        await self._run_interrupts()
                                                finally:
                                                    try:
                                                        if self.expressions is not None:
                                                            await asyncio.to_thread(self.expressions.run)
                                                    finally:
                                                        if self.overnight is not None:
                                                            await asyncio.to_thread(self.overnight.run)  # never raises
                                                        if self.momentum is not None:
                                                            await asyncio.to_thread(self.momentum.run)  # never raises
                                                        if self.day_locks is not None:
                                                            await asyncio.to_thread(self.day_locks.run)  # never raises
                                                        if self.day_plans is not None:
                                                            await asyncio.to_thread(self.day_plans.run)  # never raises
                                                        if self.day_calls is not None:
                                                            await asyncio.to_thread(self.day_calls.run)  # never raises; asks on its own thread
                                                        if self.check_ins is not None:
                                                            await asyncio.to_thread(self.check_ins.run)  # never raises
                                                        if self.provisional is not None:
                                                            await asyncio.to_thread(self.provisional.run)  # never raises
                                                        if self.follow_ups is not None:
                                                            await asyncio.to_thread(self.follow_ups.run)
                                                        await asyncio.to_thread(self.settle_expired)  # never raises

    async def _run_interrupts(self):
        try:
            await asyncio.to_thread(self.interrupts.run)
        finally:
            await asyncio.to_thread(self.interrupts.deliver)

    def settle_expired(self) -> None:
        """Every ``EXPIRY_REBUILD_SECONDS``: when an option is still open past its expiration (from 16:30 New York on
        its last day, ``reconstructor.expiry_cutoff``), queue the trade rebuild that writes it off
        (``sync.queue_expiry_rebuild``). Without it the journal shows the position as held, with no loss, until the
        next fill or scheduled sync, which the Friday week review (16:45) and that evening's reads come before. The
        same check catches a saved fill that no rebuild has put in a trade."""
        now = self.clock()
        if now - self._expiry_checked < EXPIRY_REBUILD_SECONDS:
            return
        self._expiry_checked = now
        try:
            from app.routers import sync  # the job queue lives with the Sync Center's routes
            with Session(self.engine) as db:
                if sync.queue_expiry_rebuild(db) is not None:
                    log.info("Queued a trade rebuild for expired options or unmatched fills")
        except Exception:  # noqa: BLE001 - one bad pass never stops the monitor
            log.exception("Expired-option rebuild check failed")

    async def _run_alerts(self) -> None:
        await self._record_found()
        await asyncio.to_thread(self.deliver)
        await asyncio.to_thread(self.reload)
        if self.stream is not None and self.symbols():
            self.stream.ensure_running()
        fired = await asyncio.to_thread(self.sweep)
        if fired:
            self._found.extend(fired)
            await self._record_found()
            await asyncio.to_thread(self.deliver)

    async def _record_found(self) -> None:
        """Write the firings waiting in memory. If the database fails, they wait for the next pass:
        their alerts are held out of judging until then, so dropping them would lose the firing."""
        found, self._found = self._found, []
        if not found:
            return
        try:
            await asyncio.to_thread(self.record, found)
        except Exception:
            self._found = found + self._found  # recording again is safe: a written firing is skipped
            raise

    # ------------------------------------------------------------ the stream

    def symbols(self) -> set[str]:
        """Symbols the stream should carry for touch and cross alerts, while trades can print."""
        moment = datetime.fromtimestamp(self.clock(), ET)
        minute = moment.hour * 60 + moment.minute
        if moment.weekday() >= 5 or not STREAM_HOURS[0] <= minute < STREAM_HOURS[1]:
            return set()
        return {alert["symbol"] for alert in self._watched.values() if alert["condition"] != "closes_beyond"}

    def on_tick(self, tick: dict) -> None:
        """One validated trade, before coalescing. Runs on the event loop: memory only."""
        for alert in self._watched.values():
            if alert["symbol"] != tick["symbol"] or alert["condition"] == "closes_beyond":
                continue
            if alert["session"] == "regular" and tick["session"] != "regular":
                continue
            if tick["at"] < alert["armed_at"] or (alert["id"], alert["generation"]) in self._firing:
                continue
            if level_alerts.trade_fires(alert["condition"], alert["direction"], alert["level"], tick["price"]):
                self._firing.add((alert["id"], alert["generation"]))
                self._found.append(self._event(alert, tick["price"], tick["at"], "stream", None))
                if self._wake is not None:
                    self._wake.set()

    def _event(self, alert: dict, price: float, at: float, source: str, bar_time: int | None) -> dict:
        return {"alert_id": alert["id"], "generation": alert["generation"], "level": alert["level"], "price": price,
                "event_at": at, "source": source, "bar_time": bar_time, "detected_at": self.clock()}

    # ------------------------------------------------------------ reload

    def reload(self) -> None:
        """Active alerts from the database, each on today's price basis."""
        today = datetime.fromtimestamp(self.clock(), ET).date()
        with Session(self.engine) as db:
            rows = db.exec(select(LevelAlert).where(LevelAlert.state == "active")).all()
        watched = {}
        for row in rows:
            if (row.id, row.generation) in self._firing:
                continue
            watched[row.id] = {
                "id": row.id, "generation": row.generation, "symbol": row.symbol, "condition": row.condition,
                "interval": row.interval, "session": row.session, "direction": row.direction,
                "level": self._level(row.symbol, row.price, row.created_on, today),
                "armed_at": _epoch(row.armed_at), "checked_through": row.checked_through,
            }
        self._watched = watched

    def _level(self, symbol: str, price: float, created_on: date, today: date) -> float:
        if self.splits is None or created_on >= today:
            return price
        info = self.splits.get(symbol, today)
        return level_alerts.on_today_basis(price, created_on, info["splits"])

    # ------------------------------------------------------------ sweep

    def sweep(self) -> list[dict]:
        """Judge closed candles and uncovered minutes; returns firings and saves each alert's progress.

        A symbol's minutes are read only when a candle of an alert's session
        may have become final since the alert was last judged: never on a
        closed day, before the session or once its last candle was judged, and
        touch or cross alerts the stream covered throughout need no read at all.
        """
        if self.feed is None or not self._watched:
            return []
        now = self.clock()
        today = datetime.fromtimestamp(now, ET).date()
        if now < datetime(today.year, today.month, today.day, 4, tzinfo=ET).timestamp():
            return []  # no minutes yet; Tradier refuses a start in the future
        hours = self.calendar.hours(today) if self.calendar is not None else None
        windows = session_windows(today, hours)
        if not windows:
            return []  # a weekend or a market holiday: nothing trades
        # The newest minute end that can be final: every candle ends on a minute.
        mark = int((now - level_alerts.LATENESS) // 60) * 60
        fired, progress = [], {}
        for symbol in sorted({alert["symbol"] for alert in self._watched.values()}):
            due = []
            for alert in self._watched.values():
                if alert["symbol"] != symbol or (alert["id"], alert["generation"]) in self._firing:
                    continue
                start, end = _span(today, windows, alert["session"])
                limit = min(mark, end)  # judged no further than the session's last candle
                after = max(alert["checked_through"] or 0, alert["armed_at"])
                if limit <= max(after, start):
                    continue
                if alert["condition"] != "closes_beyond" and self.stream is not None and self.stream.covered(symbol, after, limit):
                    progress[alert["id"]] = alert["checked_through"] = limit  # the stream judged every trade
                    continue
                due.append((alert, limit))
            if not due:
                continue
            try:
                data, _, _ = self.feed.read("/v1/markets/timesales", {
                    "symbol": symbol, "interval": "1min", "session_filter": "all",
                    "start": today.strftime("%Y-%m-%d 04:00"), "end": today.strftime("%Y-%m-%d 20:00"),
                }, 15)
            except ChartFeedError as exc:
                log.info("Level alert sweep skipped %s: %s", symbol, exc)
                continue
            series = (data or {}).get("series") or {}
            rows = series.get("data") if isinstance(series, dict) else None
            minutes = normalize_bars(rows if isinstance(rows, list) else [rows] if isinstance(rows, dict) else [])
            for alert, limit in due:
                found, checked = self._judge(alert, minutes, hours, today, now)
                if found:
                    self._firing.add((alert["id"], alert["generation"]))
                    fired.append(found)
                    continue
                # Judged through `limit` even where no candle traded, so a quiet minute is not read again.
                checked = max(checked or 0, limit)
                if checked != alert["checked_through"]:
                    progress[alert["id"]] = alert["checked_through"] = checked
        if progress:
            with Session(self.engine) as db:
                for alert_id, checked in progress.items():
                    db.exec(update(LevelAlert).where(LevelAlert.id == alert_id, LevelAlert.state == "active")
                            .values(checked_through=checked))
                db.commit()
        return fired

    def _judge(self, alert: dict, minutes: list[dict], hours, today: date, now: float) -> tuple[dict | None, int | None]:
        after = max(alert["checked_through"] or 0, alert["armed_at"])
        if alert["condition"] == "closes_beyond":
            bars = level_alerts.final(chart_bars(minutes, [], alert["interval"], alert["session"], {today: hours}), now, after)
            for bar in bars:
                if level_alerts.close_fires(alert["direction"], alert["level"], bar):
                    return self._event(alert, bar["close"], bar["end_time"], "closed_bar", bar["time"]), None
        else:
            # A minute that started before the alert was armed may hold trades from before it.
            bars = [bar for bar in level_alerts.final(chart_bars(minutes, [], "1m", alert["session"], {today: hours}), now, after)
                    if bar["time"] >= alert["armed_at"]]
            for bar in bars:
                if self.stream is not None and self.stream.covered(alert["symbol"], bar["time"], bar["end_time"]):
                    continue  # the stream judged every trade in this minute
                if level_alerts.minute_fires(alert["condition"], alert["direction"], alert["level"], bar):
                    extreme = bar["high"] if alert["direction"] == "up" else bar["low"]
                    return self._event(alert, extreme, bar["time"], "minute_bars", bar["time"]), None
        return None, (max(int(bar["end_time"]) for bar in bars) if bars else None)

    # ------------------------------------------------------------ record

    def record(self, found: list[dict]) -> None:
        """Write each firing once; an alert removed or re-armed meanwhile records nothing."""
        for event in found:
            with Session(self.engine) as db:
                alert = db.get(LevelAlert, event["alert_id"])
                if alert is None or alert.generation != event["generation"] or alert.state != "active":
                    continue
                db.add(LevelAlertEvent(alert_id=alert.id, generation=alert.generation, level=event["level"], price=event["price"],
                                       source=event["source"], event_at=_utc(event["event_at"]), bar_time=event["bar_time"],
                                       detected_at=_utc(event["detected_at"])))
                alert.state = "fired"
                alert.fired_at = _utc(event["event_at"])
                try:
                    db.commit()
                except IntegrityError:
                    db.rollback()  # another detector or process recorded this firing first
                    continue
                log.info("Level alert %s fired (%s)", alert.id, event["source"])

    # ------------------------------------------------------------ deliver

    def deliver(self) -> None:
        now = self.clock()
        with Session(self.engine) as db:
            db.exec(update(LevelAlertEvent).where(LevelAlertEvent.delivery == "sending", LevelAlertEvent.claimed_at < _utc(now - CLAIM_SECONDS))
                    .values(delivery="pending"))
            db.commit()
            due = db.exec(select(LevelAlertEvent.id).where(LevelAlertEvent.delivery == "pending")
                          .where((LevelAlertEvent.next_attempt_at.is_(None)) | (LevelAlertEvent.next_attempt_at <= _utc(now)))
                          .order_by(LevelAlertEvent.detected_at).limit(20)).all()
        for event_id in due:
            self._send(event_id)

    def _send(self, event_id: uuid.UUID) -> None:
        now = self.clock()
        with Session(self.engine) as db:
            claimed = db.exec(update(LevelAlertEvent).where(LevelAlertEvent.id == event_id, LevelAlertEvent.delivery == "pending")
                              .values(delivery="sending", claimed_at=_utc(now)))
            db.commit()
            if claimed.rowcount != 1:
                return  # another process or pass has it
            event = db.get(LevelAlertEvent, event_id)
            alert = db.get(LevelAlert, event.alert_id)
            if alert is None:
                return
            if now - _epoch(event.detected_at) > EXPIRE_SECONDS:
                event.delivery, event.last_error = "expired", "Not delivered within six hours, so it was not sent late."
                db.commit()
                return
            if not phone.configured():
                event.delivery, event.next_attempt_at = "pending", _utc(now + UNCONFIGURED_RETRY)
                event.last_error = "Phone alerts are not set up on this server (NTFY_URL is not set)."
                db.commit()
                return
            fired = {"level": event.level, "price": event.price, "event_at": _epoch(event.event_at), "source": event.source,
                     "bar_time": event.bar_time, "detected_at": _epoch(event.detected_at)}
            investigation = _uuid(alert.source_id) if alert.source_kind == "copilot" else None
            ticket = None
            if investigation and alert.plan_role in level_alerts.PLAN_ROLES:
                # One of a confirmed plan's levels: the message names the plan, and the tap opens its investigation
                # with the question ready (never sent on its own). The notification policy may hold it (the daily cap,
                # or a ping for the same position moments earlier); an invalidation is never over the cap.
                title, body, path = level_alerts.plan_message(alert.symbol, alert.plan_role, investigation, fired)
                practice = practice_line(db, alert.plan_role, fired["event_at"])
                body += f"\n{practice}" if practice else ""
                anchor, trade_id = notification_policy.symbol_anchor(db, alert.symbol)
                ticket = notification_policy.decide(db, sender="level_alerts", source_id=str(event.id), kind=alert.plan_role, title=title,
                                                    body=body, now=now, anchor=anchor, symbol=alert.symbol, trade_id=trade_id)
                if ticket.held:
                    event.delivery, event.last_error = "held", ticket.reason
                    db.commit()
                    return
                body += ticket.append
            else:
                title, body = level_alerts.message(
                    {"symbol": alert.symbol, "condition": alert.condition, "interval": alert.interval, "direction": alert.direction, "label": alert.label},
                    fired)
                # Confirmed in the Copilot Lab: a tap opens the investigation it came from.
                path = f"/copilot-lab?investigation={investigation}" if investigation else None
            # A plan's level carries its chart (the last 90 minutes, the plan's levels and any fill); other alerts are text.
            image = (ping_images.picture(ping_images.prepare(db, _picture, alert, event, title, now))
                     if ticket is not None and event.attempts == 0 else None)  # a retry goes as text
            image_state = "none"
            event.attempts += 1
            try:
                if path:
                    _, image_state = phone.send(title, body, kind=alert.plan_role or "level_alert", image=image, path=path, direct_click=True)
                else:
                    phone.send(title, body, kind="level_alert", path=phone.desk_link("/charts", symbol=alert.symbol))
            except phone.SendError as exc:
                event.delivery = "pending"
                event.next_attempt_at = _utc(now + BACKOFF[min(event.attempts, len(BACKOFF)) - 1])
                event.last_error = str(exc)
                db.commit()
                log.warning("Level alert delivery failed (attempt %d): %s", event.attempts, exc)
                return
            event.delivery, event.delivered_at, event.last_error = "sent", _utc(self.clock()), None
            if ticket is not None:
                notification_policy.delivered(db, ticket, now)
                ping_images.record(db, ticket, image_state)
            db.commit()


def _picture(db: Session, alert: LevelAlert, event: LevelAlertEvent, title: str, now: float):
    levels = ping_images.plan_levels(db, alert.source_id) or ((alert.plan_role, event.level),)
    _, trade_id = notification_policy.symbol_anchor(db, alert.symbol)
    return ping_images.plan_level(title, alert.symbol, levels, _epoch(event.event_at), ping_images.entry_fills(db, trade_id), now)


def _uuid(value: str | None) -> str | None:
    """The canonical id when ``value`` is a UUID, else None: nothing else is put into a notification's link."""
    try:
        return str(uuid.UUID(value or ""))
    except ValueError:
        return None


def alert_rows(db: Session, limit: int = 50) -> list[dict]:
    """Active alerts first, then fired ones newest first, each with its latest firing."""
    alerts = db.exec(select(LevelAlert)).all()
    alerts = sorted(alerts, key=lambda a: (a.state != "active", -(_epoch(a.fired_at) if a.fired_at else _epoch(a.created_at))))[:limit]
    events = {}
    if alerts:
        for event in db.exec(select(LevelAlertEvent).where(LevelAlertEvent.alert_id.in_([a.id for a in alerts]))).all():
            held = events.get(event.alert_id)
            if held is None or event.generation > held.generation:
                events[event.alert_id] = event
    rows = []
    for alert in alerts:
        event = events.get(alert.id)
        if event is not None and event.generation != alert.generation:
            event = None  # an earlier arming's firing
        rows.append({
            "id": str(alert.id), "symbol": alert.symbol, "price": alert.price, "created_on": alert.created_on.isoformat(),
            "condition": alert.condition, "interval": alert.interval, "session": alert.session, "direction": alert.direction,
            "source_kind": alert.source_kind, "source_id": alert.source_id, "label": alert.label, "plan_role": alert.plan_role, "state": alert.state,
            "armed_at": int(_epoch(alert.armed_at)),
            "event": None if event is None else {
                "level": event.level, "price": event.price, "source": event.source, "event_at": int(_epoch(event.event_at)),
                "detected_at": int(_epoch(event.detected_at)), "delivery": event.delivery, "attempts": event.attempts,
                "delivered_at": int(_epoch(event.delivered_at)) if event.delivered_at else None, "error": event.last_error,
            },
        })
    return rows


def create_alert(db: Session, *, symbol: str, price: float, reference: float, condition: str, interval: str | None,
                 session: str, source_kind: str, source_id: str | None, label: str, now: float, plan_role: str | None = None) -> LevelAlert:
    """Validate and save one alert. Raises ValueError with what the user should read."""
    way = level_alerts.direction(reference, price)
    if way is None:
        raise ValueError("Price is at this level now, so the alert has no side to wait on.")
    if condition not in level_alerts.CONDITIONS:
        raise ValueError("Choose touches, crosses or closes beyond.")
    if condition == "closes_beyond" and interval not in level_alerts.CLOSE_INTERVALS:
        raise ValueError("Choose a 1-minute to 4-hour candle for a close beyond the level.")
    if session not in level_alerts.SESSIONS:
        raise ValueError("Choose regular or extended hours.")
    active = db.exec(select(LevelAlert).where(LevelAlert.state == "active")).all()
    if len(active) >= level_alerts.MAX_ACTIVE:
        raise ValueError(f"{level_alerts.MAX_ACTIVE} alerts are already active. Remove one first.")
    if symbol not in {a.symbol for a in active} and len({a.symbol for a in active}) >= level_alerts.MAX_SYMBOLS:
        raise ValueError(f"Alerts can watch {level_alerts.MAX_SYMBOLS} symbols at once, to stay within the market-data allowance.")
    interval = interval if condition == "closes_beyond" else None
    today = datetime.fromtimestamp(now, ET).date()
    for other in active:
        if (other.symbol, other.condition, other.interval, other.created_on) == (symbol, condition, interval, today) and abs(other.price - price) < 1e-6:
            raise ValueError("This alert is already set.")
    alert = LevelAlert(symbol=symbol, price=price, created_on=today, condition=condition, interval=interval, session=session,
                       direction=way, source_kind=source_kind, source_id=source_id, label=label[:level_alerts.LABEL_MAX], plan_role=plan_role,
                       created_at=_utc(now), armed_at=_utc(now))
    db.add(alert)
    db.commit()
    db.refresh(alert)
    return alert


def rearm_alert(db: Session, alert: LevelAlert, *, price: float, reference: float, now: float) -> LevelAlert:
    """Arm a fired alert again at ``price`` (on today's basis), which way ``reference`` says."""
    way = level_alerts.direction(reference, price)
    if way is None:
        raise ValueError("Price is at this level now, so the alert has no side to wait on.")
    alert.price, alert.created_on, alert.direction = price, datetime.fromtimestamp(now, ET).date(), way
    alert.state, alert.generation, alert.armed_at = "active", alert.generation + 1, _utc(now)
    alert.checked_through, alert.fired_at = None, None
    db.commit()
    db.refresh(alert)
    return alert



def practice_line(db: Session, role: str | None, event_at: float) -> str | None:
    """The practice goal's sentence on a plan's invalidation ping while the goal is exiting at the invalidation
    (``practice_goal.ping_line``, as of the break's day); None, never an error, otherwise."""
    if role != "invalidation":
        return None
    try:
        return practice_goal.ping_line(db, "exit_at_invalidation", datetime.fromtimestamp(event_at, ET).date())
    except Exception:  # noqa: BLE001 - the ping matters more than its extras
        log.warning("Practice line skipped", exc_info=True)
        return None
