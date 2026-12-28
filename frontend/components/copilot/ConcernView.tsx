import { useState } from "react";
import { concernHeading, recordLabel, sourceIssue, type Concern, type Passage, type Review, type Version } from "./reviewHistory";

export default function ConcernView({ item, current, entries, close }: {
  item: Concern; current: Version; entries: Passage[]; close?: (draft: Review) => void;
}) {
  const [reason, setReason] = useState("");
  const [left, right] = item.pair.map(([p]) => "Answer " + p.answer + " · revision " + p.pin.revision);
  const carried = current.version !== item.origin.version;
  return <section className={"space-y-2 rounded-lg border p-3 text-sm [overflow-wrap:anywhere] " + (item.closed ? "bg-muted/30" : "border-primary/50")}>
    <h3 className="font-semibold">{concernHeading(item)}</h3>
    <p className="text-xs text-muted-foreground">{left} vs {right}</p>
    <p className="whitespace-pre-wrap">{item.note}</p>
    {item.closed ? <p>Closure reason · {item.closed.reason}</p> : carried &&
      <p className="text-xs text-muted-foreground">Carried forward. Later corrections do not settle this pair.</p>}
    <details>
      <summary className="cursor-pointer py-2 text-primary">Inspect original pair{close && !item.closed ? " or close concern" : ""}</summary>
      {item.pair.map(([p, scope], i) => {
        const issue = sourceIssue(p, entries);
        return <div key={i} className="mb-2 rounded-lg bg-muted p-3">
          <p className="text-xs">{recordLabel(p)} · {scope}</p>
          <p className="my-1">{p.words}</p>
          <p className="text-xs text-muted-foreground">Record {p.pin.record_id} · turn {p.turn} · line {p.pin.line}</p>
          {p.warning && <p>At comparison · {p.warning}</p>}
          {issue && <p className="text-amber-400">Last loaded · {issue}</p>}
        </div>;
      })}
      {close && !item.closed && <>
        <label>Why close this pair?
          <textarea className="block w-full rounded-lg border bg-card p-2" value={reason} onChange={e => setReason(e.target.value)} />
        </label>
        <button type="button" disabled={!reason.trim()} className="mt-2 min-h-11 rounded-lg border px-3 disabled:opacity-40"
          onClick={() => close({ claim: current.claim, check: current.check, evidence: current.evidence,
            reviewEvent: { kind: "close", origin: item.origin.id, reason: reason.trim() } })}>
          Close only v{item.origin.version} concern · save v{current.version + 1}
        </button>
      </>}
    </details>
  </section>;
}
