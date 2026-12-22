import os
import sqlite3
import time
from collections.abc import Generator
from pathlib import Path

from dotenv import load_dotenv
from sqlalchemy import event
from sqlmodel import Session, SQLModel, create_engine

# Load .env before reading DATABASE_URL. database.py is imported first by
# app.main (before any module that calls load_dotenv), so without this the
# DATABASE_URL set in backend/.env is ignored and the app silently falls back
# to SQLite. load_dotenv does not override already-exported env vars.
_BACKEND_DIR = Path(__file__).resolve().parent.parent
load_dotenv(_BACKEND_DIR / ".env")
load_dotenv(_BACKEND_DIR.parent / ".env")

db_path = Path(__file__).parent.parent / "data" / "trade_journal.db"
db_path.parent.mkdir(parents=True, exist_ok=True)

DEFAULT_DATABASE_URL = f"sqlite:///{db_path}"
DATABASE_URL = os.getenv("DATABASE_URL", DEFAULT_DATABASE_URL)

connect_args = {"check_same_thread": False, "timeout": 30} if DATABASE_URL.startswith("sqlite") else {}
# A read that waits on a quote keeps its connection while it waits, and up to 40 requests run at once (Starlette's
# thread pool). SQLAlchemy's default of 15 connections would make quick reads queue behind slow ones. Extra connections
# close when they are returned; the server allows 100 across this app, its workers and the sandbox. SQLite keeps the
# default: an in-memory URL refuses the option.
pool_args = {} if DATABASE_URL.startswith("sqlite") else {"max_overflow": 40}
engine = create_engine(DATABASE_URL, connect_args=connect_args, **pool_args)

if DATABASE_URL.startswith("sqlite"):
    @event.listens_for(engine, "connect")
    def _set_sqlite_wal(dbapi_conn, _rec):
        """
        WAL mode: readers never block writers, writers never block readers.
        Eliminates 'database is locked' errors when concurrent background jobs
        and API polling hit SQLite at the same time.
        NORMAL sync is safe with WAL and ~3x faster than FULL.
        """
        cur = dbapi_conn.cursor()
        # Several supervised processes can open a new database together.
        # Changing journal mode needs an exclusive lock and SQLite can reject
        # that upgrade immediately, even with a busy timeout. Existing WAL
        # databases need no mode change; retry only this initialization race.
        for attempt in range(5):
            try:
                if cur.execute("PRAGMA journal_mode").fetchone()[0].lower() != "wal":
                    cur.execute("PRAGMA journal_mode=WAL")
                break
            except sqlite3.OperationalError as exc:
                if "locked" not in str(exc).lower() or attempt == 4:
                    raise
                time.sleep(0.1 * (attempt + 1))
        cur.execute("PRAGMA synchronous=NORMAL")
        cur.close()


def create_db_and_tables() -> None:
    """
    Build the schema directly from the models, bypassing migrations.

    No longer called at startup -- Alembic owns the schema (app/schema.py).
    This remains for the places where building from the models is the correct
    thing and migrations would only be overhead: the test suite, which pins its
    own throwaway database, and scripts that construct a database to work on.
    Do not reintroduce it into an application code path.
    """
    SQLModel.metadata.create_all(engine)


def get_session() -> Generator[Session, None, None]:
    with Session(engine) as session:
        yield session
