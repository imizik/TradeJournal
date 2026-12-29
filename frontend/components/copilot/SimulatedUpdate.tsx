import { useEffect, useRef, useState } from "react";
import { precedingRevision } from "./reportChange";
import { getInvestigation, type Investigation } from "@/lib/copilot";
import { eventCodes, listenForReviewChanges, readLibrary, samePassage, type ReviewSubject, type Passage, type Version } from "./reviewHistory";

// Only for an explicitly tracked local version in the simulated desk. No polling,
// model calls or new report reads on open. The saved chat supplies the changed pin.
type Props = { subject: ReviewSubject; latest: Version; entries: Passage[]; settings?: boolean };
const button = "min-h-11 rounded-lg border px-3 text-sm hover:bg-muted";

function candidate(latest: Version, entries: Passage[]) {
  const refs = eventCodes(latest.claim);
  if (refs.size !== 1) return;
  for (const [prior, scope] of latest.evidence) {
    const found = entries.filter(p => samePassage(p, prior));
    if (scope === "Different scope" || found.length !== 1) continue;
    const { pin } = found[0];
    if (!pin.changed_reference || !refs.has(pin.changed_reference) || pin.state !== "changed" ||
        !pin.current_revision || pin.current_revision <= pin.revision ||
        entries.some(p => p.pin.record_id === pin.record_id && p.pin.revision === pin.current_revision)) continue;
    return found[0];
  }
}

export default function SimulatedUpdate({ subject, latest, entries, settings }: Props) {
  const [tracking, setTracking] = useState("");
  const [enabled, setEnabled] = useState(false);
  const [failed, setFailed] = useState(false);
  const [shown, setShown] = useState("");
  const [report, setReport] = useState<Investigation>();
  const [busy, setBusy] = useState(false);
  const view = useRef<HTMLDialogElement>(null);
  const sequence = useRef(0);
  const key = "review.fixture." + latest.id;
  const { owner, symbol, thread } = subject;
  const prior = candidate(latest, entries);
  const pin = prior?.pin;
  const event = pin ? key + "." + pin.record_id + "." + pin.current_revision : "";
  useEffect(() => {
    let generation = 0;
    const refresh = async () => {
      const request = ++generation;
      try {
        const opt = localStorage.getItem(key);
        const [row] = settings || opt ? await readLibrary(owner, { thread, symbol, review: latest, head: latest.version }) : [];
        if (generation !== request) return;
        const item = row && row.head === latest.version && row.item.listed && row.item.status !== "Resolved" ? row.item : null;
        setTracking(item?.revision || "");
        setEnabled(!!item && opt === item.revision);
        if (opt && item && opt === item.revision && event && !localStorage.getItem(event)) setShown(event);
        if (!item || opt !== item.revision) {
          setShown("");
          view.current?.close();
          sequence.current++;
        }
      } catch { if (request === generation) { setTracking(""); setShown(""); } }
    };
    void refresh();
    const stop = listenForReviewChanges(refresh);
    const onStorage = (e: StorageEvent) => {
      if (e.key === key) void refresh();
      if (event && e.key === event && !view.current?.open) setShown("");
    };
    window.addEventListener("storage", onStorage);
    return () => { generation++; stop(); window.removeEventListener("storage", onStorage); };
  }, [key, event, latest, owner, settings, symbol, thread]);

  function acknowledge() {
    // Scrolling past a source, a failed read or a late response is not a decision.
    try { localStorage.setItem(event, "seen"); } catch { /* Still close it for this view. */ }
    setShown("");
  }
  function closeInspection() {
    // A browser can suspend the tab before the queued native close event fires.
    // Record only an explicitly closed, successfully displayed revision.
    sequence.current++;
    setBusy(false);
    if (pin && report?.revision === pin.current_revision && report?.id === pin.record_id) acknowledge();
    view.current?.close();
  }
  function toggle() {
    try {
      localStorage.setItem(key, enabled ? "" : tracking);
      setEnabled(!enabled);
      window.dispatchEvent(new StorageEvent("storage", { key }));
    } catch { setFailed(true); }
  }
  async function inspect() {
    if (!pin || !prior || busy) return;
    const request = ++sequence.current;
    setBusy(true);
    setFailed(false);
    setReport(undefined);
    view.current?.showModal();
    try {
      const row = await getInvestigation(pin.record_id);
      if (row.source !== "research_job" || row.symbol !== symbol || row.revision !== pin.current_revision ||
          !row.findings?.summary || row.findings.citations.length !== 1) throw Error("Record changed");
      if (request === sequence.current) setReport(row);
    } catch { if (request === sequence.current) setFailed(true); }
    finally { if (request === sequence.current) setBusy(false); }
  }

  if (!tracking) return null;
  if (settings) return <div>
    <button type="button" className={button} aria-pressed={enabled} onClick={toggle}>
      {enabled ? "Stop flagging source changes" : "Flag source changes on reopen"}
    </button>
    <p className="mt-1 text-xs text-muted-foreground">Simulation only · this tracked version and its cited record. No background checks. Changing the question turns this off.</p>
    {failed && <p role="status">Couldn’t save that setting here.</p>}
  </div>;
  if (!enabled) return null;
  const scope = <p className="w-full text-xs text-muted-foreground">Simulated check · changed counts in cited records only. New documents, wording and timing changes aren’t covered.</p>;
  if (!event || shown !== event || !pin || !prior) return scope;
  const cite = report?.findings?.citations[0];
  const earlier = precedingRevision(entries, pin.record_id, pin.current_revision!) ?? prior;
  return <div className="flex w-full flex-wrap items-center gap-2 rounded-lg border border-primary/40 bg-primary/5 p-2 text-sm">
    <p className="flex-1 min-w-40">{pin.changed_reference} · new count in a cited record. Your claim is unchanged.</p>
    <button type="button" className={button} onClick={inspect}>Check source update</button>
    <button type="button" className="min-h-11 px-2" onClick={acknowledge}>Dismiss</button>
    {scope}
    <dialog ref={view} aria-label="Cited source update" onCancel={e => { e.preventDefault(); closeInspection(); }}
      className="m-auto max-h-[92dvh] w-[min(45rem,94vw)] overflow-y-auto rounded-xl border bg-background p-4 text-foreground backdrop:bg-black/70">
      <div className="flex items-center justify-between"><h2 className="font-semibold">Simulated source update</h2>
        <button type="button" className={button} onClick={closeInspection}>Close</button></div>
      <p className="my-3 whitespace-pre-wrap [overflow-wrap:anywhere]">Your condition · v{latest.version} · {new Date(latest.saved).toLocaleString()}<br />{latest.claim}</p>
      {earlier.pin.revision !== prior.pin.revision && <p className="mb-3 text-xs [overflow-wrap:anywhere]">
        When you saved the condition · record r{pin.revision}<br />{prior.words}</p>}
      <div className="grid gap-2 [overflow-wrap:anywhere] sm:grid-cols-2">
        <div className="space-y-2 rounded-lg border p-3"><h3 className="font-medium">Previous citation · record r{earlier.pin.revision}</h3>
          <p>{earlier.words}</p>
          <p className="text-xs">Published {earlier.pin.timing?.published || "time unknown"}</p></div>
        <div className="space-y-2 rounded-lg border p-3"><h3 className="font-medium">Now · record r{pin.current_revision}</h3>
          {busy ? "Checking cited record…" : failed ? "Couldn’t confirm this exact revision. Reopen the chat and check the original register." :
            report?.findings && cite && <>
              <p>{cite.publisher} · published {cite.published_at || "time unknown"}</p>
              <p>{report.findings.summary}</p>
              {report.findings.key_findings.concat(report.findings.counterpoints).map((text, i) => <p key={i}>{text}</p>)}
              <p>{cite.url}</p>
              <p className="text-xs">Saved here · {report.updated_at}</p>
            </>}
        </div>
      </div>
      <p className="mt-3 text-xs text-muted-foreground">Record {pin.record_id} · a change alone doesn’t prove a correction. Check the issuer, scope and deadline before revising.</p>
    </dialog>
  </div>;
}
