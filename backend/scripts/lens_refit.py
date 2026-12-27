"""Refit the Market Lens odds for the next quarter (app/engine/lens_model.py).

    python -m scripts.lens_refit fetch BARS --env-file .env [--start 2022-01-03]
    python -m scripts.lens_refit fit BARS --period 2027Q1 --out lens_model.py

`fetch` stores the first two hours of five-minute SIP bars for the current
stock list, one file per session, and resumes. It needs an Alpaca key whose
plan serves historical SIP. `fit` never touches the network.

Recipe, unchanged from the first model except the roster (the current list on
every date, where the original used a list per date) and the common 2022 start:
ridge logistic, penalty 10, intercept free, inputs standardised and clipped to
four deviations. Outcomes are the close an hour later at least 0.5% away, and
both 0.5% levels touched in that hour. The second is recalibrated with a cubic
on forecasts each quarter's model made for the *next* quarter, never on fits
to its own training days. `fit` prints that walk-forward record. Read it before
shipping. The bar is to beat the average rate and be no worse than the shipped
model on the latest quarter. That comparison only means something before the new
file replaces `lens_model.py`. Quarters before June 2026 use a stock list chosen
later, so they flatter the recipe a little. For Q1 2027 the recipe clearly beat the average rate on Q4 2026 and
was level with the model it replaced: marginally worse on the move, level or
slightly better on both sides, so the second half was narrowly missed. It has said the move is 1 to 6 points more
likely than it proved in most quarters since late 2024.
"""

from __future__ import annotations

import argparse
from datetime import date, timedelta
import gzip
import json
from pathlib import Path
from pprint import pformat
import textwrap
import time

import numpy as np

START = date(2022, 1, 3)
PENALTY = 10
FIRST_FORECAST = 4  # Quarters of training before the first scored forecast.
HOUR = 12


def quarter(day):
    return f"{day.year}Q{(day.month + 2) // 3}"


def bounds(period):
    year, q = int(period[:4]), int(period[5])
    if period != f"{year}Q{q}" or not 1 <= q <= 4:
        raise ValueError("period looks like 2027Q1")
    end = date(year + q // 4, q % 4 * 3 + 1, 1) - timedelta(days=1)
    return date(year, q * 3 - 2, 1), end


def half_day(day):
    """Regular 13:00 closes. Full closures simply have no bars."""
    first = date(day.year, 11, 1)
    thanksgiving = first + timedelta(days=(3 - first.weekday()) % 7 + 21)
    return (day.month, day.day) in ((7, 3), (12, 24)) or (
        day == thanksgiving + timedelta(days=1)
    )


def solve(x, y):
    """Newton fits of each outcome column. Returns (outcomes, 1 + inputs)."""
    x = np.column_stack((np.ones(len(x)), x))
    pen = np.eye(x.shape[1]) * PENALTY
    pen[0, 0] = 0
    out = []
    for target in y.T:
        w = np.zeros(x.shape[1])
        for _ in range(50):
            p = 1 / (1 + np.exp(-(x @ w)))
            step = np.linalg.solve(
                (x.T * (p * (1 - p))) @ x + pen, x.T @ (p - target) + pen @ w
            )
            w -= step
            if abs(step).max() < 1e-9:
                break
        else:
            raise ValueError("The fit did not converge.")
        out.append(w)
    return np.array(out)


def freeze(x, y):
    mean, sd = x.mean(0), x.std(0).clip(1e-9)
    weights = solve(((x - mean) / sd).clip(-4, 4), y)
    return {"mean": mean.tolist(), "sd": sd.tolist(), "weights": weights.tolist()}


def score(fit, x):
    z = ((x - np.array(fit["mean"])) / np.array(fit["sd"])).clip(-4, 4)
    w = np.array(fit["weights"])
    return 1 / (1 + np.exp(-(w[:, 0] + z @ w[:, 1:].T)))


def cubic(raw):
    raw = raw.clip(1e-6, 1 - 1e-6)
    z = np.log(raw / (1 - raw))
    return np.column_stack((z, z * z, z**3))


def outcomes(bars, k):
    after = bars[k : k + HOUR]
    if len(after) < HOUR:
        return None
    price = bars[k - 1][3]
    move = abs(after[-1][3] / price - 1) >= 0.005 - 1e-12
    both = (
        max(b[1] for b in after) >= price * 1.005 - 1e-9
        and min(b[2] for b in after) <= price * 0.995 + 1e-9
    )
    return float(move), float(both)


def table(folder):
    """{k: (days, inputs, outcomes)} built with the page's own feature code."""
    from app.engine import market_lens as lens

    history, rows = [], {k: ([], [], []) for k in lens.CLOCKS}
    skipped = []
    for path in sorted(Path(folder).glob("*.json.gz")):
        day = date.fromisoformat(path.name[:10])
        tape = json.loads(gzip.decompress(path.read_bytes()))
        if half_day(day) or not tape.get("SPY"):
            continue
        for k in lens.CLOCKS:
            try:
                panel = lens.features(tape, history, k)
            except lens.Unavailable:
                continue
            for symbol, (inputs, _, _) in panel.items():
                if result := outcomes(tape[symbol], k):
                    for column, value in zip(
                        rows[k], (day.toordinal(), inputs, result), strict=True
                    ):
                        column.append(value)
        try:
            history = [*history[-19:], lens.baseline(tape)]
        except lens.Unavailable:
            skipped.append(day.isoformat())
    print(f"sessions too thin to use: {len(skipped)} {skipped[-5:]}")
    return {k: tuple(np.array(c) for c in columns) for k, columns in rows.items()}


def walk(days, x, y, before):
    """Each quarter forecast by a model fitted on earlier quarters only."""
    names = np.array([quarter(date.fromordinal(d)) for d in days])
    order = [q for q in sorted(set(names)) if bounds(q)[0] < before]
    raw, final, base = (np.full((len(x), 2), np.nan) for _ in range(3))
    for q in order[FIRST_FORECAST:]:
        now, past = names == q, names < q
        raw[now] = score(freeze(x[past], y[past]), x[now])
        base[now] = y[past].mean(0)
        seen = past & np.isfinite(raw[:, 1])
        if seen.any():
            cal = freeze(cubic(raw[seen, 1]), y[seen, 1:])
            final[now] = np.column_stack(
                (raw[now, 0], score(cal, cubic(raw[now, 1]))[:, 0])
            )
    return names, raw, final, base


def compare(days, y, mine, other):
    """Brier gain of `mine` over `other`, with a standard error across days."""
    gain = (other - y) ** 2 - (mine - y) ** 2
    daily = np.array([gain[days == d].mean() for d in np.unique(days)])
    return daily.mean(), daily.std(ddof=1) / len(daily) ** 0.5


def fit(folder, period, out):
    from app.engine.lens_model import FITS, PERIOD, STOCKS

    start, end = bounds(period)
    fits, last = {}, None
    for k, (days, x, y) in table(folder).items():
        keep = days < start.toordinal()
        days, x, y = days[keep], x[keep], y[keep]
        last = date.fromordinal(int(days.max()))
        names, raw, final, base = walk(days, x, y, start)
        print(f"\ncheckpoint {k} bars, {len(x)} rows, {len(np.unique(days))} days")
        print("quarter days | move: said happened brier avg-rate | both: same")
        for q in sorted(set(names)):
            now = (names == q) & np.isfinite(final[:, 0])
            if now.any():
                cells = [
                    f"{final[now, j].mean():.3f} {y[now, j].mean():.3f} "
                    f"{((final[now, j] - y[now, j]) ** 2).mean():.4f} "
                    f"{((base[now, j] - y[now, j]) ** 2).mean():.4f}"
                    for j in (0, 1)
                ]
                print(q, len(np.unique(days[now])), "|", " | ".join(cells))
        now = names == quarter(last)
        old = score(FITS[k]["main"], x[now])
        old[:, 1] = score(FITS[k]["cal"], cubic(old[:, 1]))[:, 0]
        for j, name in enumerate(("move", "both")):
            print(f"{quarter(last)} {name}: shipped {PERIOD} model said "
                  f"{old[:, j].mean():.3f}, brier {((old[:, j] - y[now, j]) ** 2).mean():.4f}")
            for label, other in (("the average rate", base[now, j]), ("shipped", old[:, j])):
                gain, error = compare(days[now], y[now, j], final[now, j], other)
                print(f"  refit brier gain over {label}: {gain:+.5f} (se {error:.5f})")
            for low in np.arange(0, 1, 0.2):
                band = (final[now, j] >= low) & (final[now, j] < low + 0.2)
                if band.sum() >= 50:
                    print(f"  said {low:.0%}-{low + 0.2:.0%}: mean {final[now, j][band].mean():.3f} "
                          f"happened {y[now, j][band].mean():.3f} n {band.sum()}")
        known = np.isfinite(raw[:, 1])
        fits[k] = {
            "main": freeze(x, y),
            "cal": freeze(cubic(raw[known, 1]), y[known, 1:]),
        }
        new = score(fits[k]["main"], x[now])
        new[:, 1] = score(fits[k]["cal"], cubic(new[:, 1]))[:, 0]
        print("final model vs shipped on the latest quarter, mean absolute change:",
              abs(new - old).mean(0).round(4), "largest", abs(new - old).max(0).round(3))
    label = f"{period[4:]} {period[:4]}"
    Path(out).write_text(
        f'''"""Frozen morning movement fits for {label}. Trained through {last:%B} {last.day}, {last.year}.

Written by `scripts/lens_refit.py`, which holds the recipe. Only stock symbols
and aggregate fitted coefficients live here. No market tape.
Main columns are log close volatility, log range volatility, log typical range
volatility, log relative volume, log market and SPY range volatility, log pace.
The second outcome uses a separate cubic calibration of its log odds.
"""

from datetime import date

PERIOD = "{label}"
LAST_SESSION = date({end.year}, {end.month}, {end.day})  # No odds for any later session.

STOCKS = tuple("""
{textwrap.fill(" ".join(STOCKS), 100, break_on_hyphens=False)}
""".split())

FITS = {pformat(fits, width=110, sort_dicts=False)}
'''
    )
    print("\nwrote", out)


def fetch(folder, env_file, start):
    from dotenv import load_dotenv

    load_dotenv(env_file)
    from app.engine import alpaca, market_lens as lens

    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    day = start
    while day < date.today():
        path = folder / f"{day}.json.gz"
        if day.weekday() < 5 and not path.exists():
            for attempt in range(6):
                time.sleep(0.4 + 10 * attempt)
                try:
                    tape = lens.fetch(day, max(lens.CLOCKS) + HOUR)
                    break
                except (alpaca.AlpacaFastFailure, lens.Refused) as exc:
                    print(day, exc)
            else:
                raise SystemExit("Alpaca kept refusing. Run again to resume.")
            part = path.with_suffix(".part")
            part.write_bytes(gzip.compress(json.dumps(tape).encode()))
            part.rename(path)
        day += timedelta(days=1)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    get = commands.add_parser("fetch")
    get.add_argument("folder")
    get.add_argument("--env-file", default=".env")
    get.add_argument("--start", type=date.fromisoformat, default=START)
    run = commands.add_parser("fit")
    run.add_argument("folder")
    run.add_argument("--period", required=True)
    run.add_argument("--out", required=True)
    args = parser.parse_args()
    if args.command == "fetch":
        fetch(args.folder, args.env_file, args.start)
    else:
        fit(args.folder, args.period, args.out)
