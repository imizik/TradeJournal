"""The Sunday leak bill's week, end to end on the disposable browser database.

``POST /__test/leak-bill-week`` seeds the backend test's week (``backend/tests/test_leak_bill.py``: MU held deep red,
NBIS added below cost and expired, AMD clean, SNDK held past the hour with no usable bar, CRWV traded through its cut
line), then runs the real ``LeakBill`` send for Sunday Nov 22, 2026 with a capturing sender and returns the
notification as sent (title, body, path). ``?clear=true`` removes it all again, so the other /proof specs never see it.
Only minute bars are replaced (fixture bars for these trades, none for any other); this never loads in the app.
"""
from datetime import UTC, date, datetime
import os
from pathlib import Path

SUNDAY = (2026, 11, 22, 18, 5)
TICKERS = ("MU", "NBIS", "AMD", "SNDK", "CRWV")
KEY = "LB-{}-{}"  # fill source keys, apart from the seeded journal's


def install(app):
    expected = Path(__file__).resolve().parents[3] / "backend/data/e2e_seed.db"
    if os.environ.get("DATABASE_URL") != f"sqlite:///{expected}":
        raise RuntimeError("Leak bill week fixture requires the disposable e2e database")

    from app.engine import leak_bill

    def bar(hour, minute, close, day=17):
        return {"t": f"2026-11-{day}T{hour + 5:02d}:{minute:02d}:00Z", "l": close, "c": close}

    bars = {"MU": [bar(11, 6, 1.30)], "NBIS": [bar(11, 10, 0.80)], "SNDK": [bar(10, 30, 0.90)],
            "CRWV": [bar(10, 10, 1.30), bar(10, 40, 0.70)]}
    original = leak_bill._bars

    def fixture_bars(trade, fast=False, *, through=None):
        if trade.ticker in bars and trade.expiration in (date(2026, 11, 17), date(2026, 11, 18)):
            return bars[trade.ticker]
        return original(trade, fast, through=through)

    leak_bill._bars = fixture_bars  # day_card reads it by name at call time, so the /proof route sees these too

    @app.post("/__test/leak-bill-week", include_in_schema=False)
    def leak_bill_week(clear: bool = False):
        from sqlmodel import Session, delete, select
        from app.database import engine
        from app.engine.chart_math import ET
        from app.models import Account, Fill, FillInterrupt, PhonePing, Trade, TradeFill

        with Session(engine) as db:
            fills = db.exec(select(Fill).where(Fill.raw_email_id.like("LB-%"))).all()
            trade_ids = {tf.trade_id for tf in db.exec(select(TradeFill).where(TradeFill.fill_id.in_([f.id for f in fills]))).all()}
            db.exec(delete(TradeFill).where(TradeFill.trade_id.in_(trade_ids)))
            db.exec(delete(Trade).where(Trade.id.in_(trade_ids)))
            db.exec(delete(Fill).where(Fill.raw_email_id.like("LB-%")))
            db.exec(delete(FillInterrupt).where(FillInterrupt.fill_key.like("LB-%")))
            db.exec(delete(PhonePing).where(PhonePing.sender == leak_bill.KIND))
            db.commit()
            if clear:
                return {"cleared": True}
            roth = db.exec(select(Account.id).where(Account.type == "roth_ira")).one()

            def ny(hour, minute=0, day=17):
                return datetime(2026, 11, day, hour, minute)

            def trade(ticker, fills, expiration=date(2026, 11, 18), status="closed", pnl=0.0, closed_at=None):
                row = Trade(account_id=roth, ticker=ticker, instrument_type="option", contracts=1, option_type="call", strike=100,
                            expiration=expiration, opened_at=fills[0][3], closed_at=closed_at or fills[-1][3], status=status,
                            realized_pnl=pnl, avg_entry_premium=fills[0][2], total_premium_paid=fills[0][2],
                            expired_worthless=status == "expired")
                db.add(row)
                db.flush()
                for i, (side, qty, price, at) in enumerate(fills):
                    fill = Fill(account_id=roth, ticker=ticker, instrument_type="option", side=side, contracts=qty, price=price,
                                executed_at=at, raw_email_id=KEY.format(ticker, i), option_type="call", strike=100, expiration=expiration)
                    db.add(fill)
                    db.flush()
                    db.add(TradeFill(trade_id=row.id, fill_id=fill.id, role="entry" if side == "buy_to_open" else "exit"))
                return row

            buy, sell = "buy_to_open", "sell_to_close"
            trade("MU", [(buy, 2, 200, ny(10)), (sell, 2, 60, ny(14))], pnl=-280)
            trade("NBIS", [(buy, 1, 200, ny(10)), (buy, 1, 100, ny(10, 20))], status="expired", pnl=-300, closed_at=ny(16, day=18))
            trade("AMD", [(buy, 1, 100, ny(10)), (sell, 1, 140, ny(10, 30))], pnl=40)
            trade("SNDK", [(buy, 1, 100, ny(10)), (sell, 1, 20, ny(15))], pnl=-80)
            crwv = trade("CRWV", [(buy, 1, 200, ny(10)), (sell, 1, 60, ny(10, 45))], expiration=date(2026, 11, 17), pnl=-140)
            db.add(FillInterrupt(account_id=roth, fill_key=KEY.format("CRWV", 0), position_key=KEY.format("CRWV", 0), trade_id=crwv.id,
                                 ticker="CRWV", contract="CRWV", kinds="cut_line", title="Cut line", body="", executed_at=ny(10),
                                 detected_at=datetime(2026, 11, 17, 15, 0), delivery="sent"))  # 10:00 New York
            db.commit()

        sent = []
        clock = datetime(*SUNDAY, tzinfo=ET).timestamp()
        outcome = leak_bill.LeakBill(engine, clock=lambda: clock,
                                     send=lambda title, body, path: sent.append({"title": title, "body": body, "path": path}),
                                     bars_for=fixture_bars).run()
        return {"outcome": outcome, "sent": sent[0] if sent else None, "at": datetime.fromtimestamp(clock, UTC).isoformat()}
