"use client";
import * as React from "react";
import Link from "next/link";
import { apiUrl } from "@/lib/api";
import {
  facts,
  type Candle,
  type Prompt,
  type Choice,
  type Row,
  type Direction,
} from "../types";
import styles from "../Replay.module.css";
type Ext = { high: number; low: number; from: string; to: string } | null;
type Frame = Prompt & { minute: number; extended: Ext };
type StepRow = Omit<Row, "d" | "t"> & {
  d: Frame & { day: string; symbol: string };
  t: Choice & { minute: number };
};
type Study = { current: Frame | null; rows: StepRow[] };
const path = "/market-context/level-replay/step";
const time = (n: number) =>
  new Date(Date.UTC(2000, 0, 1, 9, 30 + n)).toISOString().slice(11, 16);
const price = (n: number) =>
  "$" + (Number(n.toFixed(2)) === n ? n.toFixed(2) : String(n));
const pct = (n: number) => (n > 0 ? "+" : "") + n.toFixed(2) + "%";
const cash = (n: number | null) =>
  n == null ? "—" : (n < 0 ? "−" : "+") + "$" + Math.abs(n).toFixed(2);
function aggregate(bars: (Candle | null)[], size: number): (Candle | null)[] {
  const result: (Candle | null)[] = [];
  for (let i = 0; i < bars.length; i += size) {
    const group = bars.slice(i, i + size);
    if (group.some((x) => !x)) {
      result.push(null);
      continue;
    }
    const g = group as Candle[];
    result.push([
      g[0][0],
      Math.max(...g.map((x) => x[1])),
      Math.min(...g.map((x) => x[2])),
      g[g.length - 1][3],
    ]);
  }
  return result;
}
function Chart({
  bars,
  interval,
  level,
  onPick,
  label,
  candleMinutes = interval,
  decisionMinute,
}: {
  bars: (Candle | null)[];
  interval: number;
  level: number | null;
  onPick?: (n: number) => void;
  label: string;
  candleMinutes?: number;
  decisionMinute?: number;
}) {
  const ref = React.useRef<HTMLDivElement>(null);
  const [width, setWidth] = React.useState(500);
  const [hover, setHover] = React.useState<number | null>(null);
  React.useLayoutEffect(() => {
    const e = ref.current!;
    const o = new ResizeObserver(() => setWidth(e.clientWidth));
    o.observe(e);
    setWidth(e.clientWidth);
    return () => o.disconnect();
  }, []);
  const data = aggregate(bars, interval),
    valid = data.flatMap((b) => (b ? [b[1], b[2]] : []));
  const low = Math.min(...valid),
    high = Math.max(...valid),
    span = Math.max(high - low, 0.1);
  const bottom = low - span * 0.13,
    top = low + span * 1.13,
    right = Math.max(80, width - 62),
    h = width > 480 ? 326 : 232;
  const x = (i: number) => 8 + ((i + 0.5) * (right - 12)) / data.length;
  const y = (v: number) => 12 + ((top - v) / (top - bottom)) * (h - 38);
  const w = Math.max(1.5, Math.min(20, ((right - 12) / data.length) * 0.65));
  return (
    <div className="chart" ref={ref}>
      <div className="ohlc">
        {label}{" "}
        {hover !== null && data[hover]
          ? (data[hover] as Candle).map((v, i) => (
              <span key={i}>
                {"OHLC"[i]} <em>{price(v)}</em>
              </span>
            ))
          : null}
      </div>
      <svg
        role="img"
        aria-label={label + (onPick ? " · tap to set price" : "")}
        width="100%"
        height={h}
        viewBox={`0 0 ${width} ${h}`}
        onMouseMove={(e) => {
          const r = e.currentTarget.getBoundingClientRect();
          setHover(
            Math.min(
              data.length - 1,
              Math.max(
                0,
                Math.floor(
                  ((e.clientX - r.left - 8) / (right - 12)) * data.length,
                ),
              ),
            ),
          );
        }}
        onMouseLeave={() => setHover(null)}
        onClick={(e) => {
          if (!onPick) return;
          const r = e.currentTarget.getBoundingClientRect();
          const yy = ((e.clientY - r.top) * h) / r.height;
          if (
            yy < 12 ||
            yy > h - 26 ||
            ((e.clientX - r.left) * width) / r.width > right
          )
            return;
          onPick(
            Math.round((top - ((yy - 12) / (h - 38)) * (top - bottom)) * 100) /
              100,
          );
        }}
      >
        {[0, 0.25, 0.5, 0.75, 1].map((v) => {
          const p = low + v * span;
          return (
            <g key={v}>
              <line x1={4} x2={right} y1={y(p)} y2={y(p)} stroke="#303846" />
              <text x={right + 4} y={y(p) + 4} fill="#aab6c8" fontSize="10">
                {p.toFixed(2)}
              </text>
            </g>
          );
        })}
        {data.map(
          (b, i) =>
            b && (
              <g
                key={i}
                fill={b[3] >= b[0] ? "#61d4b5" : "#fb949e"}
                stroke={b[3] >= b[0] ? "#61d4b5" : "#fb949e"}
              >
                <line x1={x(i)} x2={x(i)} y1={y(b[1])} y2={y(b[2])} />
                <rect
                  x={x(i) - w / 2}
                  y={Math.min(y(b[0]), y(b[3]))}
                  width={w}
                  height={Math.max(1, Math.abs(y(b[0]) - y(b[3])))}
                />
              </g>
            ),
        )}
        {decisionMinute != null && decisionMinute < bars.length && (
          <g>
            <line
              x1={x(decisionMinute / interval - 0.5)}
              x2={x(decisionMinute / interval - 0.5)}
              y1={8}
              y2={h - 26}
              stroke="#abc7ff"
              strokeDasharray="3 3"
            />
            <text
              x={x(decisionMinute / interval - 0.5) + 4}
              y={10}
              fill="#abc7ff"
              fontSize="10"
            >
              Decision
            </text>
          </g>
        )}
        {level !== null && level >= bottom && level <= top && (
          <line
            x1={4}
            x2={right}
            y1={y(level)}
            y2={y(level)}
            stroke="#abc7ff"
            strokeWidth="2"
            strokeDasharray="4 3"
          />
        )}
        {Array.from(
          new Set([0, Math.floor(data.length / 2), data.length - 1]),
        ).map((i) => (
          <text
            key={i}
            x={Math.max(18, x(i))}
            y={h - 5}
            textAnchor="middle"
            fill="#aab6c8"
            fontSize="10"
          >
            {time(i * candleMinutes)}
          </text>
        ))}
      </svg>
    </div>
  );
}
async function request(body?: object, wait = false): Promise<Study> {
  const response = await fetch(apiUrl(path + (wait ? "/wait" : "")), {
    method: body ? "POST" : "GET",
    cache: "no-store",
    signal: AbortSignal.timeout(20000),
    headers: body ? { "Content-Type": "application/json" } : undefined,
    body: body ? JSON.stringify(body) : undefined,
  });
  if (response.status === 409)
    throw new Error("Progress changed on another device. Refresh to continue.");
  if (!response.ok) throw new Error("Replay unavailable. Refresh to retry.");
  const data = await response.json();
  if (!Array.isArray(data.rows) || (!data.current && data.rows.length !== 100))
    throw new Error("Invalid replay response.");
  return data;
}
export default function Step() {
  const [study, setStudy] = React.useState<Study | null>(null),
    [error, setError] = React.useState(""),
    [busy, setBusy] = React.useState(true);
  const [interval, setInterval] = React.useState(1),
    [prior, setPrior] = React.useState(false),
    [board, setBoard] = React.useState(false);
  const [level, setLevel] = React.useState(""),
    [side, setSide] = React.useState<Direction | null>(null);
  const [kind, setKind] = React.useState<"trade" | "pass" | "known">("trade");
  const [review, setReview] = React.useState<number | null>(null);
  const inFlight = React.useRef(false);
  const [needsRefresh, setNeedsRefresh] = React.useState(false);
  async function load(
    body?: { id: number; minute: number; [key: string]: unknown },
    wait = false,
  ) {
    if (inFlight.current) return;
    inFlight.current = true;
    setBusy(true);
    setError("");
    try {
      const next = await request(body, wait);
      setStudy(next);
      setPrior(false);
      setNeedsRefresh(false);
      setLevel("");
      setSide(null);
      setKind("trade");
      setReview(null);
      if (body && !wait) {
        setBoard(false);
        setReview(body.id - 1);
        window.scrollTo(0, 0);
      }
    } catch (e) {
      if (body) setNeedsRefresh(true);
      setError(
        (e instanceof Error ? e.message : "Connection failed.") +
          (body
            ? " If the response was lost, refresh to check saved progress."
            : ""),
      );
    } finally {
      inFlight.current = false;
      setBusy(false);
    }
  }
  React.useEffect(() => {
    let disposed = false;
    request()
      .then(
        (value) => {
          if (!disposed) setStudy(value);
        },
        (reason) => {
          if (!disposed)
            setError(
              reason instanceof Error ? reason.message : "Cannot open replay.",
            );
        },
      )
      .finally(() => {
        if (!disposed) setBusy(false);
      });
    return () => {
      disposed = true;
    };
  }, []);
  const row = review === null ? null : study?.rows[review],
    d = row?.d ?? study?.current;
  const n = Number(level),
    valid =
      !!d &&
      n > 0 &&
      n <= 10000000 &&
      (n !== d.bars[d.minute - 1]?.[3] ||
        (Math.max(...d.bars.map((b) => b?.[1] ?? -Infinity)) !==
          Math.min(...d.bars.map((b) => b?.[2] ?? Infinity)) &&
          (n === Math.max(...d.bars.map((b) => b?.[1] ?? -Infinity)) ||
            n === Math.min(...d.bars.map((b) => b?.[2] ?? Infinity)))));
  const canLock = !!d && (kind !== "trade" || (valid && side !== null));
  function pick(v: number) {
    setPrior(false);
    setLevel(String(v));
    setKind("trade");
  }
  function waitForBars(by: number) {
    if (!d || busy || needsRefresh || row) return;
    void load({ id: d.id, minute: d.minute, by }, true);
  }
  function lock() {
    if (!d || !canLock || busy || needsRefresh || row) return;
    void load({
      id: d.id,
      minute: d.minute,
      kind,
      side: kind === "trade" ? side : null,
      level: kind === "trade" ? n : null,
      note: "",
    });
  }
  const last = d?.bars[d.minute - 1]?.[3];
  const active = !board && !row && !!study?.current;
  const paired = study?.rows.filter((r) => r.delta != null) ?? [];
  const meanNet = (leg: "a" | "b") =>
    paired.length
      ? cash(paired.reduce((sum, r) => sum + r[leg].net!, 0) / paired.length)
      : "—";
  return (
    <div className={styles.root + " " + styles.step}>
      <div className="head toolbar">
        <div>
          <Link href="/market-lens/replay" className="eyebrow">
            ← Blind replay
          </Link>
          <h1>Step replay</h1>
        </div>
        <div className="actions">
          <button
            disabled={busy || (!study?.current && !row)}
            onClick={() => {
              setBoard(!board);
              setReview(null);
            }}
          >
            {board && study?.current ? "Continue" : "History"}{" "}
            {study?.rows.length ?? 0}
          </button>
          <button disabled={busy} onClick={() => void load()}>
            Refresh
          </button>
        </div>
      </div>
      {error && <p role="alert">{error}</p>}
      {!study && !error && <p role="status">Loading replay…</p>}
      {(board || (!d && study)) && study ? (
        <section className="panel">
          <h2>Locked decisions</h2>
          <p>Step replay · {study.rows.length} / 100</p>
          <p className="small">
            {paired.length} paired mornings · Mean simulated net · You{" "}
            {meanNet("a")} · Auto {meanNet("b")}
          </p>
          <p className="small">
            Passes and untriggered plans count as zero. Familiar and unpriced
            pairs are excluded.
          </p>
          {study.rows.map((r, i) => (
            <button
              className="row"
              key={r.t.id}
              onClick={() => {
                setReview(i);
                setBoard(false);
                setPrior(false);
              }}
            >
              <b>{r.d.symbol}</b>
              <span>
                {r.d.day} · {time(r.t.minute)}
              </span>
              <span>{r.a.status}</span>
              <b>{cash(r.a.net)}</b>
            </button>
          ))}
          {study.current && (
            <button
              onClick={() => {
                setBoard(false);
                setReview(null);
              }}
            >
              Continue
            </button>
          )}
        </section>
      ) : (
        d && (
          <>
            <div className="head">
              <div>
                <div className="eyebrow">
                  Morning {d.id} / 100 · {time(d.minute)} ET
                </div>
                <h2>
                  {row
                    ? row.d.symbol + " · " + row.d.day
                    : "Read the structure"}
                </h2>
              </div>
            </div>
            <div className="workspace">
              <section className="panel market">
                <div className="stats">
                  <span>
                    Last <b>{price(d.bars[d.minute - 1]![3])}</b>
                  </span>
                  <span>
                    Prior close <b>{price(facts(d).prevClose)}</b>
                  </span>
                  <span>
                    Gap{" "}
                    <b>{pct((d.bars[0]![0] / facts(d).prevClose - 1) * 100)}</b>
                  </span>
                  <span>
                    Today{" "}
                    <b>
                      {pct(
                        (d.bars[d.minute - 1]![3] / d.bars[0]![0] - 1) * 100,
                      )}
                    </b>
                  </span>
                  <span>
                    SPY{" "}
                    <b>
                      {d.spy
                        ? pct((d.spy[d.minute - 1][3] / d.spy[0][0] - 1) * 100)
                        : "—"}
                    </b>
                  </span>
                </div>
                <div className="range">
                  <span>Prior high {price(facts(d).prevHigh)}</span>
                  <span>Prior low {price(facts(d).prevLow)}</span>
                </div>
                <div className="range">
                  <span>
                    {d.extended
                      ? "Overnight H/L · 16–20 + 04–09:30 ET"
                      : "Overnight unavailable"}
                  </span>
                  {d.extended && (
                    <>
                      <span>H {price(d.extended.high)}</span>
                      <span>L {price(d.extended.low)}</span>
                    </>
                  )}
                </div>
                <div className="top">
                  <div className="tabs">
                    <button
                      aria-pressed={!prior}
                      onClick={() => setPrior(false)}
                    >
                      Today
                    </button>
                    <button aria-pressed={prior} onClick={() => setPrior(true)}>
                      Prior session
                    </button>
                  </div>
                  {!prior && (
                    <div className="tabs">
                      {[1, 5].map((i) => (
                        <button
                          key={i}
                          aria-pressed={interval === i}
                          onClick={() => setInterval(i)}
                        >
                          {i}m
                        </button>
                      ))}
                    </div>
                  )}
                </div>
                <Chart
                  key={String(prior) + interval + d.id}
                  bars={prior ? d.prior : d.bars}
                  interval={prior ? 1 : interval}
                  candleMinutes={prior ? 30 : interval}
                  decisionMinute={row && !prior ? d.minute : undefined}
                  label={
                    prior
                      ? "Prior session · 30m"
                      : row
                        ? `Revealed session · decision ${time(d.minute)} ET`
                        : `Today · ${time(d.minute)} ET` +
                          (d.minute % interval ? " · partial candle" : "")
                  }
                  level={row ? row.t.level : Number(level) || null}
                  onPick={active && !prior ? pick : undefined}
                />
                {active && (
                  <div className="actions stepWait" aria-live="polite">
                    <b>{time(d.minute)} ET</b>
                    {d.minute < 60 ? (
                      <>
                        <button
                          disabled={busy || needsRefresh}
                          onClick={() => waitForBars(1)}
                        >
                          Wait +1m
                        </button>
                        {d.minute < 59 && (
                          <button
                            disabled={busy || needsRefresh}
                            onClick={() => waitForBars(5)}
                          >
                            Wait +{Math.min(5, 60 - d.minute)}m
                          </button>
                        )}
                      </>
                    ) : (
                      <span>Final decision time</span>
                    )}
                  </div>
                )}
                {active && (
                  <p className="small">
                    {prior
                      ? "Prior session · 30m."
                      : "Tap today’s chart to set a level."}{" "}
                    Last look 10:30 ET.
                  </p>
                )}
              </section>
              <aside className="panel sheet">
                {row ? (
                  <>
                    <h3>Locked result</h3>
                    {row.t.kind === "trade" && (
                      <p>
                        {row.t.side === 1 ? "Bullish" : "Bearish"} · Trigger{" "}
                        {price(row.t.level!)}
                      </p>
                    )}
                    <p>
                      Your plan {cash(row.a.net)} · Auto {cash(row.b.net)}
                    </p>
                    {[
                      ["Your plan", row.a],
                      ["Auto", row.b],
                    ].map(([name, leg]) => {
                      const l = leg as Row["a"];
                      return (
                        <div className="leg" key={String(name)}>
                          <b>
                            {String(name)} · {l.status}
                          </b>
                          {l.plan && (
                            <p className="small">
                              {l.plan.side === 1 ? "Bullish" : "Bearish"} ·{" "}
                              {price(l.plan.level)}
                            </p>
                          )}
                          {l.confirm != null && (
                            <p className="small">Confirmed {time(l.confirm)}</p>
                          )}
                          {l.entry != null && l.exit != null && (
                            <p className="small">
                              Entry {time(l.entry)} · Exit {time(l.exit)}
                            </p>
                          )}
                        </div>
                      );
                    })}
                    <button
                      onClick={() => {
                        setReview(null);
                        setBoard(false);
                        window.scrollTo(0, 0);
                      }}
                    >
                      {study?.current ? "Continue" : "Finish"}
                    </button>
                    <button
                      onClick={() => {
                        setReview(null);
                        setBoard(true);
                        window.scrollTo(0, 0);
                      }}
                    >
                      History
                    </button>
                  </>
                ) : (
                  <>
                    <h3 className="eyebrow">Your plan</h3>
                    <div className="tabs">
                      {(["trade", "pass", "known"] as const).map((k) => (
                        <button
                          key={k}
                          aria-pressed={kind === k}
                          onClick={() => setKind(k)}
                        >
                          {k === "trade"
                            ? "Trade"
                            : k === "pass"
                              ? "Pass"
                              : "Familiar"}
                        </button>
                      ))}
                    </div>
                    {kind === "trade" && (
                      <>
                        <div className="stepPresets">
                          {[
                            [
                              "Today high",
                              Math.max(
                                ...d.bars.map((b) => b?.[1] ?? -Infinity),
                              ),
                            ],
                            [
                              "Today low",
                              Math.min(
                                ...d.bars.map((b) => b?.[2] ?? Infinity),
                              ),
                            ],
                            ["Prior high", facts(d).prevHigh],
                            ["Prior low", facts(d).prevLow],
                            ["Prior close", facts(d).prevClose],
                            ...(d.extended
                              ? [
                                  ["Overnight high", d.extended.high],
                                  ["Overnight low", d.extended.low],
                                ]
                              : []),
                          ].map(([name, value]) => (
                            <button
                              key={String(name)}
                              aria-label={String(name)}
                              onClick={() => pick(Number(value))}
                            >
                              <span>{String(name)}</span>
                              <b>{price(Number(value))}</b>
                            </button>
                          ))}
                        </div>
                        <label className="stepPrice">
                          Trigger price
                          <input
                            aria-label="Trigger price"
                            placeholder="Enter price"
                            inputMode="decimal"
                            type="number"
                            min="0.01"
                            step="any"
                            value={level}
                            onChange={(e) => setLevel(e.target.value)}
                          />
                        </label>
                        {valid && last != null && (
                          <p className="small">
                            Trigger when a one-minute close is strictly{" "}
                            {n > last ||
                            (n === last &&
                              n ===
                                Math.max(
                                  ...d.bars.map((b) => b?.[1] ?? -Infinity),
                                ))
                              ? "above"
                              : "below"}{" "}
                            {String(n)}.
                          </p>
                        )}
                        <div className="tabs">
                          {([1, -1] as const).map((s) => (
                            <button
                              key={s}
                              aria-pressed={side === s}
                              onClick={() => setSide(s)}
                            >
                              {s === 1 ? "Bullish" : "Bearish"}
                            </button>
                          ))}
                        </div>
                      </>
                    )}
                    <button
                      className="primary"
                      disabled={!canLock || busy || needsRefresh}
                      onClick={lock}
                    >
                      Lock and reveal
                    </button>
                    <p className="small">
                      This locks across devices. A one-minute close through the
                      level in the next 30 minutes triggers entry a minute
                      later. Exit after 15 minutes. Auto follows the nearer high
                      or low at the same time. Simulates $1,000 of fractional
                      stock with 3¢ per share each way.
                    </p>
                  </>
                )}
              </aside>
            </div>
          </>
        )
      )}
      <p className="caption">
        Exploratory practice · Separate from your blind replay. Stock simulation
        with $1,000 exposure and modeled costs.
      </p>
    </div>
  );
}
