"""Historical stock replay scenarios only, independent of the journal."""
from collections import defaultdict
from datetime import date

# Bar 0 opens at 09:30 ET. Blind replay always uses 0..14, through 09:45.
OPENING = 15
WINDOW = 30
EXPOSURE = 1000


def _levels(scene, minute):
    bars = scene["bars"][:minute]
    return max(b[1] for b in bars), min(b[2] for b in bars), bars[-1][3]


def crossing(scene, level, *, minute=OPENING):
    high, low, last = _levels(scene, minute)
    if not 0 < level <= 10_000_000:
        return None
    if level != last:
        return 1 if level > last else -1
    if high != low:
        if level == high:
            return 1
        if level == low:
            return -1
    return None


def _flat(status, plan=None, unknown=False):
    net = None if unknown else 0
    return dict(status=status, plan=plan, net=net, stress=net)


def _leg(bars, level, cross, side, minute):
    plan = dict(level=level, cross=cross, side=side)
    for i in range(minute, minute + WINDOW):
        if not bars[i]:
            return _flat("Missing", plan, unknown=True)
        if (bars[i][3] - level) * cross <= 0:
            continue
        # A bar ending 09:50 confirms. Enter at 09:51 open and exit at 10:06 open.
        confirm = i + 1
        entry, end = confirm + 1, confirm + 16
        if not bars[entry] or not bars[end]:
            return {**_flat("Missing", plan, unknown=True), "confirm": confirm}
        start_px, end_px = bars[entry][0], bars[end][0]
        gross = side * (end_px - start_px)
        units = EXPOSURE / start_px
        result = {"plan": plan, "status": "Filled", "confirm": confirm, "entry": entry,
                  "exit": end, "from": start_px, "to": end_px, "gross": units * gross,
                  "net": units * (gross - 0.06), "stress": units * (gross - 0.12)}
        path = bars[entry:end]
        if all(path):
            changes = [side * (price / start_px - 1) * 100 for bar in path for price in bar[1:3]]
            result.update(best=max(changes), worst=min(changes))
        return result
    return _flat("No trigger", plan)


def outcome(scene, choice, *, minute=OPENING):
    """Evaluate both plans on the same tape and attribute the paired difference in order."""
    high, low, last = _levels(scene, minute)
    side = 1 if high - last <= last - low + 1e-10 else -1
    bars = scene["bars"]
    auto = _leg(bars, high if side == 1 else low, side, side, minute)
    kind = choice["kind"]
    if kind == "trade":
        level = choice["level"]
        cross = crossing(scene, level, minute=minute)
        if cross is None:
            raise ValueError("Invalid saved trigger")
        own = _leg(bars, level, cross, choice["side"], minute)
    else:
        own = _flat("Pass") if kind == "pass" else _flat("Recognized", unknown=True)

    parts = delta = delta6 = None
    if own["net"] is not None and auto["net"] is not None:
        delta = own["net"] - auto["net"]
        delta6 = own["stress"] - auto["stress"]
        after_pass = 0 if kind == "pass" else auto["net"]
        follow = 0 if kind == "pass" else _leg(bars, level, cross, cross, minute)["net"]
        parts = {"pass": after_pass - auto["net"], "level": follow - after_pass,
                 "bias": own["net"] - follow}
    return dict(d=scene, t=choice, a=own, b=auto, parts=parts, delta=delta, delta6=delta6)


def _mean(values):
    values = list(values)
    return sum(values) / len(values) if values else None


def _intervals(weeks):
    """Resample whole Monday weeks together, using the offline replay's fixed sequence."""
    groups = list(weeks.values())
    if len(groups) < 2:
        return None
    seed = 20261221
    own, difference = [], []
    for _ in range(10_000):
        a = b = n = 0
        for _ in groups:
            seed = (seed * 1664525 + 1013904223) % (2 ** 32)
            x, y, count = groups[(seed * len(groups)) >> 32]
            a += x
            b += y
            n += count
        own.append(a / n)
        difference.append(b / n)
    own.sort()
    difference.sort()
    return [[v[249], v[9749]] for v in (own, difference)]


def summary(rows):
    paired = [r for r in rows if r["parts"] is not None]
    fills = [r for r in paired if r["a"]["status"] == "Filled"]
    known = sum(r["t"]["kind"] == "known" for r in rows)
    weeks = defaultdict(lambda: [0, 0, 0])
    for r in paired:
        week = date.fromisoformat(r["d"]["day"]).isocalendar()[:2]
        bucket = weeks[week]
        bucket[0] += r["a"]["net"]
        bucket[1] += r["delta"]
        bucket[2] += 1

    equity = peak = drawdown = 0
    for r in sorted(paired, key=lambda r: r["d"]["day"]):
        equity += r["a"]["net"]
        peak = max(peak, equity)
        drawdown = max(drawdown, peak - equity)

    first = _mean(r["delta"] for r in paired if r["t"]["id"] <= 50)
    second = _mean(r["delta"] for r in paired if r["t"]["id"] > 50)
    diffs = [r["delta"] for r in paired]
    trimmed = (sum(diffs) - max(diffs)) / (len(diffs) - 1) if len(diffs) > 1 else None
    stress = _mean(r["a"]["stress"] for r in paired)
    stress_diff = _mean(r["delta6"] for r in paired)
    finished = len(rows) == 100
    ci = _intervals(weeks) if finished else None
    enough = len(paired) >= 90 and len(weeks) >= 30 and len(fills) >= 30
    qualifies = enough and ci is not None and all(
        value is not None and value > 1e-9
        for value in (ci[0][0], ci[1][0], first, second, trimmed, stress, stress_diff)
    )
    return {
        "finished": finished, "n": len(paired), "weeks": len(weeks), "trades": len(fills),
        "ci": ci, "enough": enough, "qualifies": qualifies, "dd": drawdown,
        "stress": stress, "stressDiff": stress_diff, "first": first, "second": second,
        "trimmed": trimmed, "wins": sum(r["a"]["net"] > 0 for r in fills),
        "passes": sum(r["t"]["kind"] == "pass" for r in paired), "known": known,
        "unpriced": len(rows) - len(paired) - known,
        "baselineFills": sum(r["b"]["status"] == "Filled" for r in paired),
        "own": _mean(r["a"]["net"] for r in paired), "diff": _mean(diffs),
        "base": _mean(r["b"]["net"] for r in paired),
        **{k: _mean(r["parts"][k] for r in paired) for k in ("pass", "level", "bias")},
    }
