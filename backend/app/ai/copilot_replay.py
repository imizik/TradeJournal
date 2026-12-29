"""Copilot Lab replay: a recorded Radar session read as if the clock were frozen (docs/copilot-lab.md).

Local-only. Reads a read-only copy of a Radar store at ``COPILOT_REPLAY_AT``
(New York time inside a recorded session). Nothing after that moment may reach
the model: Radar passes are cut at the frozen time by the existing comparison
code, quotes come from the last recorded pass at or before it, news is
filtered by publish time, and today's peer moves are refused.
"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

from app.ai.copilot_tools import (compact_comparison, compact_events, compact_news, group_mismatch, investigation_changes,
                                  saved_research)
from app.engine.chart_math import ET
from app.engine.radar_comparison import compare_group, empty_comparison, iso
from app.engine.radar_store import RadarStore, load_universe


class ReplayUnavailable(ValueError):
    pass


def parse_at(value: str) -> datetime:
    try:
        moment = datetime.fromisoformat(value.strip())
    except ValueError as exc:
        raise ReplayUnavailable("COPILOT_REPLAY_AT must look like 2026-10-23T11:12 (New York time).") from exc
    return moment.replace(tzinfo=ET) if moment.tzinfo is None else moment.astimezone(ET)


class ReplayEvidence:
    label = "replay"

    def __init__(self, store_path: str, at: datetime):
        path = Path(store_path)
        if not path.is_file():
            raise ReplayUnavailable("COPILOT_REPLAY_STORE is not a readable Radar snapshot file.")
        self.store = RadarStore(path, read_only=True)
        self.at, self.now, self.session = at, at.timestamp(), at.date().isoformat()
        self.passes = self.store.comparison_passes(self.session, iso(self.now), current_session=True)
        if not self.passes:
            raise ReplayUnavailable(f"The snapshot has no recorded passes on {self.session} at or before {at:%H:%M} ET.")

    def describe(self) -> dict:
        return {"at": self.at.isoformat(timespec="minutes"), "session": self.session,
                "passes_before": len(self.passes), "last_pass_at": self.passes[0]["started_at"]}

    def get_group_comparison(self, symbol: str, group: str | None = None) -> dict:
        universe = load_universe()
        if (mismatch := group_mismatch(symbol, group, universe)) is not None:
            return mismatch
        result = empty_comparison(symbol, group, universe, self.now)
        if result["group"] is None:
            return compact_comparison(result)
        # live=True: the frozen moment is "now" inside its own session, so no earlier session is carried.
        return compact_comparison(compare_group(self.store, result, today=self.session, now=self.now, live=True))

    def get_quotes(self, symbols: list[str]) -> dict:
        latest = self.passes[0]
        rows = self.store.pass_quotes([latest["id"]])[latest["id"]]

        def quote(r: dict) -> dict:
            prev = r.get("prev_close")
            change = round((r["last"] / prev - 1) * 100, 2) if r.get("last") and prev else None
            return {"last": r["last"], "change_pct": change, "volume": r.get("volume"), "prev_close": prev,
                    "day_high": r.get("high"), "day_low": r.get("low"), "trade_time": r.get("retrieved_at")}

        return {"fetched_at": latest["started_at"], "state": "ok", "source_note": "last recorded Radar pass at or before the replay time",
                "prices": {s: rows[s]["last"] if s in rows else None for s in symbols},
                "quotes": {s: quote(rows[s]) for s in symbols if s in rows},
                "not_recorded": [s for s in symbols if s not in rows]}

    def get_market_regime(self, symbol: str | None = None) -> dict:
        from app.ai import copilot_regime
        nxt = self.get_symbol_events(symbol).get("next_earnings") if symbol else None
        return copilot_regime.replay_regime(self.store, self.session, self.now, self.at, symbol, nxt)

    def get_radar_today(self, group: str | None = None, limit: int = 12) -> dict:
        from app.ai import copilot_regime
        from app.ai.copilot_tools import MAX_RESULT_CHARS
        out = copilot_regime.replay_radar_today(self.store, self.session, self.now, group, limit, MAX_RESULT_CHARS)
        out["as_of"] = self.at.isoformat(timespec="minutes")
        return out

    def get_chart_context(self, symbol: str, timeframe: str) -> dict:
        return {"symbol": symbol, "timeframe": timeframe, "state": "unavailable",
                "reason": "Chart bars are not in the Radar snapshot, so the chart is unavailable in replay. "
                          "Use get_group_comparison and get_quotes for recorded moves."}

    def get_moment(self, symbol: str, at: str, timeframe: str = "5m") -> dict:
        """The Radar reading and the headlines at a moment before the frozen time; bars, fills and pings are not in it."""
        from app.ai import copilot_moment
        from app.engine import symbol_info_news_feed
        moment = datetime.fromisoformat(at)
        head = {"symbol": symbol, "timeframe": timeframe, "at": moment.astimezone(ET).isoformat(timespec="minutes"),
                "as_of": self.at.isoformat(timespec="minutes")}
        if moment.timestamp() > self.now:
            return {**head, "state": "unavailable", "reason": "That moment is after the replay's frozen time, so nothing about it can be shown."}
        raw = symbol_info_news_feed.symbol_news.view(symbol)
        chart = {**head, "state": "partial", "bars": {"state": "unavailable", "reason": "Chart bars are not in the Radar snapshot, so the "
                                                                                         "candle, levels and VWAP are unavailable in replay."}}
        book = "unavailable in replay (it reads the journal as it is now, including what came after the frozen moment)"
        return copilot_moment.moment(chart, radar=copilot_moment.radar_at(self.store, symbol, moment),
                                     news=copilot_moment.news_near(raw.get("articles", []), moment, cutoff=self.at),
                                     fills={"state": "unavailable", "reason": f"The owner's fills are {book}."},
                                     pings={"state": "unavailable", "reason": f"Phone pings are {book}."})

    def get_positions(self) -> dict:
        return {"state": "unavailable", "reason": "The owner's book is unavailable in replay (it would show today's holdings)."}

    def get_trades(self, symbol: str, limit: int = 5) -> dict:
        return {"symbol": symbol, "state": "unavailable", "reason": "The owner's trades are unavailable in replay."}

    def get_my_record(self, symbol: str | None = None, setup: str | None = None, dte_bucket: str | None = None) -> dict:
        return {"filters": {"symbol": symbol, "setup": setup, "dte_bucket": dte_bucket}, "state": "unavailable",
                "reason": "The owner's trade record is unavailable in replay."}

    def owner_context(self, symbol: str | None, bounded: bool = True) -> dict:
        return {"state": "unavailable", "reason": "The owner's book, memories and notes are unavailable in replay "
                                                  "(they would show today's holdings, not the frozen moment's)."}

    def get_owner_context(self, symbol: str) -> dict:
        return self.owner_context(symbol)

    def get_trade_review(self, trade_id: str) -> dict:
        return {"state": "unavailable", "reason": "Trade reviews are unavailable in replay (they read the journal as it is now, "
                                                  "including what happened after the frozen moment)."}

    def get_week_review(self, week_start: str | None = None) -> dict:
        return {"state": "unavailable", "reason": "Week reviews are unavailable in replay (they read the journal as it is now, "
                                                  "including what happened after the frozen moment)."}

    def get_paper_book(self, symbol: str | None = None, book: str | None = None) -> dict:
        if book == "strategies":
            return {"state": "unavailable", "book": "strategies",
                    "reason": "The strategy books are unavailable in replay (they read the books as they are now)."}
        return {"state": "unavailable", "reason": "The paper book is unavailable in replay (it reads the book as it is now, "
                                                  "including paper trades after the frozen moment)."}

    def get_level_history(self, symbol: str, level: float | None = None, side: str | None = None, minutes: int | None = None,
                          entry: float | None = None, lookback_days: int = 180) -> dict:
        return {"state": "unavailable", "symbol": symbol,
                "reason": "Your history at a level is unavailable in replay (it reads the journal as it is now, including "
                          "trades after the frozen moment)."}

    def get_option_candidates(self, symbol: str, horizon_days: int, direction: str, budget_usd: float | None = None) -> dict:
        return {"symbol": symbol, "state": "unavailable", "candidates": [],
                "reason": "Option chains are not in the Radar snapshot, so option candidates are unavailable in replay "
                          "(a live read would show today's quotes, not the frozen moment's)."}

    def get_macro(self) -> dict:
        from app.ai import copilot_macro
        return copilot_macro.replay_macro(self.at)

    def get_base_rates(self, symbol: str, drawdown_pct: float | None = None) -> dict:
        from app.ai import copilot_macro
        return copilot_macro.replay_base_rates(symbol, drawdown_pct, self.at)

    def get_fact_sheet(self, symbol: str) -> dict:
        from app.ai import copilot_fact_sheet
        return {"state": "unavailable", "symbol": symbol, "as_of": self.at.isoformat(timespec="minutes"),
                "reason": copilot_fact_sheet.REPLAY_REASON}

    def get_catalysts(self, symbol: str) -> dict:
        from app.ai import copilot_catalysts
        return {"state": "unavailable", "symbol": symbol, "as_of": self.at.isoformat(timespec="minutes"),
                "reason": copilot_catalysts.REPLAY_REASON}

    def get_breadth(self) -> dict:
        from app.ai import copilot_breadth
        return {"state": "unavailable", "as_of": self.at.isoformat(timespec="minutes"),
                "reason": copilot_breadth.REPLAY_REASON.format("Breadth")}

    def get_positioning(self, symbol: str = "SPY") -> dict:
        from app.ai import copilot_breadth
        return {"symbol": symbol, "state": "unavailable", "as_of": self.at.isoformat(timespec="minutes"),
                "reason": copilot_breadth.REPLAY_REASON.format("Positioning")}

    def get_symbol_profile(self, symbol: str) -> dict:
        return {"symbol": symbol, "state": "unavailable", "as_of": self.at.isoformat(timespec="minutes"),
                "reason": "Fundamentals, short interest and analyst figures are as they are now, not as of the replay moment, "
                          "so the profile is unavailable in replay. get_symbol_events gives the earnings dates as of it."}

    def get_proof(self, scope: str, symbol: str | None = None) -> dict:
        return {"scope": scope, "symbol": symbol, "state": "unavailable", "as_of": self.at.isoformat(timespec="minutes"),
                "reason": "The proof read-out is hindsight by construction, so it is unavailable in replay."}

    def get_peer_moves(self, symbol: str) -> dict:
        return {"symbol": symbol, "state": "unavailable",
                "reason": "Peer moves read today's quotes, so they are off in replay. Use get_group_comparison for recorded peer returns."}

    def get_symbol_news(self, symbol: str, limit: int = 6) -> dict:
        from app.engine import symbol_info_news_feed
        raw = symbol_info_news_feed.symbol_news.view(symbol)
        kept = [a for a in raw.get("articles", []) if _epoch(a.get("published_at")) <= self.now]
        out = compact_news({**raw, "articles": kept}, limit)
        out.update(as_of=self.at.isoformat(timespec="minutes"), filtered_out_after_replay=len(raw.get("articles", [])) - len(kept))
        return out

    def get_investigation_changes(self, investigation_id: str, *, prior=None) -> dict:
        return investigation_changes(investigation_id, before=self.at, prior=prior)  # nothing that happened after the frozen moment

    def get_saved_research(self, symbol: str, limit: int = 3, *, question: str = "", prior=None) -> dict:
        return saved_research(symbol, limit, before=self.at, question=question, prior=prior)  # nothing saved after the frozen moment

    def get_symbol_events(self, symbol: str) -> dict:
        from app.engine import symbol_info_tradier
        out = compact_events(symbol_info_tradier.symbol_events.events(symbol, self.at.date()))
        out["recent_reports"] = [r for r in out["recent_reports"] if str(r.get("date", "")) < self.session]
        out["fetched_at"] = self.at.isoformat(timespec="minutes")  # the real fetch time would show today's date
        return out


def _epoch(value) -> float:
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return float("inf")  # an unreadable time is treated as after the cutoff
