"""GET /trades lists every trade without its saved AI review; the single trade keeps it."""
import uuid
from datetime import datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine

from app.database import get_session
from app.main import app
from app.models import Account, Trade, TradeOut


@pytest.fixture
def engine():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    SQLModel.metadata.create_all(engine)
    account = Account(id=uuid.uuid4(), name="Roth", type="roth_ira", last4="1111")
    with Session(engine) as db:
        db.add(account)
        db.add_all([Trade(account_id=account.id, ticker="NVDA", instrument_type="stock", contracts=1.5, avg_entry_premium=10,
                          total_premium_paid=15, opened_at=datetime(2026, 12, day, 10), status="closed",
                          ai_review='{"summary": "kept"}') for day in (1, 2, 3)])
        db.commit()

    def session():
        with Session(engine) as db:
            yield db
    app.dependency_overrides[get_session] = session
    yield engine
    app.dependency_overrides.pop(get_session, None)


def test_the_list_leaves_the_reviews_out_in_one_query(engine):
    queries = []
    event.listen(engine, "before_cursor_execute", lambda _c, _cur, sql, *_: queries.append(sql))
    client = TestClient(app)
    rows = client.get("/trades").json()
    assert [r["opened_at"][:10] for r in rows] == ["2026-12-03", "2026-12-02", "2026-12-01"] and rows[0]["contracts"] == 1.5
    assert len(queries) == 1 and "ai_review" not in queries[0]
    assert client.get(f"/trades/{rows[0]['id']}").json() == {**rows[0], "ai_review": '{"summary": "kept"}'}


def test_the_list_keeps_every_other_trade_column():
    assert set(TradeOut.model_fields) == set(Trade.model_fields) - {"ai_review"}
