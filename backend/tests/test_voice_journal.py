"""The voice journal (app/engine/voice_journal.py): a ping asking for a note on each closed trade, a Telegram reply to it
saved on that trade (typed or spoken), the notes' tags, and the leak bill's "what you said vs what you did". The model
and Telegram are stubs; no network."""
import json
from datetime import date, datetime
from urllib.parse import quote
import uuid

import pytest
from sqlmodel import Session, select

from app.ai import api_runner
from app.engine import leak_bill, notification_policy, trade_notes, voice_journal
from app.engine.chart_math import ET
from app.models import Account, Trade, TradeCaptureNote
import tests.test_leak_bill as leak_tests
from app.models import Fill, TradeFill
from tests.test_leak_bill import ROTH, bar, buy, engine, ny, sell  # noqa: F401

NOW = datetime(2026, 11, 17, 14, 20, tzinfo=ET).timestamp()  # Tuesday, 20 minutes after MU's 14:00 close


def trade(db, ticker, fills, expiration=leak_tests.WED, status="closed", pnl=0.0, closed_at=None, account=ROTH):
    """``test_leak_bill.trade``, with the journal's own identity: a trade's id is its first entry fill's."""
    rows = []
    for i, f in enumerate(fills):
        fill = Fill(account_id=account, ticker=ticker, instrument_type="option", side=f["side"], contracts=f["contracts"],
                    price=f["price"], executed_at=f["executed_at"], raw_email_id=f"{ticker}-{i}", option_type="call", strike=100,
                    expiration=expiration)
        db.add(fill)
        db.flush()
        rows.append((fill, f["role"]))
    row = Trade(id=rows[0][0].id, account_id=account, ticker=ticker, instrument_type="option", contracts=1, option_type="call",
                strike=100, expiration=expiration, opened_at=fills[0]["executed_at"], closed_at=closed_at or fills[-1]["executed_at"],
                status=status, realized_pnl=pnl, avg_entry_premium=fills[0]["price"], total_premium_paid=fills[0]["price"],
                expired_worthless=status == "expired")
    db.add(row)
    db.flush()
    for fill, role in rows:
        db.add(TradeFill(trade_id=row.id, fill_id=fill.id, role=role))
    db.commit()
    return row


@pytest.fixture
def week(monkeypatch):
    monkeypatch.setattr(leak_tests, "trade", trade)
    return leak_tests.week


def anchor_of(db, row) -> str:
    return notification_policy.position_anchor(db, row.id)


def test_each_long_option_closed_in_the_last_hour_gets_one_ping_with_its_anchor(engine, monkeypatch):  # noqa: F811
    monkeypatch.delenv("VOICE_JOURNAL_ENABLED", raising=False)
    assert not voice_journal.enabled()
    monkeypatch.setattr(notification_policy, "enabled", lambda: False)
    with Session(engine) as db:
        mu = trade(db, "MU", [buy(2, 200, ny(10)), sell(2, 60, ny(14))], pnl=-280)
        mu.pnl_pct, mu.hold_duration_mins = -70.0, 240
        db.add(mu)
        db.commit()
        trade(db, "AMD", [buy(1, 100, ny(10)), sell(1, 140, ny(10, 30))], pnl=40)  # closed hours ago
        webull = uuid.uuid4()
        db.add(Account(id=webull, name="Webull", type="individual", last4="0001", broker="webull"))
        trade(db, "WB", [buy(1, 200, ny(13)), sell(1, 50, ny(14, 5))], pnl=-150, account=webull)
        mu_anchor = anchor_of(db, mu)
    sent = []
    journal = voice_journal.VoiceJournal(engine, clock=lambda: NOW, send=lambda title, body, path: sent.append((title, body, path)))
    assert journal.ping_closes() == ["sent"]
    ((title, body, path),) = sent
    assert title == "Closed MU 11/18/26 100C · -$280"
    assert body == "-70%, held 4h.\nReply with a voice note: why you got in, why you got out. Saved on the trade."
    assert f"note={quote(mu_anchor, safe='')}" in path
    assert journal.ping_closes() == ["held: Already judged."] and len(sent) == 1  # once per position


def test_a_reply_finds_its_trade_by_the_link_or_the_title_and_survives_a_rebuild(engine, monkeypatch):  # noqa: F811
    monkeypatch.setattr(notification_policy, "enabled", lambda: False)
    with Session(engine) as db:
        mu = trade(db, "MU", [buy(2, 200, ny(10)), sell(2, 60, ny(14))], pnl=-280)
        anchor = anchor_of(db, mu)
    voice_journal.VoiceJournal(engine, clock=lambda: NOW, send=lambda *a, **k: None).ping_closes()
    with Session(engine) as db:
        linked = {"text": "Closed MU 11/18/26 100C · -$280\n…", "reply_markup": {"inline_keyboard": [[
            {"text": "Open", "url": "https://app.example/copilot-lab?symbol=MU&note=" + quote(anchor, safe="")}]]}}
        assert voice_journal.anchor_in(db, linked) == anchor
        assert voice_journal.anchor_in(db, {"text": "Closed MU 11/18/26 100C · -$280\n-70%"}) == anchor  # no app URL
        assert voice_journal.anchor_in(db, {"text": "Give-back on MU"}) is None
        from app.models import PhonePing
        db.add(PhonePing(sender=voice_journal.SENDER, source_id=f"{ROTH}:other", kind="close_note", rank=0, decision="sent",
                         title="Closed MU 11/18/26 100C · -$280", body=""))
        db.commit()
        assert voice_journal.anchor_in(db, {"text": "Closed MU 11/18/26 100C · -$280\n-70%"}) is None  # two positions: no guess
        assert voice_journal.anchor_in(db, linked) == anchor  # the link still says which
        assert voice_journal.save_reply(db, anchor, "Cut it at the line, chased the open though") == voice_journal.SAVED
        assert voice_journal.save_reply(db, f"{ROTH}:nope", "x").startswith("That trade is no longer")
        notes = trade_notes.for_trades(db, [mu.id])[str(mu.id)]
    assert [n["text"] for n in notes] == ["Cut it at the line, chased the open though"]


def note(db, row, text) -> TradeCaptureNote:
    return db.get(TradeCaptureNote, uuid.UUID(trade_notes.add(db, row.id, text)["id"]))


def test_notes_are_tagged_once_with_the_owner_vocabulary_and_a_failure_is_not_retried(engine, monkeypatch):  # noqa: F811
    from app.models import TradeAiTag
    with Session(engine) as db:
        mu = trade(db, "MU", [buy(2, 200, ny(10)), sell(2, 60, ny(14))], pnl=-280)
        db.add(TradeAiTag(account_id=ROTH, source_key="X", setup="orb_breakout", mistakes_json='["chase", "held_loser"]',
                          primary_mistake="chase", model="opus"))
        db.commit()
        first, second = note(db, mu, "ORB, chased it, cut at the line"), note(db, mu, "again")
        asked = []

        def ask(system, message):
            asked.append(message)
            if len(asked) == 2:
                raise api_runner.ApiCallFailed("no answer")
            return {"setup": "ORB Breakout", "mistakes": ["Chase", "none"], "cut_rule": "followed", "why_out": "hit the line",
                    "lesson": None}

        assert voice_journal.tag_notes(db, NOW, ask) == 2
        assert "orb_breakout" in asked[0] and "chase" in asked[0] and "held_loser" in asked[0]
        db.refresh(first)
        db.refresh(second)
        assert json.loads(first.tags_json) == {"setup": "orb_breakout", "mistakes": ["chase"], "cut_rule": "followed",
                                               "why_out": "hit the line", "lesson": None, "model": voice_journal.TAG_MODEL}
        assert "error" in json.loads(second.tags_json)
        assert voice_journal.tag_notes(db, NOW, ask) == 0 and len(asked) == 2  # never asked again

        third = note(db, mu, "later")

        def unavailable(system, message):
            raise api_runner.ApiUnavailable("monthly cap")

        assert voice_journal.tag_notes(db, NOW, unavailable) == 0
        db.refresh(third)
        assert third.tags_json is None  # tried again next pass


def test_the_leak_bill_says_what_he_said_against_what_the_fills_did(engine, week):  # noqa: F811
    with Session(engine) as db:
        bars = week(db)
        by = {t.ticker: t for t in db.exec(select(Trade)).all()}
        tags = {"MU": ("cut it on time", "followed", []), "AMD": ("took the quick win", "followed", ["early_exit"]),
                "NBIS": ("let it ride", "not_said", ["chase"]), "SNDK": ("faded", "broke", ["chase"])}
        for ticker, (text, cut, mistakes) in tags.items():
            row = note(db, by[ticker], text)
            row.tags_json = json.dumps({"setup": "x", "mistakes": mistakes, "cut_rule": cut, "why_out": None, "lesson": None})
            db.add(row)
        db.commit()
        bill = leak_bill.week_bill(db, date(2026, 11, 16), date(2026, 11, 22), lambda t: bars.get(t.ticker))
        _, body = leak_bill.render(bill, "Nov 16")
    lines = body.splitlines()
    start = lines.index("What you said vs what you did:")
    assert lines[start:] == [
        "What you said vs what you did:",
        "Notes on 4 of 4 trades.",
        "You said you stuck to the cut on 2; the fills agree on 1. Not on MU 11/18/26 100C (held deep red past the hour).",
        "You owned a rule break on 1.",
        "Broke a leak rule and the note didn't say so: NBIS 11/18/26 100C.",
        "Mistakes you named: chase ×2, early exit ×1.",
    ]
    # SNDK had no minute prices where the hold rule could fire: a "followed" note on it is unchecked, never agreement.
    with Session(engine) as db:
        row = db.exec(select(TradeCaptureNote).where(TradeCaptureNote.text == "faded")).one()
        row.tags_json = json.dumps({"setup": "x", "mistakes": [], "cut_rule": "followed", "why_out": None, "lesson": None})
        db.add(row)
        db.commit()
        bill = leak_bill.week_bill(db, date(2026, 11, 16), date(2026, 11, 22), lambda t: bars.get(t.ticker))
    assert ("You said you stuck to the cut on 3; the fills agree on 1 (1 had no minute prices to check). "
            "Not on MU 11/18/26 100C (held deep red past the hour).") in leak_bill.render(bill, "Nov 16")[1].splitlines()


def test_no_tagged_note_leaves_the_bill_as_it_was(engine, week):  # noqa: F811
    with Session(engine) as db:
        bars = week(db)
        mu = db.exec(select(Trade).where(Trade.ticker == "MU")).one()
        note(db, mu, "untagged yet")
        bill = leak_bill.week_bill(db, date(2026, 11, 16), date(2026, 11, 22), lambda t: bars.get(t.ticker))
    assert bill["said"] is None and "said" not in leak_bill.render(bill, "Nov 16")[1]


def test_the_migration_adds_one_nullable_column(tmp_path):
    from sqlalchemy import create_engine as sa_create_engine, inspect
    from tests.test_plan_target import _alembic
    path = tmp_path / "m.sqlite"
    _alembic(path, "upgrade", "e3b9c7a2d5f1")
    _alembic(path, "upgrade", "a9c4e6f2b8d1")
    columns = {c["name"]: c for c in inspect(sa_create_engine(f"sqlite:///{path}")).get_columns("trade_capture_note")}
    assert columns["tags_json"]["nullable"]
    _alembic(path, "downgrade", "e3b9c7a2d5f1")
    assert "tags_json" not in {c["name"] for c in inspect(sa_create_engine(f"sqlite:///{path}")).get_columns("trade_capture_note")}
