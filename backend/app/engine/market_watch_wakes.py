"""MW-2: event wake-ups for Jo's market watch, and selective messages.

Complements the selected first slice (#315): Jo's own scheduled reads at
09:50, 11:00, 12:30 and 14:00 and its snapshot publisher
(``market_watch_schedule``). This module publishes no snapshots and sends no
scheduled wakes. Off unless ``MARKET_WATCH_ENABLED`` is true and
``MARKET_WATCH_SNAPSHOTS_DIR`` (the #315 publication directory) and
``MARKET_WATCH_STORE`` are absolute paths. Each pass (about every 30 seconds in
the API process) does, in order:

1. read new sealed read notices from ``MARKET_WATCH_OUTBOX_DIR`` (written by the
   check service on ``market_watch_submit``), when that outbox is configured;
2. read the latest published current-session snapshot;
3. run the deterministic detector (``DETECTOR``) on it;
4. plan event wakes under ``WAKE_POLICY`` (coalesced with recent wakes and with
   Jo's scheduled reads) and email each wake ID to Jo through the scanner's
   mail path (``scanner_mail``);
5. push Jo's notify reads to Isaac through the server's ntfy alerts
   (``MESSAGE_POLICY``), within a daily discretionary budget; a correction of a
   message that reached Isaac skips the budget (once per message, capped).

Every event, wake, send attempt (recorded before the send starts), notice,
refused notice, message decision and failure is an append-only row in an
owner-selected SQLite file, separate from the journal database and from the
check ledger. A send whose outcome is uncertain (crash mid-send, a transport
timeout after the request went out) is recorded ``unknown`` and never resent. Nothing here places, sizes or arms an
order, writes S1 or shadow S1 (it only reads S1's email and shadow events for
the setup guard), or feeds Shadow Isaac: reads are advice to Isaac only. Thresholds are frozen and versioned; changing one is a new version.
"""
from __future__ import annotations

from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta
import json
import logging
import math
import os
from pathlib import Path
import re
import sqlite3
import uuid
from zoneinfo import ZoneInfo

from market_watch_common import PHONE_SUMMARY_MAX_CHARS, digest, parse_time, seal, session_bounds, validate_snapshot, verify

log = logging.getLogger(__name__)
ET = ZoneInfo("America/New_York")

DETECTOR = {
    "detector_version": "mw-detect-v1",
    "symbol": "SPY",
    "release_kinds": ["cpi", "fomc", "jobs"],
    "levels": ["vwap", "or15_high", "or15_low"],
    "levels_from_minutes_after_open": 15,
    "level_band_fraction": 0.0005,
    "level_cooldown_minutes": 30,
    "session_extreme_after_local_time": "11:00",
    "session_extreme_cooldown_minutes": 30,
    "atr_period": 14,
    "atr_move_multiple": 0.5,
    "max_detection_lag_minutes": 10,
}
WAKE_POLICY = {
    "wake_policy_version": "mw-wake-v1",
    "jo_scheduled_local_times": ["09:50", "11:00", "12:30", "14:00"],  # #315's scheduled task, not sent here
    "jo_scheduled_operation_prefix": "mw-scheduled-v1",
    "coalesce_before_scheduled_minutes": 5,
    "setup_guard_minutes": 10,  # no event wake while an emailed S1 setup still awaits Jo's shadow commit
    "event_min_gap_minutes": 15,
    "event_wakes_per_session": 6,
    "send_freshness_minutes": 5,
    "max_attempts": 3,
    "retry_seconds": 60,
    "email_subject_prefix": "TJ Market Watch:",
    "event_operation_prefix": "mw-event-v1",
    "read_attribution_minutes": 30,
}
MESSAGE_POLICY = {
    "message_policy_version": "mw-message-v2",
    "channel": "push",
    "transport": "ntfy",
    "discretionary_per_session": 3,
    "corrections_bypass_budget": "when_the_corrected_message_reached_isaac_once_per_message",
    "freshness_minutes": 10,
    "max_attempts": 3,
    "retry_seconds": 60,
    "max_bytes": 3500,
    "budget_free_corrections_per_session": 3,
    "cautions": ["puts in the first 15 minutes", "chasing extended moves", "late-day holds"],
}
POLICY_SHA256 = digest({"detector": DETECTOR, "wakes": WAKE_POLICY, "messages": MESSAGE_POLICY})
KINDS = ("followup_record", "followup_push", "followup_wake", "plan", "plan_cancel", "plan_event", "plan_observation", "plan_push_attempt",
         "event", "wake", "wake_attempt", "read_notice", "notice_refusal", "message_decision", "message_attempt",
         "stock_alert", "stock_mail_attempt", "stock_review_notice", "stock_push_attempt", "stock_status", "stock_observation")
NO_WAKE_EVENTS = ("minute_gap",)  # recorded so a blind spot is visible, never a reason to wake Jo
TERMINAL = ("accepted", "expired", "unknown")
APPLICATION_ID = 0x4D574431  # MWD1: the isolated MW-2 wake/delivery file.
NOTICE_LIMIT = 64 * 1024
# Owner reliability only, outside the hashed policies: a scheduled read is on time when the
# Check service received it within this many minutes of its slot. A proposal (October 21,
# 2026), not yet confirmed by Isaac; reads observed Oct 15-21 arrived 18 s to 12.4 min after
# their slot. It ends before the 30-minute attribution window, so a late read still links.
SCHEDULED_READ_DEADLINE_MINUTES = 15

_SCHEMA = """
CREATE TABLE IF NOT EXISTS record(id TEXT PRIMARY KEY, kind TEXT NOT NULL, session_date TEXT NOT NULL,
  ref TEXT, payload TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS record_session ON record(session_date, kind);
CREATE TRIGGER IF NOT EXISTS record_no_update BEFORE UPDATE ON record BEGIN SELECT RAISE(ABORT,'market watch records are immutable'); END;
CREATE TRIGGER IF NOT EXISTS record_no_delete BEFORE DELETE ON record BEGIN SELECT RAISE(ABORT,'market watch records are immutable'); END;
CREATE TRIGGER IF NOT EXISTS record_no_replace BEFORE INSERT ON record WHEN EXISTS(SELECT 1 FROM record WHERE id=NEW.id)
  BEGIN SELECT RAISE(ABORT,'market watch records are immutable'); END;
"""


def enabled() -> bool:
    return os.environ.get("MARKET_WATCH_ENABLED", "false").lower() in ("1", "true", "yes")


def _iso(value: datetime) -> str:
    return value.astimezone(UTC).isoformat(timespec="microseconds").replace("+00:00", "Z")


def _local_minutes(value: str) -> int:
    hour, minute = (int(part) for part in value.split(":"))
    return hour * 60 + minute


def _at_local(day: date, value: str) -> datetime:
    minutes = _local_minutes(value)
    return datetime(day.year, day.month, day.day, minutes // 60, minutes % 60, tzinfo=ET).astimezone(UTC)


def _new_id(prefix: str) -> str:
    return prefix + "_" + str(uuid.uuid4())


# ------------------------------------------------------------------ store

class MarketWatchWakeStore:
    """Explicit owner-selected SQLite file; every row is immutable."""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        if not self.path.is_absolute():
            raise ValueError("market-watch wake store path must be absolute")
        if self.path.is_symlink():
            raise ValueError("market-watch wake store may not be a symlink")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._db() as db:
            marker = db.execute("PRAGMA application_id").fetchone()[0]
            tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")}
            if marker == 0 and not tables:
                db.execute(f"PRAGMA application_id={APPLICATION_ID}")
            elif marker != APPLICATION_ID or tables != {"record"}:
                raise ValueError("refusing to adopt a non-MW-2 database")
            db.executescript(_SCHEMA)

    @contextmanager
    def _db(self):
        db = sqlite3.connect(self.path, timeout=10, isolation_level="IMMEDIATE")
        try:
            with db:
                yield db
        finally:
            db.close()

    def append(self, kind: str, record: dict, *, ident: str, ref: str | None = None) -> bool:
        """Insert once; an existing identical id is kept (first record wins) and reports False."""
        if kind not in KINDS:
            raise ValueError("unknown market-watch record kind")
        verify(record)
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT 1 FROM record WHERE id=?", (ident,)).fetchone():
                return False
            db.execute("INSERT INTO record VALUES(?,?,?,?,?)",
                       (ident, kind, record["session_date"], ref, json.dumps(record, sort_keys=True, separators=(",", ":"))))
        return True

    def records(self, kind: str | None = None, session_date: str | None = None) -> list[dict]:
        sql, args = "SELECT payload FROM record WHERE 1=1", []
        if kind:
            sql, args = sql + " AND kind=?", args + [kind]
        if session_date:
            sql, args = sql + " AND session_date=?", args + [session_date]
        with self._db() as db:
            rows = [json.loads(row[0]) for row in db.execute(sql + " ORDER BY rowid", args)]
        for row in rows:
            verify(row)
        return rows

    def session_dates(self) -> set[str]:
        """Every session that has a record, without reading the payloads (132k stock observations by December 2026)."""
        with self._db() as db:
            return {row[0] for row in db.execute("SELECT DISTINCT session_date FROM record")}


# --------------------------------------------------------------- detector

def _spy_bars(snapshot: dict) -> list[dict]:
    entry = next((m for m in snapshot["input_manifest"] if m.get("group") == "indices.SPY.bars_1m"), None)
    return list(entry["bars"]) if entry else []


def snapshot_price(snapshot: dict) -> float | None:
    price = snapshot["indices"]["SPY"].get("price") or {}
    value = price.get("value")
    return float(value) if isinstance(value, (int, float)) and math.isfinite(value) else None


def _event(snapshot: dict, kind: str, key: list, occurred_at: str, detected_at: datetime, detail: dict) -> dict:
    lag = (detected_at - parse_time(occurred_at)).total_seconds() / 60
    body = {"session_date": snapshot["session_date"], "detector_version": DETECTOR["detector_version"], "kind": kind, "key": key}
    return seal({"event_id": "mwv_" + digest(body)[:32], **body, "policy_sha256": POLICY_SHA256,
                 "occurred_at": occurred_at, "detected_at": _iso(detected_at), "created_at": _iso(detected_at),
                 "late": lag > DETECTOR["max_detection_lag_minutes"], "detail": detail,
                 "snapshot_id": snapshot["snapshot_id"], "snapshot_sha256": snapshot["content_sha256"]})


def detect_events(snapshot: dict, *, detected_at: datetime, atr: dict | None = None,
                  last_read: dict | None = None) -> list[dict]:
    """Replay the snapshot's frozen SPY minutes from the open; same input, same events.

    ``atr`` is ``{"atr14": float, "bars_sha256": str}`` from prior complete
    sessions; ``last_read`` is ``{"read_id", "received_at", "price"}`` (SPY at
    the read's served snapshot). Either missing simply yields no ATR event.
    """
    validate_snapshot(snapshot)
    events = []
    finished = parse_time(snapshot["collection_finished_at"])
    for item in snapshot["calendar"].get("events", []):
        if item["kind"] in DETECTOR["release_kinds"] and parse_time(item["scheduled_at"]) <= finished:
            events.append(_event(snapshot, "release_time_passed", [item["event_id"]], item["scheduled_at"], detected_at,
                                 {"calendar_event_id": item["event_id"], "release_kind": item["kind"], "name": item["name"],
                                  "scheduled_at": item["scheduled_at"], "release_values_status": item["release_values_status"]}))
    if not snapshot.get("session_open_at"):
        return events
    opened = parse_time(snapshot["session_open_at"])
    bars = _spy_bars(snapshot)
    # A missing minute ends the reproducible VWAP (nothing is invented after it) and is
    # recorded once; OR levels, session extremes and ATR moves keep using the real bars.
    gap_at = next((i for i, bar in enumerate(bars) if parse_time(bar["start"]) != opened + timedelta(minutes=i)), None)
    if gap_at is not None:
        expected = opened + timedelta(minutes=gap_at)
        events.append(_event(snapshot, "minute_gap", [_iso(expected)], _iso(expected + timedelta(minutes=1)), detected_at,
                             {"missing_from": _iso(expected), "next_bar_start": bars[gap_at]["start"],
                              "effect": "vwap_events_stop_for_the_session"}))
    or_high = or_low = None
    if all(parse_time(bar["start"]) == opened + timedelta(minutes=i) for i, bar in enumerate(bars[:15])) and len(bars) >= 15:
        or_high = max(bar["high"] for bar in bars[:15])
        or_low = min(bar["low"] for bar in bars[:15])
    extreme_after = _local_minutes(DETECTOR["session_extreme_after_local_time"])
    pv = volume = 0.0
    high = low = None
    side: dict[str, str] = {}
    last_fire: dict[str, datetime] = {}
    atr_fired: set[tuple] = set()
    band = DETECTOR["level_band_fraction"]

    def cooled(key, at, minutes):
        previous = last_fire.get(key)
        return previous is None or at - previous >= timedelta(minutes=minutes)

    for index, bar in enumerate(bars):
        end = parse_time(bar["end"])
        vwap = None
        if gap_at is None or index < gap_at:
            pv += ((bar["high"] + bar["low"] + bar["close"]) / 3) * bar["volume"]
            volume += bar["volume"]
            vwap = pv / volume if volume > 0 else None
        local = end.astimezone(ET)
        bar_brief = {k: bar[k] for k in ("start", "end", "open", "high", "low", "close")}
        if high is not None and local.hour * 60 + local.minute >= extreme_after:
            for name, broke, level in (("new_session_high", bar["high"] > high, high), ("new_session_low", bar["low"] < low, low)):
                if broke and cooled(name, end, DETECTOR["session_extreme_cooldown_minutes"]):
                    last_fire[name] = end
                    events.append(_event(snapshot, name, [bar["start"]], bar["end"], detected_at,
                                         {"prior_extreme": level, "bar": bar_brief}))
        high = bar["high"] if high is None else max(high, bar["high"])
        low = bar["low"] if low is None else min(low, bar["low"])
        if end - opened > timedelta(minutes=DETECTOR["levels_from_minutes_after_open"]):
            for name, value in (("vwap", vwap), ("or15_high", or_high), ("or15_low", or_low)):
                if value is None:
                    continue
                now_side = "above" if bar["close"] > value * (1 + band) else "below" if bar["close"] < value * (1 - band) else "at"
                if now_side == "at":
                    continue
                before = side.get(name)
                kind = direction = None
                if before is not None and before != now_side:
                    kind, direction = "level_cross", "up" if now_side == "above" else "down"
                elif before == now_side and ((now_side == "below" and bar["high"] >= value) or (now_side == "above" and bar["low"] <= value)):
                    kind, direction = "level_fail", "down" if now_side == "below" else "up"
                side[name] = now_side
                if kind and cooled(name, end, DETECTOR["level_cooldown_minutes"]):
                    last_fire[name] = end
                    events.append(_event(snapshot, kind, [name, direction, bar["start"]], bar["end"], detected_at,
                                         {"level": name, "direction": direction, "level_value": value, "bar": bar_brief}))
        if atr and last_read and atr.get("atr14") and last_read.get("price") and end > parse_time(last_read["received_at"]):
            step = DETECTOR["atr_move_multiple"] * atr["atr14"]
            move = bar["close"] - last_read["price"]
            multiple = int(abs(move) // step)
            direction = "up" if move > 0 else "down"
            if multiple >= 1 and (multiple, direction) not in atr_fired:
                atr_fired.update((k, direction) for k in range(1, multiple + 1))
                events.append(_event(snapshot, "atr_move_since_read", [last_read["read_id"], direction, multiple], bar["end"], detected_at,
                                     {"read_id": last_read["read_id"], "read_price": last_read["price"], "direction": direction,
                                      "multiple": multiple, "move": move, "atr14": atr["atr14"],
                                      "atr_bars_sha256": atr.get("bars_sha256"), "bar": bar_brief}))
    return events


def prior_atr14(daily_rows: list[dict], day: date) -> dict | None:
    """Mean true range over the 14 complete sessions before ``day`` (protocol session-label rule)."""
    rows = sorted((r for r in daily_rows if str(r.get("t", ""))[:10] < day.isoformat()), key=lambda r: str(r["t"]))
    rows = rows[-(DETECTOR["atr_period"] + 1):]
    if len(rows) < DETECTOR["atr_period"] + 1:
        return None
    try:
        ranges = [max(float(cur["h"]) - float(cur["l"]), abs(float(cur["h"]) - float(prev["c"])), abs(float(cur["l"]) - float(prev["c"])))
                  for prev, cur in zip(rows, rows[1:])]
    except (KeyError, TypeError, ValueError):
        return None
    value = sum(ranges) / len(ranges)
    if not math.isfinite(value) or value <= 0:
        return None
    return {"atr14": value, "bars_sha256": digest([{k: r.get(k) for k in ("t", "h", "l", "c")} for r in rows])}


# ----------------------------------------------------------- read notices

NOTICE_FIELDS = {"schema_version", "created_at", "content_sha256", "notice_version", "read_id", "actor", "received_at",
                 "session_date", "protocol_id", "snapshot_id", "snapshot_sha256", "read_sha256", "previous_read_id", "view",
                 "message_intent", "message_id", "is_correction", "corrects_message_id", "correction_of_read_id",
                 "main_text", "alternative_text", "invalidation_text", "change_summary", "forecasts", "quality_flags"}


def validate_notice(notice: dict, snapshots_dir: str | Path, now: datetime) -> dict:
    """Verify one outbox notice against its seal and the snapshot this app published."""
    verify(notice)
    version = notice.get("notice_version")
    fields = NOTICE_FIELDS | {"phone_summary"} if version == "mw-read-notice-v2" else NOTICE_FIELDS
    if (set(notice) != fields or version not in {"mw-read-notice-v1", "mw-read-notice-v2"}
            or notice["protocol_id"] not in {"mw-v1", "mw-tradier-v2"}):
        raise ValueError("read notice fields are invalid")
    if not re.fullmatch(r"mwr_[0-9a-f-]{36}", notice["read_id"]) or not re.fullmatch(r"check_[0-9a-f-]{36}", notice["actor"]):
        raise ValueError("read notice identity is invalid")
    if notice["view"] not in ("up", "down", "mixed", "no_view") or notice["message_intent"] not in ("none", "update", "correction"):
        raise ValueError("read notice view or intent is invalid")
    if (notice["message_intent"] == "none") != (notice["message_id"] is None):
        raise ValueError("read notice message link is invalid")
    if notice["message_id"] is not None and not re.fullmatch(r"mwm_[0-9a-f-]{36}", notice["message_id"]):
        raise ValueError("read notice message identity is invalid")
    if notice["is_correction"] != (notice["message_intent"] == "correction") or (notice["is_correction"] and not notice["corrects_message_id"]):
        raise ValueError("read notice correction link is invalid")
    for field in ("main_text", "alternative_text", "invalidation_text", "change_summary"):
        if not isinstance(notice[field], str) or not notice[field].strip() or len(notice[field]) > 2000:
            raise ValueError("read notice text is invalid")
    forecasts = notice["forecasts"]
    if (not isinstance(forecasts, list) or len(forecasts) != 3 or not all(isinstance(f, dict) and set(f) == {"horizon", "probability"} for f in forecasts)
            or {f["horizon"] for f in forecasts} != {"30m", "60m", "close"}
            or not all(f["probability"] is None or (type(f["probability"]) in (int, float) and 0 <= f["probability"] <= 1) for f in forecasts)):
        raise ValueError("read notice forecasts are invalid")
    received = parse_time(notice["received_at"])
    if received > now:
        raise ValueError("read notice is from the future")
    sha = notice["snapshot_sha256"]
    if not re.fullmatch(r"[0-9a-f]{64}", sha):
        raise ValueError("read notice snapshot hash is invalid")
    snapshot = load_snapshot(snapshots_dir, sha)
    if snapshot["snapshot_id"] != notice["snapshot_id"] or snapshot["session_date"] != notice["session_date"]:
        raise ValueError("read notice does not match a snapshot this app published")
    if received < parse_time(snapshot["collection_finished_at"]):
        raise ValueError("read notice precedes its snapshot")
    return snapshot


def load_snapshot(snapshots_dir: str | Path, sha: str) -> dict:
    from app.engine.market_watch_snapshot import _read_bounded
    if not re.fullmatch(r"[0-9a-f]{64}", sha):
        raise ValueError("snapshot hash is invalid")
    snapshot = json.loads(_read_bounded(Path(snapshots_dir) / f"{sha}.json", 2 * 1024 * 1024))
    validate_snapshot(snapshot)
    if snapshot["content_sha256"] != sha:
        raise ValueError("snapshot content does not match its address")
    return snapshot


def _data_limits(notice: dict, snapshot: dict | None) -> str:
    """Use source observations, not receipt time or freshness labels as quote times."""
    parts = []
    names = {"SPY": "SPY", "QQQ": "QQQ", "volatility": "VIX", "calendar": "Calendar", "headlines": "News"}
    for name, label in names.items():
        group = (snapshot["indices"][name] if name in ("SPY", "QQQ") else snapshot[name]) if snapshot else None
        if group is not None:
            status = group.get("status", "missing")
            stamp = group.get("retrieved_at") if name == "headlines" else group.get("observed_at")
            if status != "fresh":
                parts.append(f"{label} {status}")
            if stamp and name in ("SPY", "QQQ", "volatility"):
                parts.append(f"{label} observed {parse_time(stamp).astimezone(ET):%H:%M:%S %Z}")
    # Submission can be later than collection. Keep its stale/field-level
    # flags even when the snapshot's collection-time group status was fresh.
    for flag in notice["quality_flags"]:
        if flag == "independence-unverified":
            continue
        source, sep, status = flag.partition(":")
        label = names.get(source, source.replace(".", " "))
        disclosure = f"{label} {status}" if sep else {
            "snapshot-stale": "snapshot stale", "not-rth-eligible": "outside regular session"
        }.get(flag, flag)
        if disclosure not in parts:
            parts.append(disclosure)
    if snapshot is None:
        parts.append("source observation times unavailable")
    parts.append("analysis independence unverified")
    return "Data: " + "; ".join(parts) + "."


def message_text(notice: dict, snapshot: dict | None = None) -> tuple[str, str]:
    """Short phone summary; cosmetic failures fall back without changing send eligibility.

    Keep whole sections, never a cut-off condition. Extreme legacy fields may
    not fit in ntfy's text budget; disclose that omission rather than silently
    slicing a sentence. The complete sealed read and notice remain saved.
    """
    label = {"up": "UP", "down": "DOWN", "mixed": "MIXED", "no_view": "NO VIEW"}[notice["view"]]
    title = ("Jo correction: " if notice["is_correction"] else "Jo market read: ") + label
    title += f" · {parse_time(notice['received_at']).astimezone(ET):%H:%M %Z} saved"
    limits = _data_limits(notice, snapshot)
    summary = notice.get("phone_summary")
    usable = (isinstance(summary, str) and bool(summary.strip()) and len(summary) <= PHONE_SUMMARY_MAX_CHARS
              and not any(ord(c) < 32 and c not in "\n\t" for c in summary))
    forecasts = [f"{f['horizon']} {f['probability']:.0%}" for f in sorted(notice["forecasts"],
                 key=lambda f: ("30m", "60m", "close").index(f["horizon"])) if f["probability"] is not None]
    forecast = "Chance SPY return is negative (post-read anchor): " + " · ".join(forecasts) if forecasts else ""
    budget = MESSAGE_POLICY["max_bytes"]
    def size(lines):
        return len("\n\n".join(lines).encode("utf-8"))
    if usable and size([summary.strip(), limits]) <= budget:
        lines = [summary.strip()]
        if forecast and size([*lines, forecast, limits]) <= budget:
            lines.append(forecast)
        return title, "\n\n".join([*lines, limits])

    lines = ["Short summary unavailable; showing saved read."]
    # Reserve the complete invalidation before spending space on the main read.
    condition = "What changes this view: " + notice["invalidation_text"].strip()
    omitted = "Full alternative and detailed reasoning are saved."
    tail = [limits, omitted]
    if size([*lines, condition, *tail]) > budget:
        condition = "What changes this view: too long for this notification; see saved reasoning."
    main = notice["main_text"].strip()
    if size([*lines, main, condition, *tail]) <= budget:
        lines.append(main)
    else:
        lines.append("Main read too long for this notification; see saved reasoning.")
    lines.append(condition)
    changed = "Changed: " + notice["change_summary"].strip()
    for optional in (changed, forecast):
        if optional and size([*lines, optional, *tail]) <= budget:
            lines.append(optional)
    return title, "\n\n".join([*lines, *tail])


# ----------------------------------------------------------------- runner

def _classify(exc: BaseException) -> tuple[str, str]:
    """``failed`` when the request surely never reached the transport, else ``unknown`` (never resent)."""
    import httpx
    import smtplib
    if str(exc) in ("mail_not_configured", "ntfy_not_configured", "phone_not_configured"):
        return "failed", str(exc)
    chain, seen = [], exc
    while seen is not None and len(chain) < 5:
        chain.append(seen)
        seen = seen.__cause__ or seen.__context__
    if any(isinstance(e, (httpx.ConnectError, httpx.ConnectTimeout, smtplib.SMTPConnectError, smtplib.SMTPAuthenticationError,
                          smtplib.SMTPRecipientsRefused, smtplib.SMTPSenderRefused, ConnectionRefusedError)) for e in chain):
        return "failed", type(chain[-1]).__name__
    if any(isinstance(e, (TimeoutError, httpx.TimeoutException, httpx.ReadError, httpx.WriteError, httpx.RemoteProtocolError,
                          smtplib.SMTPServerDisconnected, ConnectionResetError)) for e in chain):
        return "unknown", type(chain[-1]).__name__
    return "failed", type(chain[-1]).__name__


def _default_mail(subject: str, body: str) -> str | None:
    from app.engine import scanner_mail
    if not scanner_mail.configured():
        raise RuntimeError("mail_not_configured")
    scanner_mail.send(subject, body)
    return None


def _default_push(title: str, body: str) -> str | None:
    from app.engine import phone
    if not phone.configured():
        raise RuntimeError("phone_not_configured")
    return phone.ntfy_style("market_watch")(title, body, priority=4, tags=("chart_with_downwards_trend",))


def _default_setup_window(now: datetime) -> bool:
    """Read-only: did S1 email a setup recently that has no shadow decision yet?

    A market-watch call inside that window would make the shadow commit
    ``clean_order=false``. Unknown state counts as busy, protecting S1.
    """
    try:
        from sqlmodel import Session, select
        from app.database import engine
        from app.models import ScannerEvent
        since = (now - timedelta(minutes=WAKE_POLICY["setup_guard_minutes"])).astimezone(UTC).replace(tzinfo=None)
        with Session(engine) as db:
            emailed = db.exec(select(ScannerEvent).where(ScannerEvent.event_type == "email")
                              .where(ScannerEvent.effective_at >= since)).all()
            pending = {e.candidate_id for e in emailed if json.loads(e.data_json).get("status") == "sent"}
            if not pending:
                return False
            decided = {e.candidate_id for e in db.exec(select(ScannerEvent).where(ScannerEvent.candidate_id.in_(pending))
                       .where(ScannerEvent.event_type.in_(("shadow_decision", "shadow_unresolved")))).all()}
        return bool(pending - decided)
    except Exception:
        log.warning("Market watch could not read S1 setup state; event wakes wait")
        return True


def _default_daily(day: date) -> list[dict]:
    from app.engine.market_watch_snapshot import tradier_source
    return tradier_source().fetch_daily_bars(["SPY"], day - timedelta(days=40), day).get("SPY", [])


class MarketWatchRunner:
    """One idempotent pass at a time; every decision is reconstructed from the store."""

    def __init__(self, store: MarketWatchWakeStore, snapshots_dir: str | Path, *, outbox_dir: str | Path | None = None,
                 clock=lambda: datetime.now(UTC), bounds=None, mail=_default_mail, push=_default_push,
                 daily=_default_daily, setup_window=_default_setup_window):
        self.store = store
        self.snapshots_dir = Path(snapshots_dir)
        self.outbox_dir = Path(outbox_dir) if outbox_dir else None
        self.clock = clock
        self.bounds = bounds
        self.mail, self.push, self.daily, self.setup_window = mail, push, daily, setup_window
        self._atr: dict[date, dict | None] = {}
        self.last_ingest: str | None = None  # last outbox pass that finished, for the owner screen and watchdog

    # The real exchange calendar is warmed once per pass; tests inject bounds.
    def _session(self, day: date):
        if self.bounds is not None:
            return self.bounds(day)
        from app.engine.chart_calendar import chart_calendar
        try:
            chart_calendar.hours(day)
        except Exception:
            pass
        return session_bounds(day)

    def run_once(self) -> None:
        day = self.clock().astimezone(ET).date()
        from app.engine.followups import FollowupRunner
        for step in (self.ingest_notices, lambda n: self.pass_session(n, day), self.deliver_messages, lambda n: FollowupRunner(self).run_once()):
            try:
                step(self.clock())  # freshness is judged when each step starts, not when the pass began
            except Exception:
                log.exception("Market watch pass step failed")

    def pass_session(self, now: datetime, day: date) -> None:
        bounds = self._session(day)
        if bounds is None:
            return
        opened, closed = bounds
        if not opened <= now <= closed + timedelta(minutes=1):
            return
        from app.engine.market_watch_snapshot import read_latest_snapshot
        snapshot = read_latest_snapshot(self.snapshots_dir, now)  # published by #315's timer, never here
        if snapshot is not None:
            self.record_events(snapshot, now, day)
        self.plan_wakes(now, day, closed, snapshot)
        self.send_wakes(self.clock(), day)  # the ATR read above may have taken a while

    def _last_read(self, day: date) -> dict | None:
        notices = sorted(self.store.records("read_notice", day.isoformat()), key=lambda n: n["received_at"])
        if not notices:
            return None
        latest = notices[-1]
        try:
            price = snapshot_price(load_snapshot(self.snapshots_dir, latest["snapshot_sha256"]))
        except (OSError, ValueError, json.JSONDecodeError):
            price = None
        return {"read_id": latest["read_id"], "received_at": latest["received_at"], "price": price} if price else None

    def record_events(self, snapshot: dict, now: datetime, day: date) -> None:
        if day not in self._atr:
            try:
                self._atr[day] = prior_atr14(self.daily(day), day)
            except Exception:
                log.warning("Market watch ATR unavailable for %s; retried next pass", day)
        for event in detect_events(snapshot, detected_at=now, atr=self._atr.get(day), last_read=self._last_read(day)):
            self.store.append("event", event, ident=event["event_id"], ref=event["kind"])

    def _wake(self, now, day, snapshot, trigger, ref, due_at, decision, reason=None, event_id=None):
        wake_id = "mwk_" + digest({"session_date": day.isoformat(), "trigger": trigger, "ref": ref})[:32]
        record = seal({"wake_id": wake_id, "session_date": day.isoformat(), "policy_sha256": POLICY_SHA256,
                       "wake_policy_version": WAKE_POLICY["wake_policy_version"], "trigger": trigger, "ref": ref,
                       "event_id": event_id, "due_at": _iso(due_at), "created_at": _iso(now), "decision": decision,
                       "reason": reason, "snapshot_id": snapshot["snapshot_id"] if snapshot else None,
                       "snapshot_sha256": snapshot["content_sha256"] if snapshot else None})
        self.store.append("wake", record, ident=wake_id, ref=trigger)

    def plan_wakes(self, now: datetime, day: date, closed: datetime, snapshot: dict | None) -> None:
        session = day.isoformat()
        planned = {w["ref"] for w in self.store.records("wake", session)}
        gap = timedelta(minutes=WAKE_POLICY["event_min_gap_minutes"])
        ahead = timedelta(minutes=WAKE_POLICY["coalesce_before_scheduled_minutes"])
        # Jo's own scheduled reads (#315) count as wakes: an event just after one, or just before one, adds nothing.
        scheduled = [slot for slot in WAKE_POLICY["jo_scheduled_local_times"]
                     if _at_local(day, slot) < closed and now - gap < _at_local(day, slot) <= now + ahead]
        events = [e for e in self.store.records("event", session) if e["event_id"] not in planned and e["kind"] not in NO_WAKE_EVENTS]
        busy = self.setup_window(now) if events else False
        for event in events:
            wakes = self.store.records("wake", session)
            sent = [w for w in wakes if w["decision"] == "send"]
            recent = [w for w in sent if now - parse_time(w["created_at"]) < gap]
            if event["late"]:
                decision, reason = "event_late", "detected after the lag limit"
            elif sum(w["trigger"] == "event" for w in sent) >= WAKE_POLICY["event_wakes_per_session"]:
                decision, reason = "rate_limited", "daily event-wake cap reached"
            elif recent:
                decision, reason = "coalesced", f"within {WAKE_POLICY['event_min_gap_minutes']} minutes of {recent[-1]['wake_id']}"
            elif scheduled:
                decision, reason = "coalesced", f"next to Jo's scheduled {scheduled[0]} read"
            elif busy:
                decision, reason = "setup_guard", "an emailed S1 setup still awaits Jo's shadow commit"
            else:
                decision, reason = "send", None
            self._wake(now, day, snapshot, "event", event["event_id"], parse_time(event["detected_at"]), decision, reason,
                       event_id=event["event_id"])

    def _attempt(self, kind, now, session, parent_field, parent_id, attempt, result, channel, receipt=None, error=None, extra=None):
        record = seal({"attempt_id": _new_id("mwa"), "session_date": session, parent_field: parent_id, "attempt": attempt,
                       "result": result, "channel": channel, "transport_receipt_id": receipt, "error_code": error,
                       "occurred_at": _iso(now), "created_at": _iso(now), **(extra or {})})
        self.store.append(kind, record, ident=record["attempt_id"], ref=parent_id)

    def _deliver(self, kind, now, session, parent_field, parent_id, created, freshness, policy, channel, send, extra=None):
        attempts = [a for a in self.store.records(kind, session) if a.get(parent_field) == parent_id]
        if any(a["result"] in TERMINAL for a in attempts):
            return
        started = [a for a in attempts if a["result"] == "sending"]
        settled = {a["attempt"] for a in attempts if a["result"] == "failed"}
        orphan = next((a for a in started if a["attempt"] not in settled), None)
        if orphan is not None:
            # The process stopped between starting a send and recording its result: it may have gone out.
            self._attempt(kind, now, session, parent_field, parent_id, orphan["attempt"], "unknown", channel,
                          error="result_not_recorded", extra=extra)
            return
        tries = [a for a in attempts if a["result"] == "failed"]
        stale = now - created > timedelta(minutes=freshness)
        if stale or len(tries) >= policy["max_attempts"]:
            self._attempt(kind, now, session, parent_field, parent_id, len(tries), "expired", channel,
                          error="past_freshness" if stale else "attempts_exhausted", extra=extra)
            return
        if tries and now - parse_time(tries[-1]["occurred_at"]) < timedelta(seconds=policy["retry_seconds"]):
            return
        number = len(tries) + 1
        self._attempt(kind, self.clock(), session, parent_field, parent_id, number, "sending", channel, extra=extra)
        try:
            receipt = send()
        except Exception as exc:
            result, code = _classify(exc)
            self._attempt(kind, self.clock(), session, parent_field, parent_id, number, result, channel, error=code, extra=extra)
            log.warning("Market watch %s %s attempt %s: %s", channel, parent_id, result, code)
            return
        self._attempt(kind, self.clock(), session, parent_field, parent_id, number, "accepted", channel, receipt=receipt, extra=extra)

    def send_wakes(self, now: datetime, day: date) -> None:
        session = day.isoformat()
        for wake in self.store.records("wake", session):
            if wake["decision"] != "send":
                continue
            subject = f"{WAKE_POLICY['email_subject_prefix']} {wake['wake_id']}"
            self._deliver("wake_attempt", now, session, "wake_id", wake["wake_id"], parse_time(wake["created_at"]),
                          WAKE_POLICY["send_freshness_minutes"], WAKE_POLICY, "email",
                          lambda: self.mail(subject, f"Wake ID: {wake['wake_id']}\n"))

    def ingest_notices(self, now: datetime) -> None:
        if self.outbox_dir is None:
            return
        from app.engine.market_watch_snapshot import _read_bounded
        known = {n["read_id"] for n in self.store.records("read_notice")}
        refused = {r["refusal_id"] for r in self.store.records("notice_refusal")}
        found = []
        for path in self.outbox_dir.glob("read-mwr_*.json"):
            read_id = path.name[len("read-"):-len(".json")]
            if read_id in known:
                continue
            raw = None
            try:
                raw = _read_bounded(path.absolute(), NOTICE_LIMIT)
                notice = json.loads(raw)
                validate_notice(notice, self.snapshots_dir, now)
                if notice["read_id"] != read_id:
                    raise ValueError("read notice file name does not match its read")
            except Exception as exc:  # one bad file never stalls the others
                refusal_id = "mwn_" + digest({"file": path.name, "content": digest(raw) if raw is not None else None,
                                               "reason": type(exc).__name__})[:32]
                if refusal_id not in refused:
                    log.warning("Market watch read notice %s refused: %s", path.name, exc)
                    record = seal({"refusal_id": refusal_id, "session_date": now.astimezone(ET).date().isoformat(),
                                   "file": path.name, "read_id": read_id, "content_sha256": digest(raw) if raw is not None else None,
                                   "reason": f"{type(exc).__name__}: {str(exc)[:200]}", "created_at": _iso(now)})
                    self.store.append("notice_refusal", record, ident=refusal_id, ref=read_id)
                    refused.add(refusal_id)
                continue
            found.append(notice)
        # Receipt order decides the message budget, so store notices in the order Jo submitted them.
        for notice in sorted(found, key=lambda n: (parse_time(n["received_at"]), n["read_id"])):
            self.store.append("read_notice", notice, ident=notice["read_id"], ref=notice["message_id"])
        self.last_ingest = _iso(now)

    def deliver_messages(self, now: datetime) -> None:
        decided = {d["message_id"]: d for d in self.store.records("message_decision")}
        for notice in self.store.records("read_notice"):
            if notice["message_id"] is None or notice["message_id"] in decided:
                continue
            session = notice["session_date"]
            received = parse_time(notice["received_at"])
            decisions = self.store.records("message_decision", session)
            attempts = self.store.records("message_attempt", session)
            def reached(message_id):
                results = {a["result"] for a in attempts if a["message_id"] == message_id}
                return "accepted" in results or "unknown" in results

            spent = free = 0
            for d in decisions:
                if d["decision"] != "send":
                    continue
                if d.get("budget_free"):
                    free += 1
                    continue
                results = {a["result"] for a in attempts if a["message_id"] == d["message_id"]}
                if "expired" not in results or "accepted" in results or "unknown" in results:
                    spent += 1  # reached Isaac, may have, or still in flight; a send that expired undelivered is refunded
            # A correction skips the budget only when it corrects a message that reached (or may have
            # reached) Isaac, once per corrected message, and at most a few times a session.
            budget_free = (notice["is_correction"] and reached(notice["corrects_message_id"])
                           and not any(d.get("budget_free") and d["corrects_message_id"] == notice["corrects_message_id"] for d in decisions)
                           and free < MESSAGE_POLICY["budget_free_corrections_per_session"])
            if now - received > timedelta(minutes=MESSAGE_POLICY["freshness_minutes"]):
                decision, reason = "expired_before_send", "notice arrived after the freshness limit"
            elif not budget_free and spent >= MESSAGE_POLICY["discretionary_per_session"]:
                decision, reason = "suppressed_budget", f"{spent} discretionary messages already used" + (
                    "; this correction's original never reached Isaac or its budget-free correction was used" if notice["is_correction"] else "")
            else:
                decision, reason = "send", None
            record = seal({"message_id": notice["message_id"], "read_id": notice["read_id"], "session_date": session,
                           "policy_sha256": POLICY_SHA256, "message_policy_version": MESSAGE_POLICY["message_policy_version"],
                           "is_correction": notice["is_correction"], "corrects_message_id": notice["corrects_message_id"],
                           "decision": decision, "reason": reason, "budget_used_before": spent,
                           "budget_free": bool(budget_free and decision == "send"),
                           "channel": MESSAGE_POLICY["channel"], "created_at": _iso(now)})
            self.store.append("message_decision", record, ident="decision:" + notice["message_id"], ref=notice["read_id"])
            decided[notice["message_id"]] = record
        notices = {n["message_id"]: n for n in self.store.records("read_notice") if n["message_id"]}
        for message_id, d in decided.items():
            if d["decision"] != "send" or message_id not in notices:
                continue
            notice = notices[message_id]
            try:
                snapshot = load_snapshot(self.snapshots_dir, notice["snapshot_sha256"])
            except (ValueError, OSError):
                # A missing archived snapshot must not lose an imported correction.
                snapshot = None
            title, body = message_text(notice, snapshot)
            self._deliver("message_attempt", now, d["session_date"], "message_id", message_id, parse_time(notice["received_at"]),
                          MESSAGE_POLICY["freshness_minutes"], MESSAGE_POLICY, MESSAGE_POLICY["channel"],
                          lambda: self.push(title, body),
                          extra={"read_id": notice["read_id"], "text_sha256": digest(notice["main_text"]),
                                 "body_sha256": digest(body)})


def runner_from_env() -> MarketWatchRunner | None:
    if not enabled():
        return None
    snapshots, store, outbox = (os.environ.get(k, "").strip() for k in
                                ("MARKET_WATCH_SNAPSHOTS_DIR", "MARKET_WATCH_STORE", "MARKET_WATCH_OUTBOX_DIR"))
    paths = [Path(p) for p in (snapshots, store, outbox) if p]
    if not snapshots or not store or any(not p.is_absolute() for p in paths):
        log.error("MARKET_WATCH_ENABLED needs absolute MARKET_WATCH_SNAPSHOTS_DIR and MARKET_WATCH_STORE; market watch stays off")
        return None
    return MarketWatchRunner(MarketWatchWakeStore(store), snapshots, outbox_dir=outbox or None)


# ----------------------------------------------------------------- report

def session_report(store: MarketWatchWakeStore, outcome_store=None) -> dict:
    """Wakes → reads → messages → outcomes per session, plus the MW-1 evaluator's score groups.

    Triggers are MW-2 event wakes that went out plus Jo's scheduled reads (#315).
    A read whose exported ``operation_id`` names its trigger
    (``mw-event-v1:<wake ID>``, ``mw-scheduled-v1:<date>:<HH:MM>``) is linked
    exactly; otherwise the first unclaimed read within the attribution window
    (and before the next trigger) is linked by time and labelled so.
    """
    exported_reads, outcomes, session_outcomes = [], [], []
    if outcome_store is not None:
        for export in outcome_store.imported_exports():
            exported_reads.extend(export["reads"])
        outcomes = outcome_store.outcomes()
        session_outcomes = outcome_store.session_outcomes()
    exported = {r["read_id"]: r for r in exported_reads}
    by_session: dict[str, dict] = {}
    sessions = sorted(store.session_dates() | {r["session_date"] for r in exported_reads})
    window = timedelta(minutes=WAKE_POLICY["read_attribution_minutes"])
    for session in sessions:
        wakes = store.records("wake", session)
        wake_attempts = store.records("wake_attempt", session)
        notices = sorted(store.records("read_notice", session), key=lambda n: n["received_at"])
        decisions = store.records("message_decision", session)
        message_attempts = store.records("message_attempt", session)
        events = store.records("event", session)
        refusals = store.records("notice_refusal", session)
        read_times = {n["read_id"]: parse_time(n["received_at"]) for n in notices}
        operations = {}
        close_at = None
        for read in exported_reads:
            if read["session_date"] == session:
                read_times.setdefault(read["read_id"], parse_time(read["received_at"]))
                operations[read.get("operation_id")] = read["read_id"]
        for export in (outcome_store.imported_exports() if outcome_store is not None else []):
            for inp in export["inputs"]:
                if inp["snapshot_json"]["session_date"] == session and inp["snapshot_json"]["session_close_at"]:
                    close_at = parse_time(inp["snapshot_json"]["session_close_at"])
        day = date.fromisoformat(session)
        # Event wakes that went out, or may have (``unknown``), and Jo's scheduled reads can be answered by a read.
        triggers = sorted([(parse_time(a["occurred_at"]), a["wake_id"], f"{WAKE_POLICY['event_operation_prefix']}:{a['wake_id']}")
                           for a in wake_attempts if a["result"] in ("accepted", "unknown")] +
                          [(_at_local(day, slot), "scheduled:" + slot, f"{WAKE_POLICY['jo_scheduled_operation_prefix']}:{session}:{slot}")
                           for slot in WAKE_POLICY["jo_scheduled_local_times"] if close_at is None or _at_local(day, slot) < close_at])
        attributed: dict[str, tuple[str, str] | None] = {}
        claimed = set()
        for _, key, operation in triggers:
            if operations.get(operation):
                attributed[key] = (operations[operation], "operation_id")
                claimed.add(operations[operation])
        # Exported reads carry their operation ID, so one that matched no trigger above (setup-context,
        # manual, an expired wake) is never credited to a trigger by time: that would hide a missed read.
        by_time = sorted(((rid, t) for rid, t in read_times.items() if rid not in exported), key=lambda kv: kv[1])
        for index, (at, key, _) in enumerate(triggers):
            if key in attributed:
                continue
            until = min(at + window, triggers[index + 1][0] if index + 1 < len(triggers) else at + window)
            first = next((rid for rid, t in by_time if at <= t < until and rid not in claimed), None)
            attributed[key] = (first, "time_window") if first else None
            if first:
                claimed.add(first)
        wake_rows = []
        for wake in wakes:
            results = [a["result"] for a in wake_attempts if a["wake_id"] == wake["wake_id"]]
            delivery = next((r for r in TERMINAL if r in results), None) or ("failed_pending" if results else
                "pending" if wake["decision"] == "send" else "not_sent")
            read_id, link = attributed.get(wake["wake_id"]) or (None, None)
            outcome = "read" if read_id else "no_read" if delivery in ("accepted", "unknown") else (
                "recorded_failure" if delivery in ("expired", "failed_pending") else wake["decision"])
            wake_rows.append({"wake_id": wake["wake_id"], "trigger": wake["trigger"], "ref": wake["ref"], "due_at": wake["due_at"],
                              "decision": wake["decision"], "reason": wake["reason"], "delivery": delivery,
                              "attempts": results.count("sending"), "read_id": read_id, "attribution": link,
                              "outcome": outcome})
        scheduled_rows = []
        for _, key, _ in triggers:
            if key.startswith("scheduled:"):
                read_id, link = attributed.get(key) or (None, None)
                scheduled_rows.append({"slot": key.removeprefix("scheduled:"), "sent_by": "jo_scheduled_task (#315)",
                                       "read_id": read_id, "attribution": link, "outcome": "read" if read_id else "no_read_seen"})
        message_rows = []
        for d in decisions:
            results = [a for a in message_attempts if a["message_id"] == d["message_id"]]
            final = next((a for a in results if a["result"] in TERMINAL), None)
            message_rows.append({"message_id": d["message_id"], "read_id": d["read_id"], "is_correction": d["is_correction"],
                                 "decision": d["decision"], "reason": d["reason"], "budget_free": d.get("budget_free", False),
                                 "attempts": sum(a["result"] == "sending" for a in results),
                                 "delivery": final["result"] if final else ("failed_pending" if results else "pending" if d["decision"] == "send" else "not_sent"),
                                 "transport_receipt_id": final.get("transport_receipt_id") if final else None,
                                 "error_code": final.get("error_code") if final else None,
                                 "decided_at": d["created_at"], "settled_at": final["occurred_at"] if final else None})
        session_reads = [rid for rid, _ in sorted(read_times.items(), key=lambda kv: kv[1])]
        read_outcomes = [o for o in outcomes if o["read_id"] in read_times]
        status_counts: dict[str, int] = {}
        for o in read_outcomes:
            status_counts[o["status"]] = status_counts.get(o["status"], 0) + 1
        notice_ids = {n["read_id"] for n in notices}
        mismatched = [n["read_id"] for n in notices if n["read_id"] in exported and exported[n["read_id"]]["content_sha256"] != n["read_sha256"]]
        triggered = wake_rows
        by_session[session] = {
            "events": {"total": len(events), "late": sum(e["late"] for e in events),
                       "by_kind": {k: sum(e["kind"] == k for e in events) for k in sorted({e["kind"] for e in events})}},
            "wakes": wake_rows,
            "scheduled_reads": scheduled_rows,
            "wake_summary": {"jo_scheduled_slots": len(scheduled_rows),
                             "jo_scheduled_with_read": sum(r["outcome"] == "read" for r in scheduled_rows),
                             "event_wakes_sent": sum(w["delivery"] == "accepted" for w in triggered),
                             "event_wakes_withheld": sum(w["decision"] != "send" for w in triggered),
                             "with_read": sum(w["outcome"] == "read" for w in wake_rows),
                             "without_read_or_failure": sum(w["outcome"] == "no_read" for w in wake_rows),
                             "recorded_failures": sum(w["outcome"] == "recorded_failure" for w in wake_rows)},
            "reads": {"total": len(session_reads), "attributed_to_wake": len(claimed),
                      "unprompted": len(session_reads) - len(claimed), "read_ids": session_reads,
                      "notices_missing_from_export": sorted(notice_ids - set(exported)) if outcome_store is not None else None,
                      "exported_without_notice": sorted(r for r in read_times if r in exported and r not in notice_ids),
                      "notice_hash_mismatches": mismatched,
                      "refused_notices": [{"file": r["file"], "reason": r["reason"]} for r in refusals]},
            "messages": message_rows,
            "message_summary": {"intents": len(message_rows),
                                "discretionary_accepted": sum(m["delivery"] == "accepted" and not m["is_correction"] for m in message_rows),
                                "corrections": sum(m["is_correction"] for m in message_rows),
                                "corrections_accepted": sum(m["delivery"] == "accepted" and m["is_correction"] for m in message_rows),
                                "suppressed_budget": sum(m["decision"] == "suppressed_budget" for m in message_rows),
                                "failed_or_expired": sum(m["delivery"] in ("expired", "failed_pending") or m["decision"] == "expired_before_send"
                                                         for m in message_rows),
                                "uncertain": sum(m["delivery"] == "unknown" for m in message_rows),
                                "budget": MESSAGE_POLICY["discretionary_per_session"],
                                "delivery_evidence": "ntfy accepted the push; phone display is not observed"},
            "outcomes": {"forecast_status_counts": status_counts,
                         "session_labels": [{"day_label": s["day_label"], "evaluation_revision": s["evaluation_revision"],
                                             "false_alarm": s["false_alarm"], "missed_before_noon": s["missed_before_noon"],
                                             "late_only": s["late_only"], "coverage_status": s["coverage_status"]}
                                            for s in session_outcomes if s["session_date"] == session]},
        }
    return {"policy_sha256": POLICY_SHA256, "detector_version": DETECTOR["detector_version"],
            "wake_policy_version": WAKE_POLICY["wake_policy_version"],
            "message_policy_version": MESSAGE_POLICY["message_policy_version"], "sessions": by_session,
            "scores": outcome_store.report(exported_reads) if outcome_store is not None else None,
            "limits": ["reads link to a trigger by operation_id when exported, else by time window; wakes with an unknown send count as sent",
                  "scheduled reads are #315's Jo task; MW-2 did not send them and cannot see a scheduled run that saved nothing",
                  "without an imported export the session close is unknown, so slots after an early close show no_read_seen",
                       "independence-unverified: reads are advice to Isaac and never feed Shadow Isaac or S1",
                       "message delivery is ntfy acceptance, not proof Isaac saw it; ratings are owner-reported"]}


def _read_text(read: dict | None) -> dict | None:
    """Jo's own words for a read as Check saved them; None when only an export without the text is known."""
    if not read or not isinstance(read.get("main_text"), str):
        return None
    return {k: read.get(k) for k in ("view", "main_text", "alternative_text", "invalidation_text", "change_summary", "is_correction")}


def reliability_report(store: MarketWatchWakeStore | None, receipt_directory: str | Path | None, days: list[date], *,
                       hours, now: datetime, outcome_store=None, reads_through: datetime | None = None) -> dict:
    """Jo's expected scheduled reads per session: publisher packet, read seen, receipt delay and delivery.

    Built only from existing records: #315's publisher receipts, the read links of
    ``session_report`` and the exchange calendar (``hours(day)`` → the
    calendar row or None). ``delivery`` judges the Check receipt time against
    the slot plus ``SCHEDULED_READ_DEADLINE_MINUTES``: on_time, late, missing,
    pending, not_expected or unknown. ``reads_through`` is when read notices were
    last imported (default ``now``); a slot is missing only once an import that
    started a minute after its deadline found no read, else unknown. ``store=None``
    or a missing receipt directory means that evidence is unknown, never that
    nothing happened.
    """
    import market_watch_schedule as schedule

    receipts = Path(receipt_directory) if receipt_directory else None
    reads_through = now if reads_through is None else reads_through
    receipts_available = bool(receipts and receipts.is_dir())
    linked = session_report(store, outcome_store)["sessions"] if store is not None else {}
    exported = [r for e in (outcome_store.imported_exports() if outcome_store is not None else []) for r in e["reads"]]
    sessions = []
    for day in days:
        session = day.isoformat()
        try:
            row = hours(day)
        except Exception:
            log.exception("Exchange calendar unavailable for %s", session)
            row = None
        known = isinstance(row, dict) and row.get("status") in ("open", "closed")
        report = linked.get(session, {})
        reads = {r["read_id"]: r for r in exported if r["session_date"] == session}
        reads.update({n["read_id"]: n for n in (store.records("read_notice", session) if store is not None else [])})
        by_slot = {r["slot"]: r for r in report.get("scheduled_reads", [])}
        slot_rows = []
        for slot in WAKE_POLICY["jo_scheduled_local_times"]:
            at = _at_local(day, slot)
            if not known:
                expected, reason = None, "exchange_calendar_unavailable"
            elif row["status"] == "closed":
                expected, reason = False, "exchange_closed"
            elif _local_minutes(slot) >= row["close"]:
                expected, reason = False, "after_close"
            else:
                expected, reason = True, None
            prep = f"{(_local_minutes(slot) - schedule.READ_MINUTES) // 60:02d}-{(_local_minutes(slot) - schedule.READ_MINUTES) % 60:02d}"
            packet = {"slot": prep, "status": "unknown" if not receipts_available else "no_receipt", "attempts": 0,
                      "recorded_at": None, "snapshot_id": None, "error_code": None, "quality_flags": []}
            if receipts_available:
                try:
                    history = schedule._attempt_records(receipts / session / prep)
                except (OSError, ValueError):
                    log.exception("Publisher receipts unreadable for %s %s", session, prep)
                    history, packet["status"] = [], "unreadable"
                if history:
                    latest = history[-1]
                    packet.update({"status": latest.get("status"), "attempts": max(r.get("attempt", 0) for r in history),
                                   "recorded_at": latest.get("recorded_at"), "snapshot_id": latest.get("snapshot_id"),
                                   "error_code": latest.get("error_code"), "quality_flags": latest.get("quality_flags", [])})
            read_id, link = (by_slot.get(slot) or {}).get("read_id"), (by_slot.get(slot) or {}).get("attribution")
            read = reads.get(read_id) if read_id else None
            received = read["received_at"] if read else None
            # A read near a slot that was not expected stays visible but never makes the slot "read".
            status = ("not_expected" if expected is False else "unknown" if store is None else "read_seen" if read_id
                      else "upcoming" if at > now else "unknown" if expected is None else "no_read_seen")
            deadline = at + timedelta(minutes=SCHEDULED_READ_DEADLINE_MINUTES)
            if expected is False:
                delivery = "not_expected"
            elif received:
                delivery = "on_time" if parse_time(received) <= deadline else "late"
            elif expected is None or store is None or read_id:
                delivery = "unknown"
            elif now < deadline:
                delivery = "pending"
            else:
                # A read Check saved just before the deadline may not be imported yet.
                delivery = "missing" if reads_through >= deadline + timedelta(minutes=1) else "unknown"
            if packet["status"] == "no_receipt" and at - timedelta(minutes=schedule.READ_MINUTES) > now:
                packet["status"] = "not_due"
            slot_rows.append({"slot": slot, "scheduled_at": _iso(at), "expected": expected, "not_expected_reason": reason,
                              "operation_id": f"{WAKE_POLICY['jo_scheduled_operation_prefix']}:{session}:{slot}",
                              "packet": packet, "status": status, "read_id": read_id, "attribution": link,
                              "received_at": received, "read": _read_text(read),
                              "receipt_delay_seconds": round((parse_time(received) - at).total_seconds()) if received else None,
                              "deadline": _iso(deadline) if expected is not False else None, "delivery": delivery,
                              "late_by_seconds": max(0, round((parse_time(received) - deadline).total_seconds())) if delivery == "late" else None,
                              "read_used_slot_packet": (read.get("snapshot_id") == packet["snapshot_id"]
                                                        if read and packet["snapshot_id"] else None)})
        credited = {r["read_id"] for r in slot_rows if r["read_id"]}
        wake_reads = {w["read_id"]: w["wake_id"] for w in report.get("wakes", []) if w["read_id"]}
        others = sorted(({"read_id": rid, "received_at": r["received_at"], "event_wake_id": wake_reads.get(rid), "read": _read_text(r)}
                         for rid, r in reads.items() if rid not in credited), key=lambda r: r["received_at"])
        sessions.append({"session_date": session,
                         "hours": ({"status": row["status"], "open": row.get("open"), "close": row.get("close")} if known else None),
                         "slots": slot_rows, "reads_not_credited_to_a_slot": others,
                         # Jo's notify reads pushed to the phone; "accepted" is ntfy taking it, not the phone showing it.
                         "messages": report.get("messages", []),
                         "summary": {k: sum(r["status"] == k for r in slot_rows)
                                     for k in ("read_seen", "no_read_seen", "upcoming", "not_expected", "unknown")},
                         "delivery_summary": {k: sum(r["delivery"] == k for r in slot_rows)
                                              for k in ("on_time", "late", "missing", "pending", "not_expected", "unknown")}})
    return {"checked_at": _iso(now), "reads_available": store is not None, "receipts_available": receipts_available,
            "reads_through": _iso(reads_through), "attribution_window_minutes": WAKE_POLICY["read_attribution_minutes"],
            "deadline_minutes": SCHEDULED_READ_DEADLINE_MINUTES, "sessions": sessions,
            "limits": ["received_at is when the Check service committed the read, not when Jo started; the delay is measured from the slot time",
                       f"on time means received within {SCHEDULED_READ_DEADLINE_MINUTES} minutes of the slot, a proposed tolerance the owner has not confirmed",
                       "a read later than the attribution window is not credited, so its slot stays missing",
                       f"without an exported operation ID a read is linked by time: the first unclaimed read within {WAKE_POLICY['read_attribution_minutes']} minutes "
                       "of the slot and before the next wake; a later read is listed as not credited and the slot shows no read seen",
                       "without an export, any read in the window is linked by time, so a manual or setup-context read there can stand in for a missed scheduled read",
                       "a slot with no read seen has no visible cause: Jo's hosted run history is outside the app",
                       "a publisher receipt proves the packet attempt, not that Jo was woken"]}
