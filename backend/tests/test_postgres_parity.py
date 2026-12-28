"""
Behavior that only Postgres can prove.

The suite runs on SQLite, but production runs on Neon. Several things differ
between the two, and the SQLite half is the only half currently exercised:

- ``ExactDecimal`` (app/models.py) returns ``String(48)`` on SQLite and
  ``Numeric(precision, scale)`` on Postgres. Decimal storage is literally
  different code per dialect.
- Several Alembic revisions use batch table recreation, a SQLite workaround
  that behaves differently on Postgres.
- Constraint and uniqueness enforcement, and transaction semantics under real
  concurrency, are Postgres's own.

These tests are skipped unless TEST_DATABASE_URL names a Postgres database:

    TEST_DATABASE_URL=postgresql+psycopg://user@host:5432/db pytest tests/test_postgres_parity.py

TEST_DATABASE_URL is deliberately a different variable from DATABASE_URL.
conftest.py pins DATABASE_URL to a throwaway SQLite file precisely so the
suite can never inherit a developer's hosted database, and that guard stays
intact -- this module builds its own engine instead, the same way most other
test modules already do.

The target is dropped and recreated, so it must be disposable. There is a
guard below that refuses a database holding fills.
"""

from __future__ import annotations

import hashlib
import secrets
import sys
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlmodel import Session, SQLModel, select

from app.models import Account, Fill, Trade
from app.engine.email_parser import ParsedFill
from app.routers.fills import _import_fills_from_gmail

BACKEND_DIR = Path(__file__).resolve().parents[1]

from tests.postgres_support import (  # noqa: E402
    ALLOW_DESTRUCTIVE,  # noqa: F401  -- re-exported for tests that assert on it
    TEST_DATABASE_URL,
    populated_tables as _populated_tables,
    refuse_if_not_disposable as _refuse_if_not_disposable,
    requires_postgres,
    reset_schema,
    run_alembic,
)

pytestmark = requires_postgres


def test_company_research_stale_restore_and_refresh_coalescing(migrated):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    from app.company_research_models import ResearchCompany
    from app.engine import company_research as research
    with Session(migrated) as first, Session(migrated) as stale:
        row = research.add(first, "RESEARCHTEST")
        identifier = row.id
        row = research.patch(first, identifier, row.revision, "Original", [], False)
        cached = stale.get(ResearchCompany, identifier)  # retain the stale identity-map object
        assert cached.revision == row.revision
        restored = research.add(first, "RESEARCHTEST")
        edited = research.patch(first, identifier, restored.revision, "New thesis", [], True)
        version = edited.revision
        assert research.add(stale, "RESEARCHTEST").revision == version
        assert research.company(stale, identifier).thesis == "New thesis"
    barrier = Barrier(2)
    def queue(_):
        with Session(migrated) as db:
            row = research.company(db, identifier)
            barrier.wait(timeout=10)
            return research.queue_refresh(db, row).id
    with ThreadPoolExecutor(max_workers=2) as pool:
        queued = list(pool.map(queue, range(2)))
    assert queued[0] == queued[1]


def test_company_restore_serializes_against_thesis_patch(migrated):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    from sqlalchemy import event
    from fastapi import HTTPException
    from app.engine import company_research as research
    with Session(migrated) as db:
        company = research.add(db, "RESTORETEST")
        company = research.patch(db, company.id, company.revision, "Original", [], False)
        identifier, revision = company.id, company.revision
    locked, patch_attempt, release = Event(), Event(), Event()
    def after(_conn, _cursor, statement, _params, _context, _many):
        if "company_research_company" in statement and "FOR UPDATE" in statement:
            locked.set()
            assert release.wait(10)
    def before(_conn, _cursor, statement, _params, _context, _many):
        if statement.startswith("UPDATE company_research_company SET") and "thesis=" in statement:
            patch_attempt.set()
    def restore():
        with Session(migrated) as db:
            return research.add(db, "RESTORETEST").revision
    def edit():
        with Session(migrated) as db:
            try:
                research.patch(db, identifier, revision, "Stale edit", [], False)
                return 200
            except HTTPException as exc:
                return exc.status_code
    event.listen(migrated, "after_cursor_execute", after)
    event.listen(migrated, "before_cursor_execute", before)
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            restoring = pool.submit(restore)
            assert locked.wait(10)
            editing = pool.submit(edit)
            assert patch_attempt.wait(10)
            release.set()
            assert restoring.result(timeout=10) == revision + 1
            assert editing.result(timeout=10) == 409
    finally:
        release.set()
        event.remove(migrated, "after_cursor_execute", after)
        event.remove(migrated, "before_cursor_execute", before)


def test_company_context_publication_cannot_reappear_after_archive(migrated, tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    from types import SimpleNamespace
    from uuid import uuid4
    from sqlalchemy import event
    from app.engine import company_research as research, company_research_assignments as tasks
    from app.engine import company_research_bridge as bridge
    from app.jobs.company_research import publish
    import jo_briefing_exchange as files
    from company_research_exchange import context_name
    root, outbox = tmp_path / "snapshots", tmp_path / "outbox"
    root.mkdir()
    outbox.mkdir()
    actor = "check_" + str(uuid4())
    config = SimpleNamespace(company_research_enabled=True, profiles=[SimpleNamespace(id=actor, enabled=True)],
        market_watch_snapshots_dir=str(root), market_watch_outbox_dir=str(outbox))
    with Session(migrated) as db:
        company = research.add(db, "PUBRACETEST")
        identifier, revision = company.id, company.revision
        assignment = tasks.create(db, identifier, "Review the report")
        assignment_id = __import__("uuid").UUID(assignment["id"])
    publishing, archive_attempt, release = Event(), Event(), Event()
    original = files.write
    def paused(directory, name, value):
        if name.startswith("company-context-"):
            publishing.set()
            assert release.wait(10)
        return original(directory, name, value)
    def before(_conn, _cursor, statement, _params, _context, _many):
        if statement.startswith("UPDATE company_research_company SET") and "thesis=" in statement:
            archive_attempt.set()
    def publish_now():
        with Session(migrated) as db:
            publish(db, assignment_id, actor, config)
    def archive():
        with Session(migrated) as db:
            research.patch(db, identifier, revision, "", [], False)
            bridge.revoke_company(db, identifier)
    monkeypatch.setattr(files, "write", paused)
    monkeypatch.setattr(bridge, "configuration", lambda: config)
    event.listen(migrated, "before_cursor_execute", before)
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(publish_now)
            assert publishing.wait(10)
            second = pool.submit(archive)
            assert archive_attempt.wait(10)
            release.set()
            first.result(timeout=10)
            second.result(timeout=10)
        assert not (root / context_name(actor, assignment_id)).exists()
    finally:
        release.set()
        event.remove(migrated, "before_cursor_execute", before)


def test_position_alert_feedback_concurrent_save_and_stale_update(migrated):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    from uuid import uuid4
    from fastapi import HTTPException
    from app.engine import alert_feedback
    from app.models import PositionAlert, PositionAlertFeedback

    alert_id = uuid4()
    with Session(migrated) as db:
        db.add(PositionAlert(id=alert_id, account_id=uuid4(), source_key=str(alert_id), kind="giveback", generation=0,
            trade_id=uuid4(), contract="Fixture", contracts=1, avg_cost=100, delivery="sent"))
        db.commit()

    def race(version, ratings):
        barrier = Barrier(2)
        def write(rating):
            with Session(migrated) as db:
                barrier.wait(timeout=10)
                try:
                    return alert_feedback.save(db, alert_id, rating, None, version)
                except HTTPException as exc:
                    return exc.status_code
        with ThreadPoolExecutor(max_workers=2) as pool:
            return list(pool.map(write, ratings))

    first = race(0, ["prompted_review", "prompted_review"])
    assert first[0] == first[1] and first[0]["version"] == 1
    second = race(1, ["already_aware", "too_late"])
    assert sum(result == 409 for result in second) == 1
    with Session(migrated) as db:
        row = db.get(PositionAlertFeedback, alert_id)
        assert row.version == 2
        db.delete(row)
        db.delete(db.get(PositionAlert, alert_id))
        db.commit()


@pytest.fixture(scope="module")
def pg_engine():
    engine = create_engine(TEST_DATABASE_URL)
    _refuse_if_not_disposable(engine)
    reset_schema(engine)
    yield engine
    # Leave the scratch database empty so a later run passes the guard without
    # anyone having to set TEST_DATABASE_ALLOW_DESTRUCTIVE. Deliberate, rather
    # than relying on whichever test happened to run last.
    reset_schema(engine)
    engine.dispose()


@pytest.fixture(scope="module")
def migrated(pg_engine):
    """The full Alembic chain, run against Postgres exactly as a deploy does."""
    result = run_alembic("upgrade", "head", url=TEST_DATABASE_URL)
    assert result.returncode == 0, (
        "alembic upgrade head failed on Postgres. Several revisions use batch "
        "table recreation, a SQLite workaround.\n\n"
        + result.stdout + result.stderr
    )
    return pg_engine


def test_full_migration_chain_applies_to_postgres(migrated):
    """The deploy path itself. SQLite passing proves nothing about Neon."""
    tables = set(inspect(migrated).get_table_names())
    expected = set(SQLModel.metadata.tables) - {"alembic_version"}
    assert expected <= tables, f"missing after migration: {sorted(expected - tables)}"


def test_a_resync_of_enriched_fills_works_on_postgres(migrated, monkeypatch):
    """Postgres enforces the market-context foreign key that SQLite ignores by default: it used to refuse every resync."""
    from app.engine import gmail_poller
    from app.models import FillMarketContext, TradeFill
    from tests import test_trades_match_fills as book

    with Session(migrated) as db:
        db.add(Account(id=book.ACCOUNT, name="Roth", type="roth_ira", last4="0001"))
        db.commit()
    ids = book.resync_book(migrated)
    monkeypatch.setattr(gmail_poller, "poll_new_fills", lambda **_kw: list(book.RESYNC_EMAILS))
    with Session(migrated) as db:
        result = book.fills_router.resync_from_gmail(db, "test")
        db.commit()
    book.check_resynced(migrated, ids, result)
    with Session(migrated) as db:  # leave the shared schema as it was
        for table in (TradeFill, Trade, FillMarketContext, Fill):
            db.execute(table.__table__.delete())
        db.delete(db.get(Account, book.ACCOUNT))
        db.commit()


def test_jo_memory_retries_and_revision_races_on_postgres(migrated):
    from tests.test_jo_briefing import exercise_concurrency

    exercise_concurrency(migrated)


def test_concurrent_paper_arms_enforce_symbol_cap_on_postgres(migrated, monkeypatch):
    from tests.test_paper_plans import check_concurrent_symbol_cap

    check_concurrent_symbol_cap(migrated, monkeypatch)


def test_gmail_fill_keeps_new_york_clock_on_postgres(migrated, monkeypatch):
    inspector = inspect(migrated)
    for table, column in (("fill", "executed_at"), ("trade", "opened_at"), ("trade", "closed_at")):
        column_type = next(item["type"] for item in inspector.get_columns(table) if item["name"] == column)
        assert column_type.timezone is False, f"{table}.{column} must store a naive New York clock"

    source_time = datetime(2026, 7, 14, 9, 30, tzinfo=ZoneInfo("America/New_York"))
    parsed = ParsedFill(
        ticker="AAPL", side="buy", contracts=Decimal("1"), price=Decimal("100"),
        executed_at=source_time, instrument_type="stock", raw_email_id="parity:gmail:time",
        account_last4="7701", account_type="individual",
    )
    monkeypatch.setattr("app.engine.gmail_poller.poll_new_fills", lambda **_kwargs: [parsed])
    with Session(migrated) as session:
        assert _import_fills_from_gmail(session, start_enrichment=False)["saved"] == 1
    with migrated.connect() as connection:
        stored = connection.execute(
            text("SELECT executed_at FROM fill WHERE raw_email_id = 'parity:gmail:time'")
        ).scalar_one()
    assert stored == datetime(2026, 7, 14, 9, 30)


def test_migrated_postgres_schema_matches_the_models(migrated):
    """
    The drift check from test_schema_migrations.py, on the dialect that
    actually matters. Startup calls create_all(), so drift is invisible
    locally and only surfaces on a migrated database like Neon.
    """
    inspector = inspect(migrated)
    for table in sorted(set(SQLModel.metadata.tables) - {"alembic_version"}):
        migrated_columns = {c["name"] for c in inspector.get_columns(table)}
        model_columns = set(SQLModel.metadata.tables[table].columns.keys())
        assert model_columns == migrated_columns, (
            f"column drift on {table!r} under Postgres.\n"
            f"  only in migrations: {sorted(migrated_columns - model_columns)}\n"
            f"  only in models:     {sorted(model_columns - migrated_columns)}"
        )


def test_exact_decimals_survive_a_postgres_round_trip(migrated):
    """
    ExactDecimal stores String(48) on SQLite and NUMERIC on Postgres, so this
    path is untested by the rest of the suite. Money must not acquire float
    error: option premium is dollars per contract, and fractional share
    quantities carry six decimal places.
    """
    values = [
        Decimal("9.785930"),      # fractional shares, full scale
        Decimal("1050.000000"),   # a strike
        Decimal("0.010000"),      # a penny
        Decimal("123456.789012"), # wide, to exercise precision
    ]

    with Session(migrated) as session:
        account = Account(name="Parity", type="individual", last4="9999")
        session.add(account)
        session.commit()
        session.refresh(account)

        for index, value in enumerate(values):
            session.add(Fill(
                account_id=account.id,
                ticker="PARITY",
                instrument_type="stock",
                side="buy",
                contracts=value,
                price=value,
                executed_at=datetime.now(timezone.utc),
                raw_email_id=f"parity-decimal-{index}",
            ))
        session.commit()

    with Session(migrated) as session:
        stored = session.exec(
            select(Fill).where(Fill.ticker == "PARITY").order_by(Fill.raw_email_id)
        ).all()

    assert [Decimal(str(f.contracts)) for f in stored] == values
    assert [Decimal(str(f.price)) for f in stored] == values


def test_exact_decimal_columns_are_numeric_not_text_on_postgres(migrated):
    """
    ExactDecimal is the one type whose storage genuinely differs by dialect:
    tradingview_alert.price is NUMERIC(28, 12) on Postgres and VARCHAR(48) on
    SQLite. Everything else in the suite exercises only the SQLite half.
    """
    column = next(
        c for c in inspect(migrated).get_columns("tradingview_alert")
        if c["name"] == "price"
    )
    rendered = str(column["type"]).upper()
    assert "NUMERIC" in rendered, (
        f"expected NUMERIC on Postgres, got {rendered}. ExactDecimal's "
        "load_dialect_impl should only return String on SQLite."
    )


def test_exact_decimal_round_trips_through_postgres_numeric(migrated):
    """
    The values that must not acquire float error. Twelve decimal places is
    the declared scale, so a value using all of them is the real test: a
    float-backed column would round it.
    """
    from app.models import TradingViewAlert

    values = [
        Decimal("123.456789012345"[:16]),  # long, within scale
        Decimal("0.000000000001"),         # smallest representable at scale 12
        Decimal("99999999999999.5"),       # large, to exercise precision
    ]

    with Session(migrated) as session:
        for index, value in enumerate(values):
            session.add(TradingViewAlert(
                alert_id=f"parity-decimal-{index}",
                contract_version=1,
                parser_revision="parity",
                indicator_version="parity",
                # The table CHECKs length()=64, so these must be real digests.
                content_sha256=hashlib.sha256(f"content-{index}".encode()).hexdigest(),
                raw_payload_sha256=hashlib.sha256(f"raw-{index}".encode()).hexdigest(),
                symbol="PARITY",
                timeframe="5",
                setup="parity",
                side="long",
                price=value,
                bar_time_ms=1700000000000 + index,
                bar_time=datetime.now(timezone.utc),
                payload_json="{}",
            ))
        session.commit()

    with Session(migrated) as session:
        stored = session.exec(
            select(TradingViewAlert)
            .where(TradingViewAlert.symbol == "PARITY")
            .order_by(TradingViewAlert.alert_id)
        ).all()

    assert [Decimal(str(a.price)) for a in stored] == values, (
        "exact decimals did not survive the Postgres NUMERIC round trip"
    )


def test_raw_email_id_uniqueness_is_enforced_by_postgres(migrated):
    """
    The fill import dedupe key. Revision 003 creates it as a named UNIQUE
    constraint while the models declare a unique index; both must actually
    enforce on the dialect that ships.
    """
    with Session(migrated) as session:
        account = session.exec(select(Account)).first()
        assert account is not None

        session.add(Fill(
            account_id=account.id,
            ticker="DUPE",
            instrument_type="stock",
            side="buy",
            contracts=Decimal("1"),
            price=Decimal("1"),
            executed_at=datetime.now(timezone.utc),
            raw_email_id="parity-duplicate",
        ))
        session.commit()

    with Session(migrated) as session:
        account = session.exec(select(Account)).first()
        session.add(Fill(
            account_id=account.id,
            ticker="DUPE",
            instrument_type="stock",
            side="buy",
            contracts=Decimal("1"),
            price=Decimal("1"),
            executed_at=datetime.now(timezone.utc),
            raw_email_id="parity-duplicate",  # same key
        ))
        with pytest.raises(IntegrityError):
            session.commit()


def test_account_last4_uniqueness_is_enforced_by_postgres(migrated):
    """Account identity. Blank-last4 Roth merging is an active cleanup story;
    the constraint behind it has to hold on Postgres."""
    with Session(migrated) as session:
        session.add(Account(name="Dupe", type="individual", last4="9999"))
        with pytest.raises(IntegrityError):
            session.commit()


def test_tradingview_alert_identity_is_enforced_by_postgres(migrated):
    """
    alert_id is the sole idempotency key for the live-alert loop: equal
    semantic hashes are retries, and a second row with the same id must never
    overwrite first evidence. That guarantee is the database's to keep.
    """

    inspector = inspect(migrated)
    columns = {c["name"] for c in inspector.get_columns("tradingview_alert")}
    assert "alert_id" in columns

    primary_key = inspector.get_pk_constraint("tradingview_alert")
    unique = {
        tuple(sorted(c["column_names"]))
        for c in inspector.get_unique_constraints("tradingview_alert")
    } | {
        tuple(sorted(i["column_names"]))
        for i in inspector.get_indexes("tradingview_alert")
        if i.get("unique")
    }
    assert ("alert_id",) in unique or primary_key["constrained_columns"] == ["alert_id"], (
        "alert_id must be unique on Postgres; it is the only idempotency key "
        "for the TradingView ingress."
    )


def test_guard_sees_data_outside_the_model_tables(migrated):
    """
    A legacy table from an older schema is not in SQLModel.metadata, but
    DROP SCHEMA public CASCADE destroys it just the same. A model-driven guard
    could not see it.
    """
    with migrated.begin() as connection:
        connection.execute(text(
            "CREATE TABLE IF NOT EXISTS legacy_probe (id INTEGER PRIMARY KEY)"
        ))
        connection.execute(text("INSERT INTO legacy_probe (id) VALUES (1)"))
    try:
        assert any(
            entry.startswith("legacy_probe") for entry in _populated_tables(migrated)
        ), "a table outside SQLModel.metadata must still be visible to the guard"
    finally:
        with migrated.begin() as connection:
            connection.execute(text("DROP TABLE legacy_probe"))


def test_guard_sees_data_outside_the_fill_table(migrated):
    """
    The original blind spot: a database with an empty `fill` table can still
    hold irreplaceable TradingView alerts, Strategy Lab runs or Webull events.
    """
    from app.models import WebullRawEvent

    with Session(migrated) as session:
        session.add(WebullRawEvent(
            event_id="guard-probe",
            event_type="TRADE",
            payload_json="{}",
        ))
        session.commit()

    assert any(
        entry.startswith("webull_raw_event") for entry in _populated_tables(migrated)
    )
    with pytest.raises(AssertionError, match="not empty"):
        _refuse_if_not_disposable(migrated)


def test_guard_accepts_an_empty_database():
    """
    Empty has nothing to lose, so it needs no confirmation.

    Checked against a throwaway in-memory engine rather than the shared
    Postgres schema: the guard only uses get_table_names() and COUNT(*), both
    dialect-agnostic, and dropping the shared schema mid-module would leave
    later tests depending on test ordering.
    """
    empty = create_engine("sqlite://")
    try:
        assert _populated_tables(empty) == []
        _refuse_if_not_disposable(empty)  # must not raise
    finally:
        empty.dispose()


def test_a3_cohort_and_agent_reservation_uniqueness_on_postgres(migrated):
    from app.engine import practice
    from app.models import PracticeAgentCall, PracticeOpportunity
    with Session(migrated) as db:
        run = practice.start(db)
        assert practice.start(db, mode="scheduled").id == run.id
        db.add(PracticeAgentCall(day=run.day, run_id=run.id, model="fixture", prompt_version="fixture", payload_json="{}", config_json="{}"))
        db.commit()
        db.add(PracticeAgentCall(day=run.day, run_id=run.id, model="fixture", prompt_version="fixture", payload_json="{}", config_json="{}"))
        with pytest.raises(IntegrityError):
            db.commit()
        db.rollback()
        first = practice.opportunities(db, run.id)[0]
        db.add(PracticeOpportunity(run_id=run.id, symbol=first.symbol))
        with pytest.raises(IntegrityError):
            db.commit()
        db.rollback()


def test_app_access_session_and_revocation_on_postgres(migrated, monkeypatch):
    from datetime import timedelta
    from starlette.requests import Request
    from app.engine import access
    from app.models import AccessPrincipal
    monkeypatch.setattr(access, "engine", migrated)
    principal_id = "pg-auth-inspector"
    with Session(migrated) as db:
        principal = AccessPrincipal(id=principal_id, grants_json='{"symbols":["SPY"],"run_ids":[],"journal_read":false}', credential_expires_at=access.now() + timedelta(days=30))
        db.add(principal)
        db.flush()
        token, _ = access.issue_session(db, principal, "assistant")
        db.commit()
    monkeypatch.setenv("TJ_OWNER_GATEWAY_KEY", "o" * 43)
    monkeypatch.setenv("TJ_ASSISTANT_GATEWAY_KEY", "p" * 43)
    monkeypatch.setenv("TJ_ASSISTANT_ORIGIN", "https://assistant.example")
    monkeypatch.delenv("TJ_ACCESS_ALLOW_LOCAL_HTTP", raising=False)
    request = Request({"type": "http", "method": "GET", "path": "/access/me", "headers": [(b"x-tj-gateway", b"p" * 43), (b"cookie", f"{access.cookie_name()}={token}".encode())], "query_string": b"", "server": ("localhost", 8080), "scheme": "http"})
    assert access.identify(request).identifier == principal_id
    with Session(migrated) as db:
        principal = db.get(AccessPrincipal, principal_id)
        principal.enabled = False
        principal.version += 1
        db.add(principal)
        db.commit()
    from fastapi import HTTPException
    with pytest.raises(HTTPException) as denied:
        access.identify(request)
    assert denied.value.status_code == 401


def test_concurrent_sample_replay_is_atomic_on_postgres(migrated, monkeypatch):
    from tests.test_sample_replay import check_concurrent_replay_store

    check_concurrent_replay_store(migrated, monkeypatch)


def test_journal_coach_export_requires_and_observes_database_read_only_role(migrated):
    """Exercise the real exporter, PostgreSQL grants and writer refusal."""
    sys.path.insert(0, str(BACKEND_DIR / "scripts"))
    from export_journal_coach import ExportError, export_snapshot  # noqa: E402
    from journal_coach_snapshot import summary  # noqa: E402

    suffix = secrets.token_hex(5)
    reader = f"jc_reader_{suffix}"
    writer = f"jc_writer_{suffix}"
    member = f"jc_member_{suffix}"
    group = f"jc_group_{suffix}"
    names = (reader, writer, member, group)
    password_by_role = {name: secrets.token_hex(24) for name in names if name != group}
    role_created: set[str] = set()
    et_close = datetime.now(ZoneInfo("America/New_York")).replace(
        tzinfo=None, minute=0, second=0, microsecond=0
    )
    et_open = et_close - timedelta(hours=1)
    with Session(migrated) as session:
        used_suffixes = set(session.exec(select(Account.last4)).all())
        available = [str(value) for value in range(1000, 10000) if str(value) not in used_suffixes]
        assert len(available) >= 2
        account_a = Account(name=f"Coach A {suffix}", type="individual", last4=available[0])
        account_b = Account(name=f"Coach B {suffix}", type="individual", last4=available[1])
        session.add_all([account_a, account_b])
        session.flush()
        session.add_all([
            Trade(account_id=account_a.id, ticker="COACH", instrument_type="stock", contracts=Decimal("2.500000"),
                  avg_entry_premium=Decimal("10.000000"), total_premium_paid=Decimal("25.000000"),
                  realized_pnl=Decimal("-25.250000"), opened_at=et_open, closed_at=et_close, status="closed"),
            Trade(account_id=account_b.id, ticker="OTHER", instrument_type="stock", contracts=Decimal("1.000000"),
                  avg_entry_premium=Decimal("10.000000"), total_premium_paid=Decimal("10.000000"),
                  realized_pnl=None, opened_at=et_open, closed_at=et_close, status="expired"),
        ])
        session.commit()
        selected_account_id = account_a.id

    # Identifiers and passwords are random lowercase hex with fixed prefixes;
    # keep utility SQL literal-safe while using the disposable test URL only.
    try:
        with migrated.begin() as connection:
            for role in (reader, writer, member):
                password = password_by_role[role]
                connection.exec_driver_sql(
                    f"CREATE ROLE {role} LOGIN PASSWORD '{password}' "
                    "NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS"
                )
            connection.exec_driver_sql(f"CREATE ROLE {group} NOLOGIN")
            for role in (reader, writer, member):
                connection.exec_driver_sql(f"GRANT USAGE ON SCHEMA public TO {role}")
                connection.exec_driver_sql(f"GRANT SELECT ON TABLE public.trade TO {role}")
            connection.exec_driver_sql(f"GRANT UPDATE (ticker) ON TABLE public.trade TO {writer}")
            connection.exec_driver_sql(f"GRANT UPDATE ON TABLE public.trade TO {group}")
            connection.exec_driver_sql(f"GRANT {group} TO {member}")
        role_created.update(names)

        base_url = make_url(TEST_DATABASE_URL)
        db_name = base_url.database
        assert db_name

        def url_for(role: str) -> str:
            return base_url.set(username=role, password=password_by_role[role]).render_as_string(hide_password=False)

        snapshot = export_snapshot(url_for(reader), [selected_account_id], et_close.date(), et_close.date())
        assert len(snapshot.trades) == 1
        assert snapshot.trades[0].ticker == "COACH"
        assert snapshot.trades[0].quantity == "2.500000"
        assert snapshot.trades[0].realized_pnl == "-25.250000"
        assert snapshot.trades[0].status == "closed"
        assert snapshot.sample_data is False
        assert snapshot.source == "approved_journal_export"
        assert summary(snapshot)["realized_pnl_total"] == "-25.250000"
        assert set(snapshot.trades[0].model_dump()) == {
            "id", "ticker", "instrument_type", "quantity", "realized_pnl", "status", "opened_at", "closed_at"
        }

        with migrated.begin() as connection:
            quoted_database = connection.dialect.identifier_preparer.quote(db_name)
            connection.exec_driver_sql(f"GRANT CREATE ON DATABASE {quoted_database} TO {reader}")
        try:
            with pytest.raises(ExportError, match="create schemas"):
                export_snapshot(url_for(reader), [selected_account_id], et_close.date(), et_close.date())
        finally:
            with migrated.begin() as connection:
                connection.exec_driver_sql(f"REVOKE CREATE ON DATABASE {quoted_database} FROM {reader}")

        for role in (writer, member):
            with pytest.raises(ExportError):
                export_snapshot(url_for(role), [selected_account_id], et_close.date(), et_close.date())

        # The migration login owns public.trade, so the exporter must refuse
        # this currently privileged connection before reading any rows.
        with pytest.raises(ExportError):
            export_snapshot(TEST_DATABASE_URL, [selected_account_id], et_close.date(), et_close.date())

        readonly_engine = create_engine(url_for(reader), connect_args={"connect_timeout": 10})
        try:
            with readonly_engine.connect() as connection:
                transaction = connection.begin()
                with pytest.raises(DBAPIError) as denied:
                    connection.execute(text("UPDATE public.trade SET status = status WHERE false"))
                assert getattr(denied.value.orig, "sqlstate", None) == "42501"
                transaction.rollback()
        finally:
            readonly_engine.dispose()
    finally:
        with migrated.begin() as connection:
            if member in role_created and group in role_created:
                connection.exec_driver_sql(f"REVOKE {group} FROM {member}")
            for role in (reader, writer, member):
                if role in role_created:
                    if role == writer:
                        connection.exec_driver_sql(f"REVOKE UPDATE (ticker) ON TABLE public.trade FROM {writer}")
                    connection.exec_driver_sql(f"REVOKE ALL PRIVILEGES ON TABLE public.trade FROM {role}")
                    connection.exec_driver_sql(f"REVOKE ALL PRIVILEGES ON SCHEMA public FROM {role}")
            if group in role_created:
                connection.exec_driver_sql(f"REVOKE UPDATE ON TABLE public.trade FROM {group}")
                connection.exec_driver_sql(f"REVOKE ALL PRIVILEGES ON TABLE public.trade FROM {group}")
                connection.exec_driver_sql(f"DROP ROLE {group}")
            for role in (reader, writer, member):
                if role in role_created:
                    connection.exec_driver_sql(f"DROP ROLE {role}")


def test_radar_scorecard_reads_journal_decisions_on_postgres(migrated, tmp_path):
    # SQLite compared the journal's date column with an ISO string; Postgres refuses (date >= character varying),
    # which once aborted the desk scorecard's transaction (#613). The day filter must be a date.
    from app.engine import radar_scorecard
    from app.engine.radar_store import RadarStore
    from app.models import DayJournalEntry
    from tests.test_radar_scorecard import DONE, FLAT, NOW, _decide, _event, _pass

    store = RadarStore(tmp_path / "radar.sqlite")
    start = _pass(store, "10:00", FLAT)
    _pass(store, "11:00", {**FLAT, "AAA": 104.0})
    _event(store, "aaa1", "relative_to_spy", "up", ["AAA"], start)
    with Session(migrated) as db:
        _decide(db, "AAA", "Watching. Radar: AAA up.", DONE, "10:05")
        try:
            card = radar_scorecard.scorecard(store, db, NOW)
            assert [(r["event_id"], r["decision"]) for r in card["rows"]] == [("aaa1", "watching")]
        finally:
            db.rollback()
            for row in db.exec(select(DayJournalEntry).where(DayJournalEntry.symbol == "AAA")).all():
                db.delete(row)
            db.commit()


def test_concurrent_investigation_saves_preserve_bound_citation(migrated, monkeypatch):
    import json
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    from uuid import uuid4

    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app.engine import copilot_investigations as inv, copilot_quotes
    from app.models import CopilotCarry
    from app.routers import copilot as routes

    monkeypatch.setenv("COPILOT_ENABLED", "true")
    app = FastAPI()
    app.include_router(routes.router, prefix="/copilot")

    def connection():
        with Session(migrated) as db:
            yield db

    app.dependency_overrides[routes.get_session] = connection
    turn = uuid4()
    pin = {"record_id": str(uuid4()), "revision": 1, "fingerprint": "test", "line": 0, "kind": "quoted"}
    with Session(migrated) as db:
        thread = inv.create(inv.InvestigationFields(title="Counts", symbol="QMUS"), session=db)
        receipt = copilot_quotes.make_receipt(thread["id"], "QMUS", "Count?", "Twelve", [pin])
        db.add(CopilotCarry(carry_id=turn.hex, mode="quotes", items_json=json.dumps([receipt])))
        db.commit()
    path = "/copilot/investigations/" + thread["id"]
    body = {"title": "Counts", "symbol": "QMUS", "revision": 1, "transcript": [
        {"role": "user", "content": "Count?"}, {"role": "assistant", "content": "Twelve",
         "metrics": {"turn_id": str(turn), "tools": ["get_saved_research"]}}]}
    read = inv._row
    both_read = Barrier(2)

    def together(*args):
        row = read(*args)
        both_read.wait(timeout=10)
        return row

    def save(_):
        with TestClient(app) as client:
            return client.put(path, json=body).status_code

    with monkeypatch.context() as patch, ThreadPoolExecutor(max_workers=2) as pool:
        patch.setattr(inv, "_row", together)
        assert sorted(pool.map(save, range(2))) == [200, 409]
    with TestClient(app) as client:
        loaded = client.get(path).json()
    assert loaded["revision"] == 2
    assert [c["record_id"] for c in loaded["transcript"][1]["claims"]] == [pin["record_id"]]
