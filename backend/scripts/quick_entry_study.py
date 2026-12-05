"""Quick-entry study: with the owner's exits taken out, do his option entries
make money, and does anything known at the entry mark the ones that do?

Protocol, committed before any outcome here was computed:
    research/quick-entry/protocol.json   quick-entry-20261205-v1
Changing a constant below makes a different study: register a new protocol id.

Read-only. ``extract`` runs one READ ONLY transaction against the journal over
SSH. ``fetch`` fills the Alpaca cache (market data only, ALPACA_DATA_FEED=sip).
``run`` writes ``<out>/quick-entry/results.json`` and ``trades.jsonl``. Both are
personal and the repository is public: keep ``<out>`` outside it. Nothing here
writes the journal or suggests an order.

Run from backend:
    python -m scripts.quick_entry_study extract --ssh HOST --out /private/x/trades.json
    ALPACA_DATA_FEED=sip python -m scripts.quick_entry_study fetch --trades /private/x/trades.json --cache data/alpaca_cache
    python -m scripts.quick_entry_study run --trades /private/x/trades.json --cache data/alpaca_cache --out /private/x
"""

from __future__ import annotations

import argparse
from collections import defaultdict
from datetime import date, datetime, time as day_time, timedelta
from decimal import Decimal
from functools import lru_cache
import json
from pathlib import Path
from statistics import median
import subprocess
import sys

import numpy as np

from scripts import exit_counterfactual_study as x

PROTOCOL_ID = "quick-entry-20261205-v1"
FIRST_DAY, LAST_DAY = date(2025, 7, 10), date(2026, 12, 4)
HOLDOUT_START, UNSEEN_START = date(2026, 8, 1), date(2026, 10, 20)
HORIZONS, PRIMARY = (15, 30, 60), 60
STALE = timedelta(minutes=15)
MIN_TO_CLOSE = timedelta(minutes=5)
CLIP = 200.0
COSTS = {"base": x.COST_BASE, "stress": x.COST_STRESS}
INDEX = {"SPY", "QQQ", "IWM", "SPX", "SPXW"}
UNDERLYING = {"SPXW": "SPY", "SPX": "SPY"}
TOD = ((570, 600, "09:30-10:00"), (600, 690, "10:00-11:30"), (690, 840, "11:30-14:00"), (840, 960, "14:00-close"))
VWAP_BAND, OPEN_BAND = 0.25, 0.5
SIZE_BIG, SIZE_SMALL, SIZE_LOOKBACK = 1.5, 0.67, 20
LEVELS = {
    "time_of_day": [name for _, _, name in TOD],
    "dte": ["0", "1-3", "4-14", "15+"],
    "side": ["call", "put"],
    "ticker_class": ["index", "single stock"],
    "vwap": ["with", "near", "against"],
    "from_open": ["with", "flat", "against"],
    "moneyness": ["in the money", "0-1% out", "1-3% out", "over 3% out"],
    "size": ["big", "normal", "small"],
    "sequence": ["first of day", "later, day down", "later, day not down"],
}
CONTRASTS = sum(len(v) for v in LEVELS.values())  # 28
MIN_LEVEL = 30
RIDGE = 10.0
BOOTSTRAP = 10000
SEED = 20261205
TAG_FIELDS = ("setup", "primary_mistake", "grade")

EXTRACT_SQL = f"""
BEGIN READ ONLY;
WITH t AS (
    SELECT tr.id, tr.ticker, tr.option_type, tr.strike, tr.expiration, tr.status,
           tr.opened_at, tr.closed_at, tr.realized_pnl, tr.total_premium_paid
    FROM trade tr
    WHERE tr.instrument_type = 'option' AND tr.status IN ('closed', 'expired')
      AND tr.opened_at >= '{FIRST_DAY}' AND tr.opened_at < '{LAST_DAY + timedelta(days=1)}'
  )
  SELECT json_build_object(
    'protocol_id', '{PROTOCOL_ID}',
    'trades', (SELECT coalesce(json_agg(t ORDER BY t.opened_at, t.id), '[]') FROM t),
    'fills', (SELECT coalesce(json_agg(x ORDER BY x.executed_at, x.fill_id), '[]') FROM (
      SELECT tf.trade_id, tf.fill_id, tf.role, f.side, f.contracts, f.price, f.executed_at
      FROM tradefill tf JOIN fill f ON f.id = tf.fill_id JOIN t ON t.id = tf.trade_id) x),
    'tags', (SELECT coalesce(json_agg(g), '[]') FROM (
      SELECT DISTINCT tf.trade_id, a.setup, a.primary_mistake, a.grade
      FROM tradefill tf JOIN fill f ON f.id = tf.fill_id JOIN t ON t.id = tf.trade_id
      JOIN trade_ai_tag a ON a.source_key = f.raw_email_id AND a.account_id = f.account_id) g)
  );
COMMIT;
"""


# ---------------------------------------------------------------- data


def load(path: Path) -> tuple[list[dict], dict, dict, dict]:
    data = json.loads(path.read_text())
    if data.get("protocol_id") != PROTOCOL_ID:
        raise SystemExit(f"extract is not for {PROTOCOL_ID}")
    fills = defaultdict(list)
    for f in data["fills"]:
        fills[f["trade_id"]].append({"side": f["side"], "contracts": Decimal(str(f["contracts"])),
                                     "price": Decimal(str(f["price"])), "at": x.et(f["executed_at"])})
    tags = {g["trade_id"]: g for g in data.get("tags", [])}
    trades, excluded = [], defaultdict(int)
    for t in data["trades"]:
        t["expiration"] = date.fromisoformat(t["expiration"]) if t["expiration"] else None
        own = fills.get(t["id"], [])
        if not t["expiration"] or not t["option_type"] or t["strike"] is None:
            excluded["incomplete contract"] += 1
        elif not own or any(f["side"] not in (x.ENTRY, x.EXIT) for f in own) or own_first(own) is None:
            excluded["a fill side other than buy_to_open or sell_to_close"] += 1
        else:
            trades.append(t)
    trades.sort(key=lambda t: (own_first(fills[t["id"]]), t["id"]))
    return trades, fills, tags, dict(excluded)


def own_first(fills: list[dict]) -> datetime | None:
    entries = [f["at"] for f in fills if f["side"] == x.ENTRY]
    return min(entries) if entries else None


def session_open(day: date) -> datetime:
    return datetime.combine(day, day_time(9, 30), x.ET).astimezone(x.UTC)


def stock_reader(cache: Path):
    @lru_cache(maxsize=4000)
    def read(ticker: str, day: date) -> list[tuple] | None:
        """Regular-session bars as (minute of day, open, close, typical or vw, volume), in order."""
        path = cache / "stocks" / "1Min" / "sip" / ticker / f"{day.isoformat()}.json"
        if not path.exists():
            return None
        out = []
        for bar in json.loads(path.read_text()):
            stamp = datetime.fromisoformat(bar["t"].replace("Z", "+00:00"))
            if not x.regular(stamp) or stamp.astimezone(x.ET).date() != day:
                continue
            local = stamp.astimezone(x.ET)
            o, h, low, c = (float(bar[k]) for k in ("o", "h", "l", "c"))
            out.append((local.hour * 60 + local.minute, o, c, float(bar.get("vw") or (h + low + c) / 3), float(bar.get("v") or 0)))
        return sorted(out) or None
    return read


# ---------------------------------------------------------------- one trade


def robot(bars: list[dict], first: datetime, close: datetime, p0: Decimal, q0: Decimal, horizon: int) -> dict | None:
    """The first lot sold by the clock ``horizon`` minutes after entry (or at the close), at both costs.
    ``p0`` is dollars per contract, as the journal stores fill prices; bar prices are per share."""
    at = min(first + timedelta(minutes=horizon), close)
    if at - first < MIN_TO_CLOSE:
        return None
    minute = timedelta(minutes=1)
    floor = first.replace(second=0, microsecond=0)
    usable = [b for b in bars if b["t"] >= floor and b["t"] + minute <= at and b["t"] >= at - STALE]
    if not usable:
        return None
    mark = max(usable, key=lambda b: b["t"])["c"]
    out = {}
    for name, cost in COSTS.items():
        value = x.haircut_price(mark, cost)
        out[name] = {"ret": float(value / p0 - 1) * 100, "dollars": float(q0 * (value - p0))}
    return out


def band(value: float | None, width: float, names: tuple[str, str, str]) -> str | None:
    if value is None:
        return None
    return names[0] if value > width else names[2] if value < -width else names[1]


def stock_features(trade: dict, bars: list[tuple] | None, minute: int, side: int) -> dict:
    before = [b for b in (bars or []) if b[0] < minute]
    volume = sum(b[4] for b in before)
    if not before or volume <= 0:
        return {"vwap": None, "from_open": None, "moneyness": None}
    price = before[-1][2]
    vwap = sum(b[3] * b[4] for b in before) / volume
    out = {"vwap": band(side * (price / vwap - 1) * 100, VWAP_BAND, ("with", "near", "against")),
           "from_open": band(side * (price / before[0][1] - 1) * 100, OPEN_BAND, ("with", "flat", "against")),
           "moneyness": None}
    if trade["ticker"] not in UNDERLYING:
        otm = side * (float(trade["strike"]) / price - 1) * 100
        out["moneyness"] = "in the money" if otm < 0 else "0-1% out" if otm < 1 else "1-3% out" if otm < 3 else "over 3% out"
    return out


def build_rows(trades, fills, tags, option_bars, stock_bars) -> tuple[list[dict], dict]:
    """One row per scored trade, in entry order. ``option_bars(trade, start, end)`` and ``stock_bars(ticker, day)`` read prices."""
    rows, excluded = [], defaultdict(int)
    premiums: list[float] = []
    day_log: dict[date, list[tuple[datetime, float]]] = defaultdict(list)  # (end, actual pnl) of that day's earlier trades
    for trade in trades:
        own = fills[trade["id"]]
        position = x.Position(own)
        first = position.first_entry
        local = first.astimezone(x.ET)
        day, minute = local.date(), local.hour * 60 + local.minute
        if not x.regular(first):
            excluded["first entry outside the regular session"] += 1
            continue
        close = x.session_close(day)
        if close - first < MIN_TO_CLOSE:
            excluded["under 5 minutes from entry to the session close"] += 1
            continue
        lot = [f for f in own if f["side"] == x.ENTRY and f["at"].replace(second=0, microsecond=0) == first.replace(second=0, microsecond=0)]
        q0 = sum(f["contracts"] for f in lot)
        p0 = sum(f["contracts"] * f["price"] for f in lot) / q0
        bars = option_bars(trade, session_open(day), close) or []
        marks = {str(h): robot(bars, first, close, p0, q0, h) for h in HORIZONS}
        if marks[str(PRIMARY)] is None:
            excluded["no option bar to mark at 60 minutes"] += 1
            continue
        try:
            actual, premium = x.actual_outcome(position)
        except ValueError:
            excluded["fills do not allocate FIFO"] += 1
            continue
        end = position.final_exit if trade["status"] == "closed" and position.final_exit else x.session_close(trade["expiration"])
        held = "under 60 minutes" if trade["status"] == "closed" and end - first < timedelta(minutes=60) else \
            "later that session" if end.astimezone(x.ET).date() == day else "past the session"
        side = 1 if trade["option_type"].lower() == "call" else -1
        dte = (trade["expiration"] - day).days
        lot_premium = float(p0 * q0)
        ratio = lot_premium / median(premiums[-SIZE_LOOKBACK:]) if len(premiums) >= SIZE_LOOKBACK else None
        earlier = day_log[day]
        closed_before = [pnl for done, pnl in earlier if done <= first]
        features = {
            "time_of_day": next(name for lo, hi, name in TOD if lo <= minute < hi),
            "dte": "0" if dte <= 0 else "1-3" if dte <= 3 else "4-14" if dte <= 14 else "15+",
            "side": "call" if side == 1 else "put",
            "ticker_class": "index" if trade["ticker"] in INDEX else "single stock",
            **stock_features(trade, stock_bars(UNDERLYING.get(trade["ticker"], trade["ticker"]), day), minute, side),
            "size": None if ratio is None else "big" if ratio > SIZE_BIG else "small" if ratio < SIZE_SMALL else "normal",
            "sequence": "first of day" if not earlier else "later, day down" if sum(closed_before) < 0 else "later, day not down",
        }
        tag = tags.get(trade["id"], {})
        rows.append({"id": trade["id"], "day": day.isoformat(), "ticker": trade["ticker"],
                     "period": "holdout" if day >= HOLDOUT_START else "discovery", "unseen": day >= UNSEEN_START,
                     "held": held, "actual_pnl": float(actual), "actual_ret": float(actual / premium * 100) if premium else None,
                     "lot_premium": lot_premium, "marks": marks, "features": features,
                     "tags": {k: tag.get(k) for k in TAG_FIELDS}})
        premiums.append(lot_premium)
        earlier.append((end, float(actual)))
    return rows, dict(excluded)


# ---------------------------------------------------------------- statistics


def ret(row: dict, horizon: int = PRIMARY, cost: str = "base", clip: bool = True) -> float | None:
    mark = row["marks"].get(str(horizon))
    if mark is None:
        return None
    return min(mark[cost]["ret"], CLIP) if clip else mark[cost]["ret"]


def day_matrix(rows: list[dict], columns: list) -> tuple[np.ndarray, int]:
    """Per-day sums of each column function over rows (None counts as absent): array [days, len(columns)]."""
    days = sorted({r["day"] for r in rows})
    index = {d: i for i, d in enumerate(days)}
    out = np.zeros((len(days), len(columns)))
    for r in rows:
        for j, fn in enumerate(columns):
            out[index[r["day"]], j] += fn(r)
    return out, len(days)


def interval(draws: np.ndarray, level: float) -> list[float] | None:
    draws = draws[np.isfinite(draws)]
    if draws.size < BOOTSTRAP // 2:
        return None
    tail = (1 - level) / 2 * 100
    return [round(float(np.percentile(draws, tail)), 3), round(float(np.percentile(draws, 100 - tail)), 3)]


def resampled(matrix: np.ndarray, rng: np.random.Generator) -> np.ndarray:
    """[BOOTSTRAP, columns]: column sums over resampled days."""
    days = matrix.shape[0]
    out = np.empty((BOOTSTRAP, matrix.shape[1]))
    for start in range(0, BOOTSTRAP, 500):
        picks = rng.integers(0, days, size=(min(500, BOOTSTRAP - start), days))
        out[start:start + picks.shape[0]] = matrix[picks].sum(axis=1)
    return out


def mean_cell(rows: list[dict], value, rng, level: float = 0.95) -> dict:
    """Mean of ``value`` over the rows where it is known, with a day-resampled interval, and its total."""
    known = [r for r in rows if value(r) is not None]
    if not known:
        return {"n": 0, "mean": None, "interval": None, "total": 0.0}
    matrix, days = day_matrix(known, [value, lambda r: 1.0])
    sums = resampled(matrix, rng)
    with np.errstate(divide="ignore", invalid="ignore"):
        draws = sums[:, 0] / sums[:, 1]
    total = float(matrix[:, 0].sum())
    return {"n": len(known), "days": days, "mean": round(total / len(known), 3), "interval": interval(draws, level), "total": round(total, 2),
            "total_interval": interval(sums[:, 0], level)}


def difference(rows: list[dict], inside, value, rng, level: float) -> dict:
    """Mean of ``value`` where ``inside`` is true minus where it is false, day-resampled."""
    known = [r for r in rows if value(r) is not None and inside(r) is not None]
    a = [value(r) for r in known if inside(r)]
    b = [value(r) for r in known if not inside(r)]
    if not a or not b:
        return {"n": len(a), "rest": len(b), "mean": None, "diff": None, "interval": None}
    matrix, _ = day_matrix(known, [lambda r: value(r) if inside(r) else 0.0, lambda r: 1.0 if inside(r) else 0.0,
                                   lambda r: 0.0 if inside(r) else value(r), lambda r: 0.0 if inside(r) else 1.0])
    sums = resampled(matrix, rng)
    with np.errstate(divide="ignore", invalid="ignore"):
        draws = sums[:, 0] / sums[:, 1] - sums[:, 2] / sums[:, 3]
    return {"n": len(a), "rest": len(b), "mean": round(sum(a) / len(a), 3), "rest_mean": round(sum(b) / len(b), 3),
            "diff": round(sum(a) / len(a) - sum(b) / len(b), 3), "interval": interval(draws, level)}


def excludes_zero(cell: dict) -> bool:
    return bool(cell.get("interval")) and (cell["interval"][0] > 0 or cell["interval"][1] < 0)


def plain_mean(rows, value) -> float | None:
    values = [v for r in rows if (v := value(r)) is not None]
    return round(sum(values) / len(values), 3) if values else None


# ---------------------------------------------------------------- parts


def part_1(rows: list[dict]) -> dict:
    out = {}
    for held in ("under 60 minutes", "later that session", "past the session"):
        group = [r for r in rows if r["held"] == held]
        out[held] = {"n": len(group), "actual_dollars": round(sum(r["actual_pnl"] for r in group), 2),
                     "won": sum(r["actual_pnl"] > 0 for r in group),
                     "by_period": {p: {"n": sum(r["period"] == p for r in group),
                                       "actual_dollars": round(sum(r["actual_pnl"] for r in group if r["period"] == p), 2)}
                                   for p in ("discovery", "holdout")}}
    return out


def robot_block(rows: list[dict], rng) -> dict:
    """Everything about selling these rows' first lots by the clock."""
    out = {"n": len(rows), "actual_dollars": round(sum(r["actual_pnl"] for r in rows), 2)}
    for h in HORIZONS:
        out[f"ret_{h}"] = mean_cell(rows, lambda r, h=h: ret(r, h), rng)
        out[f"ret_{h}_raw_mean"] = plain_mean(rows, lambda r, h=h: ret(r, h, clip=False))
        out[f"ret_{h}_stress_mean"] = plain_mean(rows, lambda r, h=h: ret(r, h, "stress"))
        dollars = mean_cell(rows, lambda r, h=h: r["marks"][str(h)]["base"]["dollars"] if r["marks"][str(h)] else None, rng)
        out[f"dollars_{h}"] = {"total": dollars["total"], "interval": dollars.get("total_interval")}
        out[f"dollars_{h}_stress"] = round(sum(r["marks"][str(h)]["stress"]["dollars"] for r in rows if r["marks"][str(h)]), 2)
    out["share_up_60"] = plain_mean(rows, lambda r: 100.0 * (ret(r) > 0))
    return out


def part_2(rows: list[dict], rng) -> dict:
    out = {"all": robot_block(rows, rng),
           "periods": {p: robot_block([r for r in rows if r["period"] == p], rng) for p in ("discovery", "holdout")},
           "unseen": robot_block([r for r in rows if r["unseen"]], rng),
           "by_what_he_did": {h: robot_block([r for r in rows if r["held"] == h], rng)
                              for h in ("under 60 minutes", "later that session", "past the session")}}
    every, hold = out["all"], out["periods"]["holdout"]
    out["entry_edge"] = bool(every["ret_60"]["interval"] and every["ret_60"]["interval"][0] > 0
                             and (hold["ret_60"]["mean"] or 0) > 0 and (every["ret_60_stress_mean"] or 0) > 0)
    quick = out["by_what_he_did"]["under 60 minutes"]["ret_60"]
    kept = mean_cell([r for r in rows if r["held"] != "under 60 minutes"], ret, rng)
    out["held_past_60_ret_60"] = kept
    out["selection"] = bool(kept["interval"] and kept["interval"][1] < 0 and quick["interval"] and quick["interval"][0] > 0)
    return out


def part_3(rows: list[dict], rng) -> dict:
    discovery = [r for r in rows if r["period"] == "discovery"]
    holdout = [r for r in rows if r["period"] == "holdout"]
    unseen = [r for r in rows if r["unseen"]]
    table, candidates = {}, []
    for feature, levels in LEVELS.items():
        table[feature] = {"unknown": sum(r["features"][feature] is None for r in rows)}
        for level in levels:
            def inside(r, feature=feature, level=level):
                value = r["features"][feature]
                return None if value is None else value == level
            members = [r for r in rows if inside(r)]
            cell = {"discovery": difference(discovery, inside, ret, rng, 1 - 0.05 / CONTRASTS),
                    "descriptive": {"ret_15": plain_mean(members, lambda r: ret(r, 15)), "ret_30": plain_mean(members, lambda r: ret(r, 30)),
                                    "actual_ret": plain_mean(members, lambda r: r["actual_ret"]),
                                    "actual_dollars": round(sum(r["actual_pnl"] for r in members), 2),
                                    "unseen_n": sum(1 for r in unseen if inside(r)),
                                    "unseen_ret_60": plain_mean([r for r in unseen if inside(r)], ret)}}
            cell["candidate"] = cell["discovery"]["n"] >= MIN_LEVEL and excludes_zero(cell["discovery"])
            if cell["candidate"]:
                candidates.append((feature, level, inside))
            cell["_inside"] = inside
            table[feature][level] = cell
    for feature, levels in LEVELS.items():
        for level in levels:
            cell = table[feature][level]
            inside = cell.pop("_inside")
            hold_level = 1 - 0.05 / len(candidates) if cell["candidate"] else 0.95
            hold = difference(holdout, inside, ret, rng, hold_level)
            members = [r for r in holdout if inside(r)]
            hold["mean_stress"] = plain_mean(members, lambda r: ret(r, cost="stress"))
            cell["holdout"] = hold
            same = cell["candidate"] and hold["diff"] is not None and (hold["diff"] > 0) == (cell["discovery"]["diff"] > 0)
            cell["confirmed"] = bool(same and hold["n"] >= MIN_LEVEL and excludes_zero(hold))
            good = (cell["discovery"]["diff"] or 0) > 0
            cell["big_enough_to_act_on"] = bool(cell["confirmed"] and ((hold["mean_stress"] > 0) if good else (hold["mean"] < 0)))
    return {"contrasts": CONTRASTS, "candidates": [f"{f}: {lv}" for f, lv, _ in candidates],
            "confirmed": [f"{f}: {lv}" for f in LEVELS for lv in LEVELS[f] if table[f][lv]["confirmed"]],
            "act_on": [f"{f}: {lv}" for f in LEVELS for lv in LEVELS[f] if table[f][lv]["big_enough_to_act_on"]],
            "features": table, "omnibus": omnibus(discovery, holdout, rng)}


def design(rows: list[dict]) -> np.ndarray:
    return np.array([[1.0 if r["features"][f] == lv else 0.0 for f in LEVELS for lv in LEVELS[f]] for r in rows])


def omnibus(discovery: list[dict], holdout: list[dict], rng) -> dict:
    if len(discovery) < 100 or len(holdout) < 30:
        return {"ran": False}
    a, y = design(discovery), np.array([ret(r) for r in discovery])
    mu, sd = a.mean(axis=0), a.std(axis=0)
    sd[sd == 0] = 1.0
    z = (a - mu) / sd
    weights = np.linalg.solve(z.T @ z + RIDGE * np.eye(z.shape[1]), z.T @ (y - y.mean()))
    scores = ((design(holdout) - mu) / sd) @ weights
    order = np.argsort(scores, kind="stable")
    third = len(holdout) // 3
    bottom, top = {holdout[i]["id"] for i in order[:third]}, {holdout[i]["id"] for i in order[-third:]}
    tails = [r for r in holdout if r["id"] in top or r["id"] in bottom]
    gap = difference(tails, lambda r: r["id"] in top, ret, rng, 0.95)
    names = [f"{f}: {lv}" for f in LEVELS for lv in LEVELS[f]]
    ranked = sorted(zip(names, weights), key=lambda p: -abs(p[1]))
    return {"ran": True, "top_third_minus_bottom_third": gap, "passes": bool(gap["interval"] and gap["interval"][0] > 0),
            "rank_correlation": round(float(np.corrcoef(np.argsort(np.argsort(scores)), np.argsort(np.argsort([ret(r) for r in holdout])))[0, 1]), 4),
            "largest_weights": [[n, round(float(w), 3)] for n, w in ranked[:8]]}


def describe(rows: list[dict], key, minimum: int = 1) -> dict:
    groups = defaultdict(list)
    for r in rows:
        groups[key(r) or "none"].append(r)
    return {name: {"n": len(g), "ret_60": plain_mean(g, ret), "share_up_60": plain_mean(g, lambda r: 100.0 * (ret(r) > 0)),
                   "robot_60_dollars": round(sum(r["marks"]["60"]["base"]["dollars"] for r in g), 2),
                   "actual_dollars": round(sum(r["actual_pnl"] for r in g), 2),
                   "holdout_n": sum(r["period"] == "holdout" for r in g),
                   "holdout_ret_60": plain_mean([r for r in g if r["period"] == "holdout"], ret)}
            for name, g in sorted(groups.items(), key=lambda kv: -len(kv[1])) if len(g) >= minimum}


# ---------------------------------------------------------------- commands


def option_reader(cache: Path, fetch: bool):
    def read(trade: dict, start: datetime, end: datetime):
        symbol = x.occ(trade["ticker"], trade["expiration"], trade["option_type"], trade["strike"])
        bars = x.cached_bars(cache, symbol, start, end)
        if bars is None and fetch:
            bars = x.fetch_bars(cache, symbol, start, end)
        return bars
    return read


def fetch(trades_path: Path, cache: Path) -> dict:
    from app.engine import alpaca
    if alpaca.ALPACA_DATA_FEED != "sip":
        raise SystemExit("set ALPACA_DATA_FEED=sip: the protocol's stock prices are SIP bars")
    alpaca.CACHE_DIR = cache
    trades, fills, _, _ = load(trades_path)
    want, options, empty = defaultdict(set), 0, 0
    read = option_reader(cache, fetch=True)
    for t in trades:
        first = own_first(fills[t["id"]])
        day = first.astimezone(x.ET).date()
        if not x.regular(first):
            continue
        want[day].add(UNDERLYING.get(t["ticker"], t["ticker"]))
        options += 1
        empty += not read(t, session_open(day), x.session_close(day))
    missing = 0
    for day in sorted(want):
        got = alpaca.fetch_minute_bars_for_date(sorted(want[day]), day)
        missing += sum(1 for t in want[day] if not got.get(t))
    return {"option_sessions": options, "option_sessions_without_bars": empty,
            "stock_sessions": sum(len(v) for v in want.values()), "stock_sessions_without_bars": missing}


def run(trades_path: Path, cache: Path, out: Path) -> dict:
    trades, fills, tags, excluded = load(trades_path)
    rows, more = build_rows(trades, fills, tags, option_reader(cache, fetch=False), stock_reader(cache))
    rng = np.random.default_rng(SEED)
    results = {"protocol_id": PROTOCOL_ID, "provenance": {**x.provenance(trades_path), "protocol_id": PROTOCOL_ID},
               "extract_trades": len(trades) + sum(excluded.values()), "scored": len(rows), "excluded": {**excluded, **more},
               "tagged": sum(1 for r in rows if r["tags"]["setup"]),
               "part_1_what_he_did": part_1(rows), "part_2_entries_without_exits": part_2(rows, rng),
               "part_3_entry_features": part_3(rows, rng),
               "descriptive": {"setup_tag": describe(rows, lambda r: r["tags"]["setup"]),
                               "primary_mistake": describe(rows, lambda r: r["tags"]["primary_mistake"]),
                               "grade": describe(rows, lambda r: r["tags"]["grade"]),
                               "ticker": describe(rows, lambda r: r["ticker"], minimum=30)}}
    folder = out / "quick-entry"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "results.json").write_text(json.dumps(results, indent=2))
    (folder / "trades.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    return results


def extract(ssh: str, out: Path) -> None:
    command = ["ssh", ssh, "sudo -u postgres psql -d tradejournal -X -q -A -t -v ON_ERROR_STOP=1"]
    payload = subprocess.run(command, input=EXTRACT_SQL, capture_output=True, text=True, check=True).stdout.strip()
    json.loads(payload)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(payload)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    e = sub.add_parser("extract")
    e.add_argument("--ssh", required=True)
    e.add_argument("--out", type=Path, required=True)
    for name in ("fetch", "run"):
        p = sub.add_parser(name)
        p.add_argument("--trades", type=Path, required=True)
        p.add_argument("--cache", type=Path, required=True)
        if name == "run":
            p.add_argument("--out", type=Path, required=True, help="a private folder outside the repository")
    args = parser.parse_args(argv)
    if args.command == "extract":
        extract(args.ssh, args.out)
    elif args.command == "fetch":
        print(json.dumps(fetch(args.trades, args.cache), indent=2))
    else:
        print(json.dumps(run(args.trades, args.cache, args.out), indent=2))


if __name__ == "__main__":
    sys.exit(main())
