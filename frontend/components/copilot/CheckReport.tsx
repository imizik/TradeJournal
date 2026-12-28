import { useState } from "react";
import { samePassage, type Concern, recordLabel, type Passage, type Review, type Version } from "./reviewHistory";
import { reportChange } from "./reportChange";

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
    <p className="font-mono text-[11px] text-muted-foreground">Record {p.pin.record_id}</p>
    {p.warning && <p className="text-xs text-amber-400">{p.warning}</p>}
  </section>;
}

export default function CheckReport({ latest, entries, additions, existing, concerns, save, saving, back, edited }: {
  latest: Version; entries: Passage[]; additions: Passage[]; save: (draft: Review) => void;
  existing: boolean; concerns: Concern[]; saving: boolean; back: () => void; edited: () => void;
}) {
  const [a, setA] = useState(0);
  const [b, setB] = useState(0);
  const [method, setMethod] = useState("");
  const [verified, setVerified] = useState(false);
  const [claim, setClaim] = useState(latest.claim);
  const [note, setNote] = useState("");
  const prior = latest.evidence.map(([p]) => p);
  const [flag, setFlag] = useState(false);
  const choices = existing ? prior.filter(p => !samePassage(prior[a], p)) : additions;
  const added = choices[b];
  const right = existing ? prior.indexOf(added) : prior.length;
  const already = concerns.find(c => !c.closed && [prior[a], added].every(p =>
    c.pair.some(([q]) => samePassage(p, q))));
  const comparison = reportChange(prior[a], added, entries, method === "Different");
  const canVerify = comparison.candidate && method === "Same";
  const title = canVerify && verified ? "Explicit revision · checked by you" : comparison.title;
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
      "Evidence check · v" + latest.version + " passage " + (a + 1) + (existing ? " vs saved passage " : " vs added passage ") + (right + 1),
      title, comparison.detail, "Release dates · " + comparison.dates,
      "Method and coverage · " + (method || "Unchecked"),
      (changed ? "Revised" : "Kept") + " my claim · " + note.trim(),
    ].join("\n");
    save({ claim, check: latest.check, evidence: existing ? latest.evidence : [...latest.evidence, [added, "Unclear"]], comparisonNote,
      reviewEvent: { kind: "check", left: a, right, track: !already && (comparison.competing || flag), note: note.trim() } });
  }
  return <fieldset disabled={saving} className="min-w-0 space-y-4 p-4 text-sm" onChange={edited}>
    <div className="rounded-lg bg-muted p-3 [overflow-wrap:anywhere]">
      <p className="mb-1 text-xs font-medium">Saved claim · v{latest.version}</p>
      <p className="whitespace-pre-wrap">{latest.claim}</p>
      {latest.check && <p className="mt-2 text-xs">Would change my mind · {latest.check}</p>}
    </div>
    <div className="grid gap-2 sm:grid-cols-2">
      <Citation label="Saved passage" options={prior} index={a} select={i => choose(i, setA)} />
      <Citation label={existing ? "Compare with" : "New passage"} options={choices} index={b} select={i => choose(i, setB)} />
    </div>
    <section aria-live="polite" className="space-y-1 rounded-lg border border-primary/50 bg-primary/5 p-3 [overflow-wrap:anywhere]">
      <h3 className="font-semibold text-primary">{title}</h3>
      <p className="whitespace-pre-wrap">{comparison.detail}</p>
      {comparison.candidate && !verified && <p>Check the issuer and counting rules before accepting the correction.</p>}
      <p className="pt-1 text-xs text-muted-foreground">Release dates in quotes · {comparison.dates}</p>
    </section>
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
      comparison.competing ? <p>Saving keeps this disagreement open until you close it with a reason.</p> :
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
