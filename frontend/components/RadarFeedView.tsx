"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useRef, useState } from "react";
import { useAppAccess } from "@/components/AccessProvider";
import { copilotStatus } from "@/lib/copilot";
import {
  MEASURE_LABELS, RATINGS, RULE_TAGS, STATUS_TEXT, coverageLine, getEvent, getFeed, getSetups, headlineMeta, measureText, newsLine, nyTime, rateEvent,
  recordVisit, radarEventChartHref, radarEventId, radarRating, radarSession, type OutsideCheckpoint, type RadarDetail, type RadarFeed, type RadarFeedEvent, type RadarNews, type RadarRating,
  type RadarSetupCard, type RadarSetups as Setups,
} from "@/lib/radar";
import AskCopilot from "@/components/copilot/AskCopilot";
import PlanATrade from "@/components/copilot/PlanATrade";
import RadarMovers from "@/components/RadarMovers";
import RadarSetups, { SetupCard } from "@/components/RadarSetups";
import { cn } from "@/lib/utils";

const NEVER_VISITED = "1970-01-01T00:00:00Z";
const STATE_TONE = { off: "text-muted-foreground", no_data: "text-muted-foreground", recording: "text-foreground", stale: "text-red-400" } as const;
const DIRECTION = {
  up: { label: "Up", className: "bg-emerald-500/10 text-emerald-400" },
  down: { label: "Down", className: "bg-red-500/10 text-red-400" },
};
const RULE_FLAG_KINDS = new Set<string>(["relative_to_spy", "relative_to_sector", "group_move"]);
const KIND = { relative_to_spy: "vs SPY", relative_to_sector: "vs sector", group_move: "Group move", dip_turn: "Dip turning up", gap_reversal: "Gap reversal" };

function OutsideList({ checkpoints }: { checkpoints: OutsideCheckpoint[] }) {
  return <section aria-label="Outside your list" className="rounded-lg border bg-card p-3.5">
    <h2 className="text-[13.5px] font-semibold">Outside your list</h2>
    <p className="mt-1 text-xs text-muted-foreground">Liquid stocks beyond Radar’s 169. Largest moves of at least 4.5 points vs SPY since the previous close.</p>
    {!checkpoints.length && <p className="mt-2 text-xs">No checkpoint saved for this session.</p>}
    {checkpoints.map((scan, i) => <details key={scan.as_of} open={i === 0} className="mt-2 border-t">
      <summary className="cursor-pointer py-2 text-xs font-medium">
        {nyTime(scan.as_of)} ET · {scan.status === "unavailable" ? "scan unavailable" : `${scan.rows.length} shown · ${scan.covered}/${scan.requested} stocks with fresh data`}
      </summary>
      {scan.status === "ok" && (scan.rows.length ? <table className="w-full text-xs">
        <thead className="text-muted-foreground"><tr><th className="text-left">Stock</th><th className="text-right">vs SPY</th>{scan.source === "tradier-quotes"
          ? <th className="text-right" title="Last price times the day's volume so far: an estimate, the quote has no VWAP">Day $ volume (est.)</th>
          : <th className="text-right">Day $ volume</th>}</tr></thead>
        <tbody>{scan.rows.map(r => <tr key={r.symbol} className="border-t">
          <td className="py-1.5 font-medium">{r.symbol}{r.sector && <span className="block text-muted-foreground">{r.sector}</span>}</td>
          <td className="text-right tabular-nums">{r.move_vs_spy_pp > 0 ? "+" : "−"}{Math.abs(r.move_vs_spy_pp).toFixed(2)} pp</td>
          <td className="text-right tabular-nums">${(r.dollar_volume / 1_000_000).toFixed(1)}M</td>
        </tr>)}</tbody>
      </table> : <p className="text-xs text-muted-foreground">No observed stock met the move and price floors.</p>)}
    </details>)}
  </section>;
}

function Evidence({ rows }: { rows: RadarDetail["event"]["evidence"] }) {
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-xs">
        <thead className="border-b text-xs font-medium text-muted-foreground">
          <tr><th className="pb-1 text-left font-medium">Symbol</th><th className="pb-1 text-right font-medium">Last</th>
            <th className="pb-1 text-right font-medium">Change</th><th className="pb-1 text-right font-medium">Quote time</th></tr>
        </thead>
        <tbody>
          {rows.map((row, i) => (
            <tr key={`${row.symbol}-${row.pass_id}-${i}`} className="border-t">
              <td className="py-1 font-medium text-foreground">{row.symbol}</td>
              <td className="py-1 text-right tabular-nums">{row.last.toFixed(2)}</td>
              <td className="py-1 text-right tabular-nums">{measureText("change_pct", row.change_pct)}</td>
              <td className="py-1 text-right tabular-nums text-muted-foreground">{nyTime(row.retrieved_at, true)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function Measures({ values }: { values: Record<string, number> }) {
  return (
    <dl className="flex flex-wrap gap-x-4 gap-y-1 text-xs">
      {Object.entries(values).map(([key, value]) => (
        <div key={key} className="flex gap-1.5">
          <dt className="text-muted-foreground">{MEASURE_LABELS[key] ?? key}</dt>
          <dd className="font-medium tabular-nums text-foreground">{measureText(key, value)}</dd>
        </div>
      ))}
    </dl>
  );
}

const CHECK_TEXT: Record<RadarNews["status"], string> = {
  found: "headlines found", none_found: "no news found — cause unknown", unavailable: "news unavailable — cause unknown",
};

function News({ news, checks, sessionDate }: { news: RadarNews | null; checks: RadarNews[]; sessionDate: string }) {
  return (
    <section aria-label="News nearby" className="space-y-1.5">
      <h3 className="text-xs font-semibold text-foreground">News nearby</h3>
      {!news && <p className="text-xs text-muted-foreground">News not checked yet.</p>}
      {news && news.status !== "found" && <p className="text-xs text-muted-foreground">{newsLine(news, sessionDate)}.</p>}
      {news && news.headlines.length > 0 && (
        <ul className="space-y-1.5">
          {news.headlines.map((h) => (
            <li key={h.url} className="min-w-0 text-xs">
              <a href={h.url} target="_blank" rel="noopener noreferrer" className="break-words text-foreground underline decoration-muted-foreground/40 underline-offset-2 hover:decoration-foreground">{h.headline}</a>
              <span className="block text-muted-foreground">{headlineMeta(h, sessionDate)}</span>
            </li>
          ))}
        </ul>
      )}
      {checks.length > 0 && (
        <p className="text-xs text-muted-foreground">
          Checked {checks.map((c) => `${nyTime(c.checked_at)} (${CHECK_TEXT[c.status]})`).join(" · ")}. Headlines published near the move; not shown to be its cause.
        </p>
      )}
    </section>
  );
}

function Detail({ event, onRated, setup }: {
  event: RadarFeedEvent; onRated: (rating: RadarRating) => void; setup?: { card: RadarSetupCard; today: string; onPlanned: (card: RadarSetupCard) => void };
}) {
  const [detail, setDetail] = useState<RadarDetail | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [rating, setRating] = useState<RadarRating | null>(event.rating);
  useEffect(() => {
    let live = true;
    getEvent(event.event_id).then((d) => { if (live) { setDetail(d); setRating(d.rating); } }, () => { if (live) setError("The saved event could not load."); });
    return () => { live = false; };
  }, [event.event_id]);
  async function rate(value: RadarRating) {
    setError(null);
    try { await rateEvent(event.event_id, value); setRating(value); onRated(value); }
    catch { setError("That rating was not saved."); }
  }
  if (!detail) return <p className="text-xs text-muted-foreground" role={error ? "alert" : "status"}>{error ?? "Loading the saved event…"}</p>;
  const symbol = detail.event.chart?.symbol ?? detail.event.symbols[0];
  return (
    <div className="space-y-3">
      {setup && <ul aria-label="Setup card"><SetupCard card={setup.card} today={setup.today} onPlanned={setup.onPlanned} /></ul>}
      <section aria-label="Original evidence" className="space-y-1.5">
        <h3 className="text-xs font-semibold text-foreground">As first saved · {nyTime(detail.event.first_seen_at, true)}</h3>
        <Measures values={detail.event.measures} />
        <Evidence rows={detail.event.evidence} />
        <p className="text-xs text-muted-foreground">
          Recording then: {detail.event.coverage.passes_recorded} of {detail.event.coverage.passes_expected} passes
          {detail.event.coverage.symbols_missing.length ? ` · missing ${detail.event.coverage.symbols_missing.join(", ")}` : ""}
          {" "}· {detail.event.rule_version}{RULE_TAGS[detail.event.rule_version] ? ` (${RULE_TAGS[detail.event.rule_version]})` : ""}
          {" "}· {detail.event.universe_version}
        </p>
      </section>
      <News news={detail.news} checks={detail.news_checks} sessionDate={detail.event.session_date} />
      <section aria-label="Revisions" className="space-y-2">
        <h3 className="text-xs font-semibold text-foreground">Later readings</h3>
        {detail.revisions.length === 0 && <p className="text-xs text-muted-foreground">No later readings yet.</p>}
        {detail.revisions.map((r) => (
          <div key={r.revision} className="space-y-1.5 rounded-md border bg-secondary/30 p-2">
            <p className="text-xs"><span className="font-medium text-foreground">{STATUS_TEXT[r.status]}</span>
              <span className="text-muted-foreground"> · {nyTime(r.recorded_at, true)}</span></p>
            {r.note && <p className="text-xs text-muted-foreground">{r.note}</p>}
            <Measures values={r.measures} />
            <Evidence rows={r.evidence} />
          </div>
        ))}
      </section>
      <div className="flex flex-wrap items-center gap-2">
        {detail.plans?.planned && <span aria-label="Plan marks" className="flex gap-1 text-[11px] font-medium">
          <span className="inline-flex h-[22px] items-center rounded-md px-2 text-[11.5px] font-medium bg-secondary text-muted-foreground">Planned</span>
          {detail.plans.traded && <span className="inline-flex h-[22px] items-center rounded-md px-2 text-[11.5px] font-medium bg-secondary text-foreground">Traded</span>}</span>}
        <PlanATrade symbol={symbol} origin="radar_event" originRef={event.event_id} line={`Radar ${nyTime(detail.event.first_seen_at, true)}: ${event.summary}`} />
        <Link href={radarEventChartHref(detail.event)} className="inline-flex h-9 items-center rounded-md border px-3 text-xs font-medium text-foreground hover:bg-secondary">
          Open chart · {symbol}
        </Link>
        <AskCopilot drawer symbol={symbol} origin={{ kind: "radar_event", ref: event.event_id }} context={`Radar ${nyTime(detail.event.first_seen_at, true)}: ${event.summary}`} />
      </div>
      <div role="group" aria-label="Was this useful?" className="space-y-1.5">
        <p className="text-xs text-muted-foreground">Was this useful? {rating ? "Your saved answer is highlighted." : "Not rated yet."}</p>
        <div className="grid grid-cols-2 gap-2 sm:flex">
          {RATINGS.map(({ value, label }) => (
            <button key={value} type="button" aria-pressed={rating === value} onClick={() => rate(value)}
              className={cn("h-10 rounded-md border px-3 text-xs font-medium transition-colors sm:h-9",
                rating === value ? "border-primary/40 bg-primary/15 text-primary" : "text-muted-foreground hover:bg-secondary hover:text-foreground")}>
              {label}
            </button>
          ))}
        </div>
      </div>
      {error && <p role="alert" className="text-xs text-red-400">{error}</p>}
    </div>
  );
}

function EventCard({ event, fresh, open, linked, onToggle, onRated, setup }: {
  event: RadarFeedEvent; fresh: boolean; open: boolean; linked: boolean; onToggle: () => void; onRated: (rating: RadarRating) => void;
  setup?: { card: RadarSetupCard; today: string; onPlanned: (card: RadarSetupCard) => void };
}) {
  const ref = useRef<HTMLLIElement>(null);
  useEffect(() => { if (linked && open) ref.current?.scrollIntoView({ block: "start" }); }, [linked, open]);
  const direction = DIRECTION[event.direction];
  const against = event.group ?? event.benchmark;
  const keys = Object.keys(event.measures).filter((k) => k !== "benchmark_change_pct" && k !== "change_pct").slice(0, 3);
  return (
    <li ref={ref} className="rounded-lg border bg-card" data-testid="radar-event">
      <button type="button" onClick={onToggle} aria-expanded={open} className="w-full min-w-0 p-3 text-left">
        <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
          <span className={cn("inline-flex h-[22px] items-center rounded-md px-2 text-[11.5px] font-medium", direction.className)}>{direction.label}</span>
          <span className="text-sm font-semibold text-foreground">{event.symbols.join(", ")}</span>
          <span className="text-xs text-muted-foreground">{KIND[event.kind]} · {against}</span>
          <span className="inline-flex h-[22px] items-center rounded-md bg-secondary px-2 text-[11.5px] text-muted-foreground"
            data-testid="radar-movers-tag" title="Movers top 10 leaders or laggards at the event's first-seen pass">
            {event.on_movers === true ? "On Movers" : event.on_movers === false ? "Not on Movers" : "Movers unavailable"}
          </span>
          {fresh && <span className="inline-flex h-[22px] items-center rounded-md px-2 text-[11.5px] font-medium bg-primary/15 text-primary">New</span>}
          {RULE_TAGS[event.rule_version] && (
            <span className="inline-flex h-[22px] items-center rounded-md px-2 text-[11.5px] font-medium bg-secondary text-muted-foreground" data-testid="radar-rules-tag">
              {RULE_TAGS[event.rule_version]}
            </span>
          )}
        </div>
        <p className="mt-1.5 text-sm text-foreground">{event.summary}</p>
        <div className="mt-1.5 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-muted-foreground">
          {keys.map((k) => <span key={k}>{MEASURE_LABELS[k] ?? k} <span className="tabular-nums text-foreground">{measureText(k, event.measures[k])}</span></span>)}
          <span>First seen {nyTime(event.first_seen_at)}</span>
          <span>{event.latest_status ? `Now: ${STATUS_TEXT[event.latest_status]}` : "No later reading yet"}</span>
          {event.rating && <span>Rated: {RATINGS.find((r) => r.value === event.rating)?.label}</span>}
        </div>
        <p className="mt-1 break-words text-xs text-muted-foreground" data-testid="radar-news-line">{newsLine(event.news, event.session_date)}</p>
      </button>
      {open && <div className="border-t p-3"><Detail event={event} onRated={onRated} setup={setup} /></div>}
    </li>
  );
}

export type RadarFeedInitial = {
  event?: string | null;
  rate?: string | null;
  session?: string | null;
  groups?: string | null;
};

export default function RadarFeedView({ initial, embedded = false }: { initial?: RadarFeedInitial; embedded?: boolean } = {}) {
  const router = useRouter();
  const { owner } = useAppAccess();
  const [feed, setFeed] = useState<RadarFeed | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [session, setSession] = useState<string | undefined>();
  const [sessionReady, setSessionReady] = useState(false);
  const [open, setOpen] = useState<string | null>(null);
  const [linked, setLinked] = useState<string | null>(null); // the event a phone alert's tap asked for
  const [unseenOnly, setUnseenOnly] = useState(true);
  const [setups, setSetups] = useState<Setups | null>(null);
  const ratedOnce = useRef<{ key: string; promise: Promise<void> } | null>(null);
  useEffect(() => {
    let live = true;
    (async () => {
      const params = new URLSearchParams(window.location.search);
      const event = radarEventId(embedded ? (initial?.event ?? null) : params.get("event"));
      const rate = radarRating(embedded ? (initial?.rate ?? null) : params.get("rate"));
      let day = embedded ? (initial?.session ?? null) : params.get("session");
      if (event && rate) {
        // A phone alert's Useful / Not useful action: the tap is the rating, saved once through the usual feedback
        // route before showing the event or handing off to the desk, and stripped right after the save so a reload
        // (or a second StrictMode effect run) cannot repeat it.
        const key = `${event}:${rate}`;
        if (ratedOnce.current?.key !== key) {
          ratedOnce.current = { key, promise: rateEvent(event, rate).then(() => undefined) };
        }
        let failed = false;
        try {
          await ratedOnce.current.promise;
        } catch {
          failed = true;
        }
        if (!live) return;
        if (failed) setNotice("That rating was not saved. You can rate the event below.");
      }
      const clean = new URL(window.location.href);
      if (clean.searchParams.has("rate")) {
        clean.searchParams.delete("rate");
        window.history.replaceState(window.history.state, "", clean);
      }
      if (!embedded && window.location.pathname === "/radar" && params.size > 0 && owner) {
        const status = await copilotStatus().catch(() => null);
        if (!live) return;
        if (status?.enabled) {
          const target = new URLSearchParams({ desk: "radar" });
          for (const key of ["event", "session", "groups"]) {
            const value = params.get(key);
            if (value) target.set(key, value);
          }
          router.replace(`/copilot-lab?${target.toString()}`);
          return;
        }
      }
      if (event && !day) {
        try { day = (await getEvent(event)).event.session_date; } catch { /* the feed's default session, then */ }
      }
      if (!live) return;
      setLinked(event); setOpen(event);
      setSession(radarSession(day)); setSessionReady(true);
    })();
    return () => { live = false; };
  }, [embedded, initial?.event, initial?.rate, initial?.session, owner, router]);
  // The last visit as it was when this page opened; opening the page records a new one.
  const baseline = useRef<string | null>(null);
  const visited = useRef(false);
  const wanted = useRef<string | undefined>(undefined);

  const load = useCallback(async (day: string | undefined, signal?: AbortSignal) => {
    try {
      const next = await getFeed(day, baseline.current ?? undefined, signal);
      if (wanted.current !== day) return; // the session changed while this read was in flight
      if (!visited.current) {
        visited.current = true;
        baseline.current = next.last_visit_at ?? NEVER_VISITED;
        if (next.state !== "off") recordVisit(next.generated_at).catch(() => {});
      }
      setFeed(next);
      setError(null);
      getSetups(next.session ?? day, signal).then((s) => { if (wanted.current === day) setSetups(s); }, () => {});
    } catch (e) {
      if ((e as Error).name !== "AbortError") setError("Radar could not be reached. Try again in a moment.");
    }
  }, []);

  useEffect(() => {
    if (!sessionReady) return;
    const controller = new AbortController();
    wanted.current = session;
    void load(session, controller.signal);
    return () => controller.abort();
  }, [load, session, sessionReady]);

  const live = feed?.coverage?.live || (feed?.outside_list !== undefined && !session);
  useEffect(() => {
    if (!live) return;
    const timer = setInterval(() => void load(session), 60_000);
    return () => clearInterval(timer);
  }, [live, load, session]);

  if (error && !feed) return <p role="alert" className="rounded-lg border bg-card p-3 text-sm text-red-400">{error}</p>;
  if (!feed) return <p role="status" className="text-sm text-muted-foreground">Loading Radar…</p>;

  const today = new Intl.DateTimeFormat("en-CA", { timeZone: "America/New_York" }).format(new Date());
  const fresh = new Set(feed.since_last_visit);
  // On the desk the rule flags are silent (study radar-rules-20261121-v1: no better than a coin flip); a linked one still opens.
  const shown = embedded ? feed.events.filter((e) => !RULE_FLAG_KINDS.has(e.kind) || e.event_id === linked) : feed.events;
  const silenced = feed.events.length - shown.length;
  // A phone/chart deep link must still open its event while the default filter is on.
  const visible = shown.filter((e) => !unseenOnly || e.on_movers !== true || e.event_id === linked);
  const newEvents = visible.filter((e) => fresh.has(e.event_id)).reverse();
  const earlier = visible.filter((e) => !fresh.has(e.event_id)).reverse();
  const rated = (id: string) => (rating: RadarRating) =>
    setFeed((f) => f && { ...f, events: f.events.map((e) => e.event_id === id ? { ...e, rating } : e) });
  const planned = (next: RadarSetupCard) =>
    setSetups((s) => s && { ...s, setups: s.setups.map((c) => c.id === next.id ? next : c),
      scorecard: s.scorecard.map((r) => r.kind === next.kind && r.direction === next.direction && next.plan.state === "planned"
        ? { ...r, planned: r.planned + 1 } : r) });
  const shownSetups = setups && setups.session === feed.session ? setups : null;
  const setupOf = new Map((shownSetups?.setups ?? []).map((c) => [c.event_id, c]));
  const card = (e: RadarFeedEvent) => {
    const setup = setupOf.get(e.event_id);
    return (
      <EventCard key={e.event_id} event={e} fresh={fresh.has(e.event_id)} open={open === e.event_id} linked={linked === e.event_id}
        onToggle={() => setOpen(open === e.event_id ? null : e.event_id)} onRated={rated(e.event_id)}
        setup={setup && { card: setup, today, onPlanned: planned }} />
    );
  };

  // Off, no-data or stale recordings lead the page; a healthy recording is one quiet line after the developments.
  const warn = feed.state !== "recording";
  const picker = feed.session && (feed.state !== "off" || feed.outside_list !== undefined) ? (
    <div className="flex items-center gap-2 text-xs text-muted-foreground">
      <label htmlFor="radar-session">Session</label>
      <select id="radar-session" value={feed.session} onChange={(e) => { setOpen(null); setSession(e.target.value);
        if (!embedded) {
          const url = new URL(window.location.href); url.searchParams.set("session", e.target.value);
          window.history.replaceState(window.history.state, "", url);
        } }}
        className="h-9 rounded-md border bg-background px-2 text-xs text-foreground">
        {Array.from(new Set([feed.session, ...(feed.sessions ?? [])])).sort().reverse().map((d) => <option key={d} value={d}>{d}</option>)}
      </select>
    </div>
  ) : null;
  const status = (
    <div className={cn("rounded-lg border bg-card px-3.5", warn ? "py-2.5" : "py-2")} role="status" data-testid="radar-coverage">
      <p className={cn(warn ? "text-sm" : "text-xs", STATE_TONE[feed.state])}>{coverageLine(feed)}{feed.coverage && ` · Universe ${feed.coverage.universe_version}`}</p>
      {feed.coverage && feed.coverage.symbols_missing.length > 0 && (
        <p className="mt-1 text-xs text-muted-foreground">Not in the latest pass: {feed.coverage.symbols_missing.slice(0, 12).join(", ")}{feed.coverage.symbols_missing.length > 12 ? "…" : ""}</p>
      )}
      {feed.state === "off" && picker && <div className="mt-1.5">{picker}</div>}
    </div>
  );

  return (
    <div className="space-y-4">
      {warn && status}
      {error && <p role="alert" className="text-xs text-red-400">{error}</p>}
      {notice && <p role="alert" className="text-xs text-red-400">{notice}</p>}

      {feed.state !== "off" && <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 className="text-[13.5px] font-semibold tracking-tight">Developments</h2>
        {picker}
        <label className="flex min-h-11 cursor-pointer items-center gap-2 text-xs text-muted-foreground">
          <input type="checkbox" checked={unseenOnly} onChange={(e) => setUnseenOnly(e.target.checked)} />
          Not on Movers
        </label>
      </div>}
      {unseenOnly && shown.length > 0 && <p className="text-xs text-muted-foreground">
        Movers membership when first seen. Unavailable comparisons and linked events remain visible.
      </p>}
      {silenced > 0 && <p className="text-xs text-muted-foreground" data-testid="radar-silenced">
        {silenced} rule flag{silenced === 1 ? "" : "s"} (vs SPY, vs sector, group) not shown: they tested no better than a coin flip.
      </p>}
      {shown.length > 0 && visible.length === 0 && <p className="rounded-lg border border-dashed p-4 text-sm text-muted-foreground">
        All developments were on Movers when first seen. Clear Not on Movers to show them.
      </p>}

      {feed.state !== "off" && shown.length === 0 && silenced === 0 && (
        <p className="rounded-lg border border-dashed p-4 text-sm text-muted-foreground">
          {feed.state === "no_data" ? "Nothing has been recorded for this session yet." : "Radar has not produced any developments yet for this session. The recording status below shows what it has covered."}
        </p>
      )}
      {newEvents.length > 0 && (
        <section aria-label="New since your last visit" className="space-y-2">
          <h2 className="text-[13.5px] font-semibold tracking-tight">New since your last visit</h2>
          <ul className="space-y-2">{newEvents.map(card)}</ul>
        </section>
      )}
      {earlier.length > 0 && (
        <section aria-label={feed.session === today ? "Earlier today" : "Earlier in this session"} className="space-y-2">
          <h2 className="text-[13.5px] font-semibold tracking-tight">{feed.session === today ? "Earlier today" : "Earlier in this session"}</h2>
          <ul className="space-y-2">{earlier.map(card)}</ul>
        </section>
      )}
      {shownSetups && <RadarSetups data={shownSetups} today={today} onPlanned={planned} />}
      {!warn && status}
      {feed.outside_list && <OutsideList checkpoints={feed.outside_list} />}
      {feed.state !== "off" && <RadarMovers session={session ?? feed.session ?? undefined} initialGroups={initial?.groups} syncUrl={!embedded} />}
    </div>
  );
}
