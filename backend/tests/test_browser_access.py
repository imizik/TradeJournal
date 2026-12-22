"""Actual requests prove identity, operation, resource and stream boundaries."""
from datetime import date, datetime, timedelta
import json
from types import SimpleNamespace
import uuid

from argon2 import PasswordHasher
from fastapi.testclient import TestClient
from fastapi.routing import APIRoute
import pytest
from sqlalchemy import event
from sqlmodel import Session, SQLModel, create_engine, select

from app import access_middleware
from app.access_manifest import DOMAIN_ROUTES
from app.database import get_session
from app.engine import access, decisions, owner_lock
from app.main import app
from app.models import AccessPrincipal, AccessSession, AccessAudit, PracticeRun, PracticeOpportunity, JobRun, DecisionRecord
from app.routers import charts, quotes, symbol_info

OWNER_KEY, PUBLIC_KEY = "o" * 43, "p" * 43
OWNER_ORIGIN, PUBLIC_ORIGIN = "http://127.0.0.1:3100", "http://127.0.0.1:3101"
# Production Argon2 costs about 0.1 s per hash or verify, and this fixture (shared by
# the sample, replay and cloud MCP suites) hashes and verifies on every test. Keys
# are still hashed and verified with Argon2id, only at the cheapest parameters;
# test_production_key_hashing_parameters_are_unchanged pins the real ones.
FIXTURE_HASHER = PasswordHasher(time_cost=1, memory_cost=8, parallelism=1)


@pytest.fixture
def boundary(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'auth.db'}", connect_args={"check_same_thread": False})
    SQLModel.metadata.create_all(engine)
    for name, value in {"TJ_ACCESS_ENABLED": "true", "TJ_OWNER_GATEWAY_KEY": OWNER_KEY,
        "TJ_ASSISTANT_GATEWAY_KEY": PUBLIC_KEY, "TJ_OWNER_ORIGIN": OWNER_ORIGIN,
        "TJ_ASSISTANT_ORIGIN": PUBLIC_ORIGIN, "TJ_ACCESS_ALLOW_LOCAL_HTTP": "true"}.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(access, "engine", engine)
    monkeypatch.setattr(access_middleware, "engine", engine)
    monkeypatch.setattr(access, "HASHER", FIXTURE_HASHER)
    def session():
        with Session(engine) as db:
            yield db
    app.dependency_overrides[get_session] = session
    owner, public = TestClient(app), TestClient(app)
    owner.headers.update({"x-tj-gateway": OWNER_KEY, "origin": OWNER_ORIGIN})
    public.headers.update({"x-tj-gateway": PUBLIC_KEY, "origin": PUBLIC_ORIGIN})
    assert owner.post("/access/bootstrap", headers={"x-tj-bootstrap": "true"}).status_code == 200
    owner.headers["x-tj-csrf"] = owner.get("/access/me").json()["csrf"]
    created = owner.post("/access/assistants", json={"identifier": "dot", "grants": {"symbols": ["SPY", "MU", "NBIS"], "run_ids": [], "journal_read": False}})
    assert created.status_code == 201, created.text
    yield SimpleNamespace(engine=engine, owner=owner, public=public, key=created.json()["key"], patch=monkeypatch)
    app.dependency_overrides.clear()
    owner.close()
    public.close()
    engine.dispose()


def test_production_key_hashing_parameters_are_unchanged():
    key = "k" * 43
    hashed = access.HASHER.hash(key)
    assert hashed.startswith("$argon2id$v=19$m=65536,t=3,p=1$")
    assert access.HASHER.verify(hashed, key)


def signin(b, *, identifier="dot", key=None):
    challenge = b.public.get("/access/challenge")
    assert challenge.status_code == 200, challenge.text
    response = b.public.post("/access/login", headers={"x-tj-csrf": challenge.json()["csrf"]}, json={"identifier": identifier, "key": key or b.key})
    if response.status_code == 200:
        b.public.headers["x-tj-csrf"] = b.public.get("/access/me").json()["csrf"]
    return response


def test_route_inventory_is_exhaustive():
    actual = {f"{method} {r.path}" for r in access_middleware.registered_routes(app.routes) if isinstance(getattr(r, "original_route", r), APIRoute) for method in r.methods}
    assert actual == DOMAIN_ROUTES | access.AUTH_PATHS | owner_lock.LOCK_PATHS
    assert access.MARKET_PATHS | access.JOURNAL_PATHS | access.PRACTICE_PATHS <= DOMAIN_ROUTES
    for allowed in access.SERVICE_PATHS.values():
        assert allowed <= DOMAIN_ROUTES


def test_contract_decisions_are_owner_only(boundary, monkeypatch):
    from app.engine import contract_decisions as tracker
    from tests.test_contract_decisions import URL, idea

    saves = []
    monkeypatch.setattr(tracker, "allowed", lambda: True)
    monkeypatch.setattr(tracker, "history", lambda: saves)
    monkeypatch.setattr(tracker, "save", lambda decision: saves.append(decision.symbol) or {"saved": True})
    monkeypatch.setattr(tracker, "resume", lambda: None)
    data = idea()
    assert boundary.public.get(URL).status_code == 401
    assert boundary.public.post(URL, json=data).status_code == 401
    assert signin(boundary).status_code == 200
    assert boundary.public.get(URL).status_code == 403
    assert boundary.public.post(URL, json=data).status_code == 403
    assert boundary.owner.post(URL, json=data, headers={"x-tj-csrf": "invalid"}).status_code == 403
    assert boundary.owner.get(URL).json() == {"decisions": []}
    assert boundary.owner.post(URL, json=data).status_code == 200
    assert boundary.owner.get(URL).json() == {"decisions": ["NBIS"]}


def test_stock_choices_stay_private(boundary, monkeypatch):
    from app.engine import contract_decisions, stock_choices
    from tests.test_stock_choices import URL, idea

    monkeypatch.setattr(contract_decisions, "allowed", lambda: True)
    monkeypatch.setattr(stock_choices, "history", lambda: [])
    monkeypatch.setattr(stock_choices, "lock", lambda p: {"choice": p.choice})
    monkeypatch.setattr(stock_choices, "review", lambda op: {"operation": str(op)})
    data = idea()
    review = f"{URL}/{data['operation']}/review"
    assert boundary.public.get(URL).status_code == 401
    assert signin(boundary).status_code == 200
    assert boundary.public.get(URL).status_code == 403
    for path in (URL, review):
        assert boundary.public.post(path, json=data).status_code == 403
        assert boundary.owner.post(path, json=data, headers={"x-tj-csrf": "invalid"}).status_code == 403
    assert boundary.owner.get(URL).json() == []
    assert boundary.owner.post(URL, json=data).json() == {"choice": data["choice"]}
    assert boundary.owner.post(review).json() == {"operation": data["operation"]}


def test_fake_headers_and_anonymous_requests_never_query_fills(boundary):
    queried = []
    event.listen(boundary.engine, "before_cursor_execute", lambda _, __, statement, *rest: queried.append(statement.lower()))
    response = boundary.public.get("/fills", headers={"x-tj-role": "owner", "x-tj-bootstrap": "true", "x-forwarded-for": "127.0.0.1"})
    assert response.status_code == 401
    assert not any("from fill" in sql for sql in queried)
    assert TestClient(app).get("/health").json() == {"status": "ok"}
    assert TestClient(app).get("/docs").status_code == 404
    assert boundary.public.post("/access/bootstrap", headers={"x-tj-bootstrap": "true"}).status_code == 403


def test_session_storage_csrf_and_logout(boundary):
    response = signin(boundary)
    assert response.status_code == 200
    assert "httponly" in response.headers["set-cookie"].lower()
    assert "samesite=lax" in response.headers["set-cookie"].lower()
    assert not boundary.public.get("/access/me").json()["owner"]
    with Session(boundary.engine) as db:
        assert db.get(AccessPrincipal, "dot").key_hash.startswith("$argon2id$")
        token = boundary.public.cookies.get(access.cookie_name())
        assert db.get(AccessSession, token) is None
        assert db.get(AccessSession, access.digest(token)) is not None
        assert boundary.key not in repr(db.exec(select(AccessAudit)).all())
    assert boundary.public.post("/access/logout", headers={"x-tj-csrf": "wrong"}).status_code == 403
    assert boundary.public.post("/access/logout", headers={"origin": "https://evil.example"}).status_code == 403
    assert boundary.public.post("/access/logout").status_code == 200
    assert boundary.public.get("/access/me").status_code == 401


def test_bad_login_rate_limit_and_uniform_errors(boundary):
    assert signin(boundary, key="wrong").json() == signin(boundary, identifier="unknown", key="wrong").json()
    for _ in range(10):
        signin(boundary, key="wrong")
    assert signin(boundary, key="wrong").status_code == 429
    assert boundary.public.get("/access/me").status_code == 401


def test_cross_audience_and_missing_configuration(boundary):
    boundary.public.cookies.set(access.cookie_name(), boundary.owner.cookies.get(access.cookie_name()))
    assert boundary.public.get("/access/me").status_code == 401
    boundary.patch.delenv("TJ_ASSISTANT_GATEWAY_KEY")
    assert boundary.owner.get("/access/me").status_code == 503


# Fixed ids, not uuid4(): parametrized ids must be identical in every pytest-xdist
# worker, or collection fails before any test runs.
@pytest.mark.parametrize("method,path", [("GET", "/fills"), ("GET", "/accounts"), ("GET", "/charts/settings"), ("GET", "/jo/conditional-plans"), ("GET", "/jo/market-reads"),
    ("GET", "/charts/symbol/SPY/you"), ("GET", "/gmail/health"), ("GET", "/access/assistants"),
    ("POST", "/sync/pipeline/run"), ("POST", "/decisions"), ("POST", "/practice/prepare"),
    ("POST", "/practice/opportunities/09f6afdc-cc00-4487-ad2e-b50f51c17838/choice"),
    ("POST", "/decisions/468aa876-bcb4-4bef-bf6a-33fd621b86bb/arm"),
    ("PUT", "/charts/settings"), ("GET", "/scanner/settings"), ("PUT", "/scanner/settings"),
    ("GET", "/jo/morning?day=2026-10-19"),
    ("GET", "/jo/check-links/for-trade/468aa876-bcb4-4bef-bf6a-33fd621b86bb"),
    ("POST", "/jo/check-links/chk_0f8c2a8e-1d6b-4c3a-9e1f-2b7a5c4d3e21/link"),
    ("POST", "/jo/briefings/468aa876-bcb4-4bef-bf6a-33fd621b86bb/feedback"),
    ("POST", "/access/assistants")])
def test_read_only_inspector_denied(boundary, method, path):
    assert signin(boundary).status_code == 200
    assert boundary.public.request(method, path, json={} if method != "GET" else None).status_code == 403


def test_scanner_settings_require_owner_and_csrf(boundary):
    current = boundary.owner.get("/scanner/settings")
    assert current.status_code == 200
    body = {"symbols": ["MU"], "base_revision": current.json()["revision"]}
    assert boundary.owner.put("/scanner/settings", json=body, headers={"x-tj-csrf": "wrong"}).status_code == 403
    assert boundary.owner.put("/scanner/settings", json=body).status_code == 200
    assert boundary.owner.get("/scanner/settings").json()["symbols"] == ["MU"]


def test_symbols_checked_before_provider(boundary):
    assert signin(boundary).status_code == 200
    called = []
    boundary.patch.setattr(quotes, "get_stock_quotes", lambda symbols: called.append(symbols) or {s: 12 for s in symbols})
    assert boundary.public.get("/quotes?tickers=MU,NBIS").status_code == 200
    for query in ("tickers=SPY,NVDA", "tickers=MU&tickers=NVDA"):
        assert boundary.public.get(f"/quotes?{query}").status_code == 403
    assert called == [["MU", "NBIS"]]


def test_insiders_obeys_symbol_grant_before_provider(boundary):
    assert signin(boundary).status_code == 200
    called = []
    boundary.patch.setattr(symbol_info.symbol_info_insiders.symbol_insiders, "view",
        lambda symbol: called.append(symbol) or {"symbol": symbol, "state": "ready"})
    assert boundary.public.get("/charts/symbol/NVDA/insiders").status_code == 403
    assert called == []
    assert boundary.public.get("/charts/symbol/MU/insiders").json()["symbol"] == "MU"
    assert boundary.owner.get("/charts/symbol/NVDA/insiders").json()["symbol"] == "NVDA"
    assert called == ["MU", "NVDA"]


@pytest.mark.parametrize("service", [False, True])
def test_authenticated_decision_actor_is_durable_and_server_owned(boundary, service):
    with Session(boundary.engine) as db:
        context, _ = decisions.freeze_context(db, "actor-context", "SPY", {"symbol": "SPY"})
        context_id = str(context.id)
    boundary.patch.setenv("TJ_ACCESS_SERVICES", json.dumps({"manual_mcp": "m" * 43}))
    with TestClient(app) as mcp:
        mcp.headers["x-tj-service"] = "m" * 43
        client = mcp if service else boundary.owner
        payload = {"operation_id": "actor-choice", "opportunity_id": "actor-opportunity",
            "actor": "human" if service else "agent:spoofed", "decision": "skip",
            "symbol": "SPY", "context_id": context_id, "rationale": "No clear setup"}
        response = client.post("/decisions", json=payload)
        assert response.status_code == 201, response.text
        saved = response.json()
        expected = "agent:manual_mcp" if service else "human"
        assert saved["actor"] == expected
        retry = client.post("/decisions", json={**payload, "actor": "agent:another-spoof"})
        assert retry.status_code == 200, retry.text
        assert retry.json()["record_sha256"] == saved["record_sha256"]
        assert client.get(f"/decisions/{saved['id']}").json()["actor"] == expected
    with Session(boundary.engine) as db:
        records = db.exec(select(DecisionRecord)).all()
        assert len(records) == 1
        assert records[0].actor == expected
        assert records[0].record_sha256 == saved["record_sha256"]


def test_market_history_does_not_query_journal(boundary):
    assert signin(boundary).status_code == 200
    boundary.patch.setattr(charts.chart_feed.daily, "page", lambda *a: {"bars": []})
    boundary.patch.setattr(charts, "_markers", lambda *a: pytest.fail("Market-only history queried journal"))
    response = boundary.public.get("/charts/history?symbol=SPY&interval=1D&session=regular&before=123456")
    assert response.status_code == 200, response.text
    assert response.json()["markers"] == []


def test_revoke_reset_and_idle_expiry(boundary):
    assert signin(boundary).status_code == 200
    assert boundary.owner.post("/access/assistants/dot/revoke", json={}).status_code == 200
    assert boundary.public.get("/access/me").status_code == 401
    reset = boundary.owner.post("/access/assistants/dot/reset", json={"grants": {"symbols": ["SPY"], "run_ids": [], "journal_read": False}})
    assert reset.status_code == 200
    assert signin(boundary).status_code == 401
    boundary.key = reset.json()["key"]
    assert signin(boundary).status_code == 200
    with Session(boundary.engine) as db:
        row = db.get(AccessSession, access.digest(boundary.public.cookies.get(access.cookie_name())))
        row.last_seen_at = access.now() - timedelta(hours=25)
        db.add(row)
        db.commit()
    assert boundary.public.get("/access/me").status_code == 401


def test_granted_practice_read_does_not_repair_interrupted_run(boundary):
    with Session(boundary.engine) as db:
        job = JobRun(job_type="practice_prepare", status="failed")
        db.add(job)
        db.flush()
        run = PracticeRun(session_key="test", day=access.now().date(), job_id=job.id, status="preparing", mode="manual", comparison="independent", deadline=access.now(), policy_version="p0", policy_hash="x")
        db.add(run)
        db.flush()
        db.add(PracticeOpportunity(run_id=run.id, symbol="SPY"))
        db.commit()
        run_id = str(run.id)
    reset = boundary.owner.post("/access/assistants/dot/reset", json={"grants": {"symbols": ["SPY"], "run_ids": [run_id], "journal_read": False}})
    boundary.key = reset.json()["key"]
    assert signin(boundary).status_code == 200
    response = boundary.public.get(f"/practice/runs/{run_id}")
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "preparing"
    assert response.json()["opportunities"][0]["agent"] is None
    assert boundary.public.get(f"/practice/runs/{uuid.uuid4()}").status_code == 404
    with Session(boundary.engine) as db:
        assert db.get(PracticeRun, uuid.UUID(run_id)).status == "preparing"


def test_actual_revocation_closes_active_stream(boundary):
    assert signin(boundary).status_code == 200
    unsubscribed = []
    clock = [0.0]
    boundary.patch.setattr(charts, "stream_clock", lambda: clock[0])
    class Queue:
        async def get(self):
            with Session(boundary.engine) as db:
                row = db.get(AccessPrincipal, "dot")
                row.enabled = False
                db.add(row)
                db.commit()
            clock[0] = 16.0
            return {"type": "trade", "price": 12}
    boundary.patch.setattr(charts.tradier, "tradier_configured", lambda: True)
    boundary.patch.setitem(app.state._state, "chart_market_stream", SimpleNamespace(subscribe=lambda wanted: (1, Queue()), unsubscribe=unsubscribed.append))
    response = boundary.public.get("/charts/stream?symbol=SPY")
    assert response.status_code == 200
    assert response.text.count("event: trade") <= 1
    assert unsubscribed == [1]


def test_sample_grants_and_internal_service_limits(boundary):
    assert boundary.owner.post("/access/assistants", json={"identifier": "coach", "grants": {"symbols": ["SPY"], "run_ids": [], "journal_read": True}}).status_code == 403
    boundary.patch.setenv("TJ_ACCESS_SERVICES", json.dumps({"monitor": "m" * 43}))
    client = TestClient(app)
    client.headers["x-tj-service"] = "m" * 43
    assert "environment" in client.get("/health").json()
    assert client.get("/fills").status_code == 403
    assert client.post("/access/bootstrap", headers={"x-tj-bootstrap": "true"}).status_code == 401


def test_workspace_defaults_cannot_expand_symbol_access(boundary):
    assert signin(boundary).status_code == 200
    boundary.patch.setattr(charts.chart_feed, "workspace", lambda *a, **kw: pytest.fail("Unauthorized provider call"))
    assert boundary.public.get("/charts/workspace?symbol=MU").status_code == 403
    assert boundary.public.get("/charts/workspace?watchlist=MU").status_code == 403
    assert boundary.public.get("/charts/workspace?symbol=MU&watchlist=MU&extras=NVDA:5m").status_code == 403


def test_absolute_expiry_and_challenge_replay(boundary):
    challenge = boundary.public.get("/access/challenge").json()
    body = {"identifier": "dot", "key": boundary.key}
    assert boundary.public.post("/access/login", headers={"x-tj-csrf": challenge["csrf"]}, json=body).status_code == 200
    assert boundary.public.post("/access/login", headers={"x-tj-csrf": challenge["csrf"]}, json=body).status_code == 401
    with Session(boundary.engine) as db:
        row = db.get(AccessSession, access.digest(boundary.public.cookies.get(access.cookie_name())))
        row.expires_at = access.now() - timedelta(seconds=1)
        db.add(row)
        db.commit()
    assert boundary.public.get("/access/me").status_code == 401


def test_secure_cookie_defaults_and_insecure_internet_config_denial(boundary):
    boundary.patch.delenv("TJ_ACCESS_ALLOW_LOCAL_HTTP")
    boundary.patch.setenv("TJ_OWNER_ORIGIN", "https://owner.example")
    boundary.patch.setenv("TJ_ASSISTANT_ORIGIN", "https://assistant.example")
    response = boundary.owner.post("/access/bootstrap", headers={"x-tj-bootstrap": "true"})
    assert response.status_code == 200
    assert "__Host-tj_session=" in response.headers["set-cookie"]
    assert "; Secure" in response.headers["set-cookie"]
    assert "Domain=" not in response.headers["set-cookie"]
    boundary.patch.setenv("TJ_ACCESS_ALLOW_LOCAL_HTTP", "true")
    assert boundary.owner.get("/access/me").status_code == 503


def test_request_rate_limit_persists_and_denies_before_provider(boundary):
    assert signin(boundary).status_code == 200
    from app.models import AccessLoginLimit
    with Session(boundary.engine) as db:
        bucket = db.get(AccessLoginLimit, access.digest("requests:dot"))
        bucket.attempts = 240
        db.add(bucket)
        db.commit()
    boundary.patch.setattr(quotes, "get_stock_quotes", lambda *a: pytest.fail("Rate-limited request reached provider"))
    assert boundary.public.get("/quotes?tickers=SPY").status_code == 429


def test_chunked_login_body_is_bounded_before_credential_validation(boundary):
    challenge = boundary.public.get("/access/challenge").json()
    content = json.dumps({"identifier": "dot", "key": "x" * 20_000}).encode()
    response = boundary.public.post("/access/login", headers={"x-tj-csrf": challenge["csrf"], "content-type": "application/json"}, content=iter([content[:10_000], content[10_000:]]))
    assert response.status_code == 413
    assert response.json() == {"detail": "Request too large"}


def test_non_ascii_forged_csrf_is_a_denial_not_a_server_error(boundary):
    assert signin(boundary).status_code == 200
    headers = [(b"x-tj-csrf", b"\xff")]
    assert boundary.public.post("/access/logout", headers=headers).status_code == 403


def test_assistant_cannot_reach_owner_advisor_shadow_routes(boundary):
    assert signin(boundary).status_code == 200
    run_id = uuid.uuid4()
    assert boundary.public.get(f"/advisor-shadow/runs/{run_id}").status_code == 403
    assert boundary.public.post(f"/advisor-shadow/runs/{run_id}/advisor-packet", json={"question": "forged", "user_plan": "forged"}).status_code == 403
    assert boundary.public.post(f"/advisor-shadow/runs/{run_id}/advisor-output", json={}).status_code == 403
    for action in ("advisor-handoff", "advisor-import"):
        assert boundary.public.post(f"/advisor-shadow/runs/{run_id}/{action}", json={}).status_code == 403


def test_proving_ground_route_is_owner_only_even_when_lab_is_off(boundary, tmp_path):
    boundary.patch.setenv("COPILOT_ENABLED", "false")
    boundary.patch.setenv("PROVING_GROUND_PATH", str(tmp_path / "missing.sqlite3"))
    assert signin(boundary).status_code == 200
    path = "/copilot/desk/proving-ground"
    assert boundary.public.get(path).status_code == 403
    owner = boundary.owner.get(path)
    assert owner.status_code == 200, owner.text
    assert "board" in owner.json()


def test_day_journal_is_owner_only_even_with_existing_journal_read_grant(boundary):
    boundary.patch.setenv("TJ_ACCESS_SAMPLE_DATA", "true")
    created = boundary.owner.post("/access/assistants", json={"identifier": "reader",
        "grants": {"symbols": ["SPY"], "run_ids": [], "journal_read": True}})
    assert created.status_code == 201
    assert signin(boundary, identifier="reader", key=created.json()["key"]).status_code == 200
    assert boundary.public.get("/day-journal/2026-09-30").status_code == 403
    assert boundary.public.post("/day-journal/2026-09-30/entries", json={"operation_id": "x", "kind": "outlook",
        "text": "SPY holds", "symbol": "SPY"}).status_code == 403
    saved = boundary.owner.post("/day-journal/2026-09-30/entries", json={"operation_id": "owner-x", "kind": "outlook",
        "text": "SPY holds", "symbol": "SPY"})
    assert saved.status_code == 200, saved.text
    assert boundary.owner.get("/day-journal/2026-09-30").json()["entries"][0]["actor"] == "owner"


def test_plan_streak_is_owner_only_even_with_journal_read(boundary):
    boundary.patch.setenv("TJ_ACCESS_SAMPLE_DATA", "true")
    created = boundary.owner.post("/access/assistants", json={"identifier": "streak-reader",
        "grants": {"symbols": ["SPY"], "run_ids": [], "journal_read": True}})
    assert created.status_code == 201
    assert signin(boundary, identifier="streak-reader", key=created.json()["key"]).status_code == 200
    assert boundary.public.get("/charts/captures/streak").status_code == 403
    owner = boundary.owner.get("/charts/captures/streak")
    assert owner.status_code == 200, owner.text
    assert owner.json()["show"] is False


def test_journal_read_assistant_cannot_retrieve_owner_thought_reviews_or_calendar_days(boundary):
    from app.models import Account, DailyReviewRecord, DayJournalEntry, Trade

    boundary.patch.setenv("TJ_ACCESS_SAMPLE_DATA", "true")
    created = boundary.owner.post("/access/assistants", json={"identifier": "reader",
        "grants": {"symbols": ["SPY"], "run_ids": [], "journal_read": True}})
    assert created.status_code == 201
    with Session(boundary.engine) as db:
        account_id = uuid.UUID(int=700)
        db.add(Account(id=account_id, name="IRA", type="roth_ira", last4="1700"))
        db.add(Trade(id=uuid.UUID(int=701), account_id=account_id, ticker="SPY", instrument_type="option",
                     contracts=1, avg_entry_premium=1, total_premium_paid=100, realized_pnl=25, pnl_pct=25,
                     opened_at=datetime(2026, 9, 30, 10), closed_at=datetime(2026, 9, 30, 11), status="closed"))
        db.add(Trade(id=uuid.UUID(int=702), account_id=account_id, ticker="SPY", instrument_type="option",
                     contracts=1, avg_entry_premium=1, total_premium_paid=100, realized_pnl=10, pnl_pct=10,
                     opened_at=datetime(2026, 9, 28, 10), closed_at=datetime(2026, 9, 28, 11), status="closed"))
        db.add(DayJournalEntry(operation_id="private-day", day=date(2026, 9, 29), kind="outlook",
                               text="SECRET thought only", created_at=datetime(2026, 9, 29, 8), actor="owner"))
        db.add(DayJournalEntry(operation_id="raced-day", day=date(2026, 9, 28), kind="update",
                               text="SECRET appended after review snapshot", created_at=datetime(2026, 9, 28, 15), actor="owner"))
        db.add(DailyReviewRecord(day=date(2026, 9, 30), review_json=json.dumps({
            "summary": "SECRET narrative from the thought", "expectation_checks": [{"entry_id": "secret-id"}],
            "owner_thoughts_included": True}), trade_count=1,
            created_at=datetime(2026, 10, 1), updated_at=datetime(2026, 10, 1)))
        db.add(DailyReviewRecord(day=date(2026, 9, 29), review_json=json.dumps({
            "summary": "SECRET thought-only review", "owner_thoughts_included": True}), trade_count=0,
            created_at=datetime(2026, 10, 1), updated_at=datetime(2026, 10, 1)))
        db.add(DailyReviewRecord(day=date(2026, 9, 28), review_json=json.dumps({
            "summary": "Old summary", "source_data_stale": False,
            "owner_data_included": False, "owner_input_count": 0}), trade_count=1,
            created_at=datetime(2026, 10, 1), updated_at=datetime(2026, 10, 1)))
        db.commit()

    assert signin(boundary, identifier="reader", key=created.json()["key"]).status_code == 200
    calendar = boundary.public.get("/daily-review").json()
    assert [item["day"] for item in calendar] == ["2026-09-30", "2026-09-28"]
    assert calendar[0]["trade_count"] == 1 and calendar[0]["closed_pnl"] == 25
    assert calendar[0]["saved"] is False and calendar[0]["generated_at"] is None
    assert calendar[1]["closed_pnl"] == 10 and calendar[1]["saved"] is False
    assert calendar[1]["source_data_stale"] is False
    assert boundary.public.get("/daily-review/2026-09-30").json() is None
    assert boundary.public.get("/daily-review/2026-09-29").json() is None
    assert boundary.public.get("/daily-review/2026-09-28").json() is None
    assert boundary.owner.get("/daily-review/2026-09-30").json()["review"]["summary"].startswith("SECRET")
    assert boundary.owner.get("/daily-review/2026-09-29").json()["review"]["summary"].startswith("SECRET")
    raced = boundary.owner.get("/daily-review/2026-09-28").json()["review"]
    assert raced["source_data_stale"] is True
    assert raced["owner_thoughts_included"] is True
    assert raced["source_data_stale_reason"] == "Owner thoughts changed after this review's input snapshot."
    owner_calendar = boundary.owner.get("/daily-review").json()
    assert next(item for item in owner_calendar if item["day"] == "2026-09-28")["source_data_stale"] is True


def test_review_inherits_private_provenance_from_prior_day_rules(boundary, monkeypatch):
    from app.ai import api_runner, review_context
    from app.models import Account, DailyReviewRecord, DayJournalEntry, Trade

    boundary.patch.setenv("TJ_ACCESS_SAMPLE_DATA", "true")
    assistant = boundary.owner.post("/access/assistants", json={"identifier": "reader",
        "grants": {"symbols": ["SPY"], "run_ids": [], "journal_read": True}})
    assert assistant.status_code == 201
    account_id, trade_id = uuid.UUID(int=710), uuid.UUID(int=711)
    day_a, day_b = date(2026, 9, 29), date(2026, 9, 30)
    with Session(boundary.engine) as db:
        db.add(Account(id=account_id, name="IRA", type="roth_ira", last4="1710"))
        db.add(DayJournalEntry(operation_id="private-a", day=day_a, kind="outlook",
                               text="Private day A thought", created_at=datetime(2026, 9, 29, 8), actor="owner"))
        db.add(DailyReviewRecord(day=day_a, review_json=json.dumps({
            "summary": "Private day A", "day_grade": "B", "next_session_rules": ["SECRET carry-forward rule"],
            "owner_thoughts_included": True, "owner_input_count": 1}), trade_count=0))
        db.add(Trade(id=trade_id, account_id=account_id, ticker="SPY", instrument_type="option",
                     contracts=1, avg_entry_premium=1, total_premium_paid=100, realized_pnl=0, pnl_pct=0,
                     opened_at=datetime(2026, 9, 30, 10), closed_at=datetime(2026, 9, 30, 11), status="closed"))
        db.commit()

    monkeypatch.setattr(review_context, "build", lambda *_args, **_kwargs: {"gaps": []})
    seen = {}
    def ask(_system, message, _schema, **_kwargs):
        context = json.loads(message.split("\n\n", 1)[1])
        seen["private_rule"] = context["history"]["prior_reviews"][0]["next_session_rules"][0]
        return type("Answer", (), {"data": {
            "summary": seen["private_rule"], "day_grade": "B", "key_takeaways": [],
            "best_trade": {"trade_id": None, "ticker": None, "reason": "No trade"},
            "worst_trade": {"trade_id": None, "ticker": None, "reason": "No trade"},
            "patterns": [], "next_session_rules": [seen["private_rule"]], "rules_check": [], "vs_baseline": [],
            "data_gaps": [], "expectation_checks": []}, "author": "test", "usage": {
            "input_tokens": 0, "output_tokens": 0, "api_equivalent_usd": 0, "seconds": 0}})()
    monkeypatch.setattr(api_runner, "ask", ask)

    generated = boundary.owner.post("/daily-review", json={"day": day_b.isoformat(), "trade_ids": [str(trade_id)]})
    assert generated.status_code == 200, generated.text
    assert seen["private_rule"] == "SECRET carry-forward rule"
    assert generated.json()["review"]["owner_thoughts_included"] is True
    assert generated.json()["review"]["summary"] == "SECRET carry-forward rule"

    assert signin(boundary, identifier="reader", key=assistant.json()["key"]).status_code == 200
    assert boundary.public.get(f"/daily-review/{day_b}").json() is None
    item = next(row for row in boundary.public.get("/daily-review").json() if row["day"] == day_b.isoformat())
    assert item["saved"] is False and item["generated_at"] is None and item["source_data_stale"] is False


def test_stream_revalidation_does_not_spend_request_budget(boundary):
    assert signin(boundary).status_code == 200
    from app.models import AccessLoginLimit
    from starlette.requests import Request
    with Session(boundary.engine) as db:
        bucket = db.get(AccessLoginLimit, access.digest("requests:dot"))
        bucket.attempts = 240
        db.add(bucket)
        db.commit()
    request = Request({"type": "http", "method": "GET", "path": "/charts/stream", "headers": [(b"x-tj-gateway", PUBLIC_KEY.encode()), (b"cookie", f"{access.cookie_name()}={boundary.public.cookies.get(access.cookie_name())}".encode())], "query_string": b"symbol=SPY", "server": ("localhost", 8080), "scheme": "http"})
    identity = access.identify(request, consume_budget=False)
    request.state.access = identity
    assert access.still_authorized(request)
    with Session(boundary.engine) as db:
        assert db.get(AccessLoginLimit, access.digest("requests:dot")).attempts == 240
    assert boundary.public.get("/access/me").status_code == 429


def test_blind_level_replay_requires_owner_including_the_results_view(boundary, monkeypatch):
    from app.engine import level_replay

    url = "/market-context/level-replay"
    payload = {"id": 1, "kind": "pass", "side": None}
    writes = []
    monkeypatch.setattr(level_replay, "view", lambda: {"current": {"id": 1}})
    monkeypatch.setattr(level_replay, "results", lambda: {"rows": []})
    monkeypatch.setattr(level_replay, "save", lambda choice: writes.append(choice.id) or {"ok": True})
    for path in (url, url + "/results"):
        assert boundary.public.get(path).status_code == 401
    assert boundary.public.post(url, json=payload).status_code == 401
    assert signin(boundary).status_code == 200
    for path in (url, url + "/results"):
        assert boundary.public.get(path).status_code == 403
    assert boundary.public.post(url, json=payload).status_code == 403
    assert boundary.owner.post(url, json=payload, headers={"x-tj-csrf": "wrong"}).status_code == 403
    assert not writes
    assert boundary.owner.get(url).json() == {"current": {"id": 1}}
    assert boundary.owner.get(url + "/results").json() == {"rows": []}
    assert boundary.owner.post(url, json=payload).status_code == 200
    assert writes == [1]
