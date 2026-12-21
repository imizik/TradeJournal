"""Command line: prefetch, replay, report, live. Run from the repository root with
``backend/.venv/bin/python -m research.opening_lab <command> --help``."""

import argparse
from datetime import date
import json
from pathlib import Path
import sys

from .contract import VARIANTS

DEFAULT_MODEL = "claude-sonnet-5-5"
# standard: trade only on a clear edge (WAIT allowed); forced: LONG or SHORT at
# every checkpoint, so every pick is graded.
PROMPTS = {"standard": Path(__file__).with_name("prompt.txt"),
           "forced": Path(__file__).with_name("prompt_forced.txt")}
TRADE_PROMPT = Path(__file__).with_name("prompt_trade.txt")


def _sessions(days, log, cross=False):
    """Load cached sessions with context (and cross-market bars); skip (and say) unusable ones."""
    from .context import attach_context
    from .cross import attach_cross
    from .data import load_session

    sessions = {}
    for day in days:
        try:
            sessions[day] = attach_context(load_session(day), fetch=False)
            if cross:
                sessions[day] = attach_cross(sessions[day], fetch=True)
        except Exception as exc:
            log(f"skip {day}: {type(exc).__name__}: {exc}")
    return sessions


def _model(args, trade=False):
    if args.model == "none":
        return None, None
    if args.fake or args.model == "fake":
        args.fake = True
        if trade:
            from .trades import FakeTrader

            return FakeTrader(), "fake"
        from .model import FakeForecaster

        return FakeForecaster(), "fake"
    from .model import ClaudeForecaster

    if args.backend == "api" and args.model == "selected":
        from backend.app.ai import providers
        from dotenv import dotenv_values
        from .model import DEFAULT_ENV_FILES
        # The lab reads its credentials from files. Shell keys may belong to a different installation.
        available = set()
        for path in DEFAULT_ENV_FILES:
            values = dotenv_values(path)
            available.update(name for name, key in providers.KEYS.items() if (values.get(key) or "").strip())
        provider = providers.selected(available=available)
        args.model = providers.model_for(provider, DEFAULT_MODEL)
    thinking = 2048 if args.thinking == "adaptive" else 0
    settings = {"model": args.model, "backend": args.backend, "effort": args.effort,
                "thinking": args.thinking, "max_tokens": args.max_tokens,
                "max_retries": args.retries}
    if trade:
        from .trades import TRADE_SCHEMA, validate_decision

        settings["mode"] = "trade"
        prompt, extra = TRADE_PROMPT, {"schema": TRADE_SCHEMA, "validate": validate_decision}
    else:
        if args.prompt != "standard":  # keeps standard runs' pinned settings unchanged
            settings["prompt"] = args.prompt
        prompt, extra = PROMPTS[args.prompt], {}
    model = ClaudeForecaster(args.model, prompt.read_text(), backend=args.backend,
                             thinking_budget=thinking, effort=args.effort,
                             max_tokens=args.max_tokens, max_retries=args.retries, **extra)
    model.settings = settings  # pinned in run.json so a run cannot mix configurations
    name = args.model + (f"@{args.effort}" if args.effort else "")
    name += "" if args.backend == "api" else "+cli"
    return model, name if trade or args.prompt == "standard" else f"{name}+{args.prompt}"


def _baselines(args):
    if args.baselines == "none":
        return {}
    from .baselines import BASELINES

    if args.baselines == "all":
        return dict(BASELINES)
    return {name: BASELINES[name] for name in args.baselines.split(",")}


def main(argv=None):
    parser = argparse.ArgumentParser(prog="opening_lab", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)

    prefetch = commands.add_parser("prefetch", help="Cache SPY/QQQ bars and news for a date range (Alpaca reads only)")
    prefetch.add_argument("--start", required=True)
    prefetch.add_argument("--end", required=True)

    def model_options(p):
        p.add_argument("--model", required=True,
                       help=f"selected (app provider) or model id (e.g. {DEFAULT_MODEL}); 'fake' for a free dry run; "
                            "'none' for baselines only")
        p.add_argument("--backend", choices=("api", "cli"), default="api",
                       help="api = selected model’s API key (billed); cli = claude -p on the Claude plan")
        p.add_argument("--thinking", choices=("adaptive", "off"), default="adaptive",
                       help="adaptive = the model decides how much to think (a 2,048-token budget "
                            "on older models); off = no thinking where the model allows")
        p.add_argument("--effort", choices=("low", "medium", "high", "max"), default="medium",
                       help="output effort; steers thinking depth on current models")
        p.add_argument("--max-tokens", type=int, default=8000)
        p.add_argument("--retries", type=int, default=2, help="SDK retries on 429/5xx (api backend)")
        p.add_argument("--prompt", choices=sorted(PROMPTS), default="standard",
                       help="standard = trade only on a clear edge; forced = LONG or SHORT every checkpoint")
        p.add_argument("--fake", action="store_true", help="deterministic fake model (no calls)")
        p.add_argument("--baselines", default="all", help="'all', 'none' or a comma list")

    replay = commands.add_parser("replay", help="Replay historical sessions (resumable)")
    replay.add_argument("--run", required=True, type=Path)
    replay.add_argument("--start", required=True)
    replay.add_argument("--end", required=True)
    replay.add_argument("--variants", default=",".join(VARIANTS))
    replay.add_argument("--workers", type=int, default=4)
    replay.add_argument("--max-cost-usd", type=float, default=None,
                        help="cap on the run directory's TOTAL reported spend (required for --backend api)")
    replay.add_argument("--estimate", action="store_true", help="count calls and input size; call nothing")
    model_options(replay)

    trade = commands.add_parser("trade", help="Trade mode: enter or wait, then hold or exit every 5 "
                                               "minutes; graded like a short-dated option (resumable)")
    trade.add_argument("--run", required=True, type=Path)
    trade.add_argument("--start", required=True)
    trade.add_argument("--end", required=True)
    trade.add_argument("--variants", default=",".join(VARIANTS))
    trade.add_argument("--workers", type=int, default=2)
    trade.add_argument("--max-cost-usd", type=float, default=None,
                       help="cap on the run directory's TOTAL reported spend (required for --backend api)")
    model_options(trade)

    mytrades = commands.add_parser("mytrades", help="Ask Claude, blind, at the owner's own opening "
                                                     "option entries and compare (resumable)")
    mytrades.add_argument("--journal", required=True, type=Path,
                          help="JSON list of trades exported from the journal API (/trades)")
    mytrades.add_argument("--run", required=True, type=Path)
    mytrades.add_argument("--workers", type=int, default=2)
    model_options(mytrades)

    trade_report = commands.add_parser("trade-report", help="Score trade runs and the benchmarks")
    trade_report.add_argument("--run", required=True, type=Path, action="append",
                              help="trade run directory; repeat to score several runs together")

    report = commands.add_parser("report", help="Score a run directory")
    report.add_argument("--run", required=True, type=Path, action="append",
                        help="run directory; repeat to score several runs together")

    live = commands.add_parser("live", help="One live morning (start before 09:30 ET)")
    live.add_argument("--run", required=True, type=Path)
    live.add_argument("--date", default=date.today().isoformat())
    live.add_argument("--variant", choices=VARIANTS, default="full")
    live.add_argument("--feed", choices=("sip", "iex"), default="sip")
    model_options(live)

    args = parser.parse_args(argv)
    log = lambda message: print(message, file=sys.stderr, flush=True)  # noqa: E731

    if args.command == "prefetch":
        from .context import prefetch_news
        from .data import prefetch as prefetch_bars

        print(json.dumps({"bars": prefetch_bars(args.start, args.end),
                          "news": prefetch_news(args.start, args.end)}, indent=2, default=str))
        return 0

    if args.command == "mytrades":
        return _mytrades_command(args, parser, log)

    if args.command in ("trade", "trade-report"):
        return _trade_command(args, parser, log)

    if args.command == "report":
        from .runner import Run, write_report

        configs = [json.loads((d / "run.json").read_text()) for d in args.run]
        runs = [Run(d, c) for d, c in zip(args.run, configs)]
        rows = [row for r in runs for row in r.rows()]
        days = sorted({row["date"] for row in rows})
        if any(c["kind"] == "live" for c in configs):
            from .data import SessionUnavailable, load_session

            # Outcomes come from the completed session's historical bars.
            try:
                sessions = {d: load_session(d, fetch=True) for d in days}
            except SessionUnavailable as exc:
                parser.error(f"cannot score yet: {exc} (bars are final after 20:00 ET)")
        else:
            sessions = _sessions(days, log)
        if len(runs) == 1:
            print(write_report(runs[0], sessions))
        else:  # merged scorecard of several runs: printed, no run directory is overwritten
            from .evaluate import render_text, score

            print(render_text(score(rows, sessions)))
        return 0

    from .data import trading_days
    from .runner import estimate, live as run_live, replay as run_replay, write_report

    model, model_name = _model(args)
    baselines = _baselines(args)

    if args.command == "live":
        if model is None:
            parser.error("live needs a model")
        run_live(args.run, args.date, model=model, model_name=model_name, variant=args.variant,
                 feed=args.feed, baselines=baselines, log=log)
        log("Morning recorded. Score it after the close: report --run " + str(args.run))
        return 0

    variants = [v for v in args.variants.split(",") if v]
    unknown = set(variants) - set(VARIANTS)
    if unknown:
        parser.error(f"unknown variants: {sorted(unknown)}")
    days = trading_days(args.start, args.end)
    sessions = _sessions(days, log)
    days = [d for d in days if d in sessions]
    if not days:
        parser.error("no usable cached sessions in range; run prefetch first")

    paid = model is not None and not args.fake and args.backend == "api"
    if paid and not args.estimate and args.max_cost_usd is None:
        parser.error("a paid API replay needs --max-cost-usd (run --estimate first)")

    if args.estimate:
        if model is None:
            parser.error("--estimate needs a model")
        print(json.dumps({"sessions": len(days), **estimate(days, sessions, variants, model)}, indent=2))
        return 0

    run = run_replay(args.run, days, sessions=sessions, model=model, model_name=model_name,
                     variants=variants if model else [], baselines=baselines, workers=args.workers,
                     max_cost_usd=args.max_cost_usd, log=log)
    print(write_report(run, sessions))
    return 0


def _mytrades_command(args, parser, log):
    from .context import attach_context
    from .cross import attach_cross
    from .data import load_session
    from .model import ClaudeForecaster
    from .mytrades import DECISION_SCHEMA, ensure_stocks, render, replay, score, select_trades, validate_call

    if args.model in ("none", "fake"):
        parser.error("mytrades needs a Claude model")
    picks = select_trades(json.loads(args.journal.read_text()))
    sessions = {}
    for day in sorted({p["date"] for p in picks}):
        try:
            sessions[day] = attach_cross(attach_context(load_session(day, fetch=True), fetch=True), fetch=True)
        except Exception as exc:
            log(f"skip {day}: {type(exc).__name__}: {exc}")
    picks = [p for p in picks if p["date"] in sessions]   # e.g. today, before its data is final
    ensure_stocks(picks, fetch=True)
    thinking = 2048 if args.thinking == "adaptive" else 0
    model = ClaudeForecaster(args.model, Path(__file__).with_name("prompt_mytrades.txt").read_text(),
                             backend=args.backend, thinking_budget=thinking, effort=args.effort,
                             max_tokens=args.max_tokens, max_retries=args.retries,
                             schema=DECISION_SCHEMA, validate=validate_call)
    model.settings = {"model": args.model, "backend": args.backend, "effort": args.effort,
                      "thinking": args.thinking, "mode": "mytrades"}
    if args.backend == "api":
        parser.error("mytrades runs on the Claude plan only (--backend cli)")
    name = f"{args.model}@{args.effort}+cli"
    run, results = replay(args.run, picks, sessions=sessions, model=model, model_name=name,
                          workers=args.workers, log=log)
    text = render(score(results), results)
    (run.dir / "mytrades_report.txt").write_text(text + "\n")
    print(text)
    return 0


def _trade_command(args, parser, log):
    from .data import trading_days
    from .runner import Run
    from .trades import render_trades, replay, score_trades

    if args.command == "trade-report":
        runs = [Run(d, json.loads((d / "run.json").read_text())) for d in args.run]
        rows = [row for r in runs for row in r.rows()]
        sessions = _sessions(sorted({row["date"] for row in rows}), log)
    else:
        variants = [v for v in args.variants.split(",") if v]
        if set(variants) - set(VARIANTS):
            parser.error(f"unknown variants: {sorted(set(variants) - set(VARIANTS))}")
        model, model_name = _model(args, trade=True)
        if model is None:
            parser.error("trade needs a model ('fake' for a dry run)")
        if not args.fake and args.backend == "api" and args.max_cost_usd is None:
            parser.error("a paid API run needs --max-cost-usd")
        days = trading_days(args.start, args.end)
        sessions = _sessions(days, log, cross="full" in variants)
        days = [d for d in days if d in sessions]
        if not days:
            parser.error("no usable cached sessions in range; run prefetch first")
        runs = [replay(args.run, days, sessions=sessions, model=model, model_name=model_name,
                       variants=variants, workers=args.workers, max_cost_usd=args.max_cost_usd, log=log)]
        rows = runs[0].rows()
    report = score_trades(rows, sessions)
    text = render_trades(report)
    if len(runs) == 1:  # a merged report is printed only, so no run's report is overwritten
        (runs[0].dir / "trade_report.json").write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
        (runs[0].dir / "trade_report.txt").write_text(text + "\n")
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
