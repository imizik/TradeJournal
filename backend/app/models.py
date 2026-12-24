import uuid
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Optional

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Index,
    JSON,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    text,
)
from sqlalchemy.orm import defer
from sqlalchemy.types import TypeDecorator
from sqlmodel import Field, Relationship, SQLModel

DECIMAL_18_6 = Numeric(18, 6)
DECIMAL_18_4 = Numeric(18, 4)


class ExactDecimal(TypeDecorator):
    """Store exact Decimals without SQLite's float-backed NUMERIC rounding."""

    impl = Numeric
    cache_ok = True

    def __init__(self, precision: int, scale: int) -> None:
        self.precision = precision
        self.scale = scale
        super().__init__()

    def load_dialect_impl(self, dialect):
        if dialect.name == "sqlite":
            # Includes sign, decimal point, and headroom for future bounds.
            return dialect.type_descriptor(String(48))
        return dialect.type_descriptor(Numeric(self.precision, self.scale))

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        decimal_value = value if isinstance(value, Decimal) else Decimal(str(value))
        if dialect.name == "sqlite":
            return format(decimal_value, "f")
        return decimal_value

    def process_result_value(self, value, _dialect):
        if value is None or isinstance(value, Decimal):
            return value
        return Decimal(str(value))


TRADINGVIEW_PRICE = ExactDecimal(28, 12)


def utc_now_naive() -> datetime:
    """Current UTC in the repository's existing naive-datetime convention."""

    return datetime.now(timezone.utc).replace(tzinfo=None)


class Account(SQLModel, table=True):
    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    name: str
    type: str   # "roth_ira"
    last4: str = Field(index=True, unique=True)  # "8267"

    # Broker linkage (additive; nullable). Populated for non-Robinhood ingest
    # paths such as Webull where account identity is an opaque broker id, not
    # a 4-digit suffix. Robinhood fills leave these NULL.
    broker: Optional[str] = Field(default=None, index=True)              # "robinhood" | "webull" | ...
    broker_account_id: Optional[str] = Field(default=None, index=True)   # raw broker account id

    fills: list["Fill"] = Relationship(back_populates="account")
    trades: list["Trade"] = Relationship(back_populates="account")


class OptionRollOrder(SQLModel, table=True):
    """A two-leg order's email: quantity and net price only. ``option_rolls`` derives its two fills."""
    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    raw_email_id: str = Field(index=True, unique=True)
    ticker: str
    contracts: float = Field(sa_column=Column(DECIMAL_18_6, nullable=False))
    net_per_contract: float = Field(sa_column=Column(DECIMAL_18_6, nullable=False))  # dollars, premium x 100
    credit_mentioned: bool = False  # never seen yet; such an order stays unresolved rather than be read as a debit
    executed_at: datetime  # naive America/New_York wall clock


class Fill(SQLModel, table=True):
    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    account_id: uuid.UUID = Field(foreign_key="account.id", index=True)
    ticker: str                  # underlying only - "NVDA" not "NVDA250328C00900000"
    instrument_type: str         # "option" | "stock"
    side: str                    # "buy_to_open" | "sell_to_close" | "buy_to_close" | "sell_to_open" | "buy" | "sell"
    contracts: float = Field(sa_column=Column(DECIMAL_18_6, nullable=False))
    price: float = Field(sa_column=Column(DECIMAL_18_6, nullable=False))
    executed_at: datetime = Field(index=True)  # naive America/New_York wall clock
    raw_email_id: str = Field(index=True, unique=True)  # Gmail message ID for traceability
    # options only
    option_type: Optional[str] = None   # "call" | "put"
    strike: Optional[float] = Field(default=None, sa_column=Column(DECIMAL_18_6, nullable=True))
    expiration: Optional[date] = None

    # Source email (populated on Gmail import, NULL for manual fills)
    email_subject: Optional[str] = None
    email_body_text: Optional[str] = None

    # Enriched after parse - all nullable, never block a fill save
    iv_at_fill: Optional[float] = Field(default=None, sa_column=Column(DECIMAL_18_6, nullable=True))
    delta_at_fill: Optional[float] = Field(default=None, sa_column=Column(DECIMAL_18_6, nullable=True))
    iv_rank_at_fill: Optional[float] = Field(default=None, sa_column=Column(DECIMAL_18_6, nullable=True))
    underlying_price_at_fill: Optional[float] = Field(default=None, sa_column=Column(DECIMAL_18_6, nullable=True))
    gamma_at_fill: Optional[float] = Field(default=None, sa_column=Column(DECIMAL_18_6, nullable=True))
    theta_at_fill: Optional[float] = Field(default=None, sa_column=Column(DECIMAL_18_6, nullable=True))
    vega_at_fill: Optional[float] = Field(default=None, sa_column=Column(DECIMAL_18_6, nullable=True))
    sma_20_at_fill: Optional[float] = Field(default=None, sa_column=Column(DECIMAL_18_6, nullable=True))
    ema_20_at_fill: Optional[float] = Field(default=None, sa_column=Column(DECIMAL_18_6, nullable=True))
    rsi_14_at_fill: Optional[float] = Field(default=None, sa_column=Column(DECIMAL_18_6, nullable=True))
    macd_at_fill: Optional[float] = Field(default=None, sa_column=Column(DECIMAL_18_6, nullable=True))
    macd_signal_at_fill: Optional[float] = Field(default=None, sa_column=Column(DECIMAL_18_6, nullable=True))
    vwap_at_fill: Optional[float] = Field(default=None, sa_column=Column(DECIMAL_18_6, nullable=True))
    ema_9_at_fill: Optional[float] = Field(default=None, sa_column=Column(DECIMAL_18_6, nullable=True))
    sma_50_at_fill: Optional[float] = Field(default=None, sa_column=Column(DECIMAL_18_6, nullable=True))
    ema_9h_at_fill: Optional[float] = Field(default=None, sa_column=Column(DECIMAL_18_6, nullable=True))

    account: Optional[Account] = Relationship(back_populates="fills")
    trade_fills: list["TradeFill"] = Relationship(back_populates="fill")


class FillOut(SQLModel):
    """API shape for a fill without the raw-email payload columns.

    Endpoints return this instead of ``Fill`` so response serialization never
    touches the deferred ``email_subject``/``email_body_text`` attributes —
    each access would lazy-load a full email body per row.
    """

    model_config = {"from_attributes": True}

    id: uuid.UUID
    account_id: uuid.UUID
    ticker: str
    instrument_type: str
    side: str
    contracts: float
    price: float
    executed_at: datetime
    raw_email_id: str
    option_type: Optional[str] = None
    strike: Optional[float] = None
    expiration: Optional[date] = None
    iv_at_fill: Optional[float] = None
    delta_at_fill: Optional[float] = None
    iv_rank_at_fill: Optional[float] = None
    underlying_price_at_fill: Optional[float] = None
    gamma_at_fill: Optional[float] = None
    theta_at_fill: Optional[float] = None
    vega_at_fill: Optional[float] = None
    sma_20_at_fill: Optional[float] = None
    ema_20_at_fill: Optional[float] = None
    rsi_14_at_fill: Optional[float] = None
    macd_at_fill: Optional[float] = None
    macd_signal_at_fill: Optional[float] = None
    vwap_at_fill: Optional[float] = None
    ema_9_at_fill: Optional[float] = None
    sma_50_at_fill: Optional[float] = None
    ema_9h_at_fill: Optional[float] = None


class Trade(SQLModel, table=True):
    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    account_id: uuid.UUID = Field(foreign_key="account.id", index=True)
    ticker: str
    instrument_type: str         # "option" | "stock"
    contracts: float = Field(sa_column=Column(DECIMAL_18_6, nullable=False))
    # options only
    option_type: Optional[str] = None
    strike: Optional[float] = Field(default=None, sa_column=Column(DECIMAL_18_6, nullable=True))
    expiration: Optional[date] = None
    avg_entry_premium: float = Field(sa_column=Column(DECIMAL_18_6, nullable=False))
    avg_exit_premium: Optional[float] = Field(default=None, sa_column=Column(DECIMAL_18_6, nullable=True))
    total_premium_paid: float = Field(sa_column=Column(DECIMAL_18_6, nullable=False))
    realized_pnl: Optional[float] = Field(default=None, sa_column=Column(DECIMAL_18_6, nullable=True))
    pnl_pct: Optional[float] = Field(default=None, sa_column=Column(DECIMAL_18_4, nullable=True))
    hold_duration_mins: Optional[int] = None
    entry_time_bucket: Optional[str] = None  # "open" | "mid" | "close"
    expired_worthless: bool = False
    roll_group_id: Optional[uuid.UUID] = None
    opened_at: datetime
    closed_at: Optional[datetime] = None
    status: str = "open"         # "open" | "closed" | "expired"
    ai_review: Optional[str] = None  # raw JSON from reviewer.py

    account: Optional[Account] = Relationship(back_populates="trades")
    trade_fills: list["TradeFill"] = Relationship(back_populates="trade")
    trade_tags: list["TradeTag"] = Relationship(back_populates="trade")


class TradeOut(SQLModel):
    """API shape for a trade in a list: every ``Trade`` column but the saved AI review, which only the trade's own page
    reads (``GET /trades/{id}``). Pair it with ``TRADE_LIGHT``."""

    model_config = {"from_attributes": True}

    id: uuid.UUID
    account_id: uuid.UUID
    ticker: str
    instrument_type: str
    contracts: float
    option_type: Optional[str] = None
    strike: Optional[float] = None
    expiration: Optional[date] = None
    avg_entry_premium: float
    avg_exit_premium: Optional[float] = None
    total_premium_paid: float
    realized_pnl: Optional[float] = None
    pnl_pct: Optional[float] = None
    hold_duration_mins: Optional[int] = None
    entry_time_bucket: Optional[str] = None
    expired_worthless: bool = False
    roll_group_id: Optional[uuid.UUID] = None
    opened_at: datetime
    closed_at: Optional[datetime] = None
    status: str = "open"


class JoMemoryRevision(SQLModel, table=True):
    """Owner-managed memory history, separate from trades and Shadow inputs."""

    __tablename__ = "jo_memory_revision"
    __table_args__ = (UniqueConstraint("memory_id", "revision", name="uq_jo_memory_revision"),)
    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    memory_id: uuid.UUID = Field(index=True)
    revision: int
    operation_id: str = Field(unique=True)
    request_sha256: str
    status: str
    symbol: Optional[str] = Field(default=None, index=True)
    body_json: str = Field(sa_column=Column(Text, nullable=False))
    created_at: datetime = Field(default_factory=utc_now_naive)
    redacted_at: Optional[datetime] = None


class MorningBriefingPacket(SQLModel, table=True):
    """Frozen, explicitly supplied evidence; collection is a separate operation."""

    __tablename__ = "morning_briefing_packet"
    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    operation_id: str = Field(unique=True)
    request_sha256: str
    day: date = Field(index=True)
    body_json: str = Field(sa_column=Column(Text, nullable=False))
    created_at: datetime = Field(default_factory=utc_now_naive)
    redacted_at: Optional[datetime] = None


class MorningBriefingRecord(SQLModel, table=True):
    """Immutable saved output bound to its packet, not a daily overwrite."""

    __tablename__ = "morning_briefing_record"
    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    packet_id: uuid.UUID = Field(foreign_key="morning_briefing_packet.id", index=True)
    operation_id: str = Field(unique=True)
    request_sha256: str
    body_json: str = Field(sa_column=Column(Text, nullable=False))
    created_at: datetime = Field(default_factory=utc_now_naive)
    redacted_at: Optional[datetime] = None


class MorningBriefingSubmission(SQLModel, table=True):
    """When Check received an imported briefing; the record's created_at is when the journal had it.

    A separate table keeps saved records immutable. No row means unknown: owner saves and
    records imported before this table existed.
    """
    __tablename__ = "morning_briefing_submission"
    briefing_id: uuid.UUID = Field(foreign_key="morning_briefing_record.id", primary_key=True)
    submitted_at: datetime


class MorningBriefingFeedback(SQLModel, table=True):
    """Owner feedback and first-open evidence; never edits generated briefing text."""
    __tablename__ = "morning_briefing_feedback"
    briefing_id: uuid.UUID = Field(foreign_key="morning_briefing_record.id", primary_key=True)
    first_opened_at: Optional[datetime] = None
    rating: Optional[str] = None
    updated_at: datetime = Field(default_factory=utc_now_naive)


class DailyReviewRecord(SQLModel, table=True):
    __tablename__ = "dailyreview"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    day: date = Field(index=True, unique=True)
    review_json: str = Field(sa_column=Column(Text, nullable=False))
    trade_count: int = 0
    created_at: datetime = Field(default_factory=datetime.utcnow)
    updated_at: datetime = Field(default_factory=datetime.utcnow)


class DayJournalEntry(SQLModel, table=True):
    """Immutable owner-authored thought saved for a New York calendar day."""
    __tablename__ = "day_journal_entry"
    __table_args__ = (UniqueConstraint("operation_id", name="uq_day_journal_entry_operation_id"),)

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    operation_id: str = Field(max_length=100)
    day: date = Field(index=True)
    kind: str = Field(max_length=16)
    text: str = Field(sa_column=Column(Text, nullable=False))
    symbol: Optional[str] = Field(default=None, max_length=16)
    not_traded: bool = False
    created_at: datetime = Field(default_factory=datetime.utcnow)
    actor: str = Field(default="owner", max_length=16)
    # A note sent to the Telegram bot (``telegram_replies``): JSON with its source, the word it began with, the tickers
    # it names, the symbols open when it was sent and, as a reply to a ping, that ping's message id and kind.
    context_json: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))


class MonthlyReviewRecord(SQLModel, table=True):
    """One calendar month's review across all its trades (app/ai/monthly_reviewer.py)."""
    __tablename__ = "monthly_review"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    month: str = Field(index=True, unique=True)  # "YYYY-MM", New York calendar
    review_json: str = Field(sa_column=Column(Text, nullable=False))
    trade_count: int = 0
    created_at: datetime = Field(default_factory=datetime.utcnow)
    updated_at: datetime = Field(default_factory=datetime.utcnow)


class WeeklyReviewRecord(SQLModel, table=True):
    """One reviewed week (app/engine/weekly_review.py): the exit rule Isaac chose
    to practise the following week, and later how it went. ``result`` is
    written by the next week's review; ``evidence_json`` freezes the trades it
    was judged on by their source identity (account plus the first entry
    fill's ``raw_email_id``), so a rebuild never moves the evidence."""
    __tablename__ = "weekly_review"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    week_start: date = Field(index=True, unique=True)  # New York Monday of the reviewed week
    rule_key: Optional[str] = None  # winner_to_red | held_hour_red | expiry_day; None = skipped
    rule_params_json: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))  # frozen thresholds
    note: Optional[str] = None
    chosen_at: datetime = Field(default_factory=datetime.utcnow)  # UTC; the practice window starts here
    result: Optional[str] = None  # kept | partly | broken | not_enough
    result_source: Optional[str] = None  # suggested | changed
    evidence_json: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    checked_at: Optional[datetime] = None  # UTC
    created_at: datetime = Field(default_factory=datetime.utcnow)
    updated_at: datetime = Field(default_factory=datetime.utcnow)


class ResearchWorkspace(SQLModel, table=True):
    """Durable editable state for a research module (e.g. the AI Buildout
    cockpit). Single-user, local-first: the whole workspace is one JSON blob
    plus a monotonically increasing ``revision`` used for optimistic-concurrency
    checks on save. ``schema_version`` tracks the seed shape so newer seed
    defaults can be deep-merged into saved data without clobbering user edits."""

    __tablename__ = "research_workspace"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    slug: str = Field(index=True, unique=True)          # "ai-buildout"
    schema_version: int = Field(default=1)
    data_json: str = Field(sa_column=Column(Text, nullable=False))
    revision: int = Field(default=0)                    # bumped on every save
    created_at: datetime = Field(default_factory=datetime.utcnow)
    updated_at: datetime = Field(default_factory=datetime.utcnow)


class DecisionRecord(SQLModel, table=True):
    """Immutable Practice decision and the exact evidence saved with it."""

    __tablename__ = "decision_record"
    __table_args__ = (UniqueConstraint("operation_id", name="uq_decision_record_operation_id"),)

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    operation_id: str = Field(index=True)
    opportunity_id: str = Field(index=True)
    actor: str = Field(index=True)  # human | agent:<stable identity>
    decision: str  # take | wait | skip
    symbol: str = Field(index=True)
    context_id: uuid.UUID = Field(foreign_key="decision_context.id", index=True)
    received_at: datetime = Field(index=True)  # UTC, set by the server
    input_cutoff: datetime  # UTC
    policy_version: str
    policy_hash: str
    evidence_json: str = Field(sa_column=Column(Text, nullable=False))
    evidence_sha256: str
    decision_json: str = Field(sa_column=Column(Text, nullable=False))
    record_sha256: str


class DecisionContext(SQLModel, table=True):
    """Durable, server-generated market packet frozen before a choice."""

    __tablename__ = "decision_context"
    __table_args__ = (UniqueConstraint("operation_id", name="uq_decision_context_operation_id"),)

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    operation_id: str = Field(index=True)
    symbol: str = Field(index=True)
    captured_at: datetime = Field(index=True)
    provider: str
    data_json: str = Field(sa_column=Column(Text, nullable=False))
    context_sha256: str


class DecisionEvent(SQLModel, table=True):
    """One append-only Practice paper event for a decision record (A2).

    ``data_json`` is the economic fact the reducer (``engine/paper_execution.py``)
    returned and is never rewritten; the unique (record, key) pair keeps a retry,
    a restart or a second pass from recording it twice. The delivery columns are
    the phone outbox, operational metadata only: sending or failing to send never
    changes the event."""

    __tablename__ = "decision_event"
    __table_args__ = (
        UniqueConstraint("record_id", "key", name="uq_decision_event_key"),
        UniqueConstraint("record_id", "seq", name="uq_decision_event_seq"),
    )

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    record_id: uuid.UUID = Field(foreign_key="decision_record.id", index=True)
    seq: int
    key: str
    event_type: str
    effective_at: datetime  # UTC: when the market condition or bar happened
    recorded_at: datetime  # UTC: when this server stored it
    exec_version: str
    source: str  # where the bars came from, e.g. tradier_timesales_1min
    reconstructed: bool = False  # judged well after it happened, e.g. after a restart
    data_json: str = Field(sa_column=Column(Text, nullable=False))
    delivery: str = Field(default="none", index=True)  # none | pending | sending | sent | expired | unknown
    attempts: int = 0
    next_attempt_at: Optional[datetime] = None
    claimed_at: Optional[datetime] = None
    delivered_at: Optional[datetime] = None
    last_error: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))


class PracticeReplayAttempt(SQLModel, table=True):
    """Durable personal replay state; sealed fixture material is server-only JSON."""

    __tablename__ = "practice_replay_attempt"
    __table_args__ = (UniqueConstraint("operation_id", name="uq_practice_replay_operation_id"),)

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    operation_id: uuid.UUID = Field(index=True)
    scenario_id: str = Field(index=True)
    state_json: str = Field(sa_column=Column(Text, nullable=False))
    revision: int = Field(default=0)
    created_at: datetime = Field(default_factory=datetime.utcnow, index=True)
    updated_at: datetime = Field(default_factory=datetime.utcnow)


class ChartSettingsRecord(SQLModel, table=True):
    """The Charts workspace every browser shares: levels, watchlist, intervals,
    indicators and layout, as one JSON document the frontend validates. The
    symbol on screen stays per device. ``revision`` is bumped on every save and
    a save based on an older revision is refused, so a phone and a desktop
    cannot silently overwrite each other. Charts uses the ``default`` row;
    the scanner's independent ticker selection uses ``scanner-universe``."""

    __tablename__ = "chart_settings"

    name: str = Field(primary_key=True)
    data_json: str = Field(sa_column=Column(Text, nullable=False))
    revision: int = Field(default=0)
    updated_at: datetime = Field(default_factory=datetime.utcnow)


class OptionChainSnapshot(SQLModel, table=True):
    """Open interest and volume for every contract of one underlying's
    expiration, as one trading session left them (Charts C4.3). Written once by
    ``engine/options_recorder.py`` and never rewritten or backfilled: open
    interest history cannot be fetched later. ``data_json`` is
    ``{"columns": [...], "rows": [[root, "C"|"P", strike, open_interest, volume]]}``
    with null where the provider gave no value."""

    __tablename__ = "option_chain_snapshot"
    __table_args__ = (
        UniqueConstraint("session_date", "underlying", "expiration", name="uq_option_chain_snapshot_session"),
    )

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    session_date: date  # the New York trading session captured
    underlying: str
    expiration: date
    provider: str  # "tradier"
    captured_at: datetime  # UTC; when the chain was received
    last_trade_at: Optional[datetime] = None  # UTC; the chain's newest trade, so how current its volume is
    contracts: int
    data_json: str = Field(sa_column=Column(Text, nullable=False))


class OptionSnapshotDay(SQLModel, table=True):
    """What the recorder holds for one underlying and trading session:
    ``recorded`` (every expiration within the horizon), ``partial`` (some are
    missing) or ``unavailable`` (the session passed without a snapshot)."""

    __tablename__ = "option_snapshot_day"

    session_date: date = Field(primary_key=True)
    underlying: str = Field(primary_key=True)
    status: str
    expirations: int = 0  # listed within the horizon that session
    recorded: int = 0
    note: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    updated_at: datetime = Field(default_factory=datetime.utcnow)


class LevelAlert(SQLModel, table=True):
    """A price alert on the chart (Charts C5.1): one level of one symbol, made
    from a saved level, a horizontal ray or an automatic level, judged by
    ``engine/level_alert_monitor.py`` whether or not a chart is open.
    ``price`` is on the chart's split-adjusted basis as of ``created_on`` (New
    York) and moves with later splits, as a saved level does. ``direction`` is
    the move that fires it, fixed when it is armed. It fires once per arming;
    re-arming bumps ``generation``. ``checked_through`` is the end (epoch
    seconds) of the newest candle the 1-minute sweep has judged."""

    __tablename__ = "level_alert"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    symbol: str = Field(index=True)
    price: float
    created_on: date
    condition: str  # touches | crosses | closes_beyond
    interval: Optional[str] = None  # closes_beyond only: 1m ... 4h
    session: str  # regular | extended: which trades and candles count
    direction: str  # up | down
    source_kind: str  # level | drawing | auto
    source_id: Optional[str] = None
    label: str = ""
    plan_role: Optional[str] = None  # entry | invalidation: one of a confirmed copilot plan's levels (source_kind copilot)
    state: str = Field(default="active", index=True)  # active | fired
    generation: int = 1
    created_at: datetime = Field(default_factory=datetime.utcnow)
    armed_at: datetime = Field(default_factory=datetime.utcnow)  # UTC
    checked_through: Optional[int] = Field(default=None, sa_column=Column(BigInteger, nullable=True))
    fired_at: Optional[datetime] = None  # UTC


class LevelAlertEvent(SQLModel, table=True):
    """One firing of a level alert, written once: the unique (alert, generation)
    pair is what keeps a reconnect, a restart or a second detector from
    recording it twice. Delivery to the phone is an outbox on the same row,
    retried until sent, and is at-least-once: a crash between ntfy accepting
    the message and this row saying so sends it again."""

    __tablename__ = "level_alert_event"
    __table_args__ = (
        UniqueConstraint("alert_id", "generation", name="uq_level_alert_event_firing"),
    )

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    alert_id: uuid.UUID = Field(sa_column=Column(Uuid, ForeignKey("level_alert.id", ondelete="CASCADE"), nullable=False, index=True))
    generation: int
    level: float  # the alert's price on the basis of the day it fired
    price: float  # the trade, the bar's extreme, or the candle's close
    source: str  # stream | minute_bars | closed_bar
    event_at: datetime  # UTC: the trade, the minute, or the candle's close
    bar_time: Optional[int] = Field(default=None, sa_column=Column(BigInteger, nullable=True))  # epoch start of the candle or minute, when a bar fired it
    detected_at: datetime = Field(default_factory=datetime.utcnow)
    delivery: str = Field(default="pending", index=True)  # pending | sending | sent | expired
    attempts: int = 0
    next_attempt_at: Optional[datetime] = None
    claimed_at: Optional[datetime] = None
    delivered_at: Optional[datetime] = None
    last_error: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))


class PositionWatch(SQLModel, table=True):
    """What the open-trade alerts remember about one open option position, so a
    restart keeps its peak. Anchored like CheckLink in the first entry fill's
    source identity (account plus ``raw_email_id``), which survives trade
    rebuilds. ``generation`` counts armings: a new cost basis (buying more, or a
    first-in-first-out sale that leaves differently priced lots) starts a new one
    with a fresh peak; a sale that leaves the basis unchanged only lowers ``contracts``."""

    __tablename__ = "position_watch"
    __table_args__ = (UniqueConstraint("account_id", "source_key", name="uq_position_watch_position"),)

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    account_id: uuid.UUID
    source_key: str
    generation: int = 0
    contracts: float  # still open, as last seen
    avg_cost: float  # per contract, of what is still open: the basis this generation is judged on
    peak_mark: Optional[float] = None  # per contract: the best midpoint seen this generation
    peak_at: Optional[datetime] = None  # UTC
    armed_at: Optional[datetime] = None  # UTC: the gain first reached the arming threshold this generation
    cut_bars_checked_at: Optional[datetime] = None  # UTC, including failed reads
    cut_bars_issue: Optional[str] = None
    updated_at: datetime = Field(default_factory=datetime.utcnow)


class CutUnpricedInterval(SQLModel, table=True):
    """Observed regular-session time without a usable midpoint while waiting for a cut cross."""
    __tablename__ = "cut_unpriced_interval"
    __table_args__ = (Index("ix_cut_interval_position", "account_id", "source_key", "started_at", unique=True),)

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    account_id: uuid.UUID
    source_key: str
    started_at: datetime  # UTC
    ended_at: datetime  # last observation, or the first usable quote
    reason: str
    resolved: bool = False


class PositionAlert(SQLModel, table=True):
    """One open-trade phone alert (give-back, held an hour, or last-day expiry), written once:
    the unique (position, kind, generation) keeps a restart or a second process
    from recording it twice. Delivery is an outbox on the same row; a send that
    may have reached ntfy is recorded ``unknown`` and never resent."""

    __tablename__ = "position_alert"
    __table_args__ = (
        UniqueConstraint("account_id", "source_key", "kind", "generation", name="uq_position_alert_firing"),
    )

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    account_id: uuid.UUID
    source_key: str = Field(index=True)
    kind: str  # giveback | expiry_first | expiry_final | expiry_eve | hold_hour | wrong_way | no_exit | same_day_1pm | cut_cross | ratchet | no_stop
    generation: int  # the give-back arming (hold_hour: the one current when it fired); 0 for expiry alerts
    trade_id: uuid.UUID  # the trade when it fired, for the notification's link (trades are rebuilt; read by source_key)
    contract: str  # e.g. "SNDK 9/18/26 230C"
    contracts: float
    avg_cost: float  # per contract, of what was still open
    mark: Optional[float] = None  # per contract: the bid/ask midpoint judged
    bid: Optional[float] = None  # per contract
    gain: Optional[float] = None  # dollars at the mark
    gain_pct: Optional[float] = None
    peak_gain: Optional[float] = None
    peak_gain_pct: Optional[float] = None
    quoted_at: Optional[datetime] = None  # UTC, Tradier's bid time
    detected_at: datetime = Field(default_factory=datetime.utcnow)
    cross_source: Optional[str] = None  # quote | last_trade | minute_bar | ask
    crossed_at: Optional[datetime] = None  # UTC, evidence time
    cross_price: Optional[float] = None  # dollars per contract, separate from the quote at detection
    # Frozen optional Radar context at detection; legacy alerts remain null.
    context_snapshot_json: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    delivery: str = Field(default="pending", index=True)  # pending | sending | sent | expired | unknown | held (notification policy)
    attempts: int = 0
    next_attempt_at: Optional[datetime] = None
    claimed_at: Optional[datetime] = None
    delivered_at: Optional[datetime] = None
    last_error: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))


class PaperCutObservation(SQLModel, table=True):
    """The paper auto-exit (``engine/paper_cut.py``): the first moment an open long option with 0-3 days to expiry,
    held an hour or more since its first entry, was marked 20% or more under its remaining cost. Written once per
    position, never changed, never sent anywhere; what selling at that bid would have fetched is scored against what the
    owner actually did (``paper_cut.summary``). Anchored like a position alert, in the account and the position's first
    entry fill, so a trade rebuild keeps it."""

    __tablename__ = "paper_cut_observation"
    __table_args__ = (UniqueConstraint("account_id", "source_key", name="uq_paper_cut_position"),)

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    account_id: uuid.UUID
    source_key: str  # the position's first entry fill (``position_alerts.anchor``)
    trade_id: uuid.UUID  # the trade when it was recorded (trades are rebuilt; read by source_key)
    contract: str  # e.g. "SPY 11/30/26 590C"
    expiration: date
    opened_at: datetime  # the first entry fill, naive New York wall clock like every fill time
    contracts: float  # still held when recorded
    avg_cost: float  # per contract, of what was still held
    mark: float  # per contract: the bid/ask midpoint that tripped the rule
    bid: float  # per contract: the paper sale price
    gain_pct: float
    sold_before: float = 0.0  # contracts the position had already sold when recorded: its later sales are the outcome
    quoted_at: Optional[datetime] = None  # UTC, Tradier's bid time
    detected_at: datetime = Field(default_factory=datetime.utcnow, index=True)  # UTC


class PositionAlertFeedback(SQLModel, table=True):
    """Owner-reported usefulness, independent of delivery, fills and habit verdicts.

    The alert identity survives journal rebuilds. One current response per alert;
    version guards edits and makes a lost-response retry safe.
    """

    __tablename__ = "position_alert_feedback"

    alert_id: uuid.UUID = Field(foreign_key="position_alert.id", primary_key=True)
    rating: str  # prompted_review | already_aware | too_late | not_useful
    reason: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    version: int = 1
    created_at: datetime = Field(default_factory=datetime.utcnow)
    updated_at: datetime = Field(default_factory=datetime.utcnow)


class RadarAlert(SQLModel, table=True):
    """One Radar phone ping (``engine/radar_alerts.py``) for a newly detected Radar event, written
    once per event: the unique event id keeps a restart or a second process from recording it twice.
    The Radar file itself stays append-only and alert-free; this outbox lives in the journal database
    so ``/radar/proof`` can count alerted events apart from events merely seen in the feed. Delivery
    is at-most-once, as position alerts are; a capped event is written ``skipped`` and never sent."""

    __tablename__ = "radar_alert"
    __table_args__ = (
        UniqueConstraint("event_id", name="uq_radar_alert_event"),
    )

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    event_id: str = Field(index=True)  # the Radar event, e.g. rv0-2026-10-22-spy-lad-up-1
    session_date: str = Field(index=True)
    rule_version: str
    kind: str  # relative_to_spy | relative_to_sector | group_move | dip_turn | gap_reversal
    subject: str = Field(index=True)  # the stock, or the group name: the hourly cap's key
    title: str  # e.g. "Radar: LAD +5.3% vs SPY +0.1%"
    body: str  # the feed's summary and the time
    first_seen_at: datetime  # UTC, the event's first sighting
    detected_at: datetime = Field(default_factory=datetime.utcnow)
    delivery: str = Field(default="pending", index=True)  # pending | sending | sent | expired | unknown | skipped | held (notification policy)
    attempts: int = 0
    next_attempt_at: Optional[datetime] = None
    claimed_at: Optional[datetime] = None
    delivered_at: Optional[datetime] = None
    last_error: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))


class RadarSetup(SQLModel, table=True):
    """One Radar setup card (``engine/radar_setup.py``): what a setup-kind Radar event (``dip_turn``,
    ``gap_reversal``) looked like as a trade idea the minute it was first seen, frozen once per event. The
    levels, the candidate contract and the owner's record line are what the phone ping showed; ``plan_*`` is
    the owner's Plan it tap (``engine/radar_setup_plan.py``) and ``paper_*`` the paper result every card gets
    (``engine/radar_setup_paper.py``). Advice only: nothing here places, changes or suggests an order.
    Additive; the Radar file stays append-only and nothing here touches fills, trades or accounts."""

    __tablename__ = "radar_setup"
    __table_args__ = (
        UniqueConstraint("event_id", name="uq_radar_setup_event"),
    )

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    event_id: str = Field(index=True)  # the Radar event, e.g. rd0-2026-11-10-dip-nbis-up-1
    session_date: str = Field(index=True)  # New York trading day
    rule_version: str
    kind: str  # dip_turn | gap_reversal
    symbol: str = Field(index=True)
    direction: str  # up | down
    entry: float  # the stock's last at the first sighting
    invalidation: float  # the session low (up) or high (down) the setup is built on
    contract_json: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))  # the candidate contract as quoted then; None when no liquid one
    record_text: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))  # the owner's record line shown
    created_at: datetime = Field(default_factory=datetime.utcnow)  # UTC
    plan_state: str = Field(default="none", sa_column_kwargs={"server_default": "none"})  # none | planned | refused
    planned_at: Optional[datetime] = None  # UTC
    investigation_id: Optional[str] = None  # the plan's desk thread
    plan_note: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))  # why a tap was refused
    paper_state: str = Field(default="none", index=True, sa_column_kwargs={"server_default": "none"})  # none | pending | open | closed | unresolved
    paper_entry_price: Optional[float] = None  # the contract's ask at the first fresh quote after the card
    paper_entry_at: Optional[datetime] = None  # UTC
    paper_exit_price: Optional[float] = None  # the bid at the first fresh quote after the exit condition
    paper_exit_at: Optional[datetime] = None  # UTC
    paper_exit_reason: Optional[str] = None  # invalidation | time_stop | session_close
    paper_pnl: Optional[float] = None  # dollars per contract, after commissions
    paper_note: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))  # why it is unresolved


class CallCheck(SQLModel, table=True):
    """One checked call (``engine/call_check.py``): a trade call the owner shared from Discord (Telegram or the desk's
    Check a call tab), what the copilot read from it, the card it gave, and the underlying's price and the contract's
    quote at the moment he checked, so a later report can score it from that price, never from the posted one.
    ``outcome`` is his Pass; a plan he saved from it is the pre-trade plan whose origin is ``checked_call:<id>``.
    Advice only: nothing here places, sizes or suggests an order. Additive; touches no fills, trades or accounts."""

    __tablename__ = "call_check"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    checked_at: datetime = Field(default_factory=datetime.utcnow, index=True)  # UTC
    day: date = Field(index=True)  # New York day
    source: str  # desk | telegram
    raw_text: str = Field(sa_column=Column(Text, nullable=False))  # the shared message as sent ("(screenshot)" for an image)
    symbol: Optional[str] = Field(default=None, index=True)  # the ticker read, None when none could be read
    reading_json: str = Field(sa_column=Column(Text, nullable=False))  # ticker, expiry, strike, side, entry, stop, target
    verdict: Optional[str] = None  # Pass | Wait | Draft; None when nothing could be checked
    card_json: str = Field(sa_column=Column(Text, nullable=False))  # headline, tiles, against, changes_if, others, note
    underlying_price: Optional[float] = None  # the underlying's last at the check
    quote_json: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))  # underlying and contract quote then
    outcome: Optional[str] = None  # passed; None until he answers
    outcome_at: Optional[datetime] = None  # UTC
    turn_id: Optional[str] = None  # its copilot_turn row


class PlanNudge(SQLModel, table=True):
    """One plan phone ping for a new position (``engine/plan_nudges.py``): the
    unplanned-entry nudge, or the one-tap link ping when a saved plan is suggested
    for it. Written once per position: the unique position anchor keeps a restart or a second process from
    recording it twice. Delivery is an outbox on the same row, as position alerts are."""

    __tablename__ = "plan_nudge"
    __table_args__ = (
        UniqueConstraint("account_id", "source_key", name="uq_plan_nudge_position"),
    )

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    account_id: uuid.UUID
    source_key: str = Field(index=True)  # the first entry fill's source identity
    trade_id: uuid.UUID  # the trade when it fired (trades are rebuilt; read by source_key)
    # no_plan: plan it now; link: a saved plan is suggested for it, tap to link (the owner's tap is the link)
    kind: str = Field(default="no_plan", sa_column_kwargs={"server_default": "no_plan"})
    ticker: str
    contract: str  # e.g. "NBIS 11/21/26 100C"
    side: str  # the first entry's opening side
    contracts: float  # entered so far
    price: float  # share-weighted entry price, in the fill's units (per contract for options)
    opened_at: datetime  # the first entry fill, a New York wall clock
    detected_at: datetime = Field(default_factory=datetime.utcnow)
    delivery: str = Field(default="pending", index=True)  # pending | sending | sent | expired | unknown | skipped | held
    attempts: int = 0
    next_attempt_at: Optional[datetime] = None
    claimed_at: Optional[datetime] = None
    delivered_at: Optional[datetime] = None
    last_error: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))


class FillInterrupt(SQLModel, table=True):
    """One judged entry fill (``engine/fill_interrupts.py``): the habit rules it fired, if any, and the phone
    message's outbox. Written once per fill: the unique fill anchor (its source identity, never the fill or trade
    UUID, which a re-import or rebuild replaces) keeps a rebuild, restart or second process from judging it twice.
    A fill that fired nothing is kept as ``none`` so it is never judged again."""

    __tablename__ = "fill_interrupt"
    __table_args__ = (
        UniqueConstraint("account_id", "fill_key", name="uq_fill_interrupt_fill"),
    )

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    account_id: uuid.UUID
    fill_key: str = Field(index=True)  # the judged entry fill's source identity
    position_key: str = Field(index=True)  # the position's first entry fill's source identity (the policy anchor)
    trade_id: uuid.UUID  # the trade when it fired (trades are rebuilt; read by position_key)
    ticker: str
    contract: str  # e.g. "NBIS 11/21/26 160C"
    kinds: str  # comma-separated rules fired, newest-first order (fill_interrupts.KINDS, after ``cut_line`` when it has the cut line); empty when none
    title: str
    body: str = Field(sa_column=Column(Text, nullable=False))
    executed_at: datetime  # the fill, a New York wall clock
    detected_at: datetime = Field(default_factory=datetime.utcnow)
    delivery: str = Field(default="pending", index=True)  # none | pending | sending | sent | expired | unknown | held
    attempts: int = 0
    next_attempt_at: Optional[datetime] = None
    claimed_at: Optional[datetime] = None
    delivered_at: Optional[datetime] = None
    last_error: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    late_reason: Optional[str] = None
    noted_at: Optional[datetime] = None  # the owner tapped Noted


class PositionCompanion(SQLModel, table=True):
    """One unplanned long option the copilot adopted (``engine/position_companion.py``): its saved investigation, the
    provisional plan (``plan_json``), the Telegram thread's root message and each update (``updates_json``). Written once
    per position: the unique position anchor keeps a trade rebuild, a restart or a second process from adopting it twice."""

    __tablename__ = "position_companion"
    __table_args__ = (
        UniqueConstraint("account_id", "source_key", name="uq_position_companion_position"),
    )

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    account_id: uuid.UUID
    source_key: str = Field(index=True)  # the first entry fill's source identity
    trade_id: uuid.UUID  # the trade when it was adopted (trades are rebuilt; read by source_key)
    ticker: str
    contract: str  # e.g. "NBIS 11/21/26 160C"
    option_type: str  # call | put
    expiration: date
    opened_at: datetime  # the first entry fill, a New York wall clock
    detected_at: datetime = Field(default_factory=datetime.utcnow)
    # adopting (the turn is running) | draft | armed (Confirm armed the invalidation) | ignored | closed | failed |
    # not_followed (a ticker hidden on the desk: never adopted, no turn; claimed again once it is followed)
    state: str = Field(default="adopting", index=True)
    watched: bool = True  # False: adopt-only, past COMPANION_MAX_POSITIONS (the newest win)
    investigation_id: Optional[uuid.UUID] = None
    plan_json: str = Field(default="{}", sa_column=Column(Text, nullable=False))
    alert_id: Optional[uuid.UUID] = None  # the invalidation level alert Confirm armed
    message_id: Optional[str] = None  # the adopt message's Telegram id: every later message replies to it
    delivery: str = Field(default="pending")  # the adopt ping: pending | sent | held | unknown | failed | off
    updates_json: str = Field(default="[]", sa_column=Column(Text, nullable=False))
    last_update_at: Optional[datetime] = None  # the adopt or the last update (UTC): triggers count after it
    last_underlying: Optional[float] = None  # the underlying then, for the move trigger
    decided_at: Optional[datetime] = None  # the Confirm or Ignore tap
    closed_at: Optional[datetime] = None
    last_error: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))



class PlanTimeStop(SQLModel, table=True):
    """A confirmed copilot plan's time stop (``engine/plan_time_stops.py``): one
    phone ping at ``due_at`` if a position in ``symbol`` opened after the plan is
    still open then, else recorded ``skipped``. ``client_id`` is minted once per
    plan card, so a retried Confirm returns the first row. Delivery is an outbox
    on the same row, at most once, as plan nudges are."""

    __tablename__ = "plan_time_stop"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    client_id: str = Field(unique=True)
    investigation_id: str = Field(index=True)  # the copilot investigation the plan came from
    symbol: str
    text: str  # the owner's words, e.g. "out by 15:30"
    due_at: datetime  # UTC
    created_at: datetime = Field(default_factory=datetime.utcnow)  # UTC: the plan's Confirm
    delivery: str = Field(default="scheduled", index=True)  # scheduled | pending | sending | sent | skipped | expired | unknown | held
    trade_id: Optional[uuid.UUID] = None  # the open position it pinged about
    detected_at: Optional[datetime] = None  # UTC: when it came due and was judged
    attempts: int = 0
    next_attempt_at: Optional[datetime] = None
    claimed_at: Optional[datetime] = None
    delivered_at: Optional[datetime] = None
    last_error: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))


class PremarketPrep(SQLModel, table=True):
    """One trading morning's pre-market prep (``engine/premarket_prep.py``): the
    copilot's short prep, saved as an investigation, and its single phone ping.
    The unique ``day`` (New York) is the once-a-day guard: a restart or a second
    process cannot prepare or send a second one. Delivery is an outbox on the same
    row, at most once, as plan nudges are."""

    __tablename__ = "premarket_prep"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    day: date = Field(unique=True)
    detected_at: datetime = Field(default_factory=datetime.utcnow)  # UTC: when the day's prep was claimed
    investigation_id: Optional[str] = None  # the saved copilot investigation the ping opens
    fallback: bool = False  # the copilot turn failed: the ping carries the raw facts
    body: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    delivery: str = Field(default="preparing", index=True)  # preparing | pending | sending | sent | expired | unknown | held
    attempts: int = 0
    next_attempt_at: Optional[datetime] = None
    claimed_at: Optional[datetime] = None
    delivered_at: Optional[datetime] = None
    last_error: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))


class WeekReviewAuto(SQLModel, table=True):
    """One week's automatic Review my week (``engine/week_review_auto.py``): the
    copilot's review, saved as an investigation, the practice it proposed (shown
    as a card when the owner opens it) and its single phone ping. The unique
    ``week_start`` (a Monday) is the once-a-week guard; a week with no closed
    trade is recorded ``skipped``. Delivery is an outbox on the same row, at most
    once, as the pre-market prep's."""

    __tablename__ = "week_review_auto"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    week_start: date = Field(unique=True)
    detected_at: datetime = Field(default_factory=datetime.utcnow)  # UTC: when the week's review was claimed
    investigation_id: Optional[str] = None  # the saved copilot investigation the ping opens
    fallback: bool = False  # the copilot turn failed: the ping carries the week's facts
    title: Optional[str] = None
    body: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    proposal_json: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))  # the practice card, if proposed
    delivery: str = Field(default="preparing", index=True)  # preparing | skipped | pending | sending | sent | expired | unknown | held
    attempts: int = 0
    next_attempt_at: Optional[datetime] = None
    claimed_at: Optional[datetime] = None
    delivered_at: Optional[datetime] = None
    last_error: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))


class DayReplay(SQLModel, table=True):
    """One trading day's Watch your day (``engine/day_replay.py``): the replay
    clips of each symbol traded, built at the close and kept as private files,
    and the single phone ping that opens them. The unique ``day`` is the
    once-a-day guard; a day with no fill is recorded ``skipped``. Delivery is an
    outbox on the same row, at most once, as the week review's."""

    __tablename__ = "day_replay"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    day: date = Field(unique=True)  # New York trading day
    detected_at: datetime = Field(default_factory=datetime.utcnow)  # UTC: when the day was claimed
    symbols: Optional[str] = None  # comma separated, the clips built
    fills: int = 0
    pings: int = 0
    title: Optional[str] = None
    body: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    delivery: str = Field(default="preparing", index=True)  # preparing | skipped | pending | sending | sent | expired | unknown | held
    attempts: int = 0
    next_attempt_at: Optional[datetime] = None
    claimed_at: Optional[datetime] = None
    delivered_at: Optional[datetime] = None
    last_error: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))


class EveningReview(SQLModel, table=True):
    """One trading day's evening review ping (``engine/evening_review.py``): what the desk had waiting for review
    after the close and the single ping that opens Close the day. The unique ``day`` is the once-a-day guard; a day
    with nothing waiting is recorded ``skipped``. Delivery is an outbox on the same row, at most once."""

    __tablename__ = "evening_review"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    day: date = Field(unique=True)  # New York trading day
    detected_at: datetime = Field(default_factory=datetime.utcnow)  # UTC: when the day was counted
    review: int = 0  # symbols still asking their close question
    alerts: int = 0  # retired 2026-11-10: ratings are no longer counted as waiting; kept 0 (no migration)
    radar: int = 0  # retired 2026-11-10, as ``alerts``
    fills: int = 0  # fills waiting to link
    body: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    delivery: str = Field(default="pending", index=True)  # skipped | pending | sending | sent | expired | unknown | held
    attempts: int = 0
    next_attempt_at: Optional[datetime] = None
    claimed_at: Optional[datetime] = None
    delivered_at: Optional[datetime] = None
    last_error: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))


class CopilotTurn(SQLModel, table=True):
    """One copilot turn's model and cost (``ai/copilot_spend.py``): what answered, rounds, tokens and the estimated
    USD, so the day's API spend can be capped and shown. Additive; it keeps no prompt or answer text."""

    __tablename__ = "copilot_turn"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    started_at: datetime = Field(default_factory=utc_now_naive, index=True)
    backend: str  # anthropic | plan | fake
    billing: str  # api | api_background | claude_plan (before the API move) | none
    model: Optional[str] = None
    symbol: Optional[str] = None
    rounds: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_input_tokens: int = 0
    cost_usd: float = Field(default=0.0, sa_column=Column(DECIMAL_18_6, nullable=False))
    total_ms: Optional[int] = None
    # Measurement (docs/copilot-lab.md § Measuring the copilot); null on rows written before it.
    kind: Optional[str] = Field(default=None, index=True)  # ask | plan | review | week_review | moment | changes | compare | pushback | briefing | prep | companion | shadow
    source: Optional[str] = None  # desk | charts | radar | panel | telegram | prep | week_review | companion | shadow
    investigation_id: Optional[uuid.UUID] = Field(default=None, index=True)  # the saved conversation, linked when it is saved
    tool_names: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))  # JSON list, the owner-context read left out
    first_text_ms: Optional[int] = None
    max_silence_ms: Optional[int] = None
    cache_creation_input_tokens: Optional[int] = None
    error: Optional[str] = None  # the turn's error code, "stopped" when the owner stopped it, a refusal code when none ran
    effort: Optional[str] = None
    evidence: Optional[str] = None  # live | fixture | replay
    # Where the owner's wait went (docs/copilot-lab.md § What every turn records): JSON with the owner context read, each
    # round's model and tool time, and each tool call's time and split. Null on rows written before it.
    timings: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))


class PhonePing(SQLModel, table=True):
    """One copilot-side phone ping as the notification policy judged it
    (``engine/notification_policy.py``): the sender's own row (``sender`` plus
    ``source_id``, unique, so a retry reuses the record), the position it is
    anchored to, the decision (``sent`` means handed to the sender to send;
    ``merged``, ``suppressed`` and ``over_cap`` were held) and, once the fills
    arrive, what the owner did next (``then``). Additive: every sender keeps its
    own outbox row; this is the one place every ping and every hold is listed."""

    __tablename__ = "phone_ping"
    __table_args__ = (
        UniqueConstraint("sender", "source_id", name="uq_phone_ping_source"),
    )

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    sender: str  # position_alerts | plan_nudges | plan_time_stops | level_alerts | research | premarket_prep
    source_id: str  # the sender's own row id
    kind: str  # expiry_final | invalidation | giveback | expiry_first | time_stop | entry | hold_hour | wrong_way | nudge | link | prep | research
    rank: int  # the kind's place in the priority order, 0 first
    symbol: Optional[str] = None
    anchor: Optional[str] = Field(default=None, index=True)  # the position: "<account id>:<first entry fill's source key>"
    trade_id: Optional[uuid.UUID] = None  # the trade when it was judged (trades are rebuilt; the anchor is the identity)
    decision: str = Field(index=True)  # sent | merged | suppressed | over_cap
    reason: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    title: str
    body: str = Field(sa_column=Column(Text, nullable=False))
    merged_into: Optional[uuid.UUID] = None  # the earlier ping this one's text rides with
    decided_at: datetime = Field(default_factory=datetime.utcnow, index=True)  # UTC
    delivered_at: Optional[datetime] = None  # UTC: ntfy accepted it (or the send may have reached the phone)
    then: Optional[str] = None  # entered | no_entry | closed | trimmed | held | linked | not_linked | unmatched
    then_minutes: Optional[int] = None  # minutes from the ping to the fill or link that answered it
    image: Optional[str] = None  # attached | none (sent as text alone) | off (PING_IMAGES_ENABLED=false); engine/ping_images.py
    cut_details: Optional[dict] = Field(default=None, sa_column=Column(JSON(none_as_null=True), nullable=True))
    judged_at: Optional[datetime] = None  # UTC: when ``then`` was decided from the fills


class PracticeGoal(SQLModel, table=True):
    """The one thing the owner chose to practice (``engine/practice_goal.py``):
    proposed by Review my week, edited and confirmed on its card. ``measure`` is
    one the app can score from existing data; ``target`` is a share (0-1) or,
    for ``max_trades_per_day``, the daily cap. One ``active`` goal at a time: a
    new Confirm ends the last one (``scored`` once its first week is over,
    ``dropped`` before). Additive; nothing else reads or changes it."""

    __tablename__ = "practice_goal"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    text: str = Field(sa_column=Column(Text, nullable=False))
    measure: str  # plan_before_entry | exit_at_invalidation | respond_to_giveback_15m | no_trade_after_hour_red | no_opening_while_green | max_trades_per_day
    target: Optional[float] = None
    week_start: date  # the Monday (New York) of the first week it is practiced
    investigation_id: Optional[str] = None  # the review conversation it came from, when saved
    status: str = Field(default="active", index=True)  # active | scored | dropped
    created_at: datetime = Field(default_factory=datetime.utcnow)  # UTC
    ended_at: Optional[datetime] = None  # UTC: when a newer goal replaced it


class CaptureTemplate(SQLModel, table=True):
    """A favorite pre-trade template (Charts C3.4): the user's setup label and
    their own invalidation/exit wording. Editing bumps ``revision``; a capture
    keeps its own copy of the wording, so an edit never changes an old plan.
    Removing one archives it."""

    __tablename__ = "capture_template"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    position: int = 0
    setup_label: str
    wording: str = Field(sa_column=Column(Text, nullable=False))
    revision: int = 1
    created_at: datetime = Field(default_factory=datetime.utcnow)
    updated_at: datetime = Field(default_factory=datetime.utcnow)
    archived_at: Optional[datetime] = None


class CaptureProfile(SQLModel, table=True):
    """The one-time capture setup (Charts C3.4): one row, ``id`` 1."""

    __tablename__ = "capture_profile"

    id: int = Field(default=1, primary_key=True)
    default_account_id: Optional[uuid.UUID] = None
    updated_at: datetime = Field(default_factory=datetime.utcnow)
    # Capture adherence (C3.6): counted for trades entered from this moment (UTC), in these accounts (a JSON list of ids).
    tracking_since: Optional[datetime] = None
    tracking_accounts: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))


class TradeCapture(SQLModel, table=True):
    """Intent recorded before a trade (Charts C3.4, C3.5): the user's own
    record, never a field on a rebuildable trade. What was submitted is never
    edited afterwards; corrections and reflections are ``TradeCaptureNote``
    rows. ``received_at`` (UTC) is when the server durably held the complete
    intent: the template or text, or the whole audio file. ``client_captured_at``
    is the browser's clock, kept for late uploads and never trusted as proof.
    Audio and the chart image are files in private storage
    (``engine/captures.py``); these rows hold their metadata."""

    __tablename__ = "trade_capture"
    __table_args__ = (
        UniqueConstraint("client_id", name="uq_trade_capture_client_id"),
    )

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    client_id: str  # idempotency key from the browser: a retry never makes a second capture
    received_at: datetime = Field(index=True)  # UTC
    client_captured_at: Optional[datetime] = None  # UTC, unverified
    account_id: uuid.UUID = Field(index=True)
    account_label: str  # as the account was named when captured
    underlying: str = Field(index=True)
    side: str  # buy_calls | buy_puts | buy_stock | short_stock | sell_calls | sell_puts
    instrument: str  # option | stock
    mode: str  # template | discretionary | voice
    template_id: Optional[uuid.UUID] = None
    template_revision: Optional[int] = None
    setup_label: Optional[str] = None  # copied from the template when captured
    wording: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    note: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    # Optional exact contract and sizing; absence is never filled in by a guess.
    strike: Optional[float] = None
    expiration: Optional[date] = None
    quantity: Optional[float] = None
    # A plan's optional profit target: the underlying's price it aims for (a copilot plan card's Target). None: no target.
    target_price: Optional[float] = None
    context_state: str  # captured | unavailable
    context_json: str = Field(default="{}", sa_column=Column(Text, nullable=False))
    image_state: str  # pending | saved | unavailable
    image_type: Optional[str] = None
    image_bytes: Optional[int] = None
    image_note: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    image_received_at: Optional[datetime] = None
    audio_type: Optional[str] = None
    audio_bytes: Optional[int] = None
    audio_ms: Optional[int] = None
    audio_sha256: Optional[str] = None
    transcript_status: Optional[str] = None  # pending | transcribing | ready | failed | not_configured
    transcript_text: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    transcript_provider: Optional[str] = None
    transcript_error: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    transcribed_at: Optional[datetime] = None
    transcript_job_id: Optional[uuid.UUID] = None
    not_taken_at: Optional[datetime] = None  # "Did not take trade"
    # What prompted the plan (docs/copilot-lab.md § Origin): radar_event | thesis_watch | premarket_prep | chart |
    # dashboard | copilot | manual; the Radar event, thesis-watch trigger or investigation id; and the context line.
    origin_kind: Optional[str] = Field(default=None, index=True)
    origin_ref: Optional[str] = Field(default=None, index=True)
    origin_text: Optional[str] = None


class CaptureLink(SQLModel, table=True):
    """A capture linked to the trade it was for (Charts C3.6), anchored in the
    source identity of that trade's first entry fill (account plus the fill's
    dedupe key), never in the trade id alone: trades are rebuilt. The trade is
    resolved through that fill's link on every read; a fill that disappears
    leaves the link unresolved, never pointing at another trade. Links are
    append-only history: unlinking stamps ``unlinked_at`` and a new link is a
    new row. Linking never changes the capture or its time."""

    __tablename__ = "capture_link"
    # One active link per plan and per anchor fill, held by the database, so two devices linking at once cannot both win.
    __table_args__ = (
        Index("uq_capture_link_active_capture", "capture_id", unique=True,
              sqlite_where=text("unlinked_at IS NULL"), postgresql_where=text("unlinked_at IS NULL")),
        Index("uq_capture_link_active_source", "account_id", "source_key", unique=True,
              sqlite_where=text("unlinked_at IS NULL"), postgresql_where=text("unlinked_at IS NULL")),
    )

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    capture_id: uuid.UUID = Field(sa_column=Column(Uuid, ForeignKey("trade_capture.id"), nullable=False, index=True))
    account_id: uuid.UUID
    source_key: str = Field(index=True)  # Fill.raw_email_id of the trade's first entry when linked
    method: str  # suggested | manual
    linked_at: datetime = Field(default_factory=datetime.utcnow)  # UTC
    unlinked_at: Optional[datetime] = None  # UTC


class CheckLink(SQLModel, table=True):
    """A saved Jo check (the Check service's ``chk_…`` ID) linked by the owner to
    the journal activity that followed it, in the CaptureLink style: anchored in
    a fill's source identity (account plus ``raw_email_id``), resolved to its
    current trade on every read. ``target`` says whether the owner chose the
    whole trade (its first entry fill) or one fill. The check itself lives in
    the Check ledger and is never copied or edited here; a link asserts nothing
    about whether the advice was followed. Unlinking stamps ``unlinked_at``."""

    __tablename__ = "check_link"
    __table_args__ = (
        Index("uq_check_link_active", "check_id", "account_id", "source_key", unique=True,
              sqlite_where=text("unlinked_at IS NULL"), postgresql_where=text("unlinked_at IS NULL")),
    )

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    check_id: str = Field(index=True)
    account_id: uuid.UUID
    source_key: str = Field(index=True)  # Fill.raw_email_id of the anchor fill
    target: str  # trade | fill
    method: str  # possible_match | manual
    linked_at: datetime = Field(default_factory=datetime.utcnow)  # UTC
    unlinked_at: Optional[datetime] = None  # UTC


class TradeCaptureNote(SQLModel, table=True):
    """Something added to a capture later, never replacing it: a transcript
    correction or a reflection. Always shown as written after the capture.

    A note written on the desk about a trade (``engine/trade_notes.py``) also
    carries that trade's anchor, as a ``CaptureLink`` does: the account and the
    ``raw_email_id`` of its first entry fill, resolved through that fill on every
    read. Its ``capture_id`` is the trade's linked plan when it has one, and
    empty when it has none: a note is never a plan."""

    __tablename__ = "trade_capture_note"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    capture_id: Optional[uuid.UUID] = Field(default=None, sa_column=Column(Uuid, ForeignKey("trade_capture.id"), nullable=True, index=True))
    kind: str  # transcript_correction | note
    text: str = Field(sa_column=Column(Text, nullable=False))
    created_at: datetime = Field(default_factory=datetime.utcnow)
    account_id: Optional[uuid.UUID] = None  # a desk note's trade anchor (with source_key); None on a plan's own note
    source_key: Optional[str] = Field(default=None, index=True)  # Fill.raw_email_id of the trade's first entry
    # The voice journal's read of a desk note (engine/voice_journal.py): setup, mistakes, cut_rule, why_out, lesson, or
    # its error; None while unread.
    tags_json: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))


class TradeAiTag(SQLModel, table=True):
    """One model-written review tag per closed long option trade: its setup, its mistakes and whether it broke the cut
    rule (held a 0-3 DTE option down 20%+ past an hour, or added below cost). Written by a one-off batch
    (``scripts/load_trade_ai_tags.py``), read by ``engine/trade_ai_tags.py``. Anchored like a desk note, in the
    account and the ``raw_email_id`` of the trade's first entry fill, so a trade rebuild keeps its tag. Never changes a
    trade, fill or money value. ``rule_broken_computed`` is the deterministic check from fills and minute bars;
    ``broke_cut_rule`` is the model's reading of the same rule."""

    __tablename__ = "trade_ai_tag"
    __table_args__ = (UniqueConstraint("account_id", "source_key", name="uq_trade_ai_tag_anchor"),)

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    account_id: uuid.UUID = Field(index=True)
    source_key: str = Field(index=True)  # Fill.raw_email_id of the trade's first entry
    trade_id_at_tagging: Optional[uuid.UUID] = None  # informational: trade ids change on rebuild
    setup: str
    mistakes_json: str = Field(default="[]", sa_column=Column(Text, nullable=False))
    primary_mistake: str = "none"
    broke_cut_rule: bool = False
    rule_broken_computed: bool = False
    grade: Optional[str] = None
    confidence: Optional[float] = None
    rationale: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    facts_json: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    model: str
    batch_id: Optional[str] = None
    tagged_at: datetime = Field(default_factory=datetime.utcnow)  # UTC


class StrategyDefinition(SQLModel, table=True):
    """Named Pine strategy whose code and assumptions evolve through versions."""

    __tablename__ = "strategy_definition"
    __table_args__ = (
        UniqueConstraint("name", name="uq_strategy_definition_name"),
    )

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    name: str = Field(index=True)
    description: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    setup_type: str = Field(default="custom", index=True)
    created_at: datetime = Field(default_factory=datetime.utcnow)
    updated_at: datetime = Field(default_factory=datetime.utcnow)


class StrategyVersion(SQLModel, table=True):
    """Immutable-after-use Pine source plus the hypothesis and test assumptions."""

    __tablename__ = "strategy_version"
    __table_args__ = (
        UniqueConstraint(
            "strategy_definition_id",
            "version_label",
            name="uq_strategy_version_definition_label",
        ),
        CheckConstraint(
            "status IN ('draft', 'challenger', 'champion', 'shadow', 'retired')",
            name="ck_strategy_version_status",
        ),
        CheckConstraint(
            "parent_version_id IS NULL OR parent_version_id <> id",
            name="ck_strategy_version_not_own_parent",
        ),
        CheckConstraint("pyramiding >= 0", name="ck_strategy_version_pyramiding"),
        Index(
            "uq_strategy_version_one_champion",
            "strategy_definition_id",
            unique=True,
            sqlite_where=text("status = 'champion'"),
            postgresql_where=text("status = 'champion'"),
        ),
    )

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    strategy_definition_id: uuid.UUID = Field(
        foreign_key="strategy_definition.id", index=True
    )
    parent_version_id: Optional[uuid.UUID] = Field(
        default=None, foreign_key="strategy_version.id", index=True
    )
    version_label: str
    pine_source: str = Field(sa_column=Column(Text, nullable=False))
    source_fingerprint: str = Field(index=True)
    source_reference: Optional[str] = None
    change_summary: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    hypothesis: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    parameters_json: str = Field(default="{}", sa_column=Column(Text, nullable=False))
    entry_rule_summary: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    exit_rule_summary: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    execution_timing: str = "unknown"  # bar_close|next_bar|intrabar|unknown
    session_mode: str = "regular"      # regular|extended|custom
    commission_type: str = "none"
    commission_value: Optional[Decimal] = Field(
        default=None, sa_column=Column(DECIMAL_18_6, nullable=True)
    )
    slippage_type: str = "none"
    slippage_value: Optional[Decimal] = Field(
        default=None, sa_column=Column(DECIMAL_18_6, nullable=True)
    )
    pyramiding: int = 0
    known_limitations: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    repainting_risk_notes: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    lookahead_risk_notes: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    status: str = Field(default="draft", index=True)
    created_at: datetime = Field(default_factory=datetime.utcnow)
    updated_at: datetime = Field(default_factory=datetime.utcnow)


class StrategyRun(SQLModel, table=True):
    """One TradingView backtest tied to the exact StrategyVersion that produced it."""

    __tablename__ = "strategy_run"
    __table_args__ = (
        UniqueConstraint(
            "strategy_version_id",
            "source_sha256",
            name="uq_strategy_run_version_source_sha256",
        ),
        CheckConstraint("pyramiding >= 0", name="ck_strategy_run_pyramiding"),
    )

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    strategy_version_id: uuid.UUID = Field(foreign_key="strategy_version.id", index=True)
    version_fingerprint: str = Field(index=True)
    source: str = Field(default="tradingview", index=True)
    symbol: str = Field(index=True)
    timeframe: str
    source_timezone: str
    backtest_start: Optional[date] = None
    backtest_end: Optional[date] = None
    initial_capital: Optional[Decimal] = Field(
        default=None, sa_column=Column(DECIMAL_18_6, nullable=True)
    )
    currency: str = "USD"
    commission_type: str = "none"
    commission_value: Optional[Decimal] = Field(
        default=None, sa_column=Column(DECIMAL_18_6, nullable=True)
    )
    slippage_type: str = "none"
    slippage_value: Optional[Decimal] = Field(
        default=None, sa_column=Column(DECIMAL_18_6, nullable=True)
    )
    execution_timing: str = "unknown"
    session_mode: str = "regular"
    extended_hours: bool = False
    pyramiding: int = 0
    parameters_json: str = Field(default="{}", sa_column=Column(Text, nullable=False))
    notes: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    source_file_name: Optional[str] = None
    source_sha256: Optional[str] = Field(default=None, index=True)
    source_headers_json: str = Field(default="[]", sa_column=Column(Text, nullable=False))
    source_mapping_json: str = Field(default="{}", sa_column=Column(Text, nullable=False))
    source_warnings_json: str = Field(default="[]", sa_column=Column(Text, nullable=False))
    source_csv_text: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    imported_at: datetime = Field(default_factory=datetime.utcnow)
    created_at: datetime = Field(default_factory=datetime.utcnow)


class StrategyRunTrade(SQLModel, table=True):
    """A simulated trade reconstructed from a TradingView Entry/Exit row pair."""

    __tablename__ = "strategy_run_trade"
    __table_args__ = (
        UniqueConstraint("run_id", "trade_number", name="uq_strategy_run_trade_number"),
        CheckConstraint("direction IN ('long', 'short')", name="ck_strategy_run_trade_direction"),
    )

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    run_id: uuid.UUID = Field(foreign_key="strategy_run.id", index=True)
    trade_number: int
    direction: str = Field(index=True)
    entry_at: Optional[datetime] = Field(default=None, index=True)
    exit_at: Optional[datetime] = Field(default=None, index=True)
    entry_at_raw: Optional[str] = None
    exit_at_raw: Optional[str] = None
    entry_price: Optional[Decimal] = Field(
        default=None, sa_column=Column(DECIMAL_18_6, nullable=True)
    )
    exit_price: Optional[Decimal] = Field(
        default=None, sa_column=Column(DECIMAL_18_6, nullable=True)
    )
    quantity: Optional[Decimal] = Field(
        default=None, sa_column=Column(DECIMAL_18_6, nullable=True)
    )
    net_pnl: Optional[Decimal] = Field(
        default=None, sa_column=Column(DECIMAL_18_6, nullable=True)
    )
    return_pct: Optional[Decimal] = Field(
        default=None, sa_column=Column(DECIMAL_18_6, nullable=True)
    )
    mfe: Optional[Decimal] = Field(default=None, sa_column=Column(DECIMAL_18_6, nullable=True))
    mfe_pct: Optional[Decimal] = Field(default=None, sa_column=Column(DECIMAL_18_6, nullable=True))
    mae: Optional[Decimal] = Field(default=None, sa_column=Column(DECIMAL_18_6, nullable=True))
    mae_pct: Optional[Decimal] = Field(default=None, sa_column=Column(DECIMAL_18_6, nullable=True))
    cumulative_pnl: Optional[Decimal] = Field(
        default=None, sa_column=Column(DECIMAL_18_6, nullable=True)
    )
    cumulative_return_pct: Optional[Decimal] = Field(
        default=None, sa_column=Column(DECIMAL_18_6, nullable=True)
    )
    duration_bars: Optional[int] = None
    duration_minutes: Optional[int] = None
    entry_signal: Optional[str] = None
    exit_signal: Optional[str] = None
    entry_comment: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    exit_comment: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    feature_snapshot_json: str = Field(default="{}", sa_column=Column(Text, nullable=False))
    raw_entry_row_json: str = Field(default="{}", sa_column=Column(Text, nullable=False))
    raw_exit_row_json: str = Field(default="{}", sa_column=Column(Text, nullable=False))
    created_at: datetime = Field(default_factory=datetime.utcnow)


class StrategyRunMetrics(SQLModel, table=True):
    """Versioned, recalculable summary derived from StrategyRunTrade rows."""

    __tablename__ = "strategy_run_metrics"

    run_id: uuid.UUID = Field(primary_key=True, foreign_key="strategy_run.id")
    calculation_version: str
    calculated_at: datetime = Field(default_factory=datetime.utcnow)
    trade_count: int = 0
    winning_trades: int = 0
    losing_trades: int = 0
    win_rate: Optional[Decimal] = Field(default=None, sa_column=Column(DECIMAL_18_6, nullable=True))
    average_winner: Optional[Decimal] = Field(default=None, sa_column=Column(DECIMAL_18_6, nullable=True))
    average_loser: Optional[Decimal] = Field(default=None, sa_column=Column(DECIMAL_18_6, nullable=True))
    payoff_ratio: Optional[Decimal] = Field(default=None, sa_column=Column(DECIMAL_18_6, nullable=True))
    expectancy: Optional[Decimal] = Field(default=None, sa_column=Column(DECIMAL_18_6, nullable=True))
    profit_factor: Optional[Decimal] = Field(default=None, sa_column=Column(DECIMAL_18_6, nullable=True))
    total_net_pnl: Optional[Decimal] = Field(default=None, sa_column=Column(DECIMAL_18_6, nullable=True))
    net_return_pct: Optional[Decimal] = Field(default=None, sa_column=Column(DECIMAL_18_6, nullable=True))
    max_drawdown: Optional[Decimal] = Field(default=None, sa_column=Column(DECIMAL_18_6, nullable=True))
    max_drawdown_pct: Optional[Decimal] = Field(default=None, sa_column=Column(DECIMAL_18_6, nullable=True))
    average_mfe: Optional[Decimal] = Field(default=None, sa_column=Column(DECIMAL_18_6, nullable=True))
    median_mfe: Optional[Decimal] = Field(default=None, sa_column=Column(DECIMAL_18_6, nullable=True))
    average_mae: Optional[Decimal] = Field(default=None, sa_column=Column(DECIMAL_18_6, nullable=True))
    median_mae: Optional[Decimal] = Field(default=None, sa_column=Column(DECIMAL_18_6, nullable=True))
    average_holding_minutes: Optional[Decimal] = Field(
        default=None, sa_column=Column(DECIMAL_18_6, nullable=True)
    )
    top_1_profit_contribution_pct: Optional[Decimal] = Field(
        default=None, sa_column=Column(DECIMAL_18_6, nullable=True)
    )
    top_3_profit_contribution_pct: Optional[Decimal] = Field(
        default=None, sa_column=Column(DECIMAL_18_6, nullable=True)
    )
    top_5_profit_contribution_pct: Optional[Decimal] = Field(
        default=None, sa_column=Column(DECIMAL_18_6, nullable=True)
    )
    long_summary_json: str = Field(default="{}", sa_column=Column(Text, nullable=False))
    short_summary_json: str = Field(default="{}", sa_column=Column(Text, nullable=False))
    time_bucket_summary_json: str = Field(default="{}", sa_column=Column(Text, nullable=False))
    coverage_json: str = Field(default="{}", sa_column=Column(Text, nullable=False))
    equity_curve_json: str = Field(default="[]", sa_column=Column(Text, nullable=False))
    drawdown_curve_json: str = Field(default="[]", sa_column=Column(Text, nullable=False))
    findings_json: str = Field(default="[]", sa_column=Column(Text, nullable=False))


class StrategyExperiment(SQLModel, table=True):
    """Lightweight record of a controlled baseline/challenger hypothesis."""

    __tablename__ = "strategy_experiment"
    __table_args__ = (
        CheckConstraint(
            "status IN ('proposed', 'running', 'passed', 'failed', 'inconclusive', 'deployed')",
            name="ck_strategy_experiment_status",
        ),
    )

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    strategy_definition_id: uuid.UUID = Field(
        foreign_key="strategy_definition.id", index=True
    )
    baseline_version_id: Optional[uuid.UUID] = Field(
        default=None, foreign_key="strategy_version.id", index=True
    )
    challenger_version_id: Optional[uuid.UUID] = Field(
        default=None, foreign_key="strategy_version.id", index=True
    )
    baseline_run_id: Optional[uuid.UUID] = Field(
        default=None, foreign_key="strategy_run.id", index=True
    )
    challenger_run_id: Optional[uuid.UUID] = Field(
        default=None, foreign_key="strategy_run.id", index=True
    )
    title: str
    hypothesis: str = Field(sa_column=Column(Text, nullable=False))
    variable_changed: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    expected_effect: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    training_start: Optional[date] = None
    training_end: Optional[date] = None
    validation_start: Optional[date] = None
    validation_end: Optional[date] = None
    test_start: Optional[date] = None
    test_end: Optional[date] = None
    status: str = Field(default="proposed", index=True)
    conclusion: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    metrics_snapshot_json: str = Field(default="{}", sa_column=Column(Text, nullable=False))
    created_at: datetime = Field(default_factory=datetime.utcnow)
    updated_at: datetime = Field(default_factory=datetime.utcnow)


class JobRun(SQLModel, table=True):
    """Durable status for import, enrichment, and path computation jobs."""
    __tablename__ = "job_run"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    job_type: str = Field(index=True)
    status: str = Field(default="queued", index=True)  # queued|running|succeeded|failed
    owner_id: Optional[str] = None
    owner_host: Optional[str] = None
    owner_lock_dir: Optional[str] = None
    params_json: str = Field(default="{}", sa_column=Column(Text, nullable=False))
    total: int = 0
    done: int = 0
    current: Optional[str] = None
    enriched: int = 0
    phase: Optional[str] = None
    wait_provider: Optional[str] = None
    wait_reason: Optional[str] = None
    wait_until: Optional[datetime] = None
    error: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    created_at: datetime = Field(default_factory=datetime.utcnow)
    started_at: Optional[datetime] = None
    finished_at: Optional[datetime] = None
    updated_at: datetime = Field(default_factory=datetime.utcnow)


class TradeFill(SQLModel, table=True):
    __tablename__ = "tradefill"
    trade_id: uuid.UUID = Field(primary_key=True, foreign_key="trade.id")
    fill_id: uuid.UUID = Field(primary_key=True, foreign_key="fill.id")
    role: str  # "entry" | "exit"

    trade: Optional[Trade] = Relationship(back_populates="trade_fills")
    fill: Optional[Fill] = Relationship(back_populates="trade_fills")


class Tag(SQLModel, table=True):
    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    name: str
    source: str  # "manual" | "auto" | "ai"

    trade_tags: list["TradeTag"] = Relationship(back_populates="tag")


class TradeTag(SQLModel, table=True):
    __tablename__ = "tradetag"
    trade_id: uuid.UUID = Field(primary_key=True, foreign_key="trade.id")
    tag_id: uuid.UUID = Field(primary_key=True, foreign_key="tag.id")

    trade: Optional[Trade] = Relationship(back_populates="trade_tags")
    tag: Optional[Tag] = Relationship(back_populates="trade_tags")


class FillMarketContext(SQLModel, table=True):
    """Alpaca-derived market context for a single fill. One row per fill."""
    __tablename__ = "fill_market_context"

    fill_id: uuid.UUID = Field(primary_key=True, foreign_key="fill.id")
    data_source: str                        # alpaca_iex | alpaca_sip
    fetched_at: datetime
    calculation_version: Optional[str] = None
    entry_context_as_of: Optional[datetime] = None  # last completed minute end, NY wall time

    # Underlying price at fill time (from minute bars)
    entry_underlying_price: Optional[float] = None
    entry_vwap: Optional[float] = None      # cumulative RTH VWAP at fill time
    entry_vs_vwap_pct: Optional[float] = None
    entry_volume: Optional[int] = None      # volume of the fill's minute bar
    cumulative_volume_at_entry: Optional[int] = None
    avg_daily_volume_20: Optional[float] = None
    simple_relative_volume: Optional[float] = None

    # Daily indicators (from daily bars, locally computed)
    entry_sma_20: Optional[float] = None
    entry_sma_50: Optional[float] = None
    entry_ema_9: Optional[float] = None
    entry_ema_20: Optional[float] = None
    entry_rsi_14: Optional[float] = None
    entry_macd: Optional[float] = None
    entry_macd_signal: Optional[float] = None
    entry_macd_histogram: Optional[float] = None
    entry_atr_14: Optional[float] = None
    entry_vs_ema9_pct: Optional[float] = None
    entry_vs_ema20_pct: Optional[float] = None

    # Intraday structure (from minute bars)
    entry_day_high_so_far: Optional[float] = None
    entry_day_low_so_far: Optional[float] = None
    entry_day_range_used_pct: Optional[float] = None
    entry_distance_from_day_high_pct: Optional[float] = None
    entry_distance_from_day_low_pct: Optional[float] = None
    premarket_high: Optional[float] = None
    premarket_low: Optional[float] = None
    entry_distance_from_premarket_high_pct: Optional[float] = None
    entry_distance_from_premarket_low_pct: Optional[float] = None
    opening_range_5m_high: Optional[float] = None
    opening_range_5m_low: Optional[float] = None
    opening_range_15m_high: Optional[float] = None
    opening_range_15m_low: Optional[float] = None
    entry_distance_from_or5_high_pct: Optional[float] = None
    entry_distance_from_or5_low_pct: Optional[float] = None
    entry_distance_from_or15_high_pct: Optional[float] = None
    entry_distance_from_or15_low_pct: Optional[float] = None
    previous_day_high: Optional[float] = None
    previous_day_low: Optional[float] = None
    previous_day_close: Optional[float] = None
    entry_distance_from_prev_high_pct: Optional[float] = None
    entry_distance_from_prev_low_pct: Optional[float] = None
    entry_gap_pct: Optional[float] = None

    # Behavioral flags: 0/1 int (None = could not compute)
    is_chase_entry: Optional[int] = None
    chase_score: Optional[float] = None       # 0-100 continuous chase intensity
    is_trend_aligned: Optional[int] = None
    is_late_move: Optional[int] = None
    is_above_vwap: Optional[int] = None       # price on correct side of VWAP at entry
    is_vwap_reclaim: Optional[int] = None     # true reclaim: prev bar below, entry bar above
    is_opening_range_breakout: Optional[int] = None
    is_premarket_breakout: Optional[int] = None
    is_near_resistance_on_call_entry: Optional[int] = None
    is_near_support_on_put_entry: Optional[int] = None
    is_overnight: Optional[int] = None
    entry_time_bucket: Optional[str] = None   # premarket|open|mid|close|afterhours
    dte_bucket: Optional[str] = None          # 0dte|1-3dte|4-7dte|8-21dte|22+dte
    setup_quality_score: Optional[float] = None  # 0-100 aggregate setup quality

    # Relative volume (time-adjusted, uses cached minute bars only)
    rvol_time_adjusted: Optional[float] = None

    # Option moneyness at entry
    moneyness_pct: Optional[float] = None     # (underlying - strike) / strike * 100 for calls, inverted for puts
    is_itm: Optional[int] = None              # 1 if in the money at entry
    is_otm: Optional[int] = None              # 1 if out of the money at entry

    # Trader-state sequence metrics at fill time, derived from the journal's
    # own fill/trade history (no external data). Same-day, same-account scope.
    entries_today_before: Optional[int] = None       # entry fills earlier the same day
    trades_closed_today_before: Optional[int] = None # trades already closed that day
    realized_pnl_today_before: Optional[float] = None  # sum of those trades' PnL
    loss_streak_today_before: Optional[int] = None   # consecutive losses ending at last close
    minutes_since_last_exit: Optional[int] = None    # since last same-day trade close
    open_positions_count: Optional[int] = None       # other trades open at fill time
    is_reentry_after_loss: Optional[int] = None      # same ticker lost within prior 60m


class TradePathMetrics(SQLModel, table=True):
    """Underlying and option path metrics for a closed trade. One row per trade."""
    __tablename__ = "trade_path_metrics"

    trade_id: uuid.UUID = Field(primary_key=True, foreign_key="trade.id")
    data_source: str
    fetched_at: datetime
    calculation_version: Optional[str] = None
    market_inputs_fingerprint: Optional[str] = None
    option_path_quality: Optional[str] = None
    option_peak_total_pnl: Optional[float] = Field(default=None, sa_column=Column(DECIMAL_18_6, nullable=True))

    hold_duration_bucket: Optional[str] = None  # scalp|intraday|swing|multi-day
    exit_time_bucket: Optional[str] = None       # premarket|open|mid|close|afterhours

    # Underlying path (Phase 1/3)
    underlying_mfe_pct: Optional[float] = None
    underlying_mae_pct: Optional[float] = None
    time_to_underlying_mfe_minutes: Optional[int] = None
    time_to_underlying_mae_minutes: Optional[int] = None
    underlying_exit_efficiency: Optional[float] = None
    underlying_giveback_pct: Optional[float] = None
    moved_in_favor_first: Optional[int] = None   # 1 if MFE reached before MAE

    # Post-exit continuation: how much did price move after exit?
    post_exit_mfe_15m: Optional[float] = None    # max favorable % move in 15m after exit
    post_exit_mfe_30m: Optional[float] = None    # max favorable % move in 30m after exit
    post_exit_mfe_60m: Optional[float] = None    # max favorable % move in 60m after exit
    time_to_post_exit_high_minutes: Optional[int] = None  # mins to the post-exit extreme

    # Option path (Phase 3 — all nullable until then)
    option_mfe_pct: Optional[float] = None
    option_mae_pct: Optional[float] = None
    option_max_price_seen: Optional[float] = None
    option_min_price_seen: Optional[float] = None
    time_to_option_mfe_minutes: Optional[int] = None
    option_exit_efficiency: Optional[float] = None
    option_giveback_pct: Optional[float] = None
    option_peak_unrealized_pnl: Optional[float] = Field(default=None, sa_column=Column(DECIMAL_18_6, nullable=True))
    option_worst_unrealized_pnl: Optional[float] = Field(default=None, sa_column=Column(DECIMAL_18_6, nullable=True))
    option_giveback_from_peak: Optional[float] = Field(default=None, sa_column=Column(DECIMAL_18_6, nullable=True))

    # ATR-normalized excursions: MFE/MAE as multiples of the entry-day ATR%
    # (ATR from the last completed daily bar / entry price), so a 1% move on a
    # quiet mega-cap and a volatile small-cap are comparable.
    mfe_atr_multiple: Optional[float] = None
    mae_atr_multiple: Optional[float] = None

    # First-order greeks PnL attribution (options only, dollars, position-signed):
    # realized_pnl ≈ delta + gamma + theta + vega + residual. Computed from the
    # entry fill's Black-Scholes greeks and entry/exit IV; residual absorbs
    # higher-order terms, intraday path effects, and spread/slippage.
    attr_delta_pnl: Optional[float] = Field(default=None, sa_column=Column(DECIMAL_18_6, nullable=True))
    attr_gamma_pnl: Optional[float] = Field(default=None, sa_column=Column(DECIMAL_18_6, nullable=True))
    attr_theta_pnl: Optional[float] = Field(default=None, sa_column=Column(DECIMAL_18_6, nullable=True))
    attr_vega_pnl: Optional[float] = Field(default=None, sa_column=Column(DECIMAL_18_6, nullable=True))
    attr_residual_pnl: Optional[float] = Field(default=None, sa_column=Column(DECIMAL_18_6, nullable=True))
    entry_iv: Optional[float] = None          # BS implied vol at entry fill (decimal)
    exit_iv: Optional[float] = None           # BS implied vol at last exit fill (decimal)

    # Hash of the trade's inputs (status + fills) when these metrics were
    # computed. A rebuild reuses this row only when the rebuilt trade's
    # fingerprint still matches; otherwise the row is dropped and recomputed.
    inputs_fingerprint: Optional[str] = Field(default=None, index=True)


class WebullRawEvent(SQLModel, table=True):
    """
    Raw Webull trade-event payload, stored before any normalization attempt.

    The envelope `id` from Webull is the natural idempotency key — repeated
    deliveries hit the primary key and are short-circuited. Normalization
    (Fill creation) only runs after the raw save succeeds.
    """
    __tablename__ = "webull_raw_event"

    event_id: str = Field(primary_key=True)                    # envelope "id"
    event_type: str = Field(index=True)                        # "TRADE" | other
    scene_type: Optional[str] = Field(default=None, index=True)  # "FILLED" | "FINAL_FILLED" | other
    order_status: Optional[str] = None                         # e.g. "PARTIAL_FILLED"
    account_id: Optional[str] = Field(default=None, index=True)
    client_order_id: Optional[str] = Field(default=None, index=True)
    symbol: Optional[str] = None
    category: Optional[str] = None                             # "US_STOCK" | "US_OPTION" | ...
    received_at: datetime = Field(default_factory=datetime.utcnow, index=True)
    filled_time: Optional[datetime] = None
    payload_json: str = Field(sa_column=Column(Text, nullable=False))

    # Set True once we've routed the event (either normalized into a Fill,
    # or explicitly decided it does not need to become a Fill).
    normalized: bool = Field(default=False, index=True)
    fill_id: Optional[uuid.UUID] = Field(default=None, foreign_key="fill.id")
    normalize_error: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    normalize_reason: Optional[str] = None                     # "fill" | "non_trade" | "non_execution" | "duplicate" | "error"


class TradingViewAlert(SQLModel, table=True):
    """One immutable TradingView delivery plus its best-effort analysis state.

    Live signals are an isolated decision-support domain: this model has no
    relationship to journal fills/trades or Strategy Lab simulations. The
    canonical ``alert_id`` is the idempotency key; duplicate/collision
    classification belongs in the persistence service, not in extra database
    uniqueness constraints.
    """

    __tablename__ = "tradingview_alert"
    __table_args__ = (
        CheckConstraint(
            "contract_version >= 1",
            name="ck_tradingview_alert_contract_version",
        ),
        CheckConstraint(
            "side IN ('long', 'short')",
            name="ck_tradingview_alert_side",
        ),
        CheckConstraint(
            "CAST(price AS NUMERIC) > 0",
            name="ck_tradingview_alert_price_positive",
        ),
        CheckConstraint(
            "analysis_attempts >= 0",
            name="ck_tradingview_alert_analysis_attempts",
        ),
        CheckConstraint(
            "analysis_status IN ('pending', 'running', 'done', 'skipped', 'error')",
            name="ck_tradingview_alert_analysis_status",
        ),
        CheckConstraint(
            "verdict IS NULL OR verdict IN "
            "('no_trade', 'wait', 'long_scalp', 'short_scalp')",
            name="ck_tradingview_alert_verdict",
        ),
        CheckConstraint(
            "confidence IS NULL OR confidence IN ('low', 'medium', 'high')",
            name="ck_tradingview_alert_confidence",
        ),
        CheckConstraint(
            "length(content_sha256) = 64",
            name="ck_tradingview_alert_content_sha256",
        ),
        CheckConstraint(
            "length(raw_payload_sha256) = 64",
            name="ck_tradingview_alert_raw_payload_sha256",
        ),
        CheckConstraint(
            "contract_version <> 1 OR "
            "(bar_time_ms >= 946684800000 AND bar_time_ms < 4102444800000)",
            name="ck_tradingview_alert_v1_bar_time",
        ),
        CheckConstraint(
            "contract_version <> 1 OR "
            "(length(alert_id) <= 200 "
            "AND length(indicator_version) <= 32 "
            "AND length(symbol) <= 32 "
            "AND length(timeframe) <= 16 "
            "AND length(setup) <= 64)",
            name="ck_tradingview_alert_v1_text_bounds",
        ),
        Index("ix_tradingview_alert_received_at", "received_at"),
        Index("ix_tradingview_alert_bar_time", "bar_time"),
        Index(
            "ix_tradingview_alert_symbol_received_at",
            "symbol",
            "received_at",
        ),
        Index(
            "ix_tradingview_alert_setup_received_at",
            "setup",
            "received_at",
        ),
        Index(
            "ix_tradingview_alert_analysis_status_updated_at",
            "analysis_status",
            "updated_at",
        ),
    )

    alert_id: str = Field(
        sa_column=Column(String(200), primary_key=True, nullable=False)
    )
    contract_version: int
    parser_revision: str = Field(
        sa_column=Column(String(64), nullable=False)
    )
    indicator_version: str = Field(
        sa_column=Column(String(32), nullable=False)
    )
    content_sha256: str = Field(
        sa_column=Column(String(64), nullable=False)
    )
    raw_payload_sha256: str = Field(
        sa_column=Column(String(64), nullable=False)
    )

    symbol: str = Field(sa_column=Column(String(32), nullable=False))
    timeframe: str = Field(sa_column=Column(String(16), nullable=False))
    setup: str = Field(sa_column=Column(String(64), nullable=False))
    side: str = Field(sa_column=Column(String(5), nullable=False))
    price: Decimal = Field(sa_column=Column(TRADINGVIEW_PRICE, nullable=False))
    bar_time_ms: int = Field(sa_column=Column(BigInteger, nullable=False))
    # UTC-naive by repository convention; bar_time_ms remains authoritative.
    bar_time: datetime = Field(sa_column=Column(DateTime, nullable=False))

    received_at: datetime = Field(
        default_factory=utc_now_naive,
        sa_column=Column(DateTime, nullable=False),
    )
    updated_at: datetime = Field(
        default_factory=utc_now_naive,
        sa_column=Column(DateTime, nullable=False),
    )

    # Exact decoded UTF-8 body is immutable audit evidence. Normalized fields
    # above drive reads and analysis; this is never fed to a future generic
    # parser.
    payload_json: str = Field(sa_column=Column(Text, nullable=False))
    levels_json: str = Field(default="{}", sa_column=Column(Text, nullable=False))
    context_json: str = Field(default="{}", sa_column=Column(Text, nullable=False))

    analysis_status: str = "pending"
    analysis_attempts: int = 0
    analysis_started_at: Optional[datetime] = None
    analysis_completed_at: Optional[datetime] = None
    # Deliberately separate from wire contract and Pine indicator versions.
    scorer_revision: Optional[str] = Field(
        default=None,
        sa_column=Column(String(64), nullable=True),
    )
    verdict: Optional[str] = Field(
        default=None,
        sa_column=Column(String(32), nullable=True),
    )
    confidence: Optional[str] = Field(
        default=None,
        sa_column=Column(String(16), nullable=True),
    )
    assessment_json: Optional[str] = Field(
        default=None,
        sa_column=Column(Text, nullable=True),
    )
    analysis_error_code: Optional[str] = Field(
        default=None,
        sa_column=Column(String(64), nullable=True),
    )
    analysis_error: Optional[str] = Field(
        default=None,
        sa_column=Column(Text, nullable=True),
    )


class AccessPrincipal(SQLModel, table=True):
    __tablename__ = "access_principal"
    id: str = Field(primary_key=True)
    key_hash: Optional[str] = None
    enabled: bool = True
    version: int = 1
    grants_json: str = Field(default="{}", sa_column=Column(Text, nullable=False))
    created_at: datetime = Field(default_factory=utc_now_naive)
    credential_expires_at: Optional[datetime] = None


class AccessSession(SQLModel, table=True):
    __tablename__ = "access_session"
    digest: str = Field(primary_key=True)
    principal_id: Optional[str] = Field(default=None, foreign_key="access_principal.id")
    version: int = 0
    audience: str
    csrf: str
    created_at: datetime = Field(default_factory=utc_now_naive)
    last_seen_at: datetime = Field(default_factory=utc_now_naive)
    expires_at: datetime


class AccessLoginLimit(SQLModel, table=True):
    __tablename__ = "access_login_limit"
    id: str = Field(primary_key=True)
    attempts: int = 0
    window_at: datetime = Field(default_factory=utc_now_naive)
    blocked_until: Optional[datetime] = None


class AccessAudit(SQLModel, table=True):
    __tablename__ = "access_audit"
    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    principal_id: Optional[str] = None
    operation: str
    resource: Optional[str] = None
    outcome: str
    request_id: str
    created_at: datetime = Field(default_factory=utc_now_naive, index=True)


# Loader options for bulk Fill queries: skip the legacy raw-email payload
# columns (write-only history; nothing reads them back). Keeps multi-KB email
# bodies per row off the wire — metered egress on hosted Postgres. Every
# multi-row `select(Fill)` should pass `.options(*FILL_LIGHT)`.
# Defined last: touching Fill's instrumented attributes configures the mappers,
# which requires every related model above to exist already.
FILL_LIGHT = (defer(Fill.email_subject), defer(Fill.email_body_text))
TRADE_LIGHT = (defer(Trade.ai_review),)
STRATEGY_VERSION_LIGHT = (defer(StrategyVersion.pine_source),)
STRATEGY_RUN_LIGHT = (
    defer(StrategyRun.source_csv_text),
    defer(StrategyRun.source_headers_json),
    defer(StrategyRun.source_mapping_json),
    defer(StrategyRun.source_warnings_json),
    defer(StrategyRun.notes),
)
STRATEGY_RUN_DETAIL_LIGHT = (
    defer(StrategyRun.source_csv_text),
    defer(StrategyRun.source_headers_json),
    defer(StrategyRun.source_mapping_json),
    defer(StrategyRun.source_warnings_json),
)
STRATEGY_RUN_TRADE_LIGHT = (
    defer(StrategyRunTrade.entry_comment),
    defer(StrategyRunTrade.exit_comment),
    defer(StrategyRunTrade.feature_snapshot_json),
    defer(StrategyRunTrade.raw_entry_row_json),
    defer(StrategyRunTrade.raw_exit_row_json),
)
TRADINGVIEW_ALERT_LIGHT = (
    defer(TradingViewAlert.payload_json),
    defer(TradingViewAlert.levels_json),
    defer(TradingViewAlert.context_json),
    defer(TradingViewAlert.assessment_json),
    defer(TradingViewAlert.analysis_error),
)


class PracticeRun(SQLModel, table=True):
    """A3 session identity; revisions never replace the canonical cohort."""
    __tablename__ = "practice_run"
    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    session_key: str = Field(unique=True)
    day: date = Field(index=True)
    revision: int = 0
    parent_id: Optional[uuid.UUID] = Field(default=None, foreign_key="practice_run.id")
    job_id: uuid.UUID = Field(foreign_key="job_run.id")
    mode: str
    comparison: str
    status: str = "queued"
    result: Optional[str] = None
    late: bool = False
    deadline: datetime
    created_at: datetime = Field(default_factory=datetime.utcnow)
    finished_at: Optional[datetime] = None
    policy_version: str
    policy_hash: str
    calendar_json: str = Field(default="{}", sa_column=Column(Text, nullable=False))
    brief_json: str = Field(default="[]", sa_column=Column(Text, nullable=False))
    timings_json: str = Field(default="{}", sa_column=Column(Text, nullable=False))
    error: Optional[str] = None


class PracticeOpportunity(SQLModel, table=True):
    __tablename__ = "practice_opportunity"
    __table_args__ = (UniqueConstraint("run_id", "symbol", name="uq_practice_opportunity_symbol"),)
    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    run_id: uuid.UUID = Field(foreign_key="practice_run.id", index=True)
    symbol: str
    context_id: Optional[uuid.UUID] = Field(default=None, foreign_key="decision_context.id")
    revealed_at: Optional[datetime] = None
    benchmark_json: str = Field(default="{}", sa_column=Column(Text, nullable=False))
    feedback_json: str = Field(default='{"rating":"unrated","phone_received":null}', sa_column=Column(Text, nullable=False))


class PracticeAgentCall(SQLModel, table=True):
    """One reserved paid attempt per ET day, including uncertain completions."""
    __tablename__ = "practice_agent_call"
    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    day: date = Field(unique=True)
    run_id: uuid.UUID = Field(foreign_key="practice_run.id", unique=True)
    status: str = "reserved"
    model: str
    prompt_version: str
    payload_json: str = Field(sa_column=Column(Text, nullable=False))
    output_json: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    config_json: str = Field(sa_column=Column(Text, nullable=False))
    usage_json: Optional[str] = None
    cost_usd: Optional[float] = None
    started_at: datetime = Field(default_factory=datetime.utcnow)
    finished_at: Optional[datetime] = None
    error: Optional[str] = None


class ScannerCandidate(SQLModel, table=True):
    """One setup the scanner found (S1, ``docs/agent/setup-scanner-contract.md``).

    Frozen at detection and never rewritten. The unique (version, symbol, setup,
    bar end) keeps a restart or a second pass from recording the same bar twice.
    ``contract_json`` is null when no contract met the choice rule."""

    __tablename__ = "scanner_candidate"
    __table_args__ = (
        UniqueConstraint("scanner_version", "symbol", "setup", "bar_end", name="uq_scanner_candidate_bar"),
    )

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    scanner_version: str
    params_hash: str
    session_date: date = Field(index=True)
    symbol: str
    setup: str  # fade | orb
    direction: str  # long | short
    bar_start: datetime  # UTC, the 5-minute bar that confirmed the setup
    bar_end: datetime
    detected_at: datetime  # UTC, when this server saved it
    expires_at: datetime
    stop: float
    target: float
    flags_json: str = Field(default="[]", sa_column=Column(Text, nullable=False))
    facts_json: str = Field(sa_column=Column(Text, nullable=False))
    contract_json: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    source: str


class ScannerEvent(SQLModel, table=True):
    """One append-only rules-only paper event for a scanner candidate.

    The trade's state is always the fold of these rows; the unique (candidate,
    key) pair keeps a retry or restart from recording a fact twice."""

    __tablename__ = "scanner_event"
    __table_args__ = (UniqueConstraint("candidate_id", "key", name="uq_scanner_event_key"),)

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    candidate_id: uuid.UUID = Field(foreign_key="scanner_candidate.id", index=True)
    key: str
    event_type: str  # entry | exit_intent | exit | unresolved
    effective_at: datetime  # UTC: the quote or market moment the event is about
    recorded_at: datetime  # UTC: when this server stored it
    data_json: str = Field(sa_column=Column(Text, nullable=False))


class ShadowBookDecision(SQLModel, table=True):
    """One shadow-book decision on one Radar event (``engine/shadow_book.py``): the copilot's own paper book, never
    the owner's. The unique ``radar_event_id`` is the one-decision-per-event guard, claimed (``deciding``) before the
    turn starts, so a restart never decides an event twice. ``plan_json`` is the frozen plan; the position's economics
    are the fold of its ``ShadowBookEvent`` rows. Additive; nothing here touches fills, trades, accounts or alerts."""

    __tablename__ = "shadow_book_decision"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    radar_event_id: str = Field(unique=True)
    session_date: date = Field(index=True)  # New York trading day
    symbol: Optional[str] = None  # the plan's symbol, else the event's first
    event_json: str = Field(sa_column=Column(Text, nullable=False))  # the Radar event as the turn saw it
    status: str  # deciding | plan | skip | error | not_decided | filtered
    reason: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))  # skip, error or not-decided reason
    plan_json: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    model: Optional[str] = None
    claimed_at: datetime = Field(default_factory=utc_now_naive)  # UTC
    decided_at: Optional[datetime] = None  # UTC: when the answer was stored, the entry's decision time


class ShadowBookEvent(SQLModel, table=True):
    """One append-only paper fact for a shadow-book plan: entry, exit_intent, exit or unresolved. The position is the
    fold of these rows; the unique (decision, event_type) pair keeps a retry or restart from recording a fact twice."""

    __tablename__ = "shadow_book_event"
    __table_args__ = (UniqueConstraint("decision_id", "event_type", name="uq_shadow_book_event_type"),)

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    decision_id: uuid.UUID = Field(foreign_key="shadow_book_decision.id", index=True)
    event_type: str  # entry | exit_intent | exit | unresolved
    effective_at: datetime  # UTC: the quote or market moment the event is about
    recorded_at: datetime  # UTC: when this server stored it
    data_json: str = Field(sa_column=Column(Text, nullable=False))


class PaperRun(SQLModel, table=True):
    """One run of the owner's own paper account (``engine/paper_book.py``): its starting cash and when it started. A
    reset adds a new run; the newest is the current one and every older run keeps its history. Insert-only. Separate
    from fills, trades, accounts and the copilot's shadow book."""

    __tablename__ = "paper_run"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    starting_cash: float
    started_at: datetime = Field(default_factory=utc_now_naive, index=True)  # UTC
    # ``live`` (the paper account, ``paper_book``) or ``replay`` (one practice run on a past day, ``paper_replay``):
    # the two never mix. ``replay_day`` is the New York day a replay run plays.
    kind: str = Field(default="live", sa_column_kwargs={"server_default": "live"})
    replay_day: date | None = None


class PaperEvent(SQLModel, table=True):
    """One append-only fact of the owner's paper book: a position opened, closed (in part or whole) or settled at
    expiry. A position is the fold of its rows; ``order_key`` (the order's own key, or ``expire:<position>``) is unique,
    so a double tap or a second settle never records a fact twice. Never touches fills, trades, accounts or P&L."""

    __tablename__ = "paper_event"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    run_id: uuid.UUID = Field(foreign_key="paper_run.id", index=True)
    position_id: uuid.UUID = Field(index=True)
    kind: str  # open | close | expire; the orders' and switches' own: order | cancel | lapse | auto | touch | trigger | levels | cut
    order_key: str = Field(unique=True)
    effective_at: datetime  # UTC: the quote (or the expiry's close) the fill priced from
    recorded_at: datetime = Field(default_factory=utc_now_naive)  # UTC
    data_json: str = Field(sa_column=Column(Text, nullable=False))


class PaperEquity(SQLModel, table=True):
    """The paper account's value once a minute in the regular session (``engine/paper_equity.py``): cash plus every open
    position at the prices the paper runner judged with, for the Paper home's portfolio graph. ``equity`` is None when a
    held leg had no price (never a zero); ``prices_at`` is the oldest of those prices' times. Insert-only, one row per
    run and minute (the recorder checks the minute; the constraint stops an exact twin); never touches fills, trades, accounts or P&L."""

    __tablename__ = "paper_equity"
    __table_args__ = (UniqueConstraint("run_id", "at", name="uq_paper_equity_minute"),)

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    run_id: uuid.UUID = Field(foreign_key="paper_run.id", index=True)
    at: datetime  # UTC: when the minute's point was taken
    equity: float | None = None
    cash: float
    prices_at: datetime | None = None  # UTC
    open_positions: int = 0


class TradingRuleRecord(SQLModel, table=True):
    """His own trading rules and the checklists of real orders he copied (``engine/trading_rules.py``). Insert-only:
    ``kind`` ``rules`` is one saved list (the newest is the list); ``ticket`` is one real order's checklist, kept when he
    copied it from the Ticket, keyed to its saved plan (``investigation_id``); ``goals`` is one saved list of his weekly
    goals (``engine/weekly_goals.py``; the newest is the list). A paper entry's checklist lives in its own paper event
    instead. Never touches fills, trades, accounts or P&L."""

    __tablename__ = "trading_rule_record"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    kind: str = Field(index=True)  # rules | ticket | goals
    record_key: str = Field(unique=True)
    investigation_id: Optional[str] = Field(default=None, index=True)
    recorded_at: datetime = Field(default_factory=utc_now_naive, index=True)  # UTC
    data_json: str = Field(sa_column=Column(Text, nullable=False))


class DeskUseDay(SQLModel, table=True):
    """How much he used each piece of the copilot desk on one New York day, on one device size (``engine/desk_use.py``):
    opens, taps and seconds on screen (15-second buckets), summed per day. Only piece ids from the desk's own catalog
    (``frontend/lib/deskUse.ts``): no keystrokes, no message text, no tickers. Stays in this database; never touches
    fills, trades, accounts or P&L."""

    __tablename__ = "desk_use_day"
    __table_args__ = (UniqueConstraint("day", "size", "piece", name="uq_desk_use_day_piece"),)

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    day: date = Field(index=True)  # New York
    size: str  # desk | phone
    piece: str
    opens: int = Field(default=0)
    taps: int = Field(default=0)
    seen_s: int = Field(default=0)
    updated_at: datetime = Field(default_factory=utc_now_naive)  # UTC


class MarketContextItem(SQLModel, table=True):
    """External market context for the pre-trade check (advisor step 9): each
    tracked symbol's next earnings date and a live VIX quote, from Tradier.

    A current snapshot, not history: each refresh replaces the rows of the kinds
    it read, in one transaction. A kind whose read failed keeps its older rows,
    which carry their own ``fetched_at`` so a reader can tell their age."""

    __tablename__ = "market_context_item"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)  # UUID: the app role has no sequence grants.
    kind: str = Field(index=True)            # "earnings" | "vix"
    symbol: str
    event_date: Optional[date] = None        # earnings: the next report date (New York)
    status: Optional[str] = None             # earnings: "confirmed" | "estimated"
    label: Optional[str] = None              # earnings: the quarter, e.g. "Q3 2026"
    value: Optional[float] = None            # vix: last
    change_pct: Optional[float] = None       # vix: change since the prior close, percent
    observed_at: Optional[datetime] = None   # vix: provider trade time (UTC)
    fetched_at: datetime                     # UTC, when the provider data was read (a cached calendar keeps its age)
    source: str


class CopilotCarry(SQLModel, table=True):
    """The evidence one copilot turn kept for the conversation's next (``app/ai/copilot.py`` § carry): its tool results,
    clipped, as the "Earlier evidence" block. Kept here as well as in the process so a follow-up after a restart or a
    reload reads none of it again; found by its ``carry_id`` (the id the panel sends back) or, after a reload, by the
    conversation's investigation. Rows older than the carry's TTL are pruned on write."""

    __tablename__ = "copilot_carry"

    carry_id: str = Field(primary_key=True, max_length=32)
    investigation_id: Optional[uuid.UUID] = Field(default=None, index=True)
    mode: str = Field(max_length=16)  # live | replay | fixture: evidence never crosses modes
    items_json: str = Field(sa_column=Column(Text, nullable=False))
    saved_at: datetime = Field(default_factory=datetime.utcnow, index=True)


class CopilotInvestigation(SQLModel, table=True):
    """A saved Copilot Lab conversation or background research result
    (docs/copilot-lab.md; app/engine/copilot_investigations.py). Text only: the
    transcript holds role/content pairs, the evidence list holds references
    (tool name, as-of time, provenance kind, which answer used it), never the
    data, and findings hold a research job's cited summary. Links to
    follow-ups, plans or decisions are deliberately absent."""

    __tablename__ = "copilot_investigation"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)  # UUID: the app role has no sequence grants.
    main_day: Optional[date] = Field(default=None, index=True)  # New York calendar day of a Main chat segment
    source: str = Field(default="copilot", index=True)  # "copilot" | "research_job" | "jo"
    title: str
    symbol: Optional[str] = Field(default=None, index=True)
    status: str = Field(default="open")      # "open" | "closed"
    conclusion: Optional[str] = None         # optional one line
    transcript_json: str = Field(sa_column=Column(Text, nullable=False))
    evidence_json: str = Field(sa_column=Column(Text, nullable=False))
    findings_json: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))  # validated Findings
    revision: int = Field(default=1)         # bumped on every save; a stale save is refused
    created_at: datetime = Field(default_factory=datetime.utcnow)
    updated_at: datetime = Field(default_factory=datetime.utcnow, index=True)


class JoRedTeamRequest(SQLModel, table=True):
    """The owner's request that Jo argue against one confirmed copilot plan (docs/agent/dots-integration.md § Jo
    research role). The plan's fields are copied at request time; the copilot's answer text never is. Jo's answer is a
    saved research record (``answer_investigation_id``, source ``jo``) shown on the plan card."""

    __tablename__ = "jo_red_team_request"
    __table_args__ = (UniqueConstraint("investigation_id", "proposal_id"),)

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    investigation_id: str = Field(index=True)  # the plan's thread (the plan id on the Plans board)
    proposal_id: str                            # the confirmed plan card within it
    symbol: str
    direction: str                              # "long" | "short"
    instrument: str                             # "stock" | "calls" | "puts"
    contract: Optional[str] = None
    thesis: str
    entry: str
    invalidation: str
    time_stop: Optional[str] = None
    status: str = Field(default="pending", index=True)  # "pending" | "answered"
    created_at: datetime = Field(default_factory=utc_now_naive)
    answered_at: Optional[datetime] = None
    answer_investigation_id: Optional[uuid.UUID] = None


class JoResearchImport(SQLModel, table=True):
    """One imported Jo research submission, committed with the research record it became, so a re-run of the
    importer after a lost receipt finds it instead of saving it twice."""

    __tablename__ = "jo_research_import"

    submission_key: str = Field(primary_key=True)  # the Check operation key (64 hex)
    kind: str
    investigation_id: uuid.UUID
    request_id: Optional[uuid.UUID] = None
    imported_at: datetime = Field(default_factory=utc_now_naive)


class ResearchJob(SQLModel, table=True):
    """One queued background research job (docs/copilot-lab.md § Research queue;
    app/engine/research_queue.py). The input is a question, a Radar event id or a
    saved investigation to reassess; the result is a saved investigation. The
    dedupe key is unique so a trigger cannot queue the same work twice."""

    __tablename__ = "research_job"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)  # UUID: the app role has no sequence grants.
    kind: str                                   # "question" | "radar_event" | "reassess"
    input_json: str = Field(sa_column=Column(Text, nullable=False))  # {question, symbols} | {event_id} | {investigation_id}
    status: str = Field(default="queued", index=True)  # queued | running | done | failed | cancelled
    dedupe_key: str = Field(sa_column=Column(String, nullable=False, unique=True))
    attempts: int = Field(default=0)
    error: Optional[str] = None                 # last failure, short text
    cost_usd: Optional[float] = None            # summed over attempts
    # One entry per attempt, {at, usd, estimated}: the attempt's budget is charged when it starts and replaced by the
    # real cost once known, so the daily cap counts retries, timeouts, cancels and restarts.
    spend_json: str = Field(default="[]", sa_column=Column(Text, nullable=False))
    # Set when a job finishes done: {material_change, material_reason, status: sent|sending|skipped|failed, reason,
    # investigation_id, day (ET), at, message_id}. At most one phone ping per job (app/engine/research_queue.py).
    notify_json: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    investigation_id: Optional[uuid.UUID] = None  # the saved result
    created_at: datetime = Field(default_factory=datetime.utcnow, index=True)
    next_attempt_at: datetime = Field(default_factory=datetime.utcnow)
    started_at: Optional[datetime] = None
    finished_at: Optional[datetime] = None


class ThesisWatchTrigger(SQLModel, table=True):
    """One thesis-watch trigger (``engine/thesis_watch.py``, docs/copilot-lab.md § Thesis watch): a new headline, a
    move since an investigation's evidence or the prior close, or earnings within two trading days, for a symbol the
    owner has a thesis on. Written once per dedupe key, so a restart never fires it twice; delivery is an outbox on
    the same row (``sending`` before the ping goes out, then ``sent``, ``failed``, ``skipped`` or ``held`` with a reason)."""

    __tablename__ = "thesis_watch_trigger"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)  # UUID: the app role has no sequence grants.
    symbol: str = Field(index=True)
    kind: str  # news | move | earnings
    dedupe_key: str = Field(sa_column=Column(String, nullable=False, unique=True))
    investigation_id: Optional[uuid.UUID] = Field(default=None, index=True)  # the open investigation it re-checks
    memory_id: Optional[uuid.UUID] = None  # the thesis memory, when there is no investigation
    held: bool = Field(default=False)  # the symbol was an open position when it fired
    day: str = Field(index=True)  # New York date it fired on
    fired_at: datetime = Field(default_factory=utc_now_naive)
    text: str  # the ping's body: the headline, the move or the earnings date; third-party text is data only
    detail_json: str = Field(default="{}", sa_column=Column(Text, nullable=False))  # url, pct, reference, basis, date
    path: str  # the deep link the ping opens
    delivery: str = Field(default="skipped", index=True)  # sending | sent | failed | skipped | held (notification policy)
    reason: Optional[str] = None  # why skipped or failed
    message_id: Optional[str] = None  # ntfy's receipt: accepted, not shown
    reassess_job_id: Optional[uuid.UUID] = None  # the research_job queued for it, when the queue is on


class Outcome(SQLModel, table=True):
    """What followed one output of the app (``engine/outcomes.py``, docs/analytics.md § Outcomes): the underlying's
    price 1 hour, 1 trading day and 5 trading days after it, what the owner did in the fills, and the dollars against
    the obvious alternative. Filled in by the sync pipeline (08:00 and 17:00 New York) from stored bars and the journal, no
    model or price provider call; a row with a window still open stays ``complete`` false and is recomputed next run. Additive: one
    row per (``subject_kind``, ``subject_id``), nothing else reads or writes the sources through it."""

    __tablename__ = "outcome"
    __table_args__ = (UniqueConstraint("subject_kind", "subject_id", name="uq_outcome_subject"),)

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)  # UUID: the app role has no sequence grants.
    subject_kind: str = Field(index=True)  # ping | plan | radar_event | research | shadow_decision | companion_update (reserved)
    subject_id: str  # the source row's id (research: "<investigation id>:<symbol>")
    source_kind: Optional[str] = None  # the source's own kind: the ping's kind, the Radar rule, the plan's setup, …
    held: bool = Field(default=False)  # a ping the notification policy held (merged, suppressed, over cap): a control
    symbol: Optional[str] = Field(default=None, index=True)
    trade_id: Optional[uuid.UUID] = None  # the trade when computed (trades are rebuilt)
    anchored_at: datetime = Field(index=True)  # UTC: the output's moment
    reference_price: Optional[float] = None  # the underlying at that moment: the source's own price, else the nearest stored bar
    h1: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))  # JSON {price, pct, high, low, complete}
    d1: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    d5: Optional[str] = Field(default=None, sa_column=Column(Text, nullable=True))
    action: Optional[str] = None  # closed | trimmed | added | held | entered | none | unknown; None while its window is open
    alt_usd: Optional[float] = None  # $ against the obvious alternative (pings: closing at the mark; Radar: one share)
    complete: bool = Field(default=False, index=True)  # every window and the action are final
    computed_at: datetime = Field(default_factory=utc_now_naive)
    version: int = 1



# Company research records share the existing pure model registry.
class ResearchCompany(SQLModel, table=True):
    __tablename__ = "company_research_company"
    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    symbol: str = Field(unique=True, index=True)
    name: str = ""
    cik: str | None = None
    followed: bool = True
    revision: int = 0
    thesis: str = ""
    assumptions_json: str = "[]"
    created_at: datetime = Field(default_factory=utc_now_naive)
    updated_at: datetime = Field(default_factory=utc_now_naive)


class ResearchSnapshot(SQLModel, table=True):
    __tablename__ = "company_research_snapshot"
    __table_args__ = (UniqueConstraint("company_id", "component", "operation_id"),)
    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    company_id: uuid.UUID = Field(index=True)
    component: str
    operation_id: str
    provider: str
    state: str = "ready"
    observed_at: datetime = Field(default_factory=utc_now_naive)
    payload_json: str
    digest: str


class ResearchAssignment(SQLModel, table=True):
    __tablename__ = "company_research_assignment"
    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    company_id: uuid.UUID = Field(index=True)
    question: str
    actor: str = "manual"
    context_json: str
    context_hash: str
    status: str = "queued"
    created_at: datetime = Field(default_factory=utc_now_naive)
    expires_at: datetime


class ResearchFinding(SQLModel, table=True):
    __tablename__ = "company_research_finding"
    __table_args__ = (UniqueConstraint("assignment_id", "operation_id"),)
    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    company_id: uuid.UUID = Field(index=True)
    assignment_id: uuid.UUID
    operation_id: str
    actor: str
    payload_json: str
    digest: str
    disposition: str = "proposed"
    created_at: datetime = Field(default_factory=utc_now_naive)


class RobinhoodExecution(SQLModel, table=True):
    """One execution Robinhood's order history reported (``engine/robinhood_fills.py``, docs/robinhood-order-fills.md).
    The source fact, recorded once per Robinhood execution id: polling twice, a restart or a re-read of a week of
    history finds the same id and adds nothing. Not a fill: nothing here reaches FIFO or trades. Only the account's last
    four digits are kept, never its number. ``price`` follows the journal's convention (an option's dollars per
    contract, a stock's per share); ``executed_at`` is a New York wall clock like ``fill.executed_at``."""

    __tablename__ = "robinhood_execution"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    execution_id: str = Field(unique=True, index=True)
    order_id: str = Field(index=True)
    account_last4: str
    instrument_type: str  # option | stock
    ticker: str
    side: str  # the journal's words: buy | sell | buy_to_open | sell_to_close | sell_to_open | buy_to_close
    option_type: Optional[str] = None
    strike: Optional[Decimal] = Field(default=None, sa_column=Column(DECIMAL_18_6, nullable=True))
    expiration: Optional[date] = None
    contracts: Decimal = Field(sa_column=Column(DECIMAL_18_6, nullable=False))
    price: Decimal = Field(sa_column=Column(DECIMAL_18_6, nullable=False))
    executed_at: datetime = Field(index=True)  # naive America/New_York wall clock
    order_state: str  # Robinhood's order state at the last read (filled, partially_filled, cancelled, ...)
    placed_agent: Optional[str] = None  # user | recurring | ... as Robinhood reports it
    legs: int = 1  # the order's leg count; a two-leg order (a roll) is never matched or written here
    first_seen_at: datetime = Field(default_factory=utc_now_naive)  # UTC


class RobinhoodReconciliation(SQLModel, table=True):
    """The outcome of pairing one Robinhood order with the journal's fills, or one email fill no order explains
    (``engine/robinhood_fills.py``). ``key`` is ``order:<order id>`` or ``fill:<fill id>``. ``outcome``: pending (seen,
    its email not yet due), matched, order_only, email_only or mismatch; ``action``: none, wrote_fill (a fill no email
    will ever bring, written from the order) or would_write_fill (shadow mode's record of the same). Both versions are
    kept on a mismatch; nothing here changes a fill. ``fill_id`` has no foreign key; a resync that corrects
    the fill compares the pair again (``recheck_corrected``)."""

    __tablename__ = "robinhood_reconciliation"

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    key: str = Field(unique=True, index=True)
    order_id: Optional[str] = Field(default=None, index=True)
    fill_id: Optional[uuid.UUID] = Field(default=None, index=True)
    outcome: str
    action: str = "none"
    mode: str  # shadow | on, at the pass that last wrote this row
    account_last4: str
    instrument_type: str
    ticker: str
    side: str  # buy | sell
    option_type: Optional[str] = None
    strike: Optional[Decimal] = Field(default=None, sa_column=Column(DECIMAL_18_6, nullable=True))
    expiration: Optional[date] = None
    placed_agent: Optional[str] = None
    rh_contracts: Optional[Decimal] = Field(default=None, sa_column=Column(DECIMAL_18_6, nullable=True))
    rh_price: Optional[Decimal] = Field(default=None, sa_column=Column(DECIMAL_18_6, nullable=True))
    rh_first_at: Optional[datetime] = None  # New York wall clock
    rh_last_at: Optional[datetime] = None
    journal_source: Optional[str] = None  # email | manual | roll | robinhood
    journal_contracts: Optional[Decimal] = Field(default=None, sa_column=Column(DECIMAL_18_6, nullable=True))
    journal_price: Optional[Decimal] = Field(default=None, sa_column=Column(DECIMAL_18_6, nullable=True))
    journal_at: Optional[datetime] = None
    journal_email_id: Optional[str] = Field(default=None, index=True)  # an email that arrived for an order already written
    note: Optional[str] = None
    created_at: datetime = Field(default_factory=utc_now_naive)
    updated_at: datetime = Field(default_factory=utc_now_naive)


class DeskAccountValue(SQLModel, table=True):
    """One account's total value at one reading of the desk's live account feed (``engine/desk_value_line.py``): the
    desk's line of account value through the day. Written only from the feed's snapshots the desk already reads (no
    read of its own); kept a week. Display only and additive: nothing here touches fills, trades or P&L. The account
    is its label and its number masked to the last four, never the number."""

    __tablename__ = "desk_account_value"
    __table_args__ = (
        UniqueConstraint("at", "masked", name="uq_desk_account_value_reading"),
    )

    id: Optional[int] = Field(default=None, primary_key=True)
    day: str = Field(index=True)  # New York date of the reading
    at: int = Field(index=True)  # the reading's time, epoch seconds
    masked: str  # ••8267
    label: str
    total_value: Optional[float] = None  # None: the feed read no value for this account at this reading
