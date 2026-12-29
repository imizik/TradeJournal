import { useState } from "react";
import { samePassage, type Concern, recordLabel, sourceTimes, type Passage, type Review, type Version } from "./reviewHistory";
import ReviewNote from "./ReviewNote";
import type { ReviewSubject } from "./reviewHistory";
import { comparisonContext, reportChange } from "./reportChange";

const field = "block w-full min-w-0 rounded-lg border bg-card p-2 text-base sm:text-sm";
const button = "min-h-11 rounded-lg border px-3 text-sm hover:bg-muted";

function Citation({ label, options, index, select }: {
  label: string; options: Passage[]; index: number; select: (i: number) => void;
}) {
  const p = options[index];
  return <section className="min-w-0 space-y-2 rounded-lg border p-3 [overflow-wrap:anywhere]">
    <h3 className="font-medium">{label}</h3>
    {options.length > 1 ? <select aria-label={label} className={field} value={index} onChange={e => select(Number(e.target.value))}>
      {options.map((item, i) => <option key={i} value={i}>{i + 1} · {recordLabel(item)}</option>)}
    </select> : <p className="text-xs text-muted-foreground">{recordLabel(p)}</p>}
    <p>{p.words}</p>
    {p.pin.timing && <p className="text-xs text-muted-foreground">{sourceTimes(p)}</p>}
    <p className="font-mono text-[11px] text-muted-foreground">Record {p.pin.record_id}</p>
    {p.warning && <p className="text-xs text-amber-400">{p.warning}</p>}
  </section>;
}

export default function CheckReport({ subject, recent, latest, entries, additions, existing, concerns, save, saving, back, edited }: {
  subject?: ReviewSubject; recent: boolean; latest: Version; entries: Passage[]; additions: Passage[]; save: (draft: Review) => void;
  existing: boolean; concerns: Concern[]; saving: boolean; back: () => void; edited: () => void;
}) {
  const [a, setA] = useState(recent && latest.reviewEvent?.kind === "check" ? latest.reviewEvent.right : 0);
  const [b, setB] = useState(0);
  const [method, setMethod] = useState("");
  const [verified, setVerified] = useState(false);
  const [claim, setClaim] = useState(latest.claim);
  const [note, setNote] = useState("");
  const prior = latest.evidence.map(([p]) => p);
  const [flag, setFlag] = useState(false);
  const choices = existing ? prior.filter(p => !samePassage(prior[a], p)) : additions;
  const added = choices[b];
  const context = recent && prior.length === 1 ? comparisonContext(prior[a], added, entries) : undefined;
  const include = !!context && !samePassage(context, prior[a]);
  // Compare against the saved decision. An intervening citation supplies context,
  // not a new baseline. A competing pair is checked as a pair in its own right.
  const competingPair = include && added.pin.kind === "ambiguous";
  const before = competingPair ? context : prior[a];
  const left = competingPair ? prior.length : a;
  const right = existing ? prior.indexOf(added) : prior.length + Number(include);
  const already = concerns.find(c => !c.closed && [before, added].every(p =>
    c.pair.some(([q]) => samePassage(p, q))));
  const comparison = reportChange(before, added, entries, method === "Different");
  const disagreement = comparison.competing || competingPair;
  const dates = before.pin.timing || added.pin.timing ?
    "Publication times · " + [before, added].map(p => p.pin.timing?.published || "unknown").join(" / ") :
    "Release dates · " + comparison.dates;
  const canVerify = comparison.candidate && method === "Same";
  const title = canVerify && verified ? "Explicit revision · checked by you" :
    include && comparison.title === "Unresolved" && disagreement ? "Conflicting accounts · unresolved" :
    include && comparison.title === "Unresolved" && added.pin.kind === "correction" ? "Correction cited · scope unresolved" :
    comparison.title;
  const changed = claim !== latest.claim;
  function choose(i: number, select: (index: number) => void) {
    if ((changed || note) && !window.confirm("Switching passages resets this draft. Continue?")) return;
    select(i);
    if (existing && select === setA) setB(0);
    setFlag(false);
    setVerified(false);
    setMethod("");
    setClaim(latest.claim);
    setNote("");
  }
  function append() {
    const comparisonNote = [
      competingPair ? "Evidence check · added passages " + (left + 1) + " and " + (right + 1) + " alongside v" + latest.version :
      "Evidence check · v" + latest.version + " passage " + (a + 1) + (existing ? " vs saved passage " : " vs added passage ") + (right + 1),
      ...(include && !competingPair ? ["Also saved the intervening citation as passage " + (prior.length + 1)] : []),
      title, comparison.detail, dates,
      "Method and coverage · " + (method || "Unchecked"),
      (changed ? "Revised" : "Kept") + " my claim · " + note.trim(),
    ].join("\n");
    const evidence = [...latest.evidence];
    if (include) evidence.push([context, "Unclear"]);
    if (!existing) evidence.push([added, "Unclear"]);
    save({ claim, check: latest.check, evidence, comparisonNote,
      reviewEvent: { kind: "check", left, right, track: !already && (disagreement || flag), note: note.trim() } });
  }
  return <fieldset disabled={saving} className="min-w-0 space-y-4 p-4 text-sm" onChange={edited}>
    <div className="rounded-lg bg-muted p-3 [overflow-wrap:anywhere]">
      <p className="mb-1 text-xs font-medium">Saved claim · v{latest.version} · {new Date(latest.saved).toLocaleString()}</p>
      <p className="whitespace-pre-wrap">{latest.claim}</p>
      {latest.check && <p className="mt-2 text-xs">Would change my mind · {latest.check}</p>}
      {competingPair && <details className="mt-2 text-xs">
        <summary className="cursor-pointer py-1">Original evidence · {recordLabel(prior[a])}</summary>
        <p>{prior[a].words}</p>
      </details>}
    </div>
    <div className="grid gap-2 sm:grid-cols-2">
      {competingPair ? <Citation label="Other account" options={[before]} index={0} select={() => {}} /> :
        <Citation label="Saved passage" options={prior} index={a} select={i => choose(i, setA)} />}
      <Citation label={existing ? "Compare with" : "New passage"} options={choices} index={b} select={i => choose(i, setB)} />
    </div>
    {include && !competingPair && <section className="space-y-1 rounded-lg border p-3 text-xs [overflow-wrap:anywhere]">
      <h3 className="font-medium">Between these two · {recordLabel(context)}</h3>
      <p>{context.words}</p>
      {context.warning && <p className="text-amber-400">{context.warning}</p>}
    </section>}
    <section aria-live="polite" className="space-y-1 rounded-lg border border-primary/50 bg-primary/5 p-3 [overflow-wrap:anywhere]">
      <h3 className="font-semibold text-primary">{title}</h3>
      <p className="whitespace-pre-wrap">{comparison.detail}</p>
      {comparison.candidate && !verified && <p>Check the issuer and counting rules before accepting the correction.</p>}
      {include ? <p className="pt-1 text-xs text-muted-foreground">Saving preserves all displayed passages with your original evidence. Neither overrides your claim.</p> :
        !before.pin.timing && !added.pin.timing && <p className="pt-1 text-xs text-muted-foreground">Release dates in quotes · {comparison.dates}</p>}
    </section>
    {subject && !existing && entries.filter(p => samePassage(p, prior[a]) && p.pin.state !== "unavailable").length === 1 &&
      <ReviewNote key={JSON.stringify([subject.owner, subject.thread, latest.id, a, b])}
      subject={subject} latest={latest} prior={prior[a]} later={added} />}
    <label className="block">Definition, denominator and coverage
      <select className={field} value={method} onChange={e => { setMethod(e.target.value); setVerified(false); }}>
        <option value="">Unknown · check the original notes</option>
        <option value="Different">Different or redefined</option>
        <option value="Same">I checked and they match</option>
      </select>
    </label>
    {canVerify && <label className="flex items-start gap-2"><input type="checkbox" className="mt-1 size-4 shrink-0 accent-primary"
      checked={verified} onChange={e => setVerified(e.target.checked)} />I verified the issuer published this final correction to the cited report.</label>}
    <label className="block">Keep or edit my claim
      <textarea className={field} value={claim} onChange={e => setClaim(e.target.value)} rows={2} />
    </label>
    <label className="block">Why keep or change it?
      <textarea className={field} value={note} onChange={e => setNote(e.target.value)} rows={2} placeholder="What changed or still needs checking?" />
    </label>
    {already ? <p>This pair already has an open concern from v{already.origin.version}.</p> :
      disagreement ? <p>Saving keeps this disagreement open until you close it with a reason.</p> :
      <button type="button" className={button} aria-pressed={flag} onClick={() => { setFlag(!flag); edited(); }}>
        {flag ? "✓ Keep this concern open" : "Keep this concern open"}
      </button>}
    <p className="text-xs text-muted-foreground">Only this pair was compared. Saves in this browser. No new search or automatic resolution.</p>
    <div className="flex flex-wrap justify-between gap-2">
      <button type="button" className={button} onClick={back}>Back to history</button>
      <button type="button" className="min-h-11 rounded-lg bg-primary px-4 font-semibold text-primary-foreground disabled:opacity-40"
        disabled={!note.trim() || !claim.trim()} onClick={append}>{changed ? "Revise claim" : "Keep claim"} · save v{latest.version + 1}</button>
    </div>
  </fieldset>;
}
