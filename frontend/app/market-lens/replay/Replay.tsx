"use client";
import * as React from "react";
import Link from "next/link";
import { lensPrice as money } from "@/lib/lensWindow";
import { apiUrl } from "@/lib/api";
import {
  type Direction,
  type Choice,
  type Leg,
  type Row,
  type Prompt,
  type Study,
  type Summary,
  facts,
  crossing,
} from "./types";
import styles from "./Replay.module.css";
const time = (i: number) => new Date(Date.UTC(2000, 0, 1, 9, 30 + i)).toISOString().slice(11, 16);
const inputPrice = (n: number) => money(n).slice(1);
const fmt = (n: number | null | undefined, suffix: string, digits: number) =>
  n == null
    ? "—"
    : (Math.abs(n) < 0.5 / 10 ** digits ? "" : n > 0 ? "+" : "−") + Math.abs(n).toFixed(digits) + suffix;
const cash = (n?: number | null) =>
  n == null ? "—" : (Math.abs(n) < 0.005 ? "" : n > 0 ? "+" : "−") + "$" + Math.abs(n).toFixed(2);
const pct = (n?: number | null) => fmt(n, "%", 2);
const tone = (n?: number | null) => (n == null || Math.abs(n) < 0.005 ? "" : n > 0 ? "pos" : "neg");
const label = (n: Direction) => (n > 0 ? "Bullish" : "Bearish");
const move = (n: Direction) => (n > 0 ? "above" : "below");
const explain = (e: unknown) => (e instanceof Error ? e.message : "Check the connection to TradeJournal.");
const blank = () => ({
  level: "",
  kind: "unset" as Choice["kind"] | "unset",
  side: null as Direction | null,
  note: "",
});
type Draft = ReturnType<typeof blank>;
function Stats({ d }: { d: Prompt }) {
  const f = facts(d),
    s = d.spy;
  const move = 100 * (f.last / f.bars[0][0] - 1),
    gap = (f.bars[0][0] / f.prevClose - 1) * 100;
  const bench = s ? 100 * (s[14][3] / s[0][0] - 1) : null;
  return (
    <div className="stats">
      <span>
        Open to now <b className={tone(move)}>{pct(move)}</b>
      </span>
      <span>
        SPY <b className={tone(bench)}>{pct(bench)}</b>
      </span>
      <span>
        Opening gap <b className={tone(gap)}>{pct(gap)}</b>
      </span>
      <span>
        Prior close <b>{money(f.prevClose)}</b>
      </span>
    </div>
  );
}
function Chart({
  d,
  prior,
  level,
  pick,
  leg,
  locked,
}: {
  d: Prompt;
  prior: boolean;
  level: number | null;
  pick?: (v: number) => void;
  leg?: Leg;
  locked: boolean;
}) {
  const container = React.useRef<HTMLDivElement>(null);
  const [width, wide] = React.useState(570),
    [hover, setHover] = React.useState<{ val: number; i: number } | null>(null);
  React.useLayoutEffect(() => {
    const e = container.current!;
    const ro = new ResizeObserver(() => wide(e.clientWidth));
    ro.observe(e);
    wide(e.clientWidth);
    return () => ro.disconnect();
  }, []);
  const bars = prior ? d.prior : locked ? d.bars : d.bars.slice(0, 15);
  const xTime = (i: number) => time(i * (prior ? 30 : 1)),
    len = bars.length;
  const small = width < 480,
    h = small ? 257 : 332,
    margin = small ? 58 : 73,
    rail = width - margin,
    pad = 9;
  const tickPrices = bars.flatMap((x) => (x ? [x[1], x[2]] : []));
  const lo = Math.min(...tickPrices),
    hi = Math.max(...tickPrices),
    span = Math.max(hi - lo, 0.1);
  const top = hi + span * 0.15,
    bot = lo - span * 0.15;
  const minY = 19,
    maxY = h - 28;
  const x = (i: number) => pad + ((i + 0.5) * (rail - pad)) / len,
    y = (v: number) => minY + ((maxY - minY) * (top - v)) / (top - bot);
  const axis = (v: number) => v.toFixed(2);
  function point(e: React.MouseEvent<SVGSVGElement>) {
    const b = e.currentTarget.getBoundingClientRect();
    const xx = (e.clientX - b.left) * (width / b.width),
      yy = (e.clientY - b.top) * (h / b.height);
    if (xx > rail + 4 || yy > maxY + 4 || yy < minY - 4) return null;
    return {
      val: Math.max(0.01, Math.round(100 * (top - ((yy - minY) / (maxY - minY)) * (top - bot))) / 100),
      i: Math.max(0, Math.min(len - 1, Math.floor(((xx - pad) / (rail - pad)) * len))),
    };
  }
  const index = hover?.i ?? len - 1,
    c = bars[index];
  const w = Math.max(1.6, Math.min(21, ((rail - pad) / len) * 0.64));
  const tagY = (price: number) => Math.min(maxY, Math.max(minY, y(price)));
  const outside = level !== null && (level > top || level < bot);
  const axisTag = (v: number, color: string, extra: string) => (
    <g>
      <rect x={rail} y={tagY(v) - 10} width={margin} height={20} fill={color} rx="4" />
      <text x={rail + margin / 2} y={tagY(v) + 3.6} textAnchor="middle" fill="#11151a" fontWeight="bold">
        {extra}
        {axis(v)}
      </text>
    </g>
  );
  const step = prior ? 3 : locked ? (small ? 15 : 10) : 5;
  const hiddenLabel = (v: number) =>
    (level !== null && Math.abs(tagY(level) - y(v)) < 22) ||
    !!(hover && pick && Math.abs(tagY(hover.val) - y(v)) < 22);
  return (
    <div ref={container} className="chart">
      <div className="ohlc" aria-label="Candle details">
        <b>{xTime(index)}</b>
        {c
          ? c.map((v, i) => (
              <span key={i}>
                {"OHLC"[i]} <em>{money(v)}</em>
              </span>
            ))
          : "Missing candle"}
      </div>
      <svg
        role="img"
        aria-label={
          (prior
            ? "Prior session in 30 minutes"
            : locked
              ? "Revealed 1-minute chart through 10:31"
              : "First 15 one-minute bars") + (pick ? ". Tap to mark a trigger price." : "")
        }
        data-count={len}
        height={h}
        viewBox={"0 0 " + width + " " + h}
        className={pick ? "place" : ""}
        onMouseMove={(e) => setHover(point(e))}
        onMouseLeave={() => setHover(null)}
        onClick={(e) => {
          const p = point(e);
          if (pick && p) {
            setHover(null);
            pick(p.val);
          }
        }}
      >
        {!prior && locked && (
          <>
            <rect x={x(14.5)} y={minY - 4} height={maxY - minY + 6} width={rail - x(14.5)} fill="#181f2a" />
            <line x1={x(14.5)} y1={minY} x2={x(14.5)} y2={maxY} stroke="#7c8ea6" strokeDasharray="2 3" />
            <text x={x(14.5)} y={11} textAnchor="middle">
              09:45
            </text>
          </>
        )}
        {[0, 0.25, 0.5, 0.75, 1].map((n) => {
          const v = lo + n * span;
          return (
            <g key={n}>
              <line x1={3} x2={rail} y1={y(v)} y2={y(v)} stroke="#28303b" />
              {!hiddenLabel(v) && (
                <text x={width - 3} y={y(v) + 4} textAnchor="end">
                  {axis(v)}
                </text>
              )}
            </g>
          );
        })}
        {locked && !prior && leg?.entry != null && leg.exit != null && (
          <rect
            x={x(leg.entry)}
            y={minY - 3}
            width={x(leg.exit) - x(leg.entry)}
            height={maxY - minY + 6}
            fill="#8cb6ff"
            opacity=".095"
          />
        )}
        {bars.map((b, i) => {
          if (!b) return <rect key={i} x={x(i) - w / 2} y={minY} width={w} height={maxY - minY} fill="#735627" />;
          const [o, high, low, cl] = b,
            col = cl >= o ? "#47c5aa" : "#f07986";
          return (
            <g key={i} data-candle={i}>
              <line x1={x(i)} x2={x(i)} y1={y(high)} y2={y(low)} strokeWidth={1.2} stroke={col} />
              <rect
                x={x(i) - w / 2}
                y={Math.min(y(o), y(cl))}
                width={w}
                height={Math.max(1.2, Math.abs(y(o) - y(cl)))}
                fill={col}
              />
            </g>
          );
        })}
        {bars.map((_, i) =>
          i % step === 0 && x(i) < rail + 3 ? (
            <text key={i} x={Math.max(19, x(i))} y={h - 6} textAnchor="middle">
              {xTime(i)}
            </text>
          ) : null,
        )}
        {level !== null && (
          <>
            {!outside && (
              <line
                x1={4}
                x2={rail}
                y1={y(level)}
                y2={y(level)}
                stroke="#f7c37a"
                strokeWidth={1.4}
                strokeDasharray="6 3"
              />
            )}
            {(!hover || !pick || Math.abs(y(hover.val) - tagY(level)) > 22) &&
              axisTag(level, "#f7c37a", outside ? (level > top ? "↑" : "↓") : "")}
          </>
        )}
        {locked && !prior && leg?.entry != null && leg.exit != null && (
          <>
            <circle cx={x(leg.entry)} cy={y(leg.from!)} r="4.5" fill="#99c6ff" stroke="#0c1015" />
            <circle cx={x(leg.exit)} cy={y(leg.to!)} r="4.5" fill="#fff" stroke="#0c1015" />
          </>
        )}
        {hover && (
          <>
            <line
              x1={x(index)}
              x2={x(index)}
              y1={minY}
              y2={maxY}
              stroke="#bec6d5"
              opacity=".55"
              strokeDasharray="2 4"
            />
            {pick && (
              <>
                <line
                  x1={3}
                  x2={rail}
                  y1={tagY(hover.val)}
                  y2={tagY(hover.val)}
                  stroke="#b2c7e8"
                  strokeDasharray="3 3"
                />
                {axisTag(hover.val, "#c6daf7", "")}
              </>
            )}
          </>
        )}
      </svg>
      <div className="chartHint">
        {pick ? (
          <>
            <span>
              {level !== null ? (
                <span className="gold">
                  Level {money(level)}
                  {outside ? " · off scale" : ""}
                </span>
              ) : (
                "Tap the chart to set a level"
              )}
            </span>
            <span>{prior ? "Prior session · 30m" : "09:30 – 09:45 ET"}</span>
          </>
        ) : (
          <>
            <span className="gold">{level == null ? "No level" : money(level)}</span>
            <span>
              {prior ? (
                "Previous session"
              ) : leg?.entry != null ? (
                <>
                  <span className="blue">● Entry</span>　● Exit
                </>
              ) : (
                "Through 10:31 ET"
              )}
            </span>
          </>
        )}
      </div>
    </div>
  );
}
function Rules() {
  return (
    <details className="rules">
      <summary>How the blind test works</summary>
      <p>
        Read one unnamed stock at 09:45 ET. Tap the chart, enter a price or use a preset. Pick bullish to simulate
        a long and bearish for a short. A higher price waits for a close above it. A lower price waits for a close
        below. You can follow or fade the break. A previously visited level can trigger again.
      </p>
      <p>
        Only the first strict minute close through your price by 10:15 counts. Enter one full minute later and hold
        15 minutes. Example — a close at 09:50 gives an entry at 09:51 and an exit at 10:06. The shaded area after
        reveal marks the hold. The chart axis rounds to cents. Exact presets and input prices determine crossings.
      </p>
      <p>
        Auto picks the nearer opening high or low from the 09:45 close, follows the break and uses the same clock.
        Ties go to the high. Both legs model $1,000 of stock exposure, including fractional shares and available
        shorts, with 3¢ per share each way. Options, borrow costs, commissions and actual fills are outside this
        test.
      </p>
      <p>
        A pass or no trigger earns $0. Auto can still trade. A recognized chart or an unpriceable pair is logged
        and excluded. Locks are permanent across devices. All 100 dates are shuffled and distinct, from June 2023
        through December 2024. This previously researched history and immediate feedback limit what we can infer
        about future performance.
      </p>
      <p>
        Only the completed run gets a formal assessment. Only saved decisions sync across devices. Unsaved drafts
        stay on this page. The separate offline exercise uses these same mornings, so flag any charts you already
        know.
      </p>
    </details>
  );
}
function Ticket({
  d,
  x,
  change,
  choose,
  commit,
  busy,
  needsRefresh,
}: {
  d: Prompt;
  x: Draft;
  change: (p: Partial<Draft>) => void;
  choose: (p: number) => void;
  commit: () => void;
  busy: boolean;
  needsRefresh: boolean;
}) {
  const f = facts(d);
  const value = Number(x.level),
    valid = /^(?:\d+\.?\d*|\.\d+)$/.test(x.level) && (x.level.split(".")[1]?.length || 0) <= 8;
  const trigger = valid ? crossing(d, value) : null;
  const skipping = x.kind === "pass" || x.kind === "known";
  const ready = skipping || !!(trigger && x.side && x.kind === "trade");
  return (
    <aside className="sheet">
      <div className="eyebrow">Your plan</div>
      <label htmlFor="level">Trigger price</label>
      <div className="field">
        <span>$</span>
        <input
          id="level"
          inputMode="decimal"
          spellCheck={false}
          autoComplete="off"
          value={x.level}
          placeholder="Tap chart or type"
          onChange={(e) => change({ level: e.target.value.trim(), kind: "trade" })}
        />
        {x.level && (
          <button aria-label="Clear level" className="clear" onClick={() => change({ level: "" })}>
            ×
          </button>
        )}
      </div>
      <div className="presets">
        {(
          [
            ["Open high", f.hi],
            ["Open low", f.lo],
            ["Prior high", f.prevHigh],
            ["Prior low", f.prevLow],
          ] as const
        ).map(([name, v]) => (
          <button key={name} onClick={() => choose(v)} aria-pressed={value === v && !skipping}>
            <span>{name}</span>
            <b>{money(v)}</b>
          </button>
        ))}
      </div>
      <div className="label">After the break</div>
      <div className="two">
        {([1, -1] as const).map((s) => (
          <button
            key={s}
            className={s === 1 ? "bull" : "bear"}
            aria-pressed={x.side === s && !skipping}
            onClick={() => change({ kind: "trade", side: s })}
          >
            {s === 1 ? "↗" : "↘"} {label(s)}
          </button>
        ))}
      </div>
      <div className="two skip">
        <button aria-pressed={x.kind === "pass"} onClick={() => change({ kind: "pass", level: "", side: null })}>
          Pass
        </button>
        <button aria-pressed={x.kind === "known"} onClick={() => change({ kind: "known", level: "", side: null })}>
          I recognize it
        </button>
      </div>
      <div className="preview" role="status">
        {x.kind === "known" ? (
          "Exclude this familiar chart from both scores."
        ) : x.kind === "pass" ? (
          "Stay flat at $0. Auto still takes its setup."
        ) : !trigger ? (
          x.level ? (
            "Choose a valid price above or below the last close."
          ) : (
            "Pick a level and direction, or pass."
          )
        ) : (
          <>
            Close{" "}
            <b>
              {move(trigger)} {money(value)}
            </b>{" "}
            by 10:15.
            {x.side
              ? " " + (x.side === trigger ? "Follow" : "Fade") + " with a " + (x.side > 0 ? "long" : "short") + "."
              : " Choose a side."}
          </>
        )}
      </div>
      <input
        aria-label="Reason"
        className="note"
        placeholder="Why?  ·  optional note"
        maxLength={200}
        value={x.note}
        onChange={(e) => change({ note: e.target.value })}
      />
      <button className="primary" id="lock" disabled={!ready || busy || needsRefresh} onClick={commit}>
        {needsRefresh
          ? "Refresh to continue"
          : busy
            ? "Saving…"
            : x.kind === "known"
              ? "Lock exclusion & reveal"
              : x.kind === "pass"
                ? "Lock pass & reveal"
                : "Lock & reveal"}{" "}
        <span>→</span>
      </button>
      <div className="fine">Final once locked · Syncs across devices</div>
    </aside>
  );
}
function LegView({ leg }: { leg: Leg }) {
  return (
    <>
      <div className="line">
        <span>
          {leg.plan
            ? (leg.plan.side === leg.plan.cross ? "Follow" : "Fade") + " · " + label(leg.plan.side)
            : leg.status}
        </span>
        <b>{leg.status === "Filled" ? "Triggered" : leg.status}</b>
      </div>
      {leg.plan && (
        <div className="line">
          <span>
            Close {move(leg.plan.cross)} {money(leg.plan.level)}
          </span>
          <b>{leg.confirm ? time(leg.confirm) : "—"}</b>
        </div>
      )}
      {leg.entry != null ? (
        <>
          <div className="line">
            <span className="blue">● Entry · {time(leg.entry)}</span>
            <b>{money(leg.from!)}</b>
          </div>
          <div className="line">
            <span>● Exit · {time(leg.exit!)}</span>
            <b>{money(leg.to!)}</b>
          </div>
          <div className="line">
            <span>Best / worst</span>
            <b>
              {pct(leg.best)} / {pct(leg.worst)}
            </b>
          </div>
          <div className="line">
            <span>Gross → net</span>
            <b>
              {cash(leg.gross)} → {cash(leg.net)}
            </b>
          </div>
        </>
      ) : (
        <div className="preview">
          {leg.status === "Recognized"
            ? "Recognized before reveal. Excluded from the comparison."
            : leg.status === "Pass"
              ? "You passed. Compare with what Auto did."
              : leg.status === "No trigger"
                ? "No qualifying close by 10:15. This leg stayed flat."
                : "A required price was missing. The pair is excluded."}
        </div>
      )}
    </>
  );
}
function Result({
  row,
  auto,
  toggle,
  advance,
  title,
}: {
  row: Row;
  auto: boolean;
  toggle: (v: boolean) => void;
  advance: () => void;
  title: string;
}) {
  return (
    <aside className="sheet" aria-label="Locked result">
      <div className="eyebrow">Decision locked</div>
      <div className="line big">
        <span>vs Auto</span>
        <strong className={tone(row.delta)}>{row.delta == null ? "Excluded" : cash(row.delta)}</strong>
      </div>
      <div className="two compare">
        {[row.a, row.b].map((leg, i) => (
          <button key={i} aria-pressed={auto === (i === 1)} onClick={() => toggle(i === 1)}>
            <span>{i ? "Auto" : "Your plan"}</span>
            <b className={tone(leg.net)}>{cash(leg.net)}</b>
          </button>
        ))}
      </div>
      <div className="leg">
        <LegView leg={auto ? row.b : row.a} />
      </div>
      {row.t.note && <p className="quote">“{row.t.note}”</p>}
      <p className="small">
        Auto follows the nearer opening edge. Select either result to view its trade on the chart.
      </p>
      <button className="primary" id="next" onClick={advance}>
        {title} →
      </button>
      <div className="fine">One stock · $1,000 exposure · 3¢ each way</div>
    </aside>
  );
}
function Score({
  rows,
  m,
  resume,
  review,
}: {
  rows: Row[];
  m: Summary;
  resume: () => void;
  review: (i: number) => void;
}) {
  const metric = (title: string, value: number | null, interval?: number[]) => (
    <div className="value">
      <span>{title}</span>
      <strong className={tone(value)}>{cash(value)}</strong>
      {interval && (
        <small>
          95% range {cash(interval[0])} to {cash(interval[1])}
        </small>
      )}
    </div>
  );
  const detail = (title: string, value: number | null) => (
    <div className="line">
      <span>{title}</span>
      <b className={tone(value)}>{cash(value)}</b>
    </div>
  );
  return (
    <div className="score">
      <div className="scoreHead">
        <div>
          <div className="eyebrow">{m.finished ? "100 decisions locked" : rows.length + " of 100 locked"}</div>
          <h1>
            {!m.finished
              ? "Progress so far"
              : !m.enough
                ? "Too few scored trades or dates"
                : m.qualifies
                  ? "Worth a separate forward test"
                  : "No clear advantage established"}
          </h1>
        </div>
        {!m.finished && (
          <button className="primary" onClick={resume}>
            Continue →
          </button>
        )}
      </div>
      <p className="small">
        {m.finished
          ? "This describes historical stock decisions. Even a pass here needs independent forward testing."
          : "Descriptive only. The test evaluates your evidence after all 100 decisions."}{" "}
        All results below are net per scored morning unless labeled otherwise.
      </p>
      <div className="trio">
        {metric("Your plan", m.own, m.ci?.[0])}
        {metric("Automatic rule", m.base)}
        {metric("Your advantage", m.diff, m.ci?.[1])}
      </div>
      <div className="counts">
        {m.n} paired · {m.weeks} weeks · {m.trades} trades ({m.wins} profitable) · {m.passes} passes ·{" "}
        {m.n - m.trades - m.passes} no trigger · {m.baselineFills} Auto trades · {m.known} recognized ·{" "}
        {m.unpriced} missing
      </div>
      <div className="twoCards">
        <div className="panel">
          <h2>Where the difference came from</h2>
          {detail("Your passes", m.pass)}
          {detail("Your trigger levels", m.level)}
          {detail("Your direction", m.bias)}
          <p className="small">
            Start with Auto. Apply your passes, then substitute your price while following the break, then use your
            side. These contributions add up before rounding. Order matters.
          </p>
        </div>
        <div className="panel">
          <h2>Does it hold up?</h2>
          {detail("Your net at 6¢ each way", m.stress)}
          {detail("Advantage at 6¢ each way", m.stressDiff)}
          {detail("Advantage without best day", m.trimmed)}
          {detail("Advantage · first 50 slots", m.first)}
          {detail("Advantage · last 50 slots", m.second)}
          {detail("Max drawdown · total", m.n ? -m.dd : null)}
        </div>
      </div>
      <details className="rules">
        <summary>What earns a forward test?</summary>
        <p>
          At 100 locked decisions require 90 scored mornings, 30 distinct weeks and 30 personal trades. Both the
          average net result and advantage over Auto need positive lower 95% limits. Resample Monday-start weeks
          10,000 times. The advantage must stay positive in both halves and without the best day. Net and advantage
          must also stay positive with 6¢ each way. Drawdown uses simulated stock results in historical date order.
        </p>
        <p>
          Passing earns zero and keeps the automatic comparison. Recognized and unpriced pairs do not count. A
          historical result cannot establish a live or options edge.
        </p>
      </details>
      <div className="journal">
        <h2>Locked decisions</h2>
        <button onClick={() => exportRows(rows)} disabled={!rows.length}>
          Export CSV
        </button>
      </div>
      {!rows.length && <div className="small">Your first locked decision will appear here.</div>}
      {[...rows].reverse().map((r) => (
        <button className="row" key={r.t.id} onClick={() => review(r.t.id - 1)}>
          <span>#{r.t.id}</span>
          <b>{r.d.symbol}</b>
          <span className="rowdate">{r.d.day}</span>
          <span>{r.a.plan ? label(r.a.plan.side) + " " + money(r.a.plan.level) : r.a.status}</span>
          <span className={tone(r.a.net)}>{cash(r.a.net)}</span>
          <span>›</span>
        </button>
      ))}
    </div>
  );
}
function exportRows(rows: Row[]) {
  const entries = rows.map(({ a, b, d, t, parts, delta, delta6 }) => [
    t.id,
    d.day,
    d.symbol,
    t.locked,
    t.kind,
    t.level,
    t.side,
    a.status,
    ...[a.confirm, a.entry, a.exit].map((x) => (x == null ? "" : time(x))),
    a.from,
    a.to,
    a.net,
    b.plan?.level,
    b.plan?.side,
    b.status,
    ...[b.confirm, b.entry, b.exit].map((x) => (x == null ? "" : time(x))),
    b.from,
    b.to,
    b.net,
    delta,
    a.stress,
    b.stress,
    delta6,
    parts?.pass,
    parts?.level,
    parts?.bias,
  ]);
  const columns =
    "round,date,stock,lock_utc,choice,level,side,status,confirm_et,entry_et,exit_et,entry_px,exit_px,own_net,auto_level,auto_side,auto_status,auto_confirm_et,auto_entry_et,auto_exit_et,auto_entry_px,auto_exit_px,auto_net,advantage,own_stress,auto_stress,stress_advantage,pass_effect,level_effect,bias_effect";
  const url = URL.createObjectURL(
    new Blob([[columns, ...entries.map((x) => x.join(","))].join("\r\n")], { type: "text/csv" }),
  );
  const link = document.createElement("a");
  link.href = url;
  link.download = "Level results.csv";
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 10000);
}
const endpoint = "/market-context/level-replay";
async function request(body?: Omit<Choice, "locked">, signal?: AbortSignal): Promise<Study> {
  const response = await fetch(apiUrl(endpoint), {
    signal: signal ?? AbortSignal.timeout(20000),
    method: body ? "POST" : "GET",
    cache: "no-store",
    headers: body ? { "Content-Type": "application/json" } : undefined,
    body: body ? JSON.stringify(body) : undefined,
  });
  if (!response.ok)
    throw new Error(
      response.status === 409
        ? "Progress changed on another device. Refresh to continue."
        : `Replay unavailable (${response.status}). Try refreshing.`,
    );
  const data = (await response.json()) as Study;
  if (!Array.isArray(data.rows) || !data.summary || (!data.current && data.rows.length !== 100))
    throw new Error("Replay data is unavailable.");
  return data;
}
export default function Replay() {
  const [study, setStudy] = React.useState<Study | null>(null),
    [error, setError] = React.useState(""),
    [busy, setBusy] = React.useState(false);
  const [pos, go] = React.useState<number | null>(null),
    [board, showBoard] = React.useState(false),
    [prior, setPrior] = React.useState(false),
    [auto, setAuto] = React.useState(false);
  const [x, setDraft] = React.useState<Draft>(blank);
  const active = React.useRef(false),
    version = React.useRef(0),
    currentId = React.useRef<number | null>(null);
  const [needsRefresh, setNeedsRefresh] = React.useState(false);
  const refresh = React.useCallback(async (signal?: AbortSignal) => {
    if (active.current) return;
    const v = ++version.current;
    try {
      const next = await request(undefined, signal);
      if (signal?.aborted || v !== version.current || active.current) return;
      if (currentId.current !== (next.current?.id ?? null)) {
        setDraft(blank());
        setPrior(false);
        setAuto(false);
      }
      currentId.current = next.current?.id ?? null;
      setStudy(next);
      setNeedsRefresh(false);
      setError("");
    } catch (e) {
      if (!signal?.aborted && v === version.current) {
        setError(explain(e));
        setNeedsRefresh(true);
      }
    }
  }, []);
  React.useEffect(() => {
    const controller = new AbortController();
    const visible = () => {
      if (document.visibilityState === "visible") void refresh(controller.signal);
    };
    visible();
    window.addEventListener("focus", visible);
    document.addEventListener("visibilitychange", visible);
    return () => {
      controller.abort();
      window.removeEventListener("focus", visible);
      document.removeEventListener("visibilitychange", visible);
    };
  }, [refresh]);
  const row = pos == null ? undefined : study?.rows[pos];
  const d = row?.d ?? study?.current;
  const change = (patch: Partial<Draft>) => setDraft((v) => ({ ...v, ...patch }));
  const choose = (value: number) => change({ level: inputPrice(value), kind: "trade" });
  function jump(i: number) {
    go(i);
    showBoard(false);
    setPrior(false);
    setAuto(false);
    window.scrollTo(0, 0);
  }
  function next() {
    go(null);
    showBoard(!study?.current);
    setPrior(false);
    setAuto(false);
    window.scrollTo(0, 0);
  }
  async function commit() {
    if (!study?.current || active.current || needsRefresh || row || x.kind === "unset") return;
    active.current = true;
    version.current++;
    setBusy(true);
    setError("");
    const id = study.current.id,
      kind = x.kind;
    try {
      const result = await request({
        id,
        kind,
        side: kind === "trade" ? x.side : null,
        level: kind === "trade" ? Number(x.level) : null,
        note: x.note.trim(),
      });
      if (!result.rows.some((r) => r.t.id === id))
        throw new Error("The decision was not confirmed. Refresh to check progress.");
      currentId.current = result.current?.id ?? null;
      setStudy(result);
      setNeedsRefresh(false);
      go(id - 1);
      setDraft(blank());
      showBoard(false);
      setPrior(false);
      setAuto(false);
      window.scrollTo(0, 0);
    } catch (e) {
      setNeedsRefresh(true);
      setError(explain(e) + " Refresh to check saved progress before retrying.");
    } finally {
      active.current = false;
      setBusy(false);
    }
  }
  const leg = row ? (auto ? row.b : row.a) : undefined;
  return (
    <div className={styles.root}>
      <div className="head toolbar">
        <div>
          <Link href="/market-lens" className="eyebrow">
            ← Market Lens
          </Link>
          <h1>Blind level replay</h1>
          <Link href="/market-lens/replay/step">Open step replay →</Link>
        </div>
        <div className="actions">
          <button
            onClick={() => {
              showBoard(true);
              window.scrollTo(0, 0);
            }}
            disabled={!study || busy}
          >
            Scorecard {study?.rows.length ?? 0}
          </button>
          <button onClick={() => void refresh()} disabled={busy}>
            Refresh
          </button>
        </div>
      </div>
      {study && (
        <div className="progress" aria-label={study.rows.length + " decisions saved"}>
          <div style={{ width: study.rows.length + "%" }} />
        </div>
      )}
      {error && <p role="alert">{error}</p>}
      {!study && !error && <p role="status">Loading replay…</p>}
      {study && (board || (!study.current && !row)) ? (
        <Score rows={study.rows} m={study.summary} resume={next} review={jump} />
      ) : (
        d && (
          <>
            <div className="head">
              <div>
                <div className="eyebrow">
                  Morning {d.id} / 100 · {row ? "Locked" : "Blind"} · ET
                </div>
                <h2>{row ? row.d.symbol + " · " + row.d.day : "Where would you trade?"}</h2>
              </div>
            </div>
            <div className="workspace">
              <section className="panel market">
                <div className="top">
                  <div>
                    <div className="small">09:45 close</div>
                    <strong>{money(facts(d).last)}</strong>
                  </div>
                  <div className="tabs">
                    <button aria-pressed={!prior} onClick={() => setPrior(false)}>
                      Open · 1m
                    </button>
                    <button aria-pressed={prior} onClick={() => setPrior(true)}>
                      Prior · 30m
                    </button>
                  </div>
                </div>
                <Stats d={d} />
                <Chart
                  key={[d.id, prior, !!row, auto].join("_")}
                  d={d}
                  prior={prior}
                  locked={!!row}
                  level={row ? (leg?.plan?.level ?? null) : crossing(d, Number(x.level)) ? Number(x.level) : null}
                  pick={row ? undefined : choose}
                  leg={leg}
                />
                <div className="range">
                  <span>
                    Opening high <b>{money(facts(d).hi)}</b>
                  </span>
                  <span>
                    Opening low <b>{money(facts(d).lo)}</b>
                  </span>
                </div>
              </section>
              {row ? (
                <Result
                  row={row}
                  auto={auto}
                  toggle={(v) => {
                    setAuto(v);
                    setPrior(false);
                  }}
                  advance={next}
                  title={row.t.id === 100 ? "Final score" : "Next morning"}
                />
              ) : (
                <Ticket
                  d={d}
                  x={x}
                  change={change}
                  choose={choose}
                  commit={() => void commit()}
                  busy={busy}
                  needsRefresh={needsRefresh}
                />
              )}
            </div>
          </>
        )
      )}
      <p className="caption">
        Confirm by 10:15 ET · Enter 1 minute later · Hold 15 minutes · $1,000 simulated stock exposure · 3¢ per
        share each way
      </p>
      <Rules />
    </div>
  );
}
