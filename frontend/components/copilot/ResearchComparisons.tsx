"use client";

import { useRef, useState } from "react";
import {
  asSide, assumptionCue, pairKey, compareEvidence, dimensions, downloadText, observedIssue, readComparisons, readLibrary,
  recordLabel, repeatedClaim, saveComparison, sideChange, wording,
  type AssumptionChoice, type Checks, type Comparison, type LibraryEntry, type LoadedReview, type Side,
} from "./reviewHistory";

const action = "min-h-11 rounded-lg border px-3 text-sm hover:bg-muted disabled:opacity-50";
const primary = "min-h-11 rounded-lg bg-primary px-4 font-semibold text-primary-foreground disabled:opacity-40";
const field = "min-h-11 w-full min-w-0 rounded-lg border bg-card px-3 py-2 text-base sm:text-sm";

function sourceStatus(s: Side, loaded?: LoadedReview) {
  if (s.thread !== loaded?.thread || s.symbol !== loaded?.symbol) return "Saved quote only · chat not loaded";
  return observedIssue(s, loaded) || "Quote matches the loaded chat";
}

function exportPair(pair: Comparison, rows: LibraryEntry[], loaded?: LoadedReview) {
  const { prior, current, checks } = pair;
  function describe(title: string, s: Side) {
    const r = s.resolution, p = r.passage;
    return ["", title + " · " + s.symbol, s.question, "Original claim · v" + s.version + " · " + s.reviewId, s.claim,
      "My conclusion · " + r.impact, r.reason, "Resolution evidence · v" + r.version + " · " + r.reviewId + " · saved " + r.saved,
      recordLabel(p) + " · " + r.scope, "Record " + p.pin.record_id, "Turn " + p.turn + " · line " + (p.pin.line + 1),
      p.words, "Saved warning · " + (p.warning || "None shown"),
      "At export · " + (sideChange(s, rows) || "No local question or review change detected"),
      "Citation at export · " + sourceStatus(s, loaded)];
  }
  downloadText("comparison-" + pair.id.slice(0, 8) + ".txt", [
    "Research comparison · " + pair.saved, "Your assessment at save. No fresh search or verification.",
    pair.finding, pair.why, "Open question · " + pair.question,
    repeatedClaim(prior, current) ? "Repeated claim wording" : "Different claim wording",
    ...(pair.assumption ? ["Possible shared assumption · " + pair.assumption.choice,
      (pair.assumption.manual ? "My description · " : "Wording cue · ") + pair.assumption.cue, "This records your judgment about the assumption, not the truth of either claim."] : []),
    compareEvidence(prior, current, checks).provenance,
    ...dimensions.map(k => k + " · " + (checks[k] ?? "Unsure")),
    ...describe("Prior", prior), ...describe("Current", current),
  ].join("\n"));
}

function Evidence({ side: s, label, changed, loaded }: { side: Side; label: string; changed: string; loaded?: LoadedReview }) {
  const r = s.resolution, p = r.passage;
  return <div className="min-w-0 space-y-2 rounded-lg border bg-card p-3">
    <p className="text-xs font-semibold text-primary">{label} · {s.symbol} · v{s.version} → v{r.version}</p>
    {changed && <p className="text-xs text-amber-400">{changed}. Showing the saved comparison.</p>}
    <p className={observedIssue(s, loaded) ? "text-xs text-amber-400" : "text-xs text-muted-foreground"}>{sourceStatus(s, loaded)}</p>
    <p className="font-medium">{s.claim}</p>
    <p className="text-xs text-muted-foreground">{s.question}</p>
    <p className="border-t pt-2 text-xs font-medium">{r.impact}</p>
    <p className="whitespace-pre-wrap">{r.reason}</p>
    <p className="border-t pt-2 text-xs text-muted-foreground">{recordLabel(p)} · {new Date(r.saved).toLocaleDateString()}</p>
    {p.warning && <p className="text-xs text-amber-400">{p.warning}</p>}
    <p className="whitespace-pre-wrap">{p.words}</p>
    <p className="break-all font-mono text-[11px] text-muted-foreground">Record {p.pin.record_id}</p>
  </div>;
}

const hints = {
  Subject: "Same entity or location?",
  Period: "Same dates and cutoff?",
  Measure: "Same definition and basis?",
  Unit: "Same units and scale?",
  Scope: "Same population and exclusions?",
};

function PairEditor({ owner, rows, prior, current, saved, loaded, onSave, busy, setBusy, setDirty }: {
  owner: string; rows: LibraryEntry[]; prior: Side; current: Side; saved?: Comparison; loaded?: LoadedReview;
  onSave: (record: Comparison) => void; busy: boolean; setBusy: (value: boolean) => void; setDirty: (value: boolean) => void;
}) {
  const [checks, setChecks] = useState<Checks>(saved?.checks ?? (prior.symbol === current.symbol ? {} : { Subject: "Different" }));
  const [manual, setManual] = useState("");
  const [choice, setChoice] = useState<AssumptionChoice>("Uncertain");
  const cue = saved ? saved.assumption?.cue : assumptionCue(prior, current);
  const canDescribe = !saved && !cue && prior.symbol === current.symbol && !repeatedClaim(prior, current);
  const [conflict, setConflict] = useState(false);
  const [why, setWhy] = useState("");
  const [question, setQuestion] = useState<string | undefined>(saved?.question);
  const [error, setError] = useState("");
  const left = observedIssue(prior, loaded), right = observedIssue(current, loaded);
  const { blocked, provenance, question: suggestion } = compareEvidence(prior, current, checks, left || right);
  const followup = question ?? suggestion;

  async function commit() {
    setBusy(true);
    try {
      if (saved) {
        const fresh = await readLibrary(owner);
        if ([prior, current].some(s => sideChange(s, fresh) === "Not tracked")) {
          setError("A question is no longer tracked. Export unavailable.");
          return;
        }
        exportPair(saved, fresh, loaded);
      } else {
        const pair = await saveComparison(owner, prior, current, checks, conflict, why, followup, loaded, choice, manual);
        setDirty(false);
        onSave(pair);
      }
    } catch {
      setError("Could not complete this action. A question or review may have changed. Reopen comparisons to check.");
    } finally { setBusy(false); }
  }

  return <div className="space-y-4">
    {saved && <div role="status" className="space-y-1 rounded-lg border border-primary/40 p-3">
      <p className="text-xs text-muted-foreground">Saved in this browser · {new Date(saved.saved).toLocaleString()}</p>
      <p className="font-medium">{saved.finding}</p>
      {(left || right || sideChange(prior, rows) || sideChange(current, rows)) &&
        <p className="text-xs text-amber-400">Check the evidence again before relying on this earlier assessment.</p>}
      {saved.why && <p>{saved.why}</p>}
      <p className="text-xs text-muted-foreground">Open question</p>
      <p>{saved.question}</p>
    </div>}
    <div className="rounded-lg bg-muted p-3">
      <p className="font-medium">{repeatedClaim(prior, current) ? "Repeated claim wording" : "Different claim wording"}</p>
      {cue && <div className="my-2 space-y-1 border-y py-2">
        <p className="font-medium text-primary">{saved?.assumption?.manual ? "Your shared assumption" : "Possible shared assumption"}</p>
        <p>{cue}</p>
        <p className="text-xs">{saved?.assumption?.choice ?? "Compare the original claims and check the scope below."} A wording match cannot verify either claim.</p>
      </div>}
      <p className="text-xs">{provenance}</p>
    </div>
    <div className="grid gap-2 sm:grid-cols-2">
      <Evidence side={prior} label="Prior" changed={sideChange(prior, rows)} loaded={loaded} />
      <Evidence side={current} label="Current" changed={sideChange(current, rows)} loaded={loaded} />
    </div>
    <fieldset disabled={busy || !!saved} className="min-w-0 space-y-3" onChange={() => setDirty(true)}>
      <legend className="font-semibold">Can these passages be compared?</legend>
      {dimensions.map(key => <label key={key} className="grid grid-cols-[1fr_7rem] items-center gap-2">
        <span>{key}<span className="block text-xs text-muted-foreground">{hints[key]}</span></span>
        <select aria-label={key} className={field} value={checks[key] ?? "Unsure"}
          disabled={key === "Subject" && prior.symbol !== current.symbol}
          onChange={e => {
            setChecks({ ...checks, [key]: e.target.value });
            setConflict(false);
            if (choice === "Confirmed by you") setChoice("Uncertain");
          }}>
          {["Unsure", "Same", "Different"].map(v => <option key={v}>{v}</option>)}
        </select>
      </label>)}
      {!saved && <>
        {canDescribe && <label className="block">
          Shared assumption you noticed (optional)
          <textarea className={field} value={manual} rows={2} placeholder="No wording hint. Describe the assumption in your own words."
            onChange={e => { setManual(e.target.value); setChoice("Uncertain"); }} />
        </label>}
        {(cue || manual.trim()) && <div className="space-y-2 rounded-lg border p-3">
          <p className="font-medium">Same underlying assumption?</p>
          <div className="flex flex-wrap gap-1" role="group" aria-label="Assumption assessment">
            {(["Uncertain", "Confirmed by you", "Dismissed by you"] as const).filter(v => !manual.trim() || v !== "Dismissed by you").map(value => (
              <button key={value} type="button" aria-pressed={choice === value}
                disabled={value === "Confirmed by you" && !!blocked}
                className={action + " aria-pressed:border-primary aria-pressed:text-primary"}
                onClick={() => { setChoice(value); setDirty(true); }}>
                {value === "Confirmed by you" ? "Confirm" : value === "Dismissed by you" ? "Dismiss" : value}
              </button>
            ))}
          </div>
          <p className="text-xs text-muted-foreground">{blocked ? "Check all five dimensions and any evidence warnings before confirming. " : ""}
            {manual.trim() ? "Confirm your description or clear it to save without a link." : "Save below to remember this choice for these two versions only."}</p>
        </div>}
        {blocked ? <p className="text-amber-400">{blocked}. Conflict unconfirmed.</p> :
          <label className="flex items-start gap-2">
            <input type="checkbox" className="mt-1" checked={conflict} onChange={e => setConflict(e.target.checked)} />
            I think these statements cannot both be true.
          </label>}
        {conflict && <label className="block">What specifically conflicts?
          <textarea className={field} rows={2} value={why} onChange={e => setWhy(e.target.value)} />
        </label>}
        <label className="block">Open question
          <textarea className={field} rows={3} value={followup} onChange={e => setQuestion(e.target.value)} />
        </label>
        {question !== undefined && question !== suggestion && <button type="button" className="text-xs underline"
          onClick={() => setQuestion(undefined)}>Use suggested question</button>}
      </>}
    </fieldset>
    <p className="text-xs text-muted-foreground">A saved comparison keeps these two snapshots and your assessment. It leaves both questions unchanged. No fresh search or AI verification.</p>
    {error && <p role="alert">{error}</p>}
    <button type="button" className={primary} onClick={() => void commit()}
      disabled={busy || !followup.trim() || (!!manual.trim() && choice !== "Confirmed by you") || (choice === "Confirmed by you" && !!blocked) || (conflict && (!why.trim() || !!blocked))}>
      {saved ? "Export comparison" : "Save comparison and question"}
    </button>
  </div>;
}

export default function ResearchComparisons({ owner, loaded }: { owner: string; loaded?: LoadedReview }) {
  const modal = useRef<HTMLDialogElement>(null);
  const [rows, setRows] = useState<LibraryEntry[]>([]);
  const [pairs, setPairs] = useState<Comparison[]>([]);
  const [prior, setPrior] = useState<Side>();
  const [current, setCurrent] = useState<Side>();
  const [saved, setSaved] = useState<Comparison>();
  const [busy, setBusy] = useState(false);
  const [dirty, setDirty] = useState(false);
  const [error, setError] = useState("");

  function select(a?: Side, b?: Side, pair?: Comparison) {
    setPrior(a);
    setCurrent(b);
    setSaved(pair);
    setDirty(false);
    modal.current?.scrollTo(0, 0);
  }

  function leave(close: boolean) {
    if (busy || (dirty && !window.confirm("Discard this unsaved comparison?"))) return;
    select();
    if (close) {
      modal.current?.close();
      setRows([]);
      setPairs([]);
    }
  }

  async function open() {
    setError("");
    setBusy(true);
    modal.current?.showModal();
    try {
      const [entries, records] = await Promise.all([readLibrary(owner), readComparisons(owner)]);
      setRows(entries);
      setPairs(records.filter(pair => [pair.prior, pair.current].every(s => sideChange(s, entries) !== "Not tracked"))
        .sort((a, b) => b.saved.localeCompare(a.saved)));
    } catch { setError("Could not open comparisons in this browser."); }
    finally { setBusy(false); }
  }

  const options = rows.map(asSide).filter((s): s is Side => !!s && s.thread !== prior?.thread);
  const threads = new Map<string, Set<string>>();
  for (const s of options) {
    const key = wording(s.claim);
    if (!threads.has(key)) threads.set(key, new Set());
    threads.get(key)?.add(s.thread);
  }
  const decisions = new Map<string, AssumptionChoice>();
  for (const pair of pairs) {
    if (!pair.assumption || pair.assumption.choice === "Uncertain") continue;
    const key = pairKey(pair.prior, pair.current);
    if (!decisions.has(key)) decisions.set(key, pair.assumption.choice);
  }
  function hint(s: Side) {
    if (!prior) return null;
    const decision = decisions.get(pairKey(prior, s));
    if (decision === "Dismissed by you") return null;
    if (decision) return "Shared assumption · " + decision;
    return assumptionCue(prior, s) ? "Possible shared assumption · check scope" : null;
  }
  const repeated = (s: Side) => prior ? repeatedClaim(prior, s) : (threads.get(wording(s.claim))?.size ?? 0) > 1;
  return <>
    <button type="button" className={action} onClick={() => void open()}>Compare resolutions</button>
    <dialog ref={modal} aria-label="Compare resolutions" onCancel={e => { e.preventDefault(); e.stopPropagation(); leave(true); }}
      className="m-auto max-h-[94dvh] w-[min(50rem,96vw)] overflow-y-auto overscroll-contain rounded-xl border bg-background p-0 text-sm text-foreground shadow-xl backdrop:bg-black/70">
      <div className="sticky top-0 z-10 flex items-center justify-between border-b bg-background px-4 py-2">
        {prior ? <button type="button" className={action} disabled={busy} onClick={() => leave(false)}>← Comparisons</button> :
          <h2 className="font-semibold">Compare resolutions</h2>}
        <button type="button" className={action} disabled={busy} onClick={() => leave(true)}>Close</button>
      </div>
      <div className="space-y-3 p-4 [overflow-wrap:anywhere]">
        {error ? <p role="alert">{error}</p> : prior && current ?
          <PairEditor key={saved?.id ?? "new"} owner={owner} rows={rows} prior={prior} current={current}
            loaded={loaded?.owner === owner ? loaded : undefined} saved={saved} busy={busy} setBusy={setBusy} setDirty={setDirty}
            onSave={pair => { setPairs([pair, ...pairs]); select(pair.prior, pair.current, pair); }} /> :
          busy ? <p>Opening local comparisons…</p> : <>
            {!prior && pairs.length > 0 && <>
              <h3 className="font-semibold">Saved comparisons · open questions</h3>
              {pairs.map(pair => <button type="button" key={pair.id} onClick={() => select(pair.prior, pair.current, pair)}
                className="block w-full space-y-1 rounded-lg border bg-card p-3 text-left hover:border-foreground/50">
                <span className="block text-xs text-muted-foreground">{pair.prior.symbol} → {pair.current.symbol} · {pair.finding}</span>
                <span className="block">{pair.question}</span>
                {pair.assumption && <span className="block text-xs">Assumption · {pair.assumption.choice}</span>}
                {[pair.prior, pair.current].some(s => sideChange(s, rows)) &&
                  <span className="block text-xs text-amber-400">Local changes since comparison</span>}
              </button>)}
            </>}
            <h3 className="font-semibold">{prior ? "Choose the current investigation" : "Choose the prior investigation"}</h3>
            {prior && <p className="text-xs">Prior · {prior.symbol} · {prior.claim}</p>}
            <p className="text-xs text-muted-foreground">Choose two tracked resolutions from different chats. After your first choice, local wording hints can flag possible links. Many paraphrases will be missed.</p>
            {options.length === 0 && <p>No matching resolutions yet. Resolve a question with evidence in another chat.</p>}
            {options.map(side => <button type="button" key={side.reviewId}
              onClick={() => prior ? select(prior, side) : select(side)}
              className="block w-full space-y-1 rounded-lg border bg-card p-3 text-left hover:border-foreground/50">
              <span className="block text-xs text-muted-foreground">{side.symbol} · v{side.version} → v{side.resolution.version} · {new Date(side.resolution.saved).toLocaleDateString()}</span>
              <span className="block font-medium">{side.claim}</span>
              <span className="block text-xs">{side.question}</span>
              {prior && <span className="block text-xs text-primary">{hint(side)}</span>}
              {repeated(side) && <span className="block text-xs text-primary">Repeated claim wording</span>}
            </button>)}
          </>}
      </div>
    </dialog>
  </>;
}
