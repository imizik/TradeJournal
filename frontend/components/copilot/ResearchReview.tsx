"use client";

import { useEffect, useRef, useState } from "react";
import { evidenceWarning, WHAT_CHANGED, type LabMessage } from "@/lib/copilot";

import ConcernView from "./ConcernView";
import SimulatedUpdate from "./SimulatedUpdate";
import CheckReport from "./CheckReport";
import { newPassages } from "./reportChange";
import ResearchLibrary from "./ResearchLibrary";
import { concernsAt, concernText, recordLabel, sourceTimes, reviewText, versionText, downloadText, listenForReviewChanges, reviewVisibility, type Review, type ReviewSubject, appendReview, readReviews, ReviewConflict, samePassage, scopes, type Passage, type Scope, type Version } from "./reviewHistory";

type Pin = NonNullable<LabMessage["claims"]>[number];
export { passageLabels } from "./reviewHistory";

export const EVIDENCE_NOTE = "\n\nEvidence note · ";

// Carry material recheck warnings with every selected passage from that answer.
// Never copy its prose, other excerpts or user-supplied text into a local review.
const recheckWarnings = [
  "I couldn’t verify the prior sources for this answer.",
  "I couldn’t verify a current report for that comparison.",
  "The prior investigation could not be fully checked.",
  "A saved lookup was unavailable.",
  "Saved search hit the tool limit.",
  "Previous source could not be rechecked.",
  "Previous source unclear.",
  "Possible correction omitted from the answer. Check the cited passage.",
  "Possible correction in the returned reports. Its passage could not be verified. Check the original.",
  "Unmatched citation or unsafe text removed.",
];

// Keep the two receipts separate. A previous investigation is optional, but an
// attempted read must keep its status even if the current search succeeded.
function readIssues(message: LabMessage, tool: "get_saved_research" | "get_investigation_changes") {
  const reads = message.tools?.filter(t => t.name === tool) ?? [];
  if (!reads.length && tool === "get_saved_research") return ["unknown"];
  return [...new Set(reads.filter(t => t.status !== "ok" || t.provenance?.state !== "ok")
    .map(t => evidenceWarning(t) ?? "unknown"))];
}

export function revisionWarning(pin: Pin) {
  if (pin.state === "unchanged") return "";
  if (pin.state !== "changed" || !pin.current_revision) return "Source unavailable";
  return pin.current_revision === pin.revision ? "Source content changed" : `Source changed to revision ${pin.current_revision}`;
}

// Take the visible text and the server's line reference together. Never infer a pairing from a title or a number.
export function passages(messages: LabMessage[]): Passage[] {
  const entries: Passage[] = [];
  let answer = 0;
  for (const message of messages) {
    if (message.role !== "assistant" || message.plan_context) continue;
    answer++;
    if (!message.claims?.length || message.error) continue;
    const lines = message.content.split("\n");
    const at = message.content.lastIndexOf(EVIDENCE_NOTE);
    const note = at < 0 ? "" : message.content.slice(at + EVIDENCE_NOTE.length).split("\n", 1)[0];
    const attention = recheckWarnings.filter(text => note.includes(text)).join(" ");
    const issues = readIssues(message, "get_saved_research");
    const prior = readIssues(message, "get_investigation_changes");
    for (const pin of message.claims) {
      const line = lines[pin.line];
      if (!line?.startsWith("- “")) continue;
      const warning = [revisionWarning(pin), issues.length ? "Answer search · " + issues.join(", ") : "",
        prior.length ? "Prior investigation · " + prior.join(", ") : "",
        attention && "Answer warning · " + attention].filter(Boolean).join(" · ");
      entries.push({ pin, turn: message.turnId ?? message.savedMetrics?.turn_id ?? "", words: line.slice(2), answer, warning });
    }
  }
  return entries;
}

const primary = "min-h-11 rounded-lg bg-primary px-4 text-sm font-semibold text-primary-foreground disabled:opacity-40";
const action = "min-h-11 rounded-md px-3 text-sm font-medium hover:bg-muted";
const input = "mt-1 block w-full resize-y rounded-lg border bg-background px-3 py-2 text-base font-normal leading-snug placeholder:text-muted-foreground focus:border-primary sm:text-sm";

function loadedStatus(entry: Passage, entries: Passage[]) {
  const matches = entries.filter(e => samePassage(e, entry));
  if (matches.length !== 1) return "No unique match in the loaded conversation";
  return matches[0].warning || "No warning in the loaded conversation";
}

function VersionView({ history, index, entries, onSelect }: {
  history: Version[]; index: number; entries: Passage[]; onSelect: (index: number) => void;
}) {
  const item = history[index], prev = history[index - 1];
  const changes: string[] = [];
  if (prev) {
    for (const [entry, scope] of item.evidence) {
      const earlier = prev.evidence.find(([p]) => samePassage(p, entry));
      const label = `${entry.pin.record_id.slice(0, 8)} · revision ${entry.pin.revision}`;
      if (!earlier) changes.push(`Added ${label}`);
      else if (earlier[1] !== scope) changes.push(`${label} · ${earlier[1]} → ${scope}`);
    }
    for (const [entry] of prev.evidence) {
      if (!item.evidence.some(([p]) => samePassage(p, entry))) {
        changes.push(`Removed ${entry.pin.record_id.slice(0, 8)} · revision ${entry.pin.revision}`);
      }
    }
  }
  return <div className="space-y-4 text-sm [overflow-wrap:anywhere]">
    <div className="flex flex-wrap items-center justify-between gap-2">
      <select className="min-h-11 rounded-lg border bg-card px-3 font-semibold" aria-label="Saved version"
        value={index} onChange={e => onSelect(Number(e.target.value))}>
        {history.map((v, i) => <option key={v.id} value={i}>Version {v.version}{i === history.length - 1 ? " · latest" : ""}</option>)}
      </select>
      <span className="text-xs text-muted-foreground">Saved here · {new Date(item.saved).toLocaleString()}</span>
    </div>
    {prev && <p className="text-xs text-muted-foreground">Compared with version {prev.version}</p>}
    {(["claim", "check"] as const).map(field => {
      const changed = prev && item[field] !== prev[field];
      return <section key={field}>
        <h3 className="mb-1.5 font-medium">{field === "claim" ? "My working claim" : "What would change my mind?"}</h3>
        <div className={changed ? "grid gap-2 sm:grid-cols-2" : ""}>
          {changed && <div className="rounded-lg border p-3">
            <div className="mb-1 text-xs text-muted-foreground">Before · v{prev.version}</div>
            <p className="whitespace-pre-wrap">{prev[field] || "(open)"}</p>
          </div>}
          <div className="rounded-lg bg-muted p-3">
            {changed && <div className="mb-1 text-xs">Revised · v{item.version}</div>}
            <p className="whitespace-pre-wrap">{item[field] || "(open)"}</p>
          </div>
        </div>
      </section>;
    })}
    {item.comparisonNote && <p className="whitespace-pre-wrap rounded-lg border border-primary/50 p-3">{item.comparisonNote}</p>}
    <section className="space-y-2">
      <h3 className="font-medium">Evidence saved with version {item.version}</h3>
      {prev && <div className="text-xs text-muted-foreground">
        {changes.length ? changes.map((line, i) => <p key={i}>{line}</p>) : "Same passages and scope choices."}
      </div>}
      {item.evidence.map(([entry, scope], i) => {
        const loaded = loadedStatus(entry, entries);
        return <div key={i} className="space-y-2 rounded-lg border bg-card p-3">
          <div className="text-xs font-medium">{recordLabel(entry)} · {scope}</div>
          <p className="whitespace-pre-wrap">{entry.words}</p>
          <p className="text-xs text-muted-foreground">{sourceTimes(entry)}</p>
          <div className="break-all font-mono text-[11px] text-muted-foreground">Record {entry.pin.record_id}</div>
          <div className="border-t pt-2 text-xs leading-relaxed">
            <p>When saved · {entry.warning || "No warning shown"}</p>
            <p className={loaded.startsWith("No warning") ? "text-muted-foreground" : "text-amber-400"}>Last loaded · {loaded}</p>
          </div>
        </div>;
      })}
      <p className="text-xs text-muted-foreground">Source status comes from the last chat load or save. No fresh search.</p>
    </section>
  </div>;
}

function OfferReview({ subject, item, entries }: { subject: ReviewSubject; item: Version; entries: Passage[] }) {
  const [enabled, setEnabled] = useState<boolean | null>(null);
  const [pending, setPending] = useState(false);
  const [failed, setFailed] = useState(false);
  const { owner, symbol, thread } = subject;
  useEffect(() => {
    let live = true;
    const refresh = () => reviewVisibility({ owner, symbol, thread }, item.id).then(value => {
      if (live) { setEnabled(value); setFailed(false); }
    }).catch(() => { if (live) setFailed(true); });
    void refresh();
    const stop = listenForReviewChanges(refresh);
    return () => { live = false; stop(); };
  }, [owner, symbol, thread, item.id]);

  const matched = item.evidence.every(([prior]) => entries.filter(p => samePassage(p, prior)).length === 1);
  async function toggle() {
    setPending(true);
    try { setEnabled(await reviewVisibility(subject, item.id, !enabled)); }
    catch { setFailed(true); }
    finally { setPending(false); }
  }
  if (failed) return <p role="status" className="text-xs">Can’t verify visibility. Reopen the review to check.</p>;
  if (!matched && !enabled) return <p className="text-xs text-muted-foreground">The original passages must be loaded to offer this version in other chats.</p>;
  return <div className="rounded-lg border p-3">
    <label className="flex cursor-pointer items-center gap-2 font-medium">
      <input type="checkbox" className="size-4 shrink-0 accent-primary" checked={!!enabled} disabled={pending || enabled === null} onChange={toggle} />
      Show v{item.version} in other {symbol} chats{pending ? " · Updating…" : ""}
    </label>
    <p className="mt-1 text-xs leading-relaxed text-muted-foreground">Only when you check past reviews in this browser. Saving another version turns this off. Nothing is sent to AI.</p>
  </div>;
}

/** A draft stays in memory until the owner explicitly saves or downloads it. */
export default function ResearchReview({ simulated, messages, conclusion, busy, notebook, subject }: {
  simulated?: boolean; subject?: ReviewSubject; messages: LabMessage[]; conclusion?: string | null; busy: boolean; notebook: string;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [entries, setEntries] = useState<Passage[]>([]);
  const [chosen, setChosen] = useState(new Map<Passage, Scope>());
  const [picking, setPicking] = useState(true);
  const [claim, setClaim] = useState("");
  const [check, setCheck] = useState("");
  const [downloaded, setDownloaded] = useState("");
  const [history, setHistory] = useState<Version[]>([]);
  const [index, setIndex] = useState(-1);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [checking, setChecking] = useState<false | "new" | "saved" | "recent">(false);
  const concerns = concernsAt(history, index);
  const [modified, setModified] = useState(false);
  const viewing = history[index];
  const latest = history.at(-1);
  const question = messages.at(-2), answer = messages.at(-1);
  const turn = answer?.role === "assistant" && !answer.error && !answer.plan_context ?
    answer.turnId ?? answer.savedMetrics?.turn_id : undefined;
  const words = question?.role === "user" && !question.plan_context && question.content.trim() !== WHAT_CHANGED ? question.content : "";
  const loaded = passages(messages);
  const recent = turn ? loaded.filter(p => p.turn === turn) : [];
  const lastReviewed = latest ? Math.max(0, ...latest.evidence.map(([p]) => p.answer)) : 0;
  // A follow-up, including a later answer with no sources, is never an owner decision.
  const pending = !!latest && newPassages(latest, loaded).some(p => p.answer > lastReviewed);
  const additions = latest && viewing === latest ? newPassages(latest, entries) : [];
  const selected = Array.from(chosen.keys());
  const repeated = new Set(selected.map(p => p.pin.record_id)).size < chosen.size;
  const draft = { claim, check, evidence: Array.from(chosen.entries()) };
  const text = reviewText(claim, check, chosen, repeated);
  const identical = latest && latest.claim === claim && latest.check === check && latest.evidence.length === chosen.size &&
    latest.evidence.every(([p, scope], i) => samePassage(p, selected[i]) && chosen.get(selected[i]) === scope);
  const dirty = modified || (!viewing && !identical && !!(claim || check || chosen.size) && downloaded !== text);
  const unavailable = "Local history unavailable. Download a copy to keep your review.";
  useEffect(() => {
    let active = true;
    readReviews(notebook).then(rows => { if (active) setHistory(rows); })
      .catch(() => { if (active) setError(unavailable); })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [notebook]);

  async function open(mode?: "condition" | "recent") {
    setLoading(true);
    setError("");
    const rows = await readReviews(notebook).catch(() => { setError(unavailable); return []; });
    setHistory(rows);
    setIndex(rows.length - 1);
    setEntries(loaded);
    if (mode === "condition" && !rows.length && words.trim() && recent.length) {
      setClaim(words);
      setChosen(new Map(recent.map(p => [p, "Unclear"] as const)));
      setPicking(false);
    }
    if (mode === "recent" && latest && rows.at(-1)?.id === latest.id && pending) {
      setChecking("recent");
    }
    setLoading(false);
    dialog.current?.showModal();
    dialog.current?.scrollTo(0, 0);
  }

  function revise() {
    if (!latest) return;
    const next = new Map<Passage, Scope>();
    const missing: Passage[] = [];
    for (const [old, scope] of latest.evidence) {
      const found = entries.filter(e => samePassage(e, old));
      if (found.length === 1) next.set(found[0], scope);
      else {
        const carried = "Carried from a prior version · no unique match in loaded chat";
        const entry = old.warning.startsWith(carried) ? old :
          { ...old, warning: carried + (old.warning ? " · Previously: " + old.warning : "") };
        missing.push(entry);
        next.set(entry, scope);
      }
    }
    setEntries([...entries, ...missing]);
    setChosen(next);
    setClaim(latest.claim);
    setCheck(latest.check);
    setDownloaded("");
    setIndex(-1);
    changeView(false);
  }

  async function save(review: Review) {
    if (saving || !review.claim.trim() || !review.evidence.length || (!checking && !review.reviewEvent && identical) || error === unavailable) return;
    setSaving(true);
    setError("");
    try {
      const row = await appendReview(notebook, latest, review);
      setChecking(false);
      setModified(false);
      setHistory([...history, row]);
      setIndex(history.length);
      dialog.current?.scrollTo(0, 0);
    } catch (e) {
      setError(e instanceof ReviewConflict ?
        "History changed in another tab. Your draft is still here. Download it, then close and reopen to see the latest version." :
        "Couldn’t save in this browser. Your draft is still here. Retry or download a copy.");
    } finally {
      setSaving(false);
    }
  }
  useEffect(() => {
    if (!dirty) return;
    const warn = (e: BeforeUnloadEvent) => { e.preventDefault(); e.returnValue = true; };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [dirty]);

  function close() {
    if (saving || (dirty && !window.confirm("Discard your unsaved edits?"))) return;
    setIndex(-1);
    dialog.current?.close();
    setChecking(false);
    setModified(false);
    setEntries([]);
    setChosen(new Map());
    setClaim("");
    setCheck("");
    setDownloaded("");
    setPicking(true);
  }

  function download() {
    if (viewing && concerns.items.some(c => c.pair.some(([p]) => !viewing.evidence.some(([q]) => samePassage(p, q)))) &&
      !window.confirm("Include earlier citations outside this version in the download?\n\n" + concernText(concerns))) return;
    downloadText(viewing ? `research-review-v${viewing.version}.txt` : "research-review.txt", viewing ? versionText(viewing, concerns) : text);
    if (!viewing) setDownloaded(text);
  }

  function changeView(selecting: boolean) {
    setPicking(selecting);
    dialog.current?.scrollTo(0, 0);
  }

  if (!latest && !messages.some(m => m.claims?.length && !m.error)) return null;
  return (
    <div className="flex flex-wrap items-center gap-1 py-1">
      {subject && latest && !loading && <div className="w-full space-y-1 border-l-2 border-primary/50 pl-2 text-xs leading-normal">
        {pending && <p className="font-semibold text-primary">New evidence to review · saved v{latest.version} is unchanged</p>}
        <p className="text-muted-foreground">Answers use the chat wording. Your saved v{latest.version} and local edits stay in this browser.</p>
      </div>}
      {simulated && subject && latest && !busy && <SimulatedUpdate key={latest.id} subject={subject} latest={latest} entries={loaded} />}
      {subject && !loading && !latest && !!words.trim() && recent.length > 0 &&
        <button type="button" disabled={busy} className={action + " text-primary"} onClick={() => void open("condition")}>Save my condition</button>}
      {subject && latest && !loading && pending &&
        <button type="button" disabled={busy} className={action + " text-primary"} onClick={() => void open("recent")}>Compare with v{latest.version}</button>}
      <button type="button" disabled={busy || loading} onClick={() => void open()} className="min-h-11 rounded-md border px-3 text-sm hover:bg-muted disabled:opacity-50 sm:min-h-9">
        {latest ? `Revisit review · v${latest.version}` : "Compare saved passages"}
      </button>
      <dialog ref={dialog} aria-label="Compare saved passages" onCancel={e => { e.preventDefault(); close(); }}
        className="m-auto max-h-[92dvh] w-[min(48rem,95vw)] overflow-y-auto overscroll-contain rounded-xl border bg-background p-0 text-foreground shadow-xl backdrop:bg-black/70">
        <div className="sticky top-0 z-10 flex items-center justify-between gap-2 border-b bg-background px-4 py-1.5">
          <h2 className="font-semibold">{checking === "saved" ? "Compare saved evidence" : checking ? "Check new evidence" : viewing ? "Review history" : picking ? "Choose saved passages" : latest ? `Revise version ${latest.version}` : "Review your claim"}</h2>
          <button type="button" onClick={close} disabled={saving} className={action}>Close</button>
        </div>
        {checking && latest ? <CheckReport recent={checking === "recent"} existing={checking === "saved"} concerns={concerns.items} latest={latest} entries={entries} subject={subject}
          additions={checking === "recent" ? [...additions].sort((a, b) => b.answer - a.answer) : additions}
          save={save} saving={saving} edited={() => setModified(true)}
          back={() => {
            if (modified && !window.confirm("Discard this evidence check?")) return;
            setChecking(false);
            setModified(false);
            dialog.current?.scrollTo(0, 0);
          }} /> : viewing ? <div className="space-y-4 p-4 text-sm">
          {subject && viewing === latest && <OfferReview key={"offer-" + viewing.id} subject={subject} item={viewing} entries={entries} />}
          {subject && viewing.evidence.every(([prior]) => entries.filter(p => samePassage(prior, p)).length === 1) &&
            <ResearchLibrary key={"library-" + viewing.id} owner={subject.owner}
              loaded={busy ? undefined : { ...subject, passages: () => passages(messages) }}
              target={{ thread: subject.thread, symbol: subject.symbol, review: viewing, head: history.length }} />}
          {simulated && subject && viewing === latest && <SimulatedUpdate settings key={latest.id} subject={subject} latest={latest} entries={entries} />}
          {concerns.legacy.length > 0 && <p>Concern status not recorded for earlier comparisons · v{concerns.legacy.join(", v")}</p>}
          {concerns.items.length > 0 && <fieldset disabled={saving} className="min-w-0 space-y-2">
            {[...concerns.items].sort((a, b) => Number(!!a.closed) - Number(!!b.closed)).map(item => <ConcernView key={item.origin.id + viewing.id} item={item} entries={entries}
              current={viewing} close={viewing === latest ? save : undefined} />)}
          </fieldset>}
          <VersionView history={history} index={index} entries={entries} onSelect={setIndex} />
        </div> : <fieldset disabled={saving} className="min-w-0 space-y-4 p-4 text-sm">
          {picking ? <p className="text-muted-foreground">Pick passages from this conversation. Source status comes from the last save or reopen. No new search.</p> : (
            <label className="block font-medium">My working claim
              <textarea className={input} rows={2} value={claim} onChange={e => setClaim(e.target.value)}
                placeholder="What do you think is true?" />
            </label>
          )}
          {!picking && !latest && claim === words && !!words &&
            <p className="text-xs text-muted-foreground">From your last message. Keep only the condition you want to revisit. Saving is optional.</p>}
          {!picking && conclusion && !claim && <button type="button" className="text-xs underline" onClick={() => setClaim(conclusion)}>Use saved conclusion</button>}
          {!picking && <p>Do these cover the same subject, period and measure as your claim?</p>}
          {!picking && repeated && <p className="text-amber-400">The same report appears more than once. Check its revisions before treating these as independent sources.</p>}
          <div className={picking ? "space-y-2" : "grid gap-3 sm:grid-cols-2"}>
            {(picking ? entries : selected).map((entry, i) => {
              const active = chosen.has(entry);
              const details = <>
                <span className="block text-xs font-medium">{recordLabel(entry)}</span>
                {entry.warning && <span className="mt-1 block text-xs text-amber-400">{entry.warning}</span>}
                <span className="my-2 block whitespace-pre-wrap leading-relaxed [overflow-wrap:anywhere]">{entry.words}</span>
                <span className="block break-all font-mono text-[11px] text-muted-foreground">Record {entry.pin.record_id}</span>
              </>;
              return picking ? (
                <label key={i} className={`flex cursor-pointer items-start gap-3 rounded-lg border p-3 ${active ? "border-primary/70 bg-primary/5" : "bg-card hover:border-foreground/40"}`}>
                  <input type="checkbox" checked={active} className="mt-0.5 size-4 shrink-0 accent-primary" onChange={() => {
                    const next = new Map(chosen);
                    if (active) next.delete(entry);
                    else next.set(entry, "Unclear");
                    setChosen(next);
                  }} />
                  <span className="min-w-0">{details}</span>
                </label>
              ) : (
                <div key={i} className="flex min-w-0 flex-col rounded-lg border bg-card p-3">
                  <div className="flex-1">{details}</div>
                  <div role="group" aria-label={`Scope for passage ${i + 1}`} className="mt-3 grid grid-cols-3 gap-1 rounded-lg bg-muted p-1">
                    {scopes.map(scope => <button type="button" key={scope} aria-pressed={chosen.get(entry) === scope}
                      className="min-h-11 rounded-md text-xs leading-tight text-muted-foreground aria-pressed:bg-background aria-pressed:font-medium aria-pressed:text-foreground aria-pressed:ring-1 aria-pressed:ring-foreground/40"
                      onClick={() => setChosen(new Map(chosen).set(entry, scope))}>{chosen.get(entry) === scope && <span aria-hidden="true">✓ </span>}{scope}</button>)}
                  </div>
                </div>
              );
            })}
          </div>
          {!picking && <label className="block font-medium">What would change my mind?
            <textarea rows={2} className={input} value={check} onChange={e => setCheck(e.target.value)}
              placeholder="What would you need to check next?" />
          </label>}
          <p className="text-xs text-muted-foreground">Saving keeps the claim and quotes in this browser profile only. Others using the profile can read them. Download a copy before clearing site data.</p>
        </fieldset>}
        <div className="sticky bottom-0 space-y-2 border-t bg-background px-3 py-2">
          {error && <p role="alert" className="text-sm text-amber-400">{error}</p>}
          {!viewing && !picking && (!claim.trim() || identical || selected.some(e => !e.turn)) &&
            <p className="text-xs text-muted-foreground">{selected.some(e => !e.turn) ? "Missing source identity. Download this review instead." :
              identical ? "Make a change to save a new version." : "Write a claim to save a version."}</p>}
          <div className="flex flex-wrap items-center justify-between gap-1">
            {checking || saving ? null : viewing ? <>
              {viewing === latest && viewing.evidence.some(([p]) => !samePassage(p, viewing.evidence[0][0])) &&
                <button type="button" className={action} disabled={saving}
                  onClick={() => { setChecking("saved"); dialog.current?.scrollTo(0, 0); }}>Compare saved evidence</button>}
              {additions.length > 0 && viewing.evidence.length > 0 && <button type="button"
                className={action + " border border-primary/60"} onClick={() => { setChecking("new"); dialog.current?.scrollTo(0, 0); }}>
                Check new evidence · {additions.length}
              </button>}
              <button type="button" className={action} onClick={download}>Download v{viewing.version}</button>
              {viewing === latest ? <button type="button" className={primary} onClick={revise}>Revise latest</button> :
                <button type="button" className={primary} onClick={() => { setIndex(history.length - 1); dialog.current?.scrollTo(0, 0); }}>View latest</button>}
            </> : picking ? <>
              <span className="text-sm" role="status">{chosen.size} selected</span>
              <button type="button" disabled={!chosen.size} onClick={() => changeView(false)} className={primary}>Review</button>
            </> : <>
              <button type="button" onClick={() => changeView(true)} disabled={saving} className={action}>Edit selection</button>
              <button type="button" disabled={saving} onClick={download} className={action}>
                {downloaded === text ? "Download again" : "Download review"}
              </button>
              <button type="button" className={primary} onClick={() => save(draft)}
                disabled={saving || !claim.trim() || !!identical || error === unavailable || selected.some(e => !e.turn)}>
                {saving ? "Saving…" : latest ? "Save new version" : "Save in browser"}
              </button>
            </>}
          </div>
        </div>
      </dialog>
    </div>
  );
}
