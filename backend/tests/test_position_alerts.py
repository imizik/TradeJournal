"""Open-trade phone alerts: give-back after a gain, and last-day expiry. Phone only;
nothing here places or changes an order."""

from datetime import UTC, date, datetime
from uuid import UUID

from fastapi import FastAPI
from fastapi.testclient import TestClient
import httpx
import pytest
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine, select

from app.database import get_session
from app.engine import alert_feedback, ntfy, position_alerts, reconstructor
from app.engine.chart_math import ET
from app.engine.position_alerts import PositionAlerts
from app.engine.tradier import TradierError, TradierQuote
from app.models import Account, Fill, PositionAlert, PositionWatch, Trade, TradeFill, TradePathMetrics
from app.routers import position_alerts as position_alerts_router
from app.routers.fills import _rebuild_trades

ROTH = UUID(int=1)
WED = date(2026, 10, 21)
FRI = date(2026, 10, 23)
OCC = "SNDK261023C00230000"
n = iter(range(100, 10_000))
OFF_CONTEXT = "\n\nSince-entry context unavailable: Radar recording is off."


def at(day: date, hhmm: str) -> float:
    h, m = map(int, hhmm.split(":"))
    return datetime(day.year, day.month, day.day, h, m, tzinfo=ET).timestamp()


class Clock:
    def __init__(self, now):
        self.now = now

    def __call__(self):
        return self.now


class Calendar:
    def __init__(self, close=960, status="open"):
        self.close, self.status = close, status

    def hours(self, day):
        return {"status": self.status, "open": 570, "close": self.close}


class Quotes:
    """Tradier's per-share bid and ask for the contract, quoted ``age`` seconds before the clock."""

    def __init__(self, clock):
        self.clock, self.bid, self.ask, self.age, self.ask_age, self.calls, self.fail = clock, None, None, 5, 5, 0, False

    def set(self, bid, ask=None):
        self.bid, self.ask = bid, ask if ask is not None else round(bid + 0.04, 2)

    def __call__(self, symbols):
        self.calls += 1
        if self.fail:
            raise TradierError("down")
        if self.bid is None:
            return {}
        bid_at, ask_at = int((self.clock() - self.age) * 1000), int((self.clock() - self.ask_age) * 1000)
        return {s: TradierQuote(symbol=s, bid=self.bid, ask=self.ask, bid_date=bid_at, ask_date=ask_at) for s in symbols}


def fill(db, side, qty, price, when, expiration=FRI, account_id=ROTH, option_type="call"):
    i = next(n)
    db.add(Fill(id=UUID(int=i), account_id=account_id, ticker="SNDK", instrument_type="option", side=side, contracts=qty, price=price,
                executed_at=datetime.fromisoformat(when), raw_email_id=f"gmail:{i}", option_type=option_type, strike=230,
                expiration=expiration))
    db.commit()
    _rebuild_trades(db, "test")
    db.commit()


class _Wednesday(date):
    @classmethod
    def today(cls):
        return WED


@pytest.fixture(autouse=True)
def on_wednesday(monkeypatch):
    """Trade rebuilds expire contracts past the machine's own date; these trades are held on WED, whatever today is."""
    monkeypatch.setattr(reconstructor, "expiry_cutoff", lambda now=None: _Wednesday.today())
    monkeypatch.setattr("app.engine.leak_bill._bars", lambda *args, **kwargs: [])
    monkeypatch.setenv("RADAR_ENABLED", "false")


@pytest.fixture
def engine():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    SQLModel.metadata.create_all(engine)
    with Session(engine) as db:
        db.add(Account(id=ROTH, name="Roth", type="roth_ira", last4="8267"))  # Robinhood accounts leave broker empty
        db.commit()
    yield engine
    engine.dispose()


@pytest.fixture
def world(engine):
    clock = Clock(at(WED, "10:00"))
    quotes = Quotes(clock)
    watcher = PositionAlerts(engine, Calendar(), clock=clock, quotes=quotes, underlying=lambda symbols: {})
    return clock, quotes, watcher


def step(clock, watcher, seconds=31):
    clock.now += seconds
    watcher.run()


def alerts(engine):
    with Session(engine) as db:
        return db.exec(select(PositionAlert).order_by(PositionAlert.detected_at)).all()


def test_a_gain_given_back_sends_one_alert(engine, world):
    clock, quotes, watcher = world
    with Session(engine) as db:
        fill(db, "buy_to_open", 2, 400, "2026-10-21T09:45")  # $800 in
    quotes.set(4.50)  # mid $4.52: +13%, +$104 -> armed
    step(clock, watcher)
    quotes.set(5.00)  # mid $5.02: peak +$204
    step(clock, watcher)
    assert alerts(engine) == []
    quotes.set(4.10)  # mid $4.12: +3% -> fires
    step(clock, watcher)
    quotes.set(3.90)
    step(clock, watcher)
    found = alerts(engine)
    assert [a.kind for a in found] == ["giveback"]
    a = found[0]
    assert (a.contracts, a.avg_cost, a.mark, a.bid, a.gain, a.peak_gain) == (2, 400, 412, 410, 24, 204)
    title, body, _ = position_alerts.message(a)
    assert title == "🟢 SNDK 230C gave back: +$204 → +$24. Take it?"
    assert body == "Peak +$204 (+26%), now +$24 (+3%). 2 contracts, bid $4.10 vs your $4.00." + OFF_CONTEXT


def test_a_small_position_never_arms_on_percent_alone(engine, world):
    clock, quotes, watcher = world
    with Session(engine) as db:
        fill(db, "buy_to_open", 1, 100, "2026-10-21T09:45")  # $100 in
    quotes.set(1.30)  # +32%, but +$32
    step(clock, watcher)
    quotes.set(0.95)
    step(clock, watcher)
    assert alerts(engine) == []


def test_floorless_exception_and_position_alerts_are_off_by_default(monkeypatch):
    monkeypatch.delenv("POSITION_ALERTS_ENABLED", raising=False)
    monkeypatch.delenv("POSITION_ALERTS_FLOORLESS_ACCOUNT_ID", raising=False)
    assert position_alerts.enabled() is False
    assert position_alerts.floorless_giveback({"account_id": ROTH, "trade": None}) is False


def test_buying_more_re_arms_and_selling_part_keeps_it_armed(engine, world):
    clock, quotes, watcher = world
    with Session(engine) as db:
        fill(db, "buy_to_open", 2, 400, "2026-10-21T09:45")
    quotes.set(4.60)
    step(clock, watcher)
    quotes.set(4.00)
    step(clock, watcher)
    assert [(a.kind, a.generation) for a in alerts(engine)] == [("giveback", 0)]
    with Session(engine) as db:
        fill(db, "buy_to_open", 2, 400, "2026-10-21T10:03")  # a new cost and a new arming
    quotes.set(4.40)
    step(clock, watcher)
    with Session(engine) as db:
        fill(db, "sell_to_close", 3, 440, "2026-10-21T10:04")  # one left: still armed
    quotes.set(4.00)
    step(clock, watcher)
    assert [(a.kind, a.generation, a.contracts) for a in alerts(engine)] == [("giveback", 0, 2), ("giveback", 1, 1)]


def test_an_unfit_quote_is_not_judged(engine, world):
    clock, quotes, watcher = world
    with Session(engine) as db:
        fill(db, "buy_to_open", 2, 400, "2026-10-21T09:45")
    quotes.set(4.60)
    step(clock, watcher)
    quotes.set(2.00, 6.00)  # mid $4.00 but the spread is 100% of it
    step(clock, watcher)
    quotes.set(4.00)
    quotes.age = 300  # a five-minute-old bid
    step(clock, watcher)
    quotes.age, quotes.ask_age = 5, 300  # a fresh bid beside a stale ask
    step(clock, watcher)
    quotes.ask_age, quotes.fail = 5, True
    step(clock, watcher)
    assert alerts(engine) == []
    quotes.fail = False
    step(clock, watcher)
    assert [a.kind for a in alerts(engine)] == ["giveback"]


def test_nothing_is_read_outside_regular_hours_or_on_a_closed_day(engine, world):
    clock, quotes, watcher = world
    with Session(engine) as db:
        fill(db, "buy_to_open", 2, 400, "2026-10-21T09:45")
    quotes.set(4.60)
    clock.now = at(WED, "09:20")
    watcher.run()
    clock.now = at(WED, "16:05")
    watcher.run()
    watcher.calendar = Calendar(status="closed")
    clock.now = at(WED, "11:00")
    watcher.run()
    assert quotes.calls == 0


def test_the_peak_survives_a_restart(engine, world):
    clock, quotes, watcher = world
    with Session(engine) as db:
        fill(db, "buy_to_open", 2, 400, "2026-10-21T09:45")
    quotes.set(4.60)
    step(clock, watcher)
    restarted = PositionAlerts(engine, Calendar(), clock=clock, quotes=quotes)
    quotes.set(4.00)
    step(clock, restarted)
    assert [(a.kind, a.peak_gain) for a in alerts(engine)] == [("giveback", 124)]


def test_a_trade_rebuild_does_not_send_again(engine, world):
    clock, quotes, watcher = world
    with Session(engine) as db:
        fill(db, "buy_to_open", 2, 400, "2026-10-21T09:45")
    quotes.set(4.60)
    step(clock, watcher)
    quotes.set(4.00)
    step(clock, watcher)
    with Session(engine) as db:
        _rebuild_trades(db, "test")
        db.commit()
    step(clock, watcher)
    assert len(alerts(engine)) == 1


def test_last_day_alerts_at_ninety_and_thirty_minutes_before_the_close(engine, world):
    clock, quotes, watcher = world
    with Session(engine) as db:
        fill(db, "buy_to_open", 3, 150, "2026-10-21T10:00", expiration=WED)
    quotes.set(0.40)
    for hhmm in ("14:29", "14:30", "14:45", "15:30", "15:50"):
        clock.now = at(WED, hhmm)
        watcher.run()
    found = alerts(engine)
    assert [a.kind for a in found] == ["expiry_first", "expiry_final"]
    assert [datetime.fromtimestamp(a.detected_at.replace(tzinfo=UTC).timestamp(), ET).strftime("%H:%M") for a in found] == ["14:30", "15:30"]
    title, body, priority = position_alerts.message(found[1], "4:00 PM", 30)
    assert title == "🔴 SNDK 230C: 30 min left, -$324 (-72%). Sell?"
    assert body == "3 contracts, bid $0.40 vs your $1.50.\nThe market closes at 4:00 PM." + OFF_CONTEXT
    assert priority == 5


def test_a_missed_first_expiry_alert_is_not_sent_late_and_half_days_move_both(engine, world):
    clock, quotes, watcher = world
    watcher.calendar = Calendar(close=780)  # a 1:00 PM close
    with Session(engine) as db:
        fill(db, "buy_to_open", 1, 150, "2026-10-21T10:00", expiration=WED)
    clock.now = at(WED, "11:29")
    watcher.run()
    clock.now = at(WED, "11:30")
    watcher.run()
    assert [a.kind for a in alerts(engine)] == ["expiry_first"]
    watcher.calendar, watcher._last_run = Calendar(), 0
    with Session(engine) as db:
        db.exec(PositionAlert.__table__.delete())
        db.commit()
    clock.now = at(WED, "15:35")  # the server was down at 14:30
    watcher.run()
    found = alerts(engine)
    assert [a.kind for a in found] == ["expiry_final"] and found[0].mark is None  # no quote: still sent
    assert "no live quote right now" in position_alerts.message(found[0])[1]


def sent_to(monkeypatch, record, buttons=None):
    def publish(title, body, priority=4, tags=(), path="", direct_click=False, more=()):
        assert direct_click is True
        record.append((title, path))
        if buttons is not None:
            buttons.append(more)
    monkeypatch.setenv("NTFY_URL", "https://ntfy.example/topic")
    monkeypatch.setattr(ntfy, "publish", publish)


def fired(engine, world):
    clock, quotes, watcher = world
    with Session(engine) as db:
        fill(db, "buy_to_open", 2, 400, "2026-10-21T09:45")
    quotes.set(4.60)
    step(clock, watcher)
    quotes.set(4.00)
    step(clock, watcher)
    return alerts(engine)[0]


def test_delivery_sends_once_with_a_link_to_the_trade(engine, world, monkeypatch):
    clock, _, watcher = world
    alert = fired(engine, world)
    sent = []
    sent_to(monkeypatch, sent)
    watcher.deliver()
    watcher.deliver()
    assert sent == [("🟢 SNDK 230C gave back: +$124 → +$4. Take it?", f"/trades/{alert.trade_id}?alert={alert.id}")]
    assert alerts(engine)[0].delivery == "sent"


def test_on_telegram_the_answers_and_why_are_reply_buttons_not_links(engine, world, monkeypatch):
    from app.engine import telegram
    _, _, watcher = world
    alert = fired(engine, world)
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123:t")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "42")
    monkeypatch.setattr(ntfy, "publish", lambda *a, **k: pytest.fail("ntfy used while Telegram is set up"))
    sent = []
    monkeypatch.setattr(telegram, "publish", lambda title, body, **kw: sent.append((title, kw)) or "9")
    watcher.deliver()
    [(title, kw)] = sent
    assert title == "🟢 SNDK 230C gave back: +$124 → +$4. Take it?" and kw["path"] == f"/trades/{alert.trade_id}?alert={alert.id}"
    # All four answers on Telegram (ntfy keeps two links, below), and Why?
    assert kw["buttons"] == (("Prompted review", f"fb:{alert.id}:prompted_review"), ("Already aware", f"fb:{alert.id}:already_aware"),
                             ("Too late", f"fb:{alert.id}:too_late"), ("Not useful", f"fb:{alert.id}:not_useful"),
                             ("Why?", f"why:{alert.id}")) and kw["links"] == (("Robinhood", "https://robinhood.com/stocks/SNDK"),)  # the one-tap link beside Open
    assert alerts(engine)[0].delivery == "sent"


def test_a_ping_opens_its_card_with_robinhood_beside_it_while_the_lab_is_on_and_the_answers_while_it_is_off(engine, world, monkeypatch):
    from urllib.parse import parse_qs, urlsplit
    clock, _, watcher = world
    alert = fired(engine, world)
    trade = f"/trades/{alert.trade_id}?alert={alert.id}"
    monkeypatch.delenv("COPILOT_ENABLED", raising=False)
    sent, buttons = [], []
    sent_to(monkeypatch, sent, buttons)
    watcher.deliver()
    assert sent[0][1] == trade  # lab off: the trade page
    assert [label for label, _ in buttons[0]] == ["Prompted review", "Already aware"]  # with ntfy's Open app: three
    for (_, path), rating in zip(buttons[0], ("prompted_review", "already_aware")):
        assert urlsplit(path).path == f"/trades/{alert.trade_id}"
        assert parse_qs(urlsplit(path).query) == {"alert": [str(alert.id)], "answer": [rating]}
        assert rating in alert_feedback.RATINGS and len("https://isaac-trading-alerts.duckdns.org" + path) <= 500

    with Session(engine) as db:
        db.get(PositionAlert, alert.id).delivery = "pending"
        db.commit()
    monkeypatch.setenv("COPILOT_ENABLED", "true")
    watcher.deliver()
    assert sent[1][1] == f"/copilot-lab?symbol=SNDK&card=alert%3A{alert.id}"  # no plan card saved this position: the desk opens on the symbol
    assert buttons[1] == (("Robinhood", "https://robinhood.com/stocks/SNDK"),)  # the desk on: Robinhood beside Open, not the survey

    with Session(engine) as db:
        db.get(PositionAlert, alert.id).delivery = "pending"
        db.commit()
    monkeypatch.setattr(position_alerts, "desk_path", lambda db, alert: 1 / 0)
    watcher.deliver()  # a broken desk link never holds back the alert
    assert sent[2][1] == trade and buttons[2] == buttons[0] and alerts(engine)[0].delivery == "sent"


def test_the_desk_link_opens_the_plan_conversation_a_plan_card_saved(engine, world, monkeypatch):
    from types import SimpleNamespace
    from app.engine import capture_links
    alert = fired(engine, world)
    plan = "0f0e0d0c-0b0a-4908-8706-050403020100"
    older = SimpleNamespace(received_at=datetime(2026, 10, 20, 13), context_json=f'{{"investigation_id": "{plan}"}}', client_id="c1")
    newer = SimpleNamespace(received_at=datetime(2026, 10, 21, 13), context_json="{}", client_id="c2")
    monkeypatch.setattr(capture_links, "for_trade", lambda db, trade_id: [newer, older])
    with Session(engine) as db:
        assert position_alerts.desk_path(db, alert) == f"/copilot-lab?investigation={plan}&card=alert%3A{alert.id}"
    monkeypatch.setattr(capture_links, "for_trade", lambda db, trade_id: [])
    with Session(engine) as db:
        assert position_alerts.desk_path(db, alert) == f"/copilot-lab?symbol=SNDK&card=alert%3A{alert.id}"


def test_publish_adds_the_extra_actions_after_open_app(monkeypatch):
    bodies = []

    def post(url, json, headers, timeout):
        bodies.append(json)
        return httpx.Response(200, json={"id": "r"})
    monkeypatch.setattr(httpx, "post", post)
    monkeypatch.setenv("NTFY_URL", "https://ntfy.example/topic")
    monkeypatch.delenv("NTFY_IPV4_ONLY", raising=False)
    monkeypatch.setenv("ALERT_APP_URL", "https://app.example/")
    ntfy.publish("t", "b", path="/trades/x", direct_click=True, more=(("Ask copilot", "/copilot-lab?symbol=X"),))
    assert bodies[0]["actions"] == [{"action": "view", "label": "Open app", "url": "https://app.example/trades/x"},
                                    {"action": "view", "label": "Ask copilot", "url": "https://app.example/copilot-lab?symbol=X"}]
    monkeypatch.delenv("ALERT_APP_URL")
    ntfy.publish("t", "b", path="/trades/x", more=(("Ask copilot", "/copilot-lab?symbol=X"),))
    assert "actions" not in bodies[1]  # no app address, no buttons


def test_a_stale_claim_is_unknown_and_never_resent(engine, world, monkeypatch):
    clock, _, watcher = world
    alert = fired(engine, world)
    with Session(engine) as db:
        row = db.get(PositionAlert, alert.id)
        row.delivery, row.claimed_at = "sending", datetime.fromtimestamp(clock.now - 200, UTC).replace(tzinfo=None)
        db.commit()
    sent = []
    sent_to(monkeypatch, sent)
    watcher.deliver()
    assert sent == [] and alerts(engine)[0].delivery == "unknown"


@pytest.mark.parametrize("cause,outcome", [
    (None, "pending"), (httpx.ConnectError("refused"), "pending"),
    (httpx.ReadTimeout("no answer"), "unknown"), (httpx.RemoteProtocolError("dropped"), "unknown"),
])
def test_only_a_send_that_surely_never_left_is_retried(engine, world, monkeypatch, cause, outcome):
    clock, _, watcher = world
    fired(engine, world)
    monkeypatch.setenv("NTFY_URL", "https://ntfy.example/topic")

    def publish(*args, **kwargs):
        if cause is None:
            raise ntfy.NtfyError("ntfy refused the notification (500).")
        raise ntfy.NtfyError("ntfy could not be reached.") from cause
    monkeypatch.setattr(ntfy, "publish", publish)
    watcher.deliver()
    assert alerts(engine)[0].delivery == outcome


def test_an_alert_not_sent_within_fifteen_minutes_expires(engine, world, monkeypatch):
    clock, _, watcher = world
    fired(engine, world)
    monkeypatch.delenv("NTFY_URL", raising=False)
    watcher.deliver()
    assert alerts(engine)[0].delivery == "pending"
    clock.now += 16 * 60
    sent = []
    sent_to(monkeypatch, sent)
    watcher.deliver()
    assert sent == [] and alerts(engine)[0].delivery == "expired"


def test_the_trade_page_reads_this_positions_alerts(engine, world, monkeypatch):
    fired(engine, world)
    monkeypatch.setenv("POSITION_ALERTS_ENABLED", "true")
    app = FastAPI()
    app.include_router(position_alerts_router.router, prefix="/trades")
    with Session(engine) as db:
        trade_id = db.exec(select(Trade.id)).one()
        app.dependency_overrides[get_session] = lambda: db
        body = TestClient(app).get(f"/trades/{trade_id}/phone-alerts").json()
        assert db.exec(select(PositionWatch)).one().armed_at is not None
    assert body["alerts"][0]["id"] == str(alerts(engine)[0].id)
    assert body["alerts"][0]["contract"] == "SNDK 10/23/26 230C"
    assert body["alerts"][0]["quoted_at"] == int(alerts(engine)[0].quoted_at.replace(tzinfo=UTC).timestamp())
    assert body["enabled"] is True
    assert body["giveback_dollar_floor_applies"] is True
    assert [(a["kind"], a["gain"], a["peak_gain"], a["delivery"]) for a in body["alerts"]] == [("giveback", 4.0, 124.0, "pending")]
    assert body["watch"] == {"peak_gain": 124.0, "peak_gain_pct": 0.155, "armed": True, "fired": True, "peak_at": body["watch"]["peak_at"]}
    # The page's Ask copilot carries what the alert saw (the ping's own Ask copilot button before #593).
    alert = alerts(engine)[0]
    clock = position_alerts._clock_label(position_alerts._minute_of(position_alerts._epoch(alert.detected_at)))
    assert body["alerts"][0]["ask_context"] == f"Review this position: {trade_id}. Give-back alert at {clock}: was +$124, now +$4."


def test_ask_context_names_each_alert_kind_and_a_missing_quote():
    at = datetime(2026, 10, 21, 15, 2, tzinfo=UTC)
    base = dict(trade_id=UUID(int=7), detected_at=at, contracts=2, peak_gain=204.0, gain=24.0, mark=412.0)
    assert position_alerts.ask_context(PositionAlert(kind="giveback", **base)) == (
        f"Review this position: {UUID(int=7)}. Give-back alert at 11:02 AM: was +$204, now +$24.")
    assert position_alerts.ask_context(PositionAlert(kind="hold_hour", **base)).endswith("One-hour alert at 11:02 AM: now +$24.")
    assert position_alerts.ask_context(PositionAlert(kind="expiry_final", **{**base, "mark": None})).endswith(
        "30-minutes-left alert at 11:02 AM: no live quote.")


def test_trade_page_reports_floorless_exception_for_configured_spy_account(engine, world, monkeypatch):
    fired(engine, world)
    monkeypatch.setenv("POSITION_ALERTS_ENABLED", "true")
    monkeypatch.setenv("POSITION_ALERTS_FLOORLESS_ACCOUNT_ID", str(ROTH))
    app = FastAPI()
    app.include_router(position_alerts_router.router, prefix="/trades")
    with Session(engine) as db:
        trade = db.exec(select(Trade)).one()
        trade.ticker = "SPY"
        db.add(trade)
        db.commit()
        app.dependency_overrides[get_session] = lambda: db
        body = TestClient(app).get(f"/trades/{trade.id}/phone-alerts").json()
    assert body["giveback_dollar_floor_applies"] is False


def test_a_trim_that_changes_the_cost_basis_re_arms_instead_of_alerting(engine, world):
    """Average up, then trim into strength: FIFO sells the cheap lot, so the gain that armed it is gone
    without any price move. That is a new basis, not a give-back."""
    clock, quotes, watcher = world
    with Session(engine) as db:
        fill(db, "buy_to_open", 1, 300, "2026-10-21T09:45")
        fill(db, "buy_to_open", 1, 500, "2026-10-21T09:50")
    quotes.set(4.58)  # mid $4.60 on a $4.00 basis: +15%, +$120 -> armed
    step(clock, watcher)
    with Session(engine) as db:
        fill(db, "sell_to_close", 1, 460, "2026-10-21T10:01")  # sells the $3.00 lot; $5.00 is left
    step(clock, watcher)
    step(clock, watcher)
    assert alerts(engine) == []
    with Session(engine) as db:
        watch = db.exec(select(PositionWatch)).one()
        assert (watch.generation, watch.avg_cost, watch.armed_at) == (1, 500, None)


def test_a_first_expiry_alert_more_than_fifteen_minutes_late_is_skipped(engine, world):
    clock, quotes, watcher = world
    with Session(engine) as db:
        fill(db, "buy_to_open", 1, 150, "2026-10-21T10:00", expiration=WED)
    for hhmm in ("14:45", "15:00", "15:29"):  # the server came up at 14:45
        clock.now = at(WED, hhmm)
        watcher.run()
    assert alerts(engine) == []
    clock.now = at(WED, "15:30")
    watcher.run()
    assert [a.kind for a in alerts(engine)] == ["expiry_final"]


def test_a_contract_too_thin_to_price_shows_its_bid_not_no_quote(engine, world):
    clock, quotes, watcher = world
    with Session(engine) as db:
        fill(db, "buy_to_open", 3, 150, "2026-10-21T10:00", expiration=WED)
    quotes.set(0.05, 0.10)
    clock.now = at(WED, "14:30")
    watcher.run()
    alert = alerts(engine)[0]
    assert (alert.mark, alert.bid) == (None, 5)
    assert position_alerts.message(alert, "4:00 PM")[1] == "3 contracts, bid $0.05, too thin to price at a midpoint.\nThe market closes at 4:00 PM." + OFF_CONTEXT


def test_an_expiry_alert_is_never_sent_after_the_close_and_states_the_minutes_left(engine, world, monkeypatch):
    clock, quotes, watcher = world
    with Session(engine) as db:
        fill(db, "buy_to_open", 1, 150, "2026-10-21T10:00", expiration=WED)
    clock.now = at(WED, "15:50")
    watcher.run()
    sent = []
    sent_to(monkeypatch, sent)
    clock.now = at(WED, "15:52")
    watcher.deliver()
    assert sent[0][0] == "SNDK 230C: 8 min left, no quote. Sell?"
    with Session(engine) as db:
        db.exec(PositionAlert.__table__.update().values(delivery="pending"))
        db.commit()
    clock.now = at(WED, "16:01")
    watcher.deliver()
    assert len(sent) == 1 and alerts(engine)[0].delivery == "expired"


def bodies_to(monkeypatch, record):
    def publish(title, body, priority=4, tags=(), path="", direct_click=False, more=()):
        record.append((title, body))
    monkeypatch.setenv("NTFY_URL", "https://ntfy.example/topic")
    monkeypatch.setattr(ntfy, "publish", publish)


def test_a_zero_bid_however_old_is_kept_and_the_last_day_alert_says_what_the_contract_is_worth(engine, world, monkeypatch):
    clock, quotes, watcher = world
    with Session(engine) as db:
        fill(db, "buy_to_open", 2, 150, "2026-10-21T10:00", expiration=WED)
    quotes.set(0.0, 0.05)
    quotes.age = 3 * 3600  # nobody has bid since the morning, so Tradier's bid time is hours old
    watcher.underlying = lambda symbols: {"SNDK": 200.0}
    clock.now = at(WED, "15:50")
    watcher.run()
    [alert] = alerts(engine)
    assert (alert.kind, alert.bid, alert.mark, alert.quoted_at is not None) == ("expiry_final", 0.0, None, True)
    sent = []
    bodies_to(monkeypatch, sent)
    clock.now = at(WED, "15:51")
    watcher.deliver()
    [(title, body)] = sent
    assert title == "SNDK 230C: 9 min left, no bids. Sell?"
    assert body.startswith("SNDK 200.00 is 30.00 below the 230 strike: worth $0 at expiry if it stays here.\n"
                           "2 contracts, no bids: worth $0 to sell now.\nThe market closes at")


def test_an_in_the_money_last_day_alert_says_what_it_is_worth_at_expiry_and_an_unread_underlying_adds_nothing(engine, world, monkeypatch):
    clock, quotes, watcher = world
    with Session(engine) as db:
        fill(db, "buy_to_open", 1, 150, "2026-10-21T10:00", expiration=WED)
    quotes.set(2.90, 3.10)
    watcher.underlying = lambda symbols: {"SNDK": 233.0}
    clock.now = at(WED, "15:50")
    watcher.run()
    sent = []
    bodies_to(monkeypatch, sent)
    clock.now = at(WED, "15:51")
    watcher.deliver()
    [(_, body)] = sent
    assert body.startswith("SNDK 233.00 is 3.00 above the 230 strike: worth about $300 at expiry if it stays here.\n1 contract, bid $2.90")
    # Without an underlying price (a feed outage, or an index option) the message is as before.
    assert position_alerts.at_expiry(alerts(engine)[0], None) == ""
    position_alerts.PositionAlerts(engine, Calendar(), clock=clock, quotes=quotes, underlying=lambda symbols: 1 / 0)
    assert watcher.__class__(engine, Calendar(), clock=clock, quotes=quotes, underlying=lambda symbols: 1 / 0)._underlying_last(alerts(engine)[0]) is None


def test_a_stale_bid_is_not_judged_unless_it_is_zero():
    now = 1_000_000.0
    hour_ago = int((now - 3600) * 1000)
    stale = TradierQuote(symbol="X", bid=0.35, ask=0.45, bid_date=hour_ago, ask_date=hour_ago)
    assert position_alerts.judged_quote(stale, now) is None
    zero = TradierQuote(symbol="X", bid=0.0, ask=0.05, bid_date=hour_ago, ask_date=int((now - 5) * 1000))
    assert position_alerts.judged_quote(zero, now) == {"mark": None, "bid": 0.0, "quoted_at": now - 3600}
    assert position_alerts.judged_quote(TradierQuote(symbol="X", bid=0.0, ask=None, bid_date=None, ask_date=None), now) == {
        "mark": None, "bid": 0.0, "quoted_at": None}


def test_the_anchor_breaks_same_minute_ties_on_the_source_id_not_the_fill_uuid():
    from types import SimpleNamespace
    when = datetime(2026, 10, 21, 10, 0)
    a = SimpleNamespace(executed_at=when, raw_email_id="gmail:A", id=UUID(int=9))
    b = SimpleNamespace(executed_at=when, raw_email_id="gmail:B", id=UUID(int=1))
    assert position_alerts.anchor([a, b]) == position_alerts.anchor([b, a]) == "gmail:A"

@pytest.mark.parametrize('symbol,account,configured,expected', [
    ('SPY', ROTH, str(ROTH), True),
    ('QQQ', ROTH, str(ROTH), True),
    ('SPY', UUID(int=2), str(ROTH), False),
    ('SNDK', ROTH, str(ROTH), False),
    ('SPY', ROTH, '', False),
    ('SPY', ROTH, 'invalid', False),
])
def test_floorless_account_and_symbol_scope(monkeypatch, symbol, account, configured, expected):
    from types import SimpleNamespace
    monkeypatch.setenv('POSITION_ALERTS_FLOORLESS_ACCOUNT_ID', configured)
    position = {'account_id': account, 'trade': SimpleNamespace(ticker=symbol, instrument_type='option')}
    assert position_alerts.floorless_giveback(position) is expected
    position['trade'].instrument_type = 'stock'
    assert position_alerts.floorless_giveback(position) is False

@pytest.mark.parametrize('symbol,account,configured,should_fire', [
    ('SPY', ROTH, str(ROTH), True),
    ('QQQ', ROTH, str(ROTH), True),
    ('SPY', UUID(int=2), str(ROTH), False),
    ('SPY', ROTH, '', False),
    ('SNDK', ROTH, str(ROTH), False),
])
def test_small_position_floor_exception_lifecycle(engine, world, monkeypatch, symbol, account, configured, should_fire):
    monkeypatch.setenv('POSITION_ALERTS_FLOORLESS_ACCOUNT_ID', configured)
    clock, quotes, watcher = world
    with Session(engine) as db:
        if account != ROTH:
            db.add(Account(id=account, name="Other", type="taxable", last4="0000", broker="robinhood"))
            db.commit()
        fill(db, 'buy_to_open', 1, 100, '2026-10-21T09:45', account_id=account)
        trade = db.exec(select(Trade)).one()
        trade.ticker = symbol
        db.add(trade)
        db.commit()
    quotes.set(1.07)  # midpoint +9% does not arm
    step(clock, watcher)
    with Session(engine) as db:
        assert db.exec(select(PositionWatch)).one().armed_at is None
    quotes.set(1.08)  # midpoint +10%, only $10 gain
    step(clock, watcher)
    quotes.set(1.02)  # midpoint +4%, does not fire
    step(clock, watcher)
    assert alerts(engine) == []
    quotes.set(1.01)  # midpoint +3%
    step(clock, watcher)
    assert len(alerts(engine)) == int(should_fire)



# ---------------------------------------------------------------- held an hour


@pytest.fixture
def hold_on(monkeypatch):
    monkeypatch.setenv("POSITION_ALERTS_ENABLED", "true")
    monkeypatch.setenv("POSITION_HOLD_ALERTS", "true")


def run_at(clock, watcher, day, *times):
    for hhmm in times:
        clock.now = at(day, hhmm)
        watcher.run()


def kinds(engine):
    return [a.kind for a in alerts(engine)]


def test_a_position_held_sixty_minutes_gets_one_re_decide_alert(engine, world, hold_on):
    clock, quotes, watcher = world
    with Session(engine) as db:
        fill(db, "buy_to_open", 1, 400, "2026-10-21T10:00")
    quotes.set(4.46)  # mid $4.48: +12%, +$48 -- under $50, so give-back never arms
    run_at(clock, watcher, WED, "10:30")
    quotes.set(3.74)  # mid $3.76: -6%
    run_at(clock, watcher, WED, "10:59")
    assert alerts(engine) == []
    run_at(clock, watcher, WED, "11:00", "11:01", "11:10")
    found = alerts(engine)
    assert kinds(engine) == ["hold_hour"]
    title, body, _ = position_alerts.message(found[0])
    assert title == "🔴 SNDK 230C -$24 (-6%), open an hour"
    assert body == "1 contract, bid $3.74 vs your $4.00." + OFF_CONTEXT


def test_an_entry_before_the_open_counts_from_nine_thirty(engine, world, hold_on):
    clock, quotes, watcher = world
    with Session(engine) as db:
        fill(db, "buy_to_open", 1, 400, "2026-10-21T08:15")
    quotes.set(4.00)
    run_at(clock, watcher, WED, "09:45", "10:29")
    assert alerts(engine) == []
    run_at(clock, watcher, WED, "10:30")
    assert kinds(engine) == ["hold_hour"]


def test_a_half_day_close_before_the_hour_skips_it_and_moves_nothing_else(engine, world, hold_on):
    clock, quotes, watcher = world
    watcher.calendar = Calendar(close=780)  # a 1:00 PM close
    with Session(engine) as db:
        fill(db, "buy_to_open", 1, 400, "2026-10-21T11:30")
        fill(db, "buy_to_open", 1, 400, "2026-10-21T12:10", expiration=date(2026, 10, 30))
    quotes.set(4.00)
    run_at(clock, watcher, WED, "12:30", "12:59")
    assert [a.contract for a in alerts(engine)] == ["SNDK 10/23/26 230C"]  # the 11:30 entry's hour lands before the close


def test_once_per_position_whether_it_is_added_to_before_or_after_the_alert(engine, world, hold_on):
    clock, quotes, watcher = world
    with Session(engine) as db:
        fill(db, "buy_to_open", 1, 400, "2026-10-21T10:00")
    quotes.set(4.00)
    run_at(clock, watcher, WED, "10:20")
    with Session(engine) as db:
        fill(db, "buy_to_open", 1, 300, "2026-10-21T10:25")  # a new basis within the hour: the clock is the first entry's
    run_at(clock, watcher, WED, "10:30", "11:00", "11:01")
    with Session(engine) as db:
        fill(db, "buy_to_open", 1, 500, "2026-10-21T11:02")  # a new basis inside the alert's window
    run_at(clock, watcher, WED, "11:03", "11:10", "12:03")
    assert [(a.kind, a.generation) for a in alerts(engine)] == [("hold_hour", 1)]


def test_a_hold_alert_more_than_fifteen_minutes_late_is_skipped(engine, world, hold_on):
    clock, quotes, watcher = world
    with Session(engine) as db:
        fill(db, "buy_to_open", 1, 400, "2026-10-21T10:00")
    quotes.set(4.00)
    run_at(clock, watcher, WED, "11:15", "11:30")  # the server was down at 11:00
    assert alerts(engine) == []


def test_an_expiry_alert_due_within_fifteen_minutes_wins(engine, world, hold_on):
    clock, quotes, watcher = world
    with Session(engine) as db:
        fill(db, "buy_to_open", 1, 150, "2026-10-21T13:25", expiration=WED)  # an hour lands at 14:25, the first expiry at 14:30
    quotes.set(1.50)
    run_at(clock, watcher, WED, "14:25", "14:30", "14:35")
    assert kinds(engine) == ["expiry_first"]
    regular = ("regular", 570, 960)

    def due(hhmm, expires):
        return position_alerts.hold_due(datetime.fromisoformat(f"2026-10-21T{hhmm}"), WED, regular, expires)
    assert (due("12:00", True), due("13:15", True), due("14:20", True), due("14:40", True)) == (780, 855, None, None)
    assert (due("13:25", False), due("15:00", False)) == (865, None)
    assert position_alerts.hold_due(datetime(2026, 10, 20, 15, 30), WED, regular, False) is None  # opened another day


@pytest.mark.parametrize("flags", [{"POSITION_ALERTS_ENABLED": "true"}, {"POSITION_HOLD_ALERTS": "true"}])
def test_the_hold_alert_is_off_without_both_switches(engine, world, monkeypatch, flags):
    clock, quotes, watcher = world
    monkeypatch.delenv("POSITION_ALERTS_ENABLED", raising=False)
    monkeypatch.delenv("POSITION_HOLD_ALERTS", raising=False)
    for name, value in flags.items():
        monkeypatch.setenv(name, value)
    with Session(engine) as db:
        fill(db, "buy_to_open", 1, 400, "2026-10-21T10:00")
    quotes.set(4.00)
    run_at(clock, watcher, WED, "11:00")
    assert alerts(engine) == []


def test_a_quote_that_cannot_be_judged_still_sends_saying_so(engine, world, hold_on):
    clock, quotes, watcher = world
    with Session(engine) as db:
        fill(db, "buy_to_open", 1, 400, "2026-10-21T10:00")
    quotes.set(2.00, 6.00)  # a spread of 100% of the midpoint
    run_at(clock, watcher, WED, "11:00")
    found = alerts(engine)
    assert (found[0].kind, found[0].mark, found[0].bid) == ("hold_hour", None, 200)
    assert position_alerts.message(found[0]) == ("SNDK 230C no quote, open an hour",
                                                 "1 contract, bid $2.00, too thin to price at a midpoint." + OFF_CONTEXT, 4)
    found[0].bid = None
    assert position_alerts.message(found[0])[1].startswith("1 contract, no live quote right now.")


def test_hold_alert_delivery_is_at_most_once(engine, world, hold_on, monkeypatch):
    clock, quotes, watcher = world
    with Session(engine) as db:
        fill(db, "buy_to_open", 1, 400, "2026-10-21T10:00")
    quotes.set(2.38)
    run_at(clock, watcher, WED, "11:00")
    alert = alerts(engine)[0]
    sent = []
    sent_to(monkeypatch, sent)
    watcher.deliver()
    watcher.deliver()
    assert sent == [("🔴 SNDK 230C -$160 (-40%) an hour in, expires in 2 days. Cut?", f"/trades/{alert.trade_id}?alert={alert.id}")]
    with Session(engine) as db:
        row = db.get(PositionAlert, alert.id)
        row.delivery, row.claimed_at = "sending", datetime.fromtimestamp(clock.now - 200, UTC).replace(tzinfo=None)
        db.commit()
    watcher.deliver()
    assert len(sent) == 1 and alerts(engine)[0].delivery == "unknown"


# ---------------------------------------------------------------- wrong way at 30 minutes


@pytest.fixture
def wrong_way_on(monkeypatch):
    monkeypatch.setenv("POSITION_ALERTS_ENABLED", "true")
    monkeypatch.setenv("POSITION_WRONG_WAY_ALERTS", "true")


def underlying(monkeypatch, path, symbol="SNDK"):
    """Today's minute bars for ``symbol`` from 09:30: ``path(minutes since 09:30)`` is each bar's open; it closes at the next
    bar's open."""
    first = at(WED, "09:30")
    bars = [{"time": first + 60 * i, "open": path(i), "high": max(path(i), path(i + 1)), "low": min(path(i), path(i + 1)),
             "close": path(i + 1)} for i in range(150)]
    seen = []

    def today_bars(sym):
        seen.append(sym)
        return bars if sym == symbol else []
    monkeypatch.setattr(position_alerts.ping_images, "today_bars", today_bars)
    return seen


def falling(i):
    return 100.0 - 0.02 * i  # 10:01 (i=31) 99.38 -> 10:31 (i=61) 98.78: -0.60%


def test_a_call_whose_underlying_fell_30_minutes_in_gets_one_wrong_way_alert(engine, world, wrong_way_on, monkeypatch):
    clock, quotes, watcher = world
    underlying(monkeypatch, falling)
    with Session(engine) as db:
        fill(db, "buy_to_open", 1, 400, "2026-10-21T10:00")
    quotes.set(3.74)  # mid $3.76: -6%
    run_at(clock, watcher, WED, "10:20", "10:30")
    assert alerts(engine) == []
    run_at(clock, watcher, WED, "10:31", "10:32", "10:35")
    found = alerts(engine)
    assert [(a.kind, a.generation) for a in found] == [("wrong_way", 0)]
    with Session(engine) as db:
        facts = position_alerts.wrong_way_facts(db, found[0])
    assert facts == {"move": pytest.approx(98.78 / 99.38 - 1), "record": None}
    title, body, _ = position_alerts.message(found[0], facts=facts)
    assert title == "🔴 SNDK 230C -$24 (-6%), going the wrong way. Cut?"
    assert body == ("SNDK down 0.60% in the 30 min after your entry, against your call.\n"
                    "1 contract, bid $3.74 vs your $4.00.") + OFF_CONTEXT


def test_the_right_way_sends_nothing_and_a_put_is_judged_the_other_way(engine, world, wrong_way_on, monkeypatch):
    clock, quotes, watcher = world
    underlying(monkeypatch, falling)
    with Session(engine) as db:
        fill(db, "buy_to_open", 1, 400, "2026-10-21T10:00", option_type="put")
    quotes.set(4.40)
    run_at(clock, watcher, WED, "10:31", "10:33")
    assert alerts(engine) == []
    underlying(monkeypatch, lambda i: 100.0 + 0.02 * i)
    with Session(engine) as db:
        fill(db, "buy_to_open", 1, 400, "2026-10-21T10:05", option_type="put", expiration=date(2026, 10, 30))
    run_at(clock, watcher, WED, "10:36")
    found = alerts(engine)
    assert [(a.kind, a.contract) for a in found] == [("wrong_way", "SNDK 10/30/26 230P")]
    assert position_alerts.message(found[0], facts={"move": 0.0061, "record": None})[1].startswith(
        "SNDK up 0.61% in the 30 min after your entry, against your put.\n")


def test_only_opening_entries_on_time_are_checked_and_index_options_read_spy(engine, world, wrong_way_on, monkeypatch):
    clock, quotes, watcher = world
    seen = underlying(monkeypatch, falling)
    with Session(engine) as db:
        fill(db, "buy_to_open", 1, 400, "2026-10-21T10:30")  # after the first hour
        fill(db, "buy_to_open", 1, 400, "2026-10-21T09:40", expiration=date(2026, 10, 30))  # due 10:11
    quotes.set(3.74)
    run_at(clock, watcher, WED, "10:16", "11:01", "11:05")  # the 09:40 entry is checked 5 minutes late: skipped
    assert alerts(engine) == [] and seen == []
    regular = ("regular", 570, 960)

    def due(when, day=WED, close=960):
        return position_alerts.wrong_way_due(datetime.fromisoformat(when), day, ("regular", 570, close))
    assert (due("2026-10-21T09:30"), due("2026-10-21T10:29"), due("2026-10-21T10:30"), due("2026-10-21T09:15")) == (601, 660, None, None)
    assert due("2026-10-20T09:45") is None and due("2026-10-21T09:45", close=600) is None
    assert position_alerts.hold_due(datetime(2026, 10, 21, 10), WED, regular, False) == 660  # unchanged
    seen = underlying(monkeypatch, falling, symbol="SPY")
    assert position_alerts.underlying_move("SPXW", datetime(2026, 10, 21, 10, 0)) == pytest.approx(98.78 / 99.38 - 1)
    assert seen == ["SPY"]
    spx = PositionAlert(kind="wrong_way", contract="SPXW 10/21/26 6800P", contracts=1, mark=None, bid=None)
    assert position_alerts.message(spx, facts={"move": 0.0018, "record": None})[1].startswith(
        "SPY (for SPXW) up 0.18% in the 30 min after your entry, against your put.\n1 contract, no live quote right now.")


def test_no_bars_means_no_alert(engine, world, wrong_way_on, monkeypatch):
    clock, quotes, watcher = world
    underlying(monkeypatch, falling, symbol="OTHER")
    with Session(engine) as db:
        fill(db, "buy_to_open", 1, 400, "2026-10-21T10:00")
    quotes.set(3.74)
    run_at(clock, watcher, WED, "10:31")

    def broken(symbol):
        raise RuntimeError("feed down")
    monkeypatch.setattr(position_alerts.ping_images, "today_bars", broken)
    run_at(clock, watcher, WED, "10:32")
    monkeypatch.setattr(position_alerts.ping_images, "today_bars", lambda symbol: [{"t": 1}])  # malformed
    run_at(clock, watcher, WED, "10:33")
    assert alerts(engine) == []


@pytest.mark.parametrize("flags", [{"POSITION_ALERTS_ENABLED": "true"}, {"POSITION_WRONG_WAY_ALERTS": "true"}])
def test_the_wrong_way_alert_is_off_without_both_switches(engine, world, monkeypatch, flags):
    clock, quotes, watcher = world
    seen = underlying(monkeypatch, falling)
    monkeypatch.delenv("POSITION_ALERTS_ENABLED", raising=False)
    monkeypatch.delenv("POSITION_WRONG_WAY_ALERTS", raising=False)
    for name, value in flags.items():
        monkeypatch.setenv(name, value)
    with Session(engine) as db:
        fill(db, "buy_to_open", 1, 400, "2026-10-21T10:00")
    quotes.set(3.74)
    run_at(clock, watcher, WED, "10:31")
    assert alerts(engine) == [] and seen == []


@pytest.mark.parametrize("mark,expiration", [(3.60, FRI), (4.40, FRI), (2.38, date(2026, 11, 20))])
def test_the_one_hour_alert_is_recorded_but_not_sent_unless_short_dated_and_deep_red(engine, world, hold_on, monkeypatch, mark, expiration):
    """Small red, green, or deep red with weeks left: on the trade page with the reason, never on the phone."""
    clock, quotes, watcher = world
    with Session(engine) as db:
        fill(db, "buy_to_open", 1, 400, "2026-10-21T10:00", expiration=expiration)
    quotes.set(mark)
    run_at(clock, watcher, WED, "11:00")
    sent = []
    sent_to(monkeypatch, sent)
    watcher.deliver()
    [alert] = alerts(engine)
    assert sent == [] and (alert.kind, alert.delivery, alert.last_error) == ("hold_hour", "held", position_alerts.HOUR_NOT_SENT)
    with Session(engine) as db:
        from app.models import PhonePing
        assert db.exec(select(PhonePing)).all() == []  # never offered to the policy: no quiet window, nothing counted


def test_the_ninety_minute_last_day_alert_is_recorded_but_not_sent_and_the_final_still_is(engine, world, monkeypatch):
    clock, quotes, watcher = world
    with Session(engine) as db:
        fill(db, "buy_to_open", 3, 150, "2026-10-21T10:00", expiration=WED)
    quotes.set(0.40)
    sent = []
    sent_to(monkeypatch, sent)
    for hhmm in ("14:30", "15:30"):
        clock.now, watcher._last_run = at(WED, hhmm), 0
        watcher.run()
        watcher.deliver()
    assert [(a.kind, a.delivery) for a in alerts(engine)] == [("expiry_first", "held"), ("expiry_final", "sent")]
    assert alerts(engine)[0].last_error == position_alerts.NOT_SENT["expiry_first"]
    assert [t.split(",")[0] for t, _ in sent] == ["🔴 SNDK 230C: 30 min left"]


def closed(db, opened, minutes, pnl, instrument="option"):
    db.add(Trade(account_id=ROTH, ticker="NBIS", instrument_type=instrument, contracts=1, avg_entry_premium=1,
                 total_premium_paid=100, realized_pnl=pnl, hold_duration_mins=minutes, opened_at=datetime.fromisoformat(opened),
                 status="closed"))


def test_the_message_carries_the_owners_opening_record_and_is_sent_once(engine, world, wrong_way_on, monkeypatch):
    clock, quotes, watcher = world
    underlying(monkeypatch, falling)
    with Session(engine) as db:
        fill(db, "buy_to_open", 1, 400, "2026-10-21T10:00")  # first: a trade rebuild replaces the hand-made rows below
        for i in range(5):
            closed(db, f"2026-09-0{i + 1}T09:45", 12, 100.0 if i < 3 else -50.0)   # quick: 3 of 5 won, +$200
            closed(db, f"2026-09-0{i + 1}T10:15", 300, -400.0 if i else 150.0)      # held 5 h: 1 of 5 won, -$1,450
        closed(db, "2026-09-01T10:45", 300, -9999.0)                                  # opened after the first hour
        closed(db, "2026-09-01T09:45", 300, -9999.0, instrument="stock")
        db.commit()
        assert position_alerts.opening_record(db) == ("Your past opening option trades: closed within 30 min, 5 won 60% (+$200); "
                                                      "held 2 h or more, 5 won 20% (-$1,450).")
    quotes.set(3.74)
    run_at(clock, watcher, WED, "10:31")
    alert = alerts(engine)[0]
    with Session(engine) as db:
        db.get(PositionAlert, alert.id).trade_id = UUID(int=9)  # a trade id gone stale: the anchor still finds the entry
        db.commit()
    sent = []

    def publish(title, body, priority=4, tags=(), path="", direct_click=False, more=()):
        sent.append((title, body, path))
    monkeypatch.setenv("NTFY_URL", "https://ntfy.example/topic")
    monkeypatch.setattr(ntfy, "publish", publish)
    watcher.deliver()
    watcher.deliver()
    assert sent == []  # recorded for the trade page, not sent since the November 25, 2026 ping review
    with Session(engine) as db:
        row = db.get(PositionAlert, alert.id)
        assert (row.delivery, row.last_error) == ("held", position_alerts.NOT_SENT["wrong_way"])
        title, body, _ = position_alerts.message(row, facts=position_alerts.wrong_way_facts(db, row))
    assert title == "🔴 SNDK 230C -$24 (-6%), going the wrong way. Cut?"
    assert body.startswith("SNDK down 0.60% in the 30 min after your entry, against your call.\n1 contract, bid $3.74")
    assert ("\nYour past opening option trades: closed within 30 min, 5 won 60% (+$200); held 2 h or more, "
            "5 won 20% (-$1,450).") in body
    assert position_alerts.ask_context(alert).endswith("Wrong-way alert at 10:31 AM: now -$24.")


# ------------------------------------------------------------ the day before expiry

THU = date(2026, 10, 22)


class Weekdays(Calendar):
    def hours(self, day):
        return {"status": "closed"} if day.weekday() >= 5 else super().hours(day)


def test_the_trading_day_before_expiry_gets_one_alert_with_this_weeks_premium_at_risk(engine, world, monkeypatch):
    clock, quotes, watcher = world
    watcher.calendar = Weekdays()
    with Session(engine) as db:
        fill(db, "buy_to_open", 2, 400, "2026-10-21T09:45")  # expires Friday the 23rd: $800
        fill(db, "buy_to_open", 1, 300, "2026-10-21T10:15", expiration=date(2026, 10, 27))  # next Tuesday: $300
        fill(db, "buy_to_open", 4, 100, "2026-10-21T10:20", expiration=date(2026, 11, 6))  # two weeks out: not this week
    quotes.set(4.50)  # mid $4.52
    for hhmm in ("15:29", "15:30", "15:31", "15:44"):
        clock.now, watcher._last_run = at(THU, hhmm), 0
        watcher.run()
    with Session(engine) as db:
        _rebuild_trades(db, "test")
        db.commit()
    clock.now, watcher._last_run = at(THU, "15:40"), 0
    watcher.run()
    [eve] = [a for a in alerts(engine) if a.kind == "expiry_eve"]
    assert len(alerts(engine)) == 1 and (eve.contract, eve.contracts, eve.avg_cost, eve.mark) == ("SNDK 10/23/26 230C", 2, 400, 452)
    sent = []
    monkeypatch.setenv("NTFY_URL", "https://ntfy.example/topic")
    monkeypatch.setattr(ntfy, "publish", lambda title, body, **kw: sent.append((title, body, kw["priority"])))
    clock.now = at(THU, "15:41")
    watcher.deliver()
    [(title, body, priority)] = sent
    assert (title, priority) == ("🟢 SNDK 230C +$104 (+13%), expires tomorrow", 2)  # green: a reminder, no sound
    assert body.startswith("2 contracts, bid $4.50 vs your $4.00.\nExpiring this week: 3 contracts, $1,100 "
                           "premium at risk.\n\nSince-entry context unavailable")  # an overnight position has no since-entry context
    with Session(engine) as db:
        from app.models import PhonePing
        ping = db.exec(select(PhonePing)).one()
        assert (ping.kind, ping.rank, ping.decision) == ("expiry_eve", 3, "sent")  # ranked with the time stop
    assert position_alerts.ask_context(eve).endswith("Day-before-expiry alert at 3:30 PM: now +$104.")


def test_a_monday_expiry_is_alerted_friday_and_a_half_day_moves_it_before_the_close(engine, world):
    clock, quotes, watcher = world
    watcher.calendar = Weekdays()
    monday, friday = date(2026, 10, 26), date(2026, 10, 23)
    with Session(engine) as db:
        fill(db, "buy_to_open", 1, 150, "2026-10-21T10:00", expiration=monday)
    clock.now = at(THU, "15:30")  # Thursday is not Monday's eve
    watcher.run()
    assert alerts(engine) == []

    class HalfFriday(Weekdays):
        def hours(self, day):
            return {"status": "open", "open": 570, "close": 780} if day == friday else super().hours(day)
    watcher.calendar, watcher._last_run = HalfFriday(), 0
    clock.now = at(friday, "12:30")  # 30 minutes before a 1:00 PM close
    watcher.run()
    [eve] = alerts(engine)
    assert eve.kind == "expiry_eve" and eve.mark is None
    title, body, _ = position_alerts.message(eve, facts={"expires": "Monday", "week": {"contracts": 1, "premium": 150.0}})
    assert title == "SNDK 230C no quote, expires Monday"
    assert body.startswith("1 contract, no live quote right now.\nExpiring this week: 1 contract, $150 premium at risk.")
    assert position_alerts.trading_days_after(Weekdays(), friday, 2) == [monday, date(2026, 10, 27)]


def test_new_years_eve_looks_past_new_years_day_though_the_calendar_has_no_january_yet():
    from app.engine.week_review_auto import last_trading_day
    class ThisMonth(Weekdays):
        def hours(self, day):
            return None if day > date(2026, 12, 31) else super().hours(day)
    assert position_alerts.trading_days_after(ThisMonth(), date(2026, 12, 31), 1) == [date(2027, 1, 4)]
    assert last_trading_day(ThisMonth(), date(2026, 12, 31)) and not last_trading_day(ThisMonth(), date(2026, 12, 30))
    # With no calendar at all the holiday itself is not a second last day.
    assert last_trading_day(None, date(2026, 12, 31)) and not last_trading_day(None, date(2027, 1, 1))
    assert position_alerts.trading_days_after(None, date(2026, 12, 23), 3) == [date(2026, 12, 24), date(2026, 12, 28), date(2026, 12, 29)]


# ------------------------------------------------------------ the give-back record

def peaked(db, pnl, peak_pct=20.0, peak_dollars=120.0, path=True, side="buy_to_open"):
    """One closed long NBIS call with its entry fill and, unless ``path`` is False, its option path peak."""
    i = next(n)
    trade = Trade(account_id=ROTH, ticker="NBIS", instrument_type="option", contracts=1, avg_entry_premium=1,
                  total_premium_paid=100, realized_pnl=pnl, hold_duration_mins=90, opened_at=datetime(2026, 9, 1, 10),
                  closed_at=datetime(2026, 9, 1, 11, 30), status="closed")
    db.add(trade)
    db.add(Fill(id=UUID(int=i), account_id=ROTH, ticker="NBIS", instrument_type="option", side=side, contracts=1, price=1,
                executed_at=datetime(2026, 9, 1, 10), raw_email_id=f"gmail:{i}", option_type="call", strike=100, expiration=FRI))
    db.flush()
    db.add(TradeFill(trade_id=trade.id, fill_id=UUID(int=i), role="entry"))
    if path:
        db.add(TradePathMetrics(trade_id=trade.id, data_source="test", fetched_at=datetime(2026, 9, 2),
                                option_mfe_pct=peak_pct, option_peak_unrealized_pnl=peak_dollars))


def giveback_sent(world, monkeypatch):
    """Deliver the fired give-back alert and return the bodies published."""
    sent = []

    def publish(title, body, priority=4, tags=(), path="", direct_click=False, more=()):
        sent.append(body)
    monkeypatch.setenv("NTFY_URL", "https://ntfy.example/topic")
    monkeypatch.setattr(ntfy, "publish", publish)
    world[2].deliver()
    return sent


def test_the_give_back_alert_carries_the_owners_record_from_a_green_peak(engine, world, monkeypatch):
    fired(engine, world)  # first: a trade rebuild replaces the hand-made rows below
    with Session(engine) as db:
        for i in range(5):
            peaked(db, 100.0 + i)                                # closed green after the peak: +$510
        for _ in range(6):
            peaked(db, -200.0)                                   # closed red after the peak: -$1,200
        peaked(db, -9999.0, peak_pct=9.0)                        # under +10%: never armed
        peaked(db, -9999.0, peak_dollars=40.0)                   # under $50: never armed
        peaked(db, -9999.0, path=False)                          # no path data: left out, not a zero
        peaked(db, -9999.0, side="sell_to_open")                 # not a long option
        peaked(db, 0.0)                                          # flat: neither side
        db.commit()
        line = position_alerts.giveback_record(db)
    assert line == "Your record from a green peak: closed green 5 of 11 (+$510), closed red 6 (-$1,200)."
    assert len(line) < 150
    sent = giveback_sent(world, monkeypatch)
    assert alerts(engine)[0].delivery == "sent"
    assert ("vs your $4.00.\nYour record from a green peak: closed green 5 of 11 (+$510), closed red 6 (-$1,200).") in sent[0]


@pytest.mark.parametrize("greens,reds,pathless", [(4, 6, False), (6, 4, False), (5, 5, True)])
def test_no_record_line_under_five_a_side_or_without_path_data(engine, world, monkeypatch, greens, reds, pathless):
    fired(engine, world)
    with Session(engine) as db:
        for i in range(greens):
            peaked(db, 100.0, path=not (pathless and i == 0))    # a path-less trade is dropped, leaving 4 green
        for _ in range(reds):
            peaked(db, -200.0)
        db.commit()
        assert position_alerts.giveback_record(db) is None
    sent = giveback_sent(world, monkeypatch)
    assert "Your record" not in sent[0] and "2 contracts, bid" in sent[0]


def test_a_record_failure_never_holds_the_give_back_alert(engine, world, monkeypatch):
    def broken(db):
        raise RuntimeError("record query failed")
    monkeypatch.setattr(position_alerts, "giveback_record", broken)
    fired(engine, world)
    sent = giveback_sent(world, monkeypatch)
    assert alerts(engine)[0].delivery == "sent" and "2 contracts, bid" in sent[0]


def practice_stub(monkeypatch, goal):
    """``practice_goal.ping_line`` answering for ``goal`` only, or raising when ``goal`` is "raises"."""
    def ping_line(db, measure, today):
        assert today == WED
        if goal == "raises":
            raise RuntimeError("boom")
        return f"Practice this week: {measure} · kept 2 of 3 so far" if measure == goal else None
    monkeypatch.setattr(position_alerts.practice_goal, "ping_line", ping_line)


@pytest.mark.parametrize("goal", ["respond_to_giveback_15m", "no_trade_after_hour_red", "raises"])
def test_the_give_back_alert_ends_with_the_practice_goal_it_tests(engine, world, monkeypatch, goal):
    practice_stub(monkeypatch, goal)
    fired(engine, world)
    sent = giveback_sent(world, monkeypatch)
    assert alerts(engine)[0].delivery == "sent"
    if goal == "respond_to_giveback_15m":
        assert "\nPractice this week: respond_to_giveback_15m · kept 2 of 3 so far\n\n" in sent[0]
    else:
        assert "Practice" not in sent[0] and "2 contracts, bid" in sent[0]


@pytest.mark.parametrize("goal", ["no_trade_after_hour_red", "respond_to_giveback_15m", "raises"])
def test_the_one_hour_alert_ends_with_the_practice_goal_it_tests(engine, world, hold_on, monkeypatch, goal):
    practice_stub(monkeypatch, goal)
    clock, quotes, watcher = world
    with Session(engine) as db:
        fill(db, "buy_to_open", 1, 400, "2026-10-21T10:00")
    quotes.set(2.38)
    run_at(clock, watcher, WED, "11:00")
    sent = giveback_sent(world, monkeypatch)
    assert alerts(engine)[0].delivery == "sent" and "contract, bid" in sent[0]
    assert ("\nPractice this week: no_trade_after_hour_red · kept 2 of 3 so far\n\n" in sent[0]) == (goal == "no_trade_after_hour_red")
    assert ("Practice" in sent[0]) == (goal == "no_trade_after_hour_red")


# ---------------------------------------------------------------- no exit order at 5 minutes


@pytest.fixture
def no_exit_on(monkeypatch):
    monkeypatch.setenv("POSITION_ALERTS_ENABLED", "true")
    monkeypatch.setenv("POSITION_NO_EXIT_ALERTS", "true")


class Orders:
    """Robinhood's working orders as the order-history pass holds them: ``read_at`` is that pass's time; None is no read."""

    def __init__(self, clock):
        self.clock, self.rows, self.off, self.lag = clock, [], False, 0

    def sell(self, last4="8267", strike=230, expiry="2026-10-23", option_type="call", action="sell_to_close", price_kind="limit", limit=None):
        self.rows.append({"working": True, "action": action, "last4": last4, "symbol": "SNDK", "instrument": "option",
                          "option_type": option_type, "strike": strike, "expiry": expiry, "price_kind": price_kind, "limit": limit})

    def __call__(self, now):
        return None if self.off else (list(self.rows), now - self.lag)


@pytest.fixture
def exits(engine):
    clock = Clock(at(WED, "10:00"))
    quotes = Quotes(clock)
    orders = Orders(clock)
    watcher = PositionAlerts(engine, Calendar(), clock=clock, quotes=quotes, underlying=lambda symbols: {}, orders=orders)
    return clock, quotes, orders, watcher


def test_no_sell_order_five_minutes_after_the_buy_sends_one_alert(engine, exits, no_exit_on):
    clock, quotes, orders, watcher = exits
    with Session(engine) as db:
        fill(db, "buy_to_open", 2, 400, "2026-10-21T10:00")
    quotes.set(3.90, 3.94)  # mid $3.92: -$16
    run_at(clock, watcher, WED, "10:04")
    assert alerts(engine) == []
    run_at(clock, watcher, WED, "10:05", "10:06", "10:12")
    assert kinds(engine) == ["no_exit"]
    title, body, _ = position_alerts.message(alerts(engine)[0])
    assert title == "🔴 SNDK 230C: no sell order set, -$16 (-2%)"
    assert body == ("Bought 5 min ago, 2 contracts, bid $3.90 vs your $4.00. Nothing working on Robinhood: set your stop and "
                    "target now, while it is calm.") + OFF_CONTEXT


def test_a_working_sell_order_for_that_contract_and_account_keeps_it_quiet(engine, exits, no_exit_on):
    clock, quotes, orders, watcher = exits
    with Session(engine) as db:
        fill(db, "buy_to_open", 1, 400, "2026-10-21T10:00")
    quotes.set(4.00)
    orders.sell()
    run_at(clock, watcher, WED, "10:05", "10:10")
    assert alerts(engine) == []


@pytest.mark.parametrize("other", [{"last4": "1111"}, {"strike": 235}, {"expiry": "2026-10-30"}, {"option_type": "put"},
                                   {"action": "buy_to_open"}])
def test_an_order_on_another_contract_account_or_side_is_not_an_exit(engine, exits, no_exit_on, other):
    clock, quotes, orders, watcher = exits
    with Session(engine) as db:
        fill(db, "buy_to_open", 1, 400, "2026-10-21T10:00")
    quotes.set(4.00)
    orders.sell(**other)
    run_at(clock, watcher, WED, "10:05")
    assert kinds(engine) == ["no_exit"]


def test_no_order_read_or_a_read_from_before_the_deadline_never_guesses(engine, exits, no_exit_on):
    clock, quotes, orders, watcher = exits
    with Session(engine) as db:
        fill(db, "buy_to_open", 1, 400, "2026-10-21T10:00")
    quotes.set(4.00)
    orders.off = True
    run_at(clock, watcher, WED, "10:05")
    orders.off, orders.lag = False, 90  # the last pass was at 10:04:30, before the 10:05 deadline
    run_at(clock, watcher, WED, "10:06")
    assert alerts(engine) == []
    orders.lag = 30
    run_at(clock, watcher, WED, "10:07")  # read at 10:06:30: after the deadline
    assert kinds(engine) == ["no_exit"]


def test_it_is_skipped_late_for_yesterday_s_positions_and_without_both_switches(engine, exits, monkeypatch):
    clock, quotes, orders, watcher = exits
    with Session(engine) as db:
        fill(db, "buy_to_open", 1, 400, "2026-10-20T15:00")  # yesterday's
        fill(db, "buy_to_open", 1, 400, "2026-10-21T10:00", expiration=date(2026, 10, 30))
    quotes.set(4.00)
    monkeypatch.setenv("POSITION_ALERTS_ENABLED", "true")
    run_at(clock, watcher, WED, "10:05")  # the no-exit switch is off
    monkeypatch.setenv("POSITION_NO_EXIT_ALERTS", "true")
    run_at(clock, watcher, WED, "10:15", "10:30")  # past the 10-minute grace
    assert alerts(engine) == []


def test_the_scorecard_leaves_the_no_exit_alert_out(engine, exits, no_exit_on):
    from app.engine import alert_scorecard
    clock, quotes, orders, watcher = exits
    with Session(engine) as db:
        fill(db, "buy_to_open", 1, 400, "2026-10-21T10:00")
    quotes.set(4.00)
    run_at(clock, watcher, WED, "10:05")
    with Session(engine) as db:
        row = db.exec(select(PositionAlert)).one()
        row.delivery = "sent"
        db.commit()
        assert alert_scorecard.scorecard(db, clock.now)["alerts"] == 0


def test_a_position_in_another_broker_s_account_is_not_judged(engine, exits, no_exit_on):
    clock, quotes, orders, watcher = exits
    webull = UUID(int=2)
    with Session(engine) as db:
        db.add(Account(id=webull, name="Webull", type="individual", last4="wb01", broker="webull"))
        db.commit()
        fill(db, "buy_to_open", 1, 400, "2026-10-21T10:00", account_id=webull)
    quotes.set(4.00)
    run_at(clock, watcher, WED, "10:05")
    assert alerts(engine) == []


def test_the_order_read_is_none_when_a_tried_page_was_not_read_whole():
    from app.engine.robinhood_fills import Poller
    poller = Poller(now=lambda: 1_000.0)
    line = {"working": True, "action": "sell_to_close"}
    poller._desk = {"at": 1_000.0, "orders": [line], "whole": True}
    assert poller.working(1_000.0) == ([line], 1_000.0)
    poller._desk["whole"] = False
    assert poller.working(1_000.0) is None


def test_robinhood_link_opens_the_contract_or_the_stock_page_for_robinhood_positions_only(engine, monkeypatch):
    from app.engine import telegram
    alert = PositionAlert(account_id=ROTH, source_key="k", kind="giveback", generation=0, trade_id=__import__("uuid").uuid4(),
                          contract="SNDK 10/23/26 230C", contracts=1, avg_cost=100)
    with Session(engine) as db:
        assert position_alerts.robinhood_link(db, alert) == ("Robinhood", "https://robinhood.com/stocks/SNDK")
        alert.contract = "SPXW 10/23/26 6800C"
        assert position_alerts.robinhood_link(db, alert) is None  # an index has no stock page
        webull = __import__("uuid").uuid4()
        db.add(Account(id=webull, name="Webull", type="individual", last4="wb02", broker="webull"))
        db.commit()
        alert.contract, alert.account_id = "SNDK 10/23/26 230C", webull
        assert position_alerts.robinhood_link(db, alert) is None
    # With the Robinhood feed holding the contract in this account, the button opens the contract itself.
    from app.engine import robinhood_book
    with Session(engine) as db:
        trade = Trade(account_id=ROTH, ticker="SPXW", instrument_type="option", contracts=1, option_type="call", strike=6800,
                      expiration=date(2026, 10, 23), avg_entry_premium=100, total_premium_paid=100, opened_at=datetime(2026, 10, 23, 10),
                      status="open")
        db.add(trade)
        db.commit()
        alert.account_id, alert.trade_id, alert.contract = ROTH, trade.id, "SPXW 10/23/26 6800C"
        seen = []
        monkeypatch.setattr(robinhood_book, "option_link", lambda *a: seen.append(a) or "https://robinhood.com/options/abc")
        assert position_alerts.robinhood_link(db, alert) == ("Robinhood", "https://robinhood.com/options/abc")
        assert seen == [("8267", "SPXW", "call", 6800, "2026-10-23")]
        monkeypatch.setattr(robinhood_book, "option_link", lambda *a: None)
        assert position_alerts.robinhood_link(db, alert) is None  # not in the feed: an index still has no stock page
    # On Telegram it sits beside Open, whole, even beside the answer buttons.
    rows = telegram.keyboard("/x", (("Why?", "why:a"),), (("Robinhood", "https://robinhood.com/stocks/SNDK"),))["inline_keyboard"]
    assert rows[-1] == [{"text": "Robinhood", "url": "https://robinhood.com/stocks/SNDK"}]  # no ALERT_APP_URL: Open is left out


# ------------------------------------------------------------ the November 25, 2026 audit's changes

def ended(db, opened, closed_at, expiration, pnl, worthless=False):
    """A closed option trade as the records read it: when it opened and closed, its expiry and its P&L."""
    start, end = datetime.fromisoformat(opened), datetime.fromisoformat(closed_at)
    db.add(Trade(account_id=ROTH, ticker="NBIS", instrument_type="option", contracts=1, avg_entry_premium=1, total_premium_paid=100,
                 realized_pnl=pnl, hold_duration_mins=int((end - start).total_seconds() // 60), opened_at=start, closed_at=end,
                 expiration=expiration, expired_worthless=worthless, status="expired" if worthless else "closed"))


def test_a_short_dated_option_down_thirty_percent_at_the_hour_gets_its_own_words_and_record(engine, world, hold_on):
    clock, quotes, watcher = world
    with Session(engine) as db:
        fill(db, "buy_to_open", 2, 400, "2026-10-21T10:00")  # expires Friday: two calendar days
        for i in range(5):
            day = f"2026-09-0{i + 1}"
            ended(db, f"{day}T10:00", f"{day}T10:20", date(2026, 9, i + 2), 90.0 if i < 4 else -40.0)  # inside the hour: +$320
            ended(db, f"{day}T10:30", f"{day}T13:00", date(2026, 9, i + 3), -300.0 if i else 60.0)       # held 2.5 h: -$1,140
        ended(db, "2026-09-01T11:00", "2026-09-01T15:00", date(2026, 9, 18), -9999.0)                    # 17 days out: not short-dated
        ended(db, "2026-09-01T11:00", "2026-09-01T12:30", date(2026, 9, 2), -9999.0)                     # 90 minutes: neither side
        db.commit()
        assert position_alerts.short_dated_record(db) == ("Your options with 3 days or less to expiry: closed within the hour, "
                                                          "5 won 80% (+$320); held 2 h or more, 5 won 20% (-$1,140).")
    quotes.set(2.78)  # mid $2.80: -30%, -$240
    run_at(clock, watcher, WED, "11:00")
    [alert] = alerts(engine)
    with Session(engine) as db:
        facts = position_alerts.hold_facts(db, alert, at(WED, "11:00"))
        assert facts["days"] == 2
        title, body, priority = position_alerts.message(alert, facts=facts)
        assert (title, priority) == ("🔴 SNDK 230C -$240 (-30%) an hour in, expires in 2 days. Cut?", 4)
        assert body == ("2 contracts, bid $2.78 vs your $4.00.\nWorth $560 now.\nYour options with 3 days or less to expiry: closed within the hour, "
                        "5 won 80% (+$320); held 2 h or more, 5 won 20% (-$1,140).") + OFF_CONTEXT
        alert.gain_pct = (7.07 - 10.10) / 10.10  # exactly 30% down, a hair above -0.30 as a float
        assert alert.gain_pct > -0.30 and position_alerts.hold_facts(db, alert, at(WED, "11:00"))["days"] == 2
        alert.gain_pct = -0.30
        # Down 29%, a longer-dated contract, or no quote to judge: the hour alert's usual words.
        alert.gain_pct = -0.29
        assert position_alerts.hold_facts(db, alert, at(WED, "11:00")) == {"days": None, "record": None}
        assert position_alerts.message(alert, facts={"days": None, "record": None})[0] == "🔴 SNDK 230C -$240 (-29%), open an hour"
        alert.gain_pct = -0.50
        assert position_alerts.hold_facts(db, alert, at(date(2026, 10, 19), "11:00"))["days"] is None  # four days left
        alert.gain_pct = None
        assert position_alerts.hold_facts(db, alert, at(WED, "11:00"))["days"] is None


def test_the_deep_red_hour_alert_is_sent_with_its_title_and_expiry_day_says_today(engine, world, hold_on, monkeypatch):
    clock, quotes, watcher = world
    with Session(engine) as db:
        fill(db, "buy_to_open", 1, 400, "2026-10-21T10:00", expiration=WED)
    quotes.set(1.98)  # mid $2.00: -50%
    run_at(clock, watcher, WED, "11:00")
    sent = []
    monkeypatch.setenv("NTFY_URL", "https://ntfy.example/topic")
    monkeypatch.setattr(ntfy, "publish", lambda title, body, **kw: sent.append((title, body)))
    watcher.deliver()
    [(title, body)] = sent
    assert title.startswith("🔴 SNDK 230C -$") and title.endswith("(-50%) an hour in, expires today. Cut?")
    assert body.split("\n\n")[0].split("\n") == ["1 contract, bid $1.98 vs your $4.00.", "Worth $200 now."]  # no record yet: no line


def test_a_morning_same_day_option_still_open_at_one_gets_one_alert_with_the_record(engine, world, monkeypatch):
    clock, quotes, watcher = world
    monkeypatch.setenv("POSITION_ALERTS_ENABLED", "true")
    with Session(engine) as db:
        fill(db, "buy_to_open", 2, 150, "2026-10-21T10:15", expiration=WED)
        for i in range(5):
            day = f"2026-09-0{i + 1}"
            ended(db, f"{day}T09:50", f"{day}T10:30", date(2026, 9, i + 1), 120.0 if i < 3 else -60.0)        # out by 1 PM: +$240
            ended(db, f"{day}T10:10", f"{day}T16:00", date(2026, 9, i + 1), -150.0, worthless=True)           # held: -$750
        ended(db, "2026-09-01T12:30", "2026-09-01T16:00", date(2026, 9, 1), -9999.0, worthless=True)          # bought after noon
        ended(db, "2026-09-01T10:00", "2026-09-01T15:00", date(2026, 9, 4), -9999.0)                          # not same-day
        db.commit()
        assert position_alerts.morning_record(db) == ("Your same-day options bought before noon: closed by 1 PM, 5 won 60% (+$240); "
                                                      "still open after 1 PM, 5 won 0% (-$750).")
    quotes.set(0.88)  # mid $0.90: -40%
    run_at(clock, watcher, WED, "12:59")
    assert alerts(engine) == []
    run_at(clock, watcher, WED, "13:00", "13:01", "13:14")
    [alert] = alerts(engine)
    assert (alert.kind, alert.generation) == ("same_day_1pm", 0)
    sent = []
    monkeypatch.setenv("NTFY_URL", "https://ntfy.example/topic")
    monkeypatch.setattr(ntfy, "publish", lambda title, body, **kw: sent.append((title, body, kw["priority"])))
    watcher.underlying = lambda symbols: {"SNDK": 228.0}
    clock.now = at(WED, "13:01")
    watcher.deliver()
    watcher.deliver()
    [(title, body, priority)] = sent
    assert (title, priority) == ("🔴 SNDK 230C -$120 (-40%) at 1 PM, expires today. Cut?", 4)
    assert body.startswith("SNDK 228.00 is 2.00 below the 230 strike: worth $0 at expiry if it stays here.\n"
                           "2 contracts, bid $0.88 vs your $1.50. Bought this morning.\nYour same-day options bought before noon: closed by 1 PM, "
                           "5 won 60% (+$240); still open after 1 PM, 5 won 0% (-$750).")
    assert position_alerts.ask_context(alert).endswith("1 PM same-day alert at 1:00 PM: now -$120.")
    with Session(engine) as db:
        fill(db, "buy_to_open", 1, 160, "2026-10-21T09:50", expiration=WED)  # an earlier entry's email arrives late: a new anchor
    run_at(clock, watcher, WED, "13:05")
    assert kinds(engine) == ["same_day_1pm"]  # still one for the contract
    with Session(engine) as db:
        from app.models import PhonePing
        ping = db.exec(select(PhonePing)).one()
        assert (ping.kind, ping.decision) == ("same_day_1pm", "sent")


@pytest.mark.parametrize("opened, expiration, close, times", [
    ("2026-10-21T12:00", WED, 960, ("13:00",)),             # bought at noon: not a morning entry
    ("2026-10-21T10:15", FRI, 960, ("13:00",)),             # does not expire today
    ("2026-10-20T10:15", WED, 960, ("13:00",)),             # carried in from yesterday: the last-day alerts cover it
    ("2026-10-21T10:15", WED, 960, ("13:15", "13:40")),     # more than fifteen minutes late: skipped
    ("2026-10-21T10:15", WED, 13 * 60 + 20, ("13:00",)),    # a close within thirty minutes: the last-day alert's job
])
def test_the_one_pm_alert_is_only_for_a_morning_entry_expiring_today_on_time(engine, world, monkeypatch, opened, expiration, close, times):
    clock, quotes, watcher = world
    monkeypatch.setenv("POSITION_ALERTS_ENABLED", "true")
    watcher.calendar = Calendar(close=close)
    with Session(engine) as db:
        fill(db, "buy_to_open", 1, 150, opened, expiration=expiration)
    quotes.set(0.88)
    run_at(clock, watcher, WED, *times)
    assert "same_day_1pm" not in kinds(engine)


def test_the_day_before_expiry_alert_adds_the_carry_record_only_when_red(engine, world, monkeypatch):
    clock, quotes, watcher = world
    watcher.calendar = Weekdays()
    with Session(engine) as db:
        fill(db, "buy_to_open", 2, 400, "2026-10-21T09:45")  # expires Friday the 23rd
        for i in range(4):
            ended(db, f"2026-09-0{i + 1}T10:00", f"2026-09-0{i + 3}T16:00", date(2026, 9, i + 3), -200.0, worthless=True)
        ended(db, "2026-09-08T10:00", "2026-09-10T11:00", date(2026, 9, 10), 150.0)       # sold on its expiration day
        ended(db, "2026-09-08T10:00", "2026-09-09T11:00", date(2026, 9, 10), -9999.0)     # out the day before: not carried
        ended(db, "2026-09-10T10:00", "2026-09-10T16:00", date(2026, 9, 10), -9999.0, worthless=True)  # bought that day
        db.commit()
        assert position_alerts.carry_record(db) == ("Your record carrying an option into its expiration day: 5 trades, "
                                                    "4 expired worthless, -$650.")
    quotes.set(3.00)  # mid $3.02: red
    clock.now = at(THU, "15:30")
    watcher.run()
    [eve] = alerts(engine)
    sent = []
    monkeypatch.setenv("NTFY_URL", "https://ntfy.example/topic")
    priorities = []
    monkeypatch.setattr(ntfy, "publish", lambda title, body, **kw: (sent.append(body), priorities.append(kw["priority"])))
    watcher.deliver()
    assert priorities == [4]  # red: it makes a sound (a green one is sent silently)
    assert sent[0].startswith("2 contracts, bid $3.00 vs your $4.00.\nExpiring this week: 2 contracts, $800 premium "
                              "at risk.\nYour record carrying an option into its expiration day: 5 trades, 4 expired worthless, -$650.")
    facts = {"record": "Your record carrying an option into its expiration day: 5 trades, 4 expired worthless, -$650."}
    eve.gain, eve.gain_pct = 104.0, 0.13
    assert "Your record" not in position_alerts.message(eve, facts=facts)[1]  # green: the record stays out
    eve.mark = eve.gain = eve.gain_pct = None
    assert "Your record carrying" in position_alerts.message(eve, facts=facts)[1]  # no price to judge: it is said


def test_the_records_count_long_options_only_never_the_alerts_own_trade_and_a_one_pm_close_is_out_by_one(engine):
    with Session(engine) as db:
        # First, before the hand-made rows a rebuild would replace: a short that expired worthless (it kept its premium),
        # and a long that stands for the alert's own position, closed between the alert and its send.
        fill(db, "sell_to_open", 1, 200, "2026-09-08T10:00", expiration=date(2026, 9, 8))
        fill(db, "buy_to_open", 1, 300, "2026-09-09T10:00", expiration=date(2026, 9, 9))
        short = db.exec(select(Trade).where(Trade.opened_at == datetime.fromisoformat("2026-09-08T10:00"))).one()
        own = db.exec(select(Trade).where(Trade.opened_at == datetime.fromisoformat("2026-09-09T10:00"))).one()
        assert (short.status, float(short.realized_pnl), own.status, float(own.realized_pnl)) == ("expired", 200.0, "expired", -300.0)
        for i in range(5):
            day = f"2026-09-0{i + 1}"
            ended(db, f"{day}T09:50", f"{day}T13:00", date(2026, 9, i + 1), 100.0)                   # closed in the 1 PM minute
            ended(db, f"{day}T10:10", f"{day}T16:00", date(2026, 9, i + 1), -150.0, worthless=True)
        db.commit()
        # The short is in neither group; the 13:00 closes are out by one.
        assert position_alerts.morning_record(db) == ("Your same-day options bought before noon: closed by 1 PM, 5 won 100% (+$500); "
                                                      "still open after 1 PM, 6 won 0% (-$1,050).")
        assert position_alerts.morning_record(db, {own.id}) == ("Your same-day options bought before noon: closed by 1 PM, 5 won 100% "
                                                              "(+$500); still open after 1 PM, 5 won 0% (-$750).")


def test_a_one_pm_alert_whose_position_closed_before_the_send_is_not_sent_and_an_earlier_entry_keeps_it_out_of_its_record(engine, world, monkeypatch):
    clock, quotes, watcher = world
    monkeypatch.setenv("POSITION_ALERTS_ENABLED", "true")
    with Session(engine) as db:
        fill(db, "buy_to_open", 1, 150, "2026-10-21T10:15", expiration=WED)
    quotes.set(0.88)
    run_at(clock, watcher, WED, "13:00")
    [alert] = alerts(engine)
    with Session(engine) as db:
        fill(db, "buy_to_open", 1, 160, "2026-10-21T09:50", expiration=WED)  # an earlier entry arrives: the trade gets a new id
        [now] = db.exec(select(Trade)).all()
        assert now.id != alert.trade_id and position_alerts.own_trades(db, alert) == {alert.trade_id, now.id}
        fill(db, "sell_to_close", 2, 90, "2026-10-21T13:00", expiration=WED)  # and its 13:00 exit before the send
        [closed_trade] = db.exec(select(Trade)).all()
        assert closed_trade.status == "closed" and closed_trade.id in position_alerts.own_trades(db, alert)
    sent = []
    monkeypatch.setenv("NTFY_URL", "https://ntfy.example/topic")
    monkeypatch.setattr(ntfy, "publish", lambda title, body, **kw: sent.append(title))
    clock.now = at(WED, "13:02")
    watcher.deliver()
    assert sent == [] and [(a.delivery, a.last_error) for a in alerts(engine)] == [
        ("expired", "The position was no longer a morning entry still open when this was sent, so it was not sent.")]


def test_a_one_pm_alert_links_the_trade_as_it_is_at_the_send(engine, world, monkeypatch):
    clock, quotes, watcher = world
    monkeypatch.setenv("POSITION_ALERTS_ENABLED", "true")
    with Session(engine) as db:
        fill(db, "buy_to_open", 1, 150, "2026-10-21T10:15", expiration=WED)
    quotes.set(0.88)
    run_at(clock, watcher, WED, "13:00")
    with Session(engine) as db:
        fill(db, "buy_to_open", 1, 160, "2026-10-21T09:50", expiration=WED)  # an earlier entry arrives: the trade gets a new id
        [now] = db.exec(select(Trade)).all()
    sent = []
    monkeypatch.setenv("NTFY_URL", "https://ntfy.example/topic")
    monkeypatch.setattr(ntfy, "publish", lambda title, body, **kw: sent.append(kw["path"]))
    clock.now = at(WED, "13:02")
    watcher.deliver()
    [alert] = alerts(engine)
    assert alert.delivery == "sent" and sent == [f"/trades/{now.id}?alert={alert.id}"]


def test_the_deep_red_hour_words_survive_a_new_trade_id(engine, world, hold_on):
    clock, quotes, watcher = world
    with Session(engine) as db:
        fill(db, "buy_to_open", 1, 400, "2026-10-21T10:00")
    quotes.set(1.98)
    run_at(clock, watcher, WED, "11:00")
    [alert] = alerts(engine)
    with Session(engine) as db:
        fill(db, "buy_to_open", 1, 400, "2026-10-21T09:55")  # an earlier entry arrives before the send
        assert db.get(Trade, alert.trade_id) is None
        assert position_alerts.hold_facts(db, alert, at(WED, "11:01"))["days"] == 2


@pytest.fixture
def cut_on(monkeypatch):
    monkeypatch.setenv("POSITION_ALERTS_ENABLED", "true")
    monkeypatch.setenv("POSITION_CUT_LINE_ALERTS", "true")


def test_a_short_dated_option_crossing_its_cut_line_gets_one_alert(engine, world, cut_on):
    clock, quotes, watcher = world
    with Session(engine) as db:
        fill(db, "buy_to_open", 2, 400, "2026-10-21T09:45")  # Friday expiry, 2 days out: cut line $2.80
    quotes.set(2.84)  # mid $2.86: above the line
    run_at(clock, watcher, WED, "10:00")
    assert kinds(engine) == []
    quotes.set(2.76)  # mid $2.78: under
    run_at(clock, watcher, WED, "10:01", "10:02")
    with Session(engine) as db:
        fill(db, "buy_to_open", 1, 250, "2026-10-21T10:03")  # an add below cost does not re-arm it
    quotes.set(2.50)
    run_at(clock, watcher, WED, "10:04")
    assert kinds(engine) == ["cut_cross"]
    [alert] = alerts(engine)
    with Session(engine) as db:
        facts = position_alerts.cut_facts(db, alert)
    assert facts == {"cut": pytest.approx(280)}
    title, body, _ = position_alerts.message(alert, facts=facts)
    assert title == "🔴 SNDK 230C -$244 (-30%), past your cut line $2.80. Cut it."
    assert body.startswith("2 contracts, bid $2.76 vs your $4.00.\nYour rule: 30% under the first buy is out.")


@pytest.mark.parametrize("flags", [{"POSITION_CUT_LINE_ALERTS": "false"}, {"POSITION_ALERTS_ENABLED": "false"}])
def test_the_cut_line_alert_is_off_without_both_switches_and_never_for_a_longer_dated_option(engine, world, monkeypatch, cut_on, flags):
    clock, quotes, watcher = world
    with Session(engine) as db:
        fill(db, "buy_to_open", 1, 400, "2026-10-21T09:45", expiration=date(2026, 10, 30))  # 9 days out: no cut line
    quotes.set(1.00)
    run_at(clock, watcher, WED, "10:00")
    assert kinds(engine) == []
    with Session(engine) as db:
        fill(db, "buy_to_open", 1, 400, "2026-10-21T09:50")  # short-dated
    for name, value in flags.items():
        monkeypatch.setenv(name, value)
    run_at(clock, watcher, WED, "10:01")
    assert kinds(engine) == []


def test_the_cut_line_ping_has_cut_it_and_holding_15m_and_no_why(engine, world, cut_on, monkeypatch):
    from app.engine import telegram
    clock, quotes, watcher = world
    with Session(engine) as db:
        fill(db, "buy_to_open", 1, 400, "2026-10-21T09:45")
    quotes.set(2.00)
    run_at(clock, watcher, WED, "10:00")
    [alert] = alerts(engine)
    monkeypatch.setenv("COPILOT_ENABLED", "true")
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123:t")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "42")
    sent = []
    monkeypatch.setattr(telegram, "publish", lambda title, body, **kw: sent.append((title, kw)) or "9")
    watcher.deliver()
    [(title, kw)] = sent
    assert "past your cut line $2.80" in title
    assert kw["buttons"] == (("I cut it", f"cx:{alert.id}:c"), ("Holding +15m", f"cx:{alert.id}:h15"))
    assert kw["path"].startswith("/copilot-lab?") and kw["links"] == (("Robinhood", "https://robinhood.com/stocks/SNDK"),)


def test_the_breakeven_stop_alert_is_off_by_default_and_once_per_arming(engine, world, monkeypatch):
    clock, quotes, watcher = world
    monkeypatch.delenv("POSITION_RATCHET_PING", raising=False)
    with Session(engine) as db:
        fill(db, "buy_to_open", 2, 400, "2026-10-21T09:45")  # $800 in
    quotes.set(5.00)  # mid $5.02: +25%, armed and past +20% in one pass
    step(clock, watcher)
    assert alerts(engine) == []
    monkeypatch.setenv("POSITION_RATCHET_PING", "true")
    assert position_alerts.ratchet_enabled() is False  # still needs the open-trade alerts on
    monkeypatch.setenv("POSITION_ALERTS_ENABLED", "true")
    quotes.set(4.70)  # mid $4.72: +18%, armed but under +20%
    step(clock, watcher)
    assert alerts(engine) == []
    quotes.set(5.00)
    step(clock, watcher)
    quotes.set(5.50)
    step(clock, watcher)
    found = alerts(engine)
    assert [(a.kind, a.generation, a.gain) for a in found] == [("ratchet", 0, 204)]
    title, body, _ = position_alerts.message(found[0])
    assert title == "🟢 SNDK 230C +$204 (+26%). Stop to breakeven $4.00?"
    assert body == "A stop at your cost keeps this winner from going red. 2 contracts, bid $5.00 vs your $4.00." + OFF_CONTEXT
    quotes.set(4.00)  # the give-back still fires on its own
    step(clock, watcher)
    assert [a.kind for a in alerts(engine)] == ["ratchet", "giveback"]


def test_the_breakeven_floor_shows_once_armed_on_the_cost_held(engine, world):
    clock, quotes, watcher = world
    with Session(engine) as db:
        fill(db, "buy_to_open", 2, 400, "2026-10-21T09:45")
    quotes.set(4.20)  # +5%: not armed
    step(clock, watcher)
    with Session(engine) as db:
        positions = position_alerts.open_positions(db)
        assert position_alerts.breakeven_floors(db, positions) == {}
    quotes.set(4.60)  # +16%, +$124: armed
    step(clock, watcher)
    quotes.set(3.00)  # back under cost: the floor stays (it is where the stop belongs)
    step(clock, watcher)
    with Session(engine) as db:
        positions = position_alerts.open_positions(db)
        assert position_alerts.breakeven_floors(db, positions) == {positions[0]["trade"].id: 400.0}
    with Session(engine) as db:
        fill(db, "buy_to_open", 2, 300, "2026-10-21T10:03")  # a new cost: no floor until it arms again
        positions = position_alerts.open_positions(db)
        assert position_alerts.breakeven_floors(db, positions) == {}
    step(clock, watcher)
    with Session(engine) as db:
        assert position_alerts.breakeven_floors(db, position_alerts.open_positions(db)) == {}


# ---------------------------------------------------------------- only a take-profit set


@pytest.fixture
def no_stop_on(monkeypatch):
    monkeypatch.setenv("POSITION_ALERTS_ENABLED", "true")
    monkeypatch.setenv("POSITION_NO_STOP_ALERTS", "true")


def test_only_a_far_take_profit_working_sends_one_alert_naming_the_cut_line(engine, exits, no_stop_on, monkeypatch):
    clock, quotes, orders, watcher = exits
    with Session(engine) as db:
        fill(db, "buy_to_open", 2, 400, "2026-10-21T10:00")  # Friday expiry: cut line $2.80
    quotes.set(3.98, 4.02)  # mid $4.00
    orders.sell(limit=6.00)  # a take-profit 50% over the mark
    run_at(clock, watcher, WED, "10:01", "10:02", "10:30")
    assert kinds(engine) == ["no_stop"]
    [alert] = alerts(engine)
    with Session(engine) as db:
        facts = watcher._no_stop_facts(db, alert, clock.now)
    assert facts == {"cut": pytest.approx(280), "take_profit": 6.0}
    title, body, _ = position_alerts.message(alert, facts=facts)
    assert title == "🟢 SNDK 230C +$0 (+0%): only a take-profit at $6.00 is set"
    assert body.startswith("Nothing sells if it drops. Robinhood holds your contracts for one sell: swap it for a stop at your "
                           "cut line $2.80 (or split: keep it on some, stop the rest).")


@pytest.mark.parametrize("order", [{"price_kind": "stop", "limit": 3.0}, {"limit": 4.20}, {"price_kind": "market", "limit": None}])
def test_a_stop_a_near_limit_or_a_market_sell_is_protection(engine, exits, no_stop_on, order):
    clock, quotes, orders, watcher = exits
    with Session(engine) as db:
        fill(db, "buy_to_open", 1, 400, "2026-10-21T10:00")
    quotes.set(4.00)
    orders.sell(**order)
    if order.get("price_kind") == "stop":
        orders.sell(limit=6.00)  # a take-profit beside a stop
    run_at(clock, watcher, WED, "10:01")
    assert kinds(engine) == []


def test_no_sell_at_all_a_longer_dated_option_or_no_read_stays_quiet(engine, exits, no_stop_on):
    clock, quotes, orders, watcher = exits
    with Session(engine) as db:
        fill(db, "buy_to_open", 1, 400, "2026-10-21T10:00", expiration=date(2026, 10, 30))  # no cut line
    quotes.set(4.00)
    orders.sell(expiry="2026-10-30", limit=6.00)
    run_at(clock, watcher, WED, "10:01")
    assert kinds(engine) == []
    with Session(engine) as db:
        fill(db, "buy_to_open", 1, 400, "2026-10-21T10:02")  # short-dated, nothing working on it
    run_at(clock, watcher, WED, "10:03")
    assert kinds(engine) == []
    orders.sell(limit=6.00)
    orders.off = True
    run_at(clock, watcher, WED, "10:04")
    assert kinds(engine) == []
    orders.off = False
    run_at(clock, watcher, WED, "10:05")
    assert kinds(engine) == ["no_stop"]


def test_it_is_not_sent_once_a_stop_is_set_and_never_without_its_switch(engine, exits, no_stop_on, monkeypatch):
    clock, quotes, orders, watcher = exits
    with Session(engine) as db:
        fill(db, "buy_to_open", 1, 400, "2026-10-21T10:00")
    quotes.set(4.00)
    orders.sell(limit=6.00)
    monkeypatch.setenv("POSITION_NO_STOP_ALERTS", "false")
    run_at(clock, watcher, WED, "10:01")
    assert kinds(engine) == []
    monkeypatch.setenv("POSITION_NO_STOP_ALERTS", "true")
    run_at(clock, watcher, WED, "10:02")
    assert kinds(engine) == ["no_stop"]
    orders.rows.clear()
    orders.sell(price_kind="stop", limit=2.80)  # he swapped it before the send
    sent = giveback_sent((clock, quotes, watcher), monkeypatch)
    assert sent == []
    [alert] = alerts(engine)
    assert alert.delivery == "held" and alert.last_error == position_alerts.NO_STOP_NOT_SENT


def test_the_scorecard_leaves_the_no_stop_alert_out():
    from app.engine import alert_scorecard
    assert "no_stop" in alert_scorecard.NOT_SCORED


def test_a_holding_already_under_its_cut_line_gets_no_stop_advice(engine, exits, no_stop_on):
    clock, quotes, orders, watcher = exits
    with Session(engine) as db:
        fill(db, "buy_to_open", 1, 400, "2026-10-21T10:00")  # cut line $2.80
    quotes.set(2.00)  # under the line: a stop at $2.80 would be above the market
    orders.sell(limit=6.00)
    run_at(clock, watcher, WED, "10:01", "10:02")
    assert kinds(engine) == []


def test_between_pass_trade_or_minute_low_sends_the_cross_once(engine, world, cut_on, monkeypatch):
    clock, quotes, watcher = world
    with Session(engine) as db:
        fill(db, "buy_to_open", 1, 400, "2026-10-21T09:50")
    quotes.set(3.80)
    rows = []
    monkeypatch.setattr(ntfy, "publish", lambda title, body, **kw: rows.append((title, body)))
    monkeypatch.setenv("NTFY_URL", "https://ntfy.example/topic")
    run_at(clock, watcher, WED, "10:00")
    def quote_with_trade(symbols):
        result = quotes(symbols)
        for q in result.values():
            q.last, q.trade_date = 2.80, int((at(WED, "10:00") + 20) * 1000)
        return result
    watcher.quotes = quote_with_trade
    run_at(clock, watcher, WED, "10:01")
    watcher.deliver()
    monkeypatch.setattr("app.engine.leak_bill._bars", lambda *a, **kw: pytest.fail("already crossed"))
    run_at(clock, watcher, WED, "10:04")
    watcher.deliver()
    [alert] = alerts(engine)
    assert (alert.cross_source, alert.cross_price, alert.mark) == ("last_trade", 280, 382)
    assert len(rows) == 1 and "Last trade" in rows[0][1] and "10:00" in rows[0][0]


def test_bar_catchup_during_five_wide_passes_keeps_one_gap(engine, world, cut_on, monkeypatch):
    from app.models import CutUnpricedInterval
    clock, quotes, watcher = world
    with Session(engine) as db:
        fill(db, "buy_to_open", 1, 400, "2026-10-21T09:50")
    calls, sent = [], []
    def bars(trade, fast, through):
        calls.append(through)
        return [{"t": "2026-10-21T13:49:00Z", "l": 1.10}, {"t": "2026-10-21T16:00:00Z", "l": 1.50},
                {"t": "2026-10-21T14:01:00Z", "l": 2.80, "c": 3.10}] if len(calls) > 1 else []
    monkeypatch.setattr("app.engine.leak_bill._bars", bars)
    monkeypatch.setattr(ntfy, "publish", lambda title, body, **kw: sent.append((title, body)))
    monkeypatch.setenv("NTFY_URL", "https://ntfy.example/topic")
    quotes.set(1.00, 5.00)
    for seconds in (0, 45, 90, 135, 180):
        clock.now = at(WED, "10:00") + seconds
        watcher.run()
        watcher.deliver()
    quotes.set(2.50)
    run_at(clock, watcher, WED, "10:05")
    watcher.deliver()
    assert len(calls) == 2 and len(sent) == 1
    assert "10:01 ET" in sent[0][0] and "Minute bar low: $2.80" in sent[0][1]
    with Session(engine) as db:
        gap = db.exec(select(CutUnpricedInterval)).one()
        assert (gap.reason, (gap.ended_at - gap.started_at).total_seconds()) == ("wide spread", 180)
        cross = db.exec(select(PositionAlert)).one()
        assert (cross.cross_source, cross.mark, cross.cross_price) == ("minute_bar", None, 280)


@pytest.mark.parametrize("kind", ["no quote", "zero bid", "stale quote", "wide spread"])
def test_unusable_quotes_and_switch_off(engine, world, cut_on, monkeypatch, kind):
    from app.models import CutUnpricedInterval
    clock, quotes, watcher = world
    with Session(engine) as db:
        fill(db, "buy_to_open", 1, 400, "2026-10-21T09:50")
    if kind != "no quote":
        quotes.set(0 if kind == "zero bid" else 2, 4 if kind == "wide spread" else 2.10)
        quotes.ask_age = 130 if kind == "stale quote" else 0
    reads = []
    monkeypatch.setattr("app.engine.leak_bill._bars", lambda *a, **kw: reads.append(1))
    monkeypatch.setenv("POSITION_CUT_LINE_ALERTS", "false")
    run_at(clock, watcher, WED, "10:00")
    with Session(engine) as db:
        assert db.exec(select(CutUnpricedInterval)).all() == [] and reads == []
    monkeypatch.setenv("POSITION_CUT_LINE_ALERTS", "true")
    run_at(clock, watcher, WED, "10:01")
    quotes.set(3.90)
    quotes.ask_age = 0
    run_at(clock, watcher, WED, "10:02")
    with Session(engine) as db:
        gap = db.exec(select(CutUnpricedInterval)).one()
        assert gap.reason == kind and gap.resolved and (gap.ended_at - gap.started_at).total_seconds() == 60
        assert db.exec(select(PositionAlert)).all() == []


def test_restart_retains_failed_bar_check_and_quote_cross_wins_once(engine, world, cut_on, monkeypatch):
    clock, quotes, watcher = world
    with Session(engine) as db:
        fill(db, "buy_to_open", 1, 400, "2026-10-21T09:50")
    quotes.set(3.50)
    reads = []
    monkeypatch.setattr("app.engine.leak_bill._bars", lambda *a, **kw: reads.append(1))
    run_at(clock, watcher, WED, "10:00")
    with Session(engine) as db:
        assert "No usable" in db.exec(select(PositionWatch)).one().cut_bars_issue
    again = PositionAlerts(engine, Calendar(), clock=clock, quotes=quotes)
    run_at(clock, again, WED, "10:01")
    quotes.set(2.70)
    run_at(clock, again, WED, "10:02")
    quotes.set(3.50)
    monkeypatch.setattr("app.engine.leak_bill._bars", lambda *a, **kw: pytest.fail("a recorded quote cross is final"))
    run_at(clock, again, WED, "10:05")
    [cross] = alerts(engine)
    assert cross.cross_source == "quote" and reads == [1]
    assert "Quote midpoint" in position_alerts.message(cross)[1]


@pytest.fixture
def deep_red_on(monkeypatch):
    monkeypatch.setenv("POSITION_ALERTS_ENABLED", "true")
    monkeypatch.setenv("POSITION_DEEP_RED_ALERTS", "true")
    monkeypatch.setenv("POSITION_HOLD_ALERTS", "true")
    monkeypatch.delenv("POSITION_CUT_LINE_ALERTS", raising=False)


def deep_reds(engine):
    return [(a.generation % 100, datetime.fromtimestamp(_epoch_of(a.detected_at), ET).strftime("%a %H:%M"))
            for a in alerts(engine) if a.kind == "deep_red"]


def _epoch_of(moment):
    return moment.replace(tzinfo=UTC).timestamp()


def test_deep_red_past_the_hour_repeats_every_15_minutes_until_a_sale(engine, world, deep_red_on):
    clock, quotes, watcher = world
    with Session(engine) as db:
        fill(db, "buy_to_open", 2, 400, "2026-10-21T09:45")  # Friday expiry: cut line $2.80 from the first buy
    quotes.set(2.00)  # mid $2.02: past the line, but only 15 min in
    run_at(clock, watcher, WED, "10:00", "10:30")
    assert deep_reds(engine) == []
    run_at(clock, watcher, WED, "10:45", "10:50", "10:55")
    assert deep_reds(engine) == [(0, "Wed 10:45")]
    with Session(engine) as db:
        fill(db, "buy_to_open", 2, 150, "2026-10-21T10:58")  # averaging down: the average is $2.75, the cut line stays $2.80
    run_at(clock, watcher, WED, "11:00", "11:15")
    assert deep_reds(engine) == [(0, "Wed 10:45"), (1, "Wed 11:00"), (2, "Wed 11:15")]
    with Session(engine) as db:
        fill(db, "sell_to_close", 1, 200, "2026-10-21T11:20")  # a sale: no more today
    run_at(clock, watcher, WED, "11:30", "12:00")
    assert len(deep_reds(engine)) == 3
    run_at(clock, watcher, THU, "09:31")  # still held and under the next session: again, from the open
    assert deep_reds(engine)[-1] == (0, "Thu 09:31")
    assert "hold_hour" not in kinds(engine)  # this covers the one-hour alert's only sent case


def test_deep_red_stops_on_i_cut_it_and_says_the_first_buy(engine, world, deep_red_on):
    from app.models import DayJournalEntry
    clock, quotes, watcher = world
    with Session(engine) as db:
        fill(db, "buy_to_open", 2, 400, "2026-10-21T09:00")  # before the open: the hour counts from 9:30
    quotes.set(1.98)  # mid $2.00
    run_at(clock, watcher, WED, "10:29")
    assert deep_reds(engine) == []
    run_at(clock, watcher, WED, "10:30")
    [alert] = alerts(engine)
    with Session(engine) as db:
        facts = position_alerts.deep_red_facts(db, alert)
        db.add(DayJournalEntry(operation_id=f"telegram-cut-{alert.id}", day=WED, kind="decision",
                               text="Exiting. Deep-red alert at 10:30; tapped Cut it on the phone."))
        db.commit()
    title, body, priority = position_alerts.message(alert, facts=facts)
    assert title == "🔴 SNDK 230C -50% from your first buy, held 1h 30m. Cut it."
    assert "Your cut line $2.80: 30% under the first buy, held past the hour, is out." in body
    assert priority == 5
    run_at(clock, watcher, WED, "10:45", "11:00")
    assert len(deep_reds(engine)) == 1


def test_deep_red_reads_a_recent_last_trade_when_the_quote_is_too_wide(engine, world, deep_red_on):
    clock, quotes, watcher = world

    def wide(symbols):
        now = int(clock() * 1000)
        return {s: TradierQuote(symbol=s, bid=0.50, ask=2.50, last=1.20, trade_date=now - 60_000, bid_date=now, ask_date=now) for s in symbols}

    watcher.quotes = wide
    with Session(engine) as db:
        fill(db, "buy_to_open", 1, 400, "2026-10-21T09:45")
    run_at(clock, watcher, WED, "10:45")
    [alert] = alerts(engine)
    assert (alert.kind, alert.mark, alert.cross_source, alert.cross_price) == ("deep_red", None, "last_trade", 120)
    with Session(engine) as db:
        title, body, _ = position_alerts.message(alert, facts=position_alerts.deep_red_facts(db, alert))
    assert title.startswith("SNDK 230C -70% from your first buy")
    assert body.startswith("Last trade $1.20 (the quote is too wide to judge).")


@pytest.mark.parametrize("bid, ask, fires", [(0.02, 0.05, True), (0.50, 2.50, True), (0.50, 3.50, False), (0.0, 0.05, False)])
def test_deep_red_reads_the_ask_of_a_dying_contract_nobody_is_trading(engine, world, deep_red_on, bid, ask, fires):
    """No midpoint to judge and no trade in the last five minutes: an ask at or under the $2.80 cut line still proves it.
    An ask over the line proves nothing, and with no bid there is nothing left to sell."""
    clock, _, watcher = world

    def dying(symbols):
        now = int(clock() * 1000)
        return {s: TradierQuote(symbol=s, bid=bid, ask=ask, last=1.20, trade_date=now - 3_600_000, bid_date=now - 600_000, ask_date=now - 900_000)
                for s in symbols}

    watcher.quotes = dying
    with Session(engine) as db:
        fill(db, "buy_to_open", 2, 400, "2026-10-21T09:45")
    run_at(clock, watcher, WED, "10:45", "10:50")
    assert len(deep_reds(engine)) == int(fires)
    if (bid, ask) == (0.02, 0.05):
        [alert] = alerts(engine)
        assert (alert.mark, alert.bid, alert.cross_source, alert.cross_price) == (None, 2, "ask", 5)
        with Session(engine) as db:
            title, body, _ = position_alerts.message(alert, facts=position_alerts.deep_red_facts(db, alert))
        assert title.startswith("SNDK 230C at least 98% under your first buy") and title.endswith("Cut it.")
        assert body.startswith("Bid $0.02, ask $0.05, no recent trade. Your cut line $2.80")


@pytest.mark.parametrize("bid_age, ask_age, fires", [(2, 63_000, False), (63_000, 2, False), (2, None, False), (None, 2, False), (2, 2, True)])
def test_deep_red_at_the_open_ignores_a_side_left_from_yesterday(engine, world, deep_red_on, bid_age, ask_age, fires):
    """Held overnight it is past the hour at 9:31: yesterday's ask beside this morning's bid says nothing about today."""
    clock, _, watcher = world

    def opening(symbols):
        now = int(clock() * 1000)
        return {s: TradierQuote(symbol=s, bid=0.50, ask=2.60, last=1.20, trade_date=now - 63_000_000,
                                bid_date=None if bid_age is None else now - bid_age * 1000,
                                ask_date=None if ask_age is None else now - ask_age * 1000) for s in symbols}

    watcher.quotes = opening
    with Session(engine) as db:
        fill(db, "buy_to_open", 1, 400, "2026-10-21T14:45")
    run_at(clock, watcher, THU, "09:31")
    assert len(deep_reds(engine)) == int(fires)


@pytest.mark.parametrize("quoted, traded, last, fires", [("09:50", "09:40", 1.20, True), ("09:40", "09:35", 1.20, False),
                                                         ("09:50", "10:20", 4.40, False), ("09:50", "10:20", 2.40, True)])
def test_deep_red_does_not_trust_an_ask_from_before_the_buy_or_under_a_later_trade(engine, world, deep_red_on, quoted, traded, last, fires):
    clock, _, watcher = world
    stamp = {at: int(datetime.combine(WED, datetime.strptime(at, "%H:%M").time(), ET).timestamp() * 1000) for at in (quoted, traded)}
    watcher.quotes = lambda symbols: {s: TradierQuote(symbol=s, bid=1.00, ask=2.60, last=last, trade_date=stamp[traded],
                                                      bid_date=stamp[quoted], ask_date=stamp[quoted]) for s in symbols}
    with Session(engine) as db:
        fill(db, "buy_to_open", 1, 400, "2026-10-21T09:45")
    run_at(clock, watcher, WED, "10:50")
    assert len(deep_reds(engine)) == int(fires)


def test_deep_red_is_off_by_default_and_skips_longer_dated_options(engine, world, monkeypatch):
    clock, quotes, watcher = world
    monkeypatch.setenv("POSITION_ALERTS_ENABLED", "true")
    monkeypatch.delenv("POSITION_DEEP_RED_ALERTS", raising=False)
    with Session(engine) as db:
        fill(db, "buy_to_open", 1, 400, "2026-10-21T09:45")
    quotes.set(1.00)
    run_at(clock, watcher, WED, "10:45")
    assert "deep_red" not in kinds(engine)
    monkeypatch.setenv("POSITION_DEEP_RED_ALERTS", "true")
    with Session(engine) as db:
        fill(db, "buy_to_open", 1, 400, "2026-10-21T09:45", expiration=date(2026, 10, 30))  # 9 days out: no cut line
    run_at(clock, watcher, WED, "11:00")
    assert [a.contract for a in alerts(engine) if a.kind == "deep_red"] == ["SNDK 10/23/26 230C"]


def test_deep_red_stops_on_a_desk_exiting_decision_and_is_loud_without_why(engine, world, deep_red_on):
    from app.engine import phone
    from app.models import DayJournalEntry
    assert phone.loud("deep_red") and "deep_red" in phone.NO_WHY
    clock, quotes, watcher = world
    with Session(engine) as db:
        fill(db, "buy_to_open", 2, 400, "2026-10-21T09:45")
    quotes.set(2.00)
    run_at(clock, watcher, WED, "10:45")
    with Session(engine) as db:
        db.add(DayJournalEntry(operation_id="decision-abc", day=WED, kind="decision", symbol="SNDK",
                               text="Exiting. Cutting it from the desk."))
        db.commit()
    run_at(clock, watcher, WED, "11:00", "11:15")
    assert len(deep_reds(engine)) == 1
