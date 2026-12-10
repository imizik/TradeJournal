"use client";

// The Sunday leak bill's tap destination (/proof?week=YYYY-MM-DD): that week's bill from /analytics/leak-bill, the
// same function the ping was built with (app/engine/leak_bill.py breakdown), so the number, its contributors and what
// was left out read as the ping did. The cut-line dollars are shown apart: the bill never adds them into its number.

type Rule = { trades: number; saved: number | null; unmeasured_contracts?: number };
type Break = { position: string; contract: string; pnl: number; rules: Record<string, number | null> };
type CutRow = { position: string; contract: string; state: string; usd: number | null };
export type LeakBillWeekBody = {
  week: string; sunday: string; title: string; lines: string[]; labels: Record<string, string>;
  sent: { title: string; at: number | null } | null;
  bill: { trades: number; pnl: number; broke: number; broke_pnl: number; saved: number | null; unpriced: number; unmeasured_contracts?: number;
    by_rule: Record<string, Rule>; breaks: Break[]; unpriced_rows: { position: string; contract: string }[];
    cut_line: { pings: number; ignored: number; ignored_cost: number; ignored_priced: number; rows: CutRow[] } };
};

/** As the ping writes a signed amount ("-$580", "+$40", "$0"), so the two read alike. */
const signed = (v: number) => `${v < -0.5 ? "-" : v > 0.5 ? "+" : ""}$${Math.round(Math.abs(v)).toLocaleString("en-US")}`;
const usd = (v: number) => `$${Math.round(Math.abs(v)).toLocaleString("en-US")}`;
const trades = (n: number) => `${n} trade${n === 1 ? "" : "s"}`;
const day = (iso: string, withYear = false) => new Date(`${iso}T12:00:00Z`).toLocaleDateString("en-US",
  { month: "short", day: "numeric", ...(withYear ? { year: "numeric" } : {}), timeZone: "UTC" });
/** What one rule did: "cost $220", "paid $55", "came out even", or "unmeasured". */
const what = (v: number | null) => v == null ? "unmeasured" : Math.abs(v) <= 0.5 ? "came out even" : `${v > 0 ? "cost" : "paid"} ${usd(v)}`;

export function LeakBillWeek({ body }: { body: LeakBillWeekBody }) {
  const b = body.bill;
  const amount = body.title.split("· ")[1] ?? body.title;
  const headline = b.saved != null && b.saved > 0.5 ? `the ${usd(b.saved)}` : "the leak-rule number";
  const rules = Object.entries(body.labels).filter(([rule]) => b.by_rule[rule]?.trades);
  const broken = new Set(b.breaks.map(x => x.position));
  const priced = b.cut_line.rows.filter(r => r.state === "ignored" && r.usd != null);
  const overlap = priced.filter(r => broken.has(r.position)).length;
  const cost = b.cut_line.ignored_cost;
  const basis = body.lines.find(l => l.startsWith("Priced at"));
  return <section aria-label="Sunday leak bill" data-testid="leak-bill-week" className="space-y-3 rounded-lg border bg-card p-4">
    <div>
      <p className="text-xs text-muted-foreground" data-testid="leak-bill-week-of">Sunday leak bill · week of {day(body.week)} to {day(body.sunday, true)}</p>
      <p data-testid="leak-bill-week-number" className={`mt-1 text-4xl font-semibold tabular-nums ${b.saved != null && b.saved > 0.5 ? "text-red-400" : "text-foreground"}`}>{amount}</p>
      <p className="mt-1 text-sm">{body.lines[0]}</p>
      {body.sent && body.sent.title !== body.title && <p className="mt-1 text-xs text-amber-400" data-testid="leak-bill-week-changed">
        Sunday&apos;s ping said {body.sent.title.split("· ")[1] ?? body.sent.title}. Fills or minute prices for this week have changed since.</p>}
    </div>

    {b.broke > 0 && b.saved != null && <p className="text-sm" data-testid="leak-bill-week-math">
      {b.broke} of {b.trades} option trades broke a rule and ended <span className="tabular-nums">{signed(b.broke_pnl)}</span>.
      Priced as if each break had followed the rule: <span className="tabular-nums">{signed(b.broke_pnl + b.saved)}</span>.
      The difference is {headline}. Your week: <span className="tabular-nums">{signed(b.pnl)}</span> on {trades(b.trades).replace("trade", "option trade")}.
    </p>}

    {rules.length > 0 && <div className="space-y-1.5" data-testid="leak-bill-week-rules">
      <h3 className="text-[13.5px] font-semibold tracking-tight">What it is made of</h3>
      <ul className="space-y-2">{rules.map(([rule, label]) => {
        const row = b.by_rule[rule];
        const each = b.breaks.filter(x => rule in x.rules);
        return <li key={rule} data-testid={`leak-bill-rule-${rule}`}>
          <p className="flex justify-between gap-3 text-sm"><span>{label} <span className="text-muted-foreground">· {trades(row.trades)}</span></span>
            <span className="shrink-0 tabular-nums">{what(row.saved)}</span></p>
          <ul className="mt-0.5 space-y-0.5 text-xs text-muted-foreground">{each.map(x =>
            <li key={x.position} className="flex justify-between gap-3"><span>{x.contract} <span>(ended {signed(x.pnl)})</span></span>
              <span className="shrink-0 tabular-nums">{what(x.rules[rule])}</span></li>)}</ul>
        </li>;
      })}</ul>
      {basis && <p className="text-xs text-muted-foreground">{basis} Each contract is billed once, under one rule.</p>}
    </div>}

    <div className="space-y-0.5" data-testid="leak-bill-week-excluded">
      <h3 className="text-[13.5px] font-semibold tracking-tight">Not in the number</h3>
      {b.unpriced_rows.length || b.unmeasured_contracts ? <ul className="space-y-0.5 text-sm">
        {b.unpriced_rows.map(r => <li key={r.position}>{r.contract}: held short-dated past an hour, no minute prices.</li>)}
        {!!b.unmeasured_contracts && <li>{b.unmeasured_contracts} rolled contract{b.unmeasured_contracts === 1 ? "" : "s"} excluded from rule dollars.</li>}
      </ul> : <p className="text-sm text-muted-foreground">Nothing: every rule break this week was priced.</p>}
    </div>

    {b.cut_line.pings > 0 && <div className="space-y-0.5 border-t pt-3" data-testid="leak-bill-week-cut">
      <h3 className="text-[13.5px] font-semibold tracking-tight">Cut line, counted apart</h3>
      <p className="text-sm">{b.cut_line.ignored_priced
        ? <>Holding past the cut line {what(cost)}, separate from {headline} and not added to it.</>
        : <>No cut-line holding was priced this week.</>}</p>
      <p className="text-xs text-muted-foreground">The cut line prices holding past a delivered cut-line ping, from that ping&apos;s minute.
        The leak rules above are priced on every trade whether or not a ping fired.
        {b.cut_line.ignored_priced > 0 && (overlap
          ? ` ${overlap} of ${priced.length} priced cut-line trade${priced.length === 1 ? "" : "s"} also broke a leak rule above, so the two can price the same contracts.`
          : " No priced cut-line trade broke a leak rule above, so this week the two price different trades.")}</p>
    </div>}

    <details className="text-xs text-muted-foreground">
      <summary className="cursor-pointer">The ping as sent</summary>
      <p className="mt-1 font-medium text-foreground">{body.sent?.title ?? body.title}</p>
      <div className="mt-0.5 space-y-0.5" data-testid="leak-bill-week-lines">{body.lines.map((l, i) => <p key={i}>{l}</p>)}</div>
    </details>
  </section>;
}
