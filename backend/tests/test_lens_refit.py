"""Invented prices only. The refit must train on what the page computes."""

from datetime import date, timedelta
import gzip
import importlib.util
import json

import numpy as np

from app.engine import market_lens as lens
from scripts import lens_refit as r


def test_calendar_and_periods():
    assert r.bounds("2027Q1") == (date(2027, 1, 1), date(2027, 3, 31))
    assert r.bounds("2026Q4") == (date(2026, 10, 1), date(2026, 12, 31))
    assert r.half_day(date(2024, 11, 29)) and r.half_day(date(2026, 11, 27))
    assert r.half_day(date(2025, 12, 24)) and not r.half_day(date(2024, 11, 22))


def test_outcomes_use_only_the_hour_after_the_checkpoint():
    flat = [[100, 100.1, 99.9, 100, 10]] * 24
    assert r.outcomes(flat, 3) == (0, 0)
    assert r.outcomes(flat[:14], 3) is None
    bars = [list(b) for b in flat]
    bars[2][1], bars[15][2] = 200, 1  # The checkpoint's own bar and one bar late.
    assert r.outcomes(bars, 3) == (0, 0)
    bars[3][1], bars[14][2] = 100.5, 99.5
    assert r.outcomes(bars, 3) == (0, 1)
    bars[14][3] = 99.5
    assert r.outcomes(bars, 3) == (1, 1)


def test_solver_recovers_known_odds():
    rng = np.random.default_rng(1)
    x = rng.normal(size=(40000, 2))
    p = 1 / (1 + np.exp(-(-0.5 + 0.8 * x[:, 0] - 0.3 * x[:, 1])))
    y = (rng.random(len(p)) < p).astype(float)[:, None]
    assert abs(r.solve(x, y)[0] - [-0.5, 0.8, -0.3]).max() < 0.05


def test_walk_forward_never_sees_its_own_quarter():
    rng = np.random.default_rng(2)
    days = np.repeat([date(2022 + i // 4, i % 4 * 3 + 1, 5).toordinal() for i in range(7)], 400)
    x, y = rng.normal(size=(2800, 7)), (rng.random((2800, 2)) < 0.3).astype(float)
    _, raw, final, _ = r.walk(days, x, y, date(2023, 10, 1))
    assert np.isnan(raw[:1600]).all() and np.isfinite(raw[1600:]).all()
    changed = y.copy()
    changed[2400:] = 1 - changed[2400:]
    _, again, fixed, _ = r.walk(days, x, changed, date(2023, 10, 1))
    assert (again[1600:] == raw[1600:]).all() and (fixed[2000:] == final[2000:]).all()


def test_fit_writes_a_model_the_page_can_load(tmp_path):
    rng = np.random.default_rng(3)
    folder = tmp_path / "bars"
    folder.mkdir()
    day, sessions = date(2025, 1, 2), []
    # Five sessions a month after a month of daily baselines keeps this quick.
    while day < date(2026, 12, 20):
        if day.weekday() < 5 and (day < date(2025, 2, 5) or day.day % 7 == 0):
            sessions.append(day)
        day += timedelta(days=1)
    for day in sessions:
        tape = {}
        for symbol in lens.SYMBOLS:
            close = 100 * np.exp(np.cumsum(rng.normal(0, 0.002, 24)))
            tape[symbol] = [[c, c * 1.002, c * 0.998, c, 1000] for c in close]
        (folder / f"{day}.json.gz").write_bytes(gzip.compress(json.dumps(tape).encode()))
    out = tmp_path / "model.py"
    r.fit(folder, "2027Q1", out)
    spec = importlib.util.spec_from_file_location("model", out)
    model = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(model)
    assert model.PERIOD == "Q1 2027" and model.LAST_SESSION == date(2027, 3, 31)
    assert model.STOCKS == lens.STOCKS and set(model.FITS) == set(lens.CLOCKS)
    x = rng.normal(size=(5, 7))
    for fit in model.FITS.values():
        # Training's scorer and the page's scorer read the same numbers.
        page = [lens._predict(fit["main"], row) for row in x.tolist()]
        assert np.allclose(page, r.score(fit["main"], x))
