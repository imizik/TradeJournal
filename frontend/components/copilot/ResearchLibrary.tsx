"use client";

import ResearchComparisons from "./ResearchComparisons";
import { useEffect, useRef, useState } from "react";
import {
  impacts, matchesChat, resolutionChoices, resolutionIssue, sourceIssue, recordLabel, downloadText, passageLabels,
  type LoadedReview, type QuestionSnapshot, questionStates, readLibrary, ReviewConflict, saveQuestion, versionText,
  type LibraryEntry, type LibraryTarget, type QuestionState,
} from "./reviewHistory";

const action = "min-h-11 rounded-lg px-3 text-sm hover:bg-muted disabled:opacity-50";
const primary = "min-h-11 rounded-lg bg-primary px-4 text-sm font-semibold text-primary-foreground disabled:opacity-50";
const field = "min-h-11 w-full min-w-0 rounded-lg border bg-card px-3 py-2 text-base sm:text-sm";

function warnings({ review, head, item }: LibraryEntry) {
  return [...new Set([
    item.status === "Resolved" && !item.resolution ? "Earlier resolution · no evidence linked" : "",
    item.resolution && head > item.resolution.version ? "A later review exists beyond the cited evidence." : "",
    head > review.version ? "A newer review exists. This question keeps its original version." : "",
    ...review.evidence.map(([entry]) => entry.warning),
  ].filter(Boolean))];
}

function decisionText(item: QuestionSnapshot, loaded?: LoadedReview) {
  if (item.status !== "Resolved") return [];
  const r = item.resolution;
  if (!r) return ["Earlier resolution · no evidence linked"];
  const p = r.passage;
  return ["My assessment · " + r.impact, r.reason,
    "Selected evidence · review v" + r.version + " · " + r.reviewId + " · saved " + r.saved,
    recordLabel(p) + " · " + r.scope, "Record " + p.pin.record_id,
    "Turn " + p.turn + " · line " + (p.pin.line + 1), p.words, "At review save · " + (p.warning || "No warning shown"),
    "At export · " + (loaded ? (sourceIssue(p, loaded.passages()) || "No source change shown in loaded chat") :
      "Original chat not loaded. Source status unchecked.")];
}

function DecisionView({ item, loaded }: { item: QuestionSnapshot; loaded?: LoadedReview }) {
  if (item.status !== "Resolved") return null;
  const r = item.resolution;
  if (!r) return <p className="text-amber-400">Earlier resolution · no evidence linked</p>;
  const p = r.passage;
  const issue = loaded && sourceIssue(p, loaded.passages());
  return <div className="space-y-2 rounded-lg border border-primary/40 bg-card p-3">
    <p className="text-xs text-muted-foreground">My assessment · review v{r.version}</p>
    <p className="font-medium">{r.impact}</p>
    <p className="whitespace-pre-wrap">{r.reason}</p>
    {issue && <p className="text-amber-400">Loaded chat · {issue}. This decision keeps the original quote.</p>}
    {!loaded && <p className="text-xs text-amber-400">Saved evidence only. Open the original chat to check its status.</p>}
    <p className="border-t pt-2 text-xs">{recordLabel(p)} · {r.scope}</p>
    {p.warning && <p className="text-xs text-amber-400">{p.warning}</p>}
    <p className="whitespace-pre-wrap">{p.words}</p>
    <p className="break-all font-mono text-[11px] text-muted-foreground">Record {p.pin.record_id}</p>
  </div>;
}

function exportQuestion(row: LibraryEntry, loaded?: LoadedReview) {
  const { item, review } = row;
  downloadText(`question-${item.symbol}-v${review.version}.txt`, [
    `Research question · ${item.symbol}`, item.question, "", `Question status · ${item.status}`,
    "Status describes the follow-up only. The claim remains unverified.", item.note || "(no note)",
    "Last question update · " + item.updated, "Original conversation · " + row.thread,
    "Review ID · " + review.id, ...warnings(row), ...decisionText(item, loaded), "",
    "Question history · oldest first",
    ...(item.history ?? []).flatMap(past => ["", past.updated + " · " + past.status, past.question, past.note, ...decisionText(past, loaded)]),
    "", versionText(review),
  ].join("\n"));
}

function blank(target: LibraryTarget): LibraryEntry {
  return { thread: target.thread, review: target.review, head: target.head, item: {
    version: target.review.version, symbol: target.symbol, question: target.review.check,
    note: "", status: "Open", updated: "", revision: "", listed: false,
  } };
}

type Filter = QuestionState | "Unresolved" | "All";

export default function ResearchLibrary({ owner, target, loaded, onRevisit }: {
  owner: string; loaded?: LoadedReview; target?: LibraryTarget; onRevisit?: (thread: string) => void }) {
  const modal = useRef<HTMLDialogElement>(null);
  const [rows, setRows] = useState<LibraryEntry[]>([]);
  const [active, setActive] = useState<LibraryEntry | null>(null);
  const [query, setQuery] = useState("");
  const [filter, setFilter] = useState<Filter>("Unresolved");
  const [sort, setSort] = useState("Oldest first");
  const [question, setQuestion] = useState("");
  const [status, setStatus] = useState<QuestionState>("Open");
  const [note, setNote] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  const [choices, setChoices] = useState<Awaited<ReturnType<typeof resolutionChoices>>>();
  const [index, setIndex] = useState(-1);
  const [impact, setImpact] = useState("");
  const [reason, setReason] = useState("");
  const chat = active && matchesChat(owner, active, loaded) ? loaded : undefined;
  const closing = status === "Resolved" && active?.item.status !== "Resolved";
  const picked = choices?.evidence[index];
  const canClose = active && chat && picked && impact && reason.trim() && !resolutionIssue(active.review, picked, chat.passages());
  const dirty = !!active && (question !== active.item.question || status !== active.item.status || note !== active.item.note);

  useEffect(() => {
    if (!dirty) return;
    const warn = (e: BeforeUnloadEvent) => { e.preventDefault(); e.returnValue = true; };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [dirty]);

  function resetDecision() {
    setChoices(undefined);
    setIndex(-1);
    setImpact("");
    setReason("");
  }

  async function chooseVersion(version: number) {
    if (!active || !chat || busy) return;
    setBusy(true);
    resetDecision();
    setError("");
    try {
      setChoices(await resolutionChoices(owner, active, chat, version));
    } catch {
      setError("Could not read this version. Reopen the question to check for changes.");
    } finally { setBusy(false); }
  }

  function edit(row: LibraryEntry | null) {
    resetDecision();
    setActive(row);
    setQuestion(row?.item.question ?? "");
    setStatus(row?.item.status ?? "Open");
    setNote(row?.item.note ?? "");
    setError("");
    setNotice("");
    modal.current?.scrollTo(0, 0);
  }

  async function open() {
    setBusy(true);
    modal.current?.showModal();
    try {
      const items = await readLibrary(owner, target);
      setRows(items);
      edit(target ? items[0] ?? blank(target) : null);
    } catch {
      setError("Could not read the library in this browser. Original reviews are unchanged.");
    } finally { setBusy(false); }
  }

  function leave(back = false) {
    if (busy || (dirty && !window.confirm("Discard unsaved changes to this question?"))) return;
    edit(null);
    if (!back) {
      modal.current?.close();
      setRows([]);
      setFilter("Unresolved");
      setQuery("");
      setSort("Oldest first");
    }
  }

  async function save(listed = true) {
    if (!active || busy || !question.trim()) return;
    setBusy(true);
    setError("");
    try {
      const item = await saveQuestion(owner, active, { question, status, note, listed },
        closing && choices && chat ? { reviewId: choices.id, version: choices.version, head: active.head,
          index, reason, impact, loaded: chat } : undefined);
      resetDecision();
      const saved = { ...active, item };
      setRows(old => [...old.filter(row => row.review.id !== active.review.id), ...(listed ? [saved] : [])]);
      setActive(saved);
      setNotice(listed ? "Saved in this browser." : "No longer listed. Your review is unchanged.");
    } catch (err) {
      setError(err instanceof ReviewConflict ?
        "This question or its evidence changed elsewhere. Your edits are still here. Copy them before reopening." :
        "Could not save. Your edits are still here.");
    } finally { setBusy(false); }
  }

  const terms = query.trim().toLowerCase().split(/\s+/);
  const visible = rows.filter(({ item, review }) => {
    if (filter === "Unresolved" ? item.status === "Resolved" : filter !== "All" && item.status !== filter) return false;
    const text = [item.symbol, item.question, item.note, item.resolution?.reason, item.resolution?.passage.words, item.resolution?.passage.pin.record_id, review.claim, review.check,
      ...review.evidence.map(([p]) => p.pin.record_id + " " + p.words)].join(" ").toLowerCase();
    return terms.every(term => text.includes(term));
  }).sort((a, b) => {
    const byTime = a.item.updated.localeCompare(b.item.updated);
    if (sort === "Subject") return a.item.symbol.localeCompare(b.item.symbol) || byTime;
    return sort === "Newest first" ? -byTime : byTime;
  });
  const next = visible.find(row => row.item.status === "Open");
  const title = target ? "Track a question" : "Research library";
  const listed = active?.item.listed;
  return <>
    <button type="button" aria-label={title} title={title} onClick={open}
      className={target ? "min-h-11 rounded-lg border px-3 text-sm hover:bg-muted" :
        "min-h-11 px-1 text-xs text-muted-foreground hover:text-foreground sm:min-h-7"}>
      {target ? "Track a question" : "Library"}
    </button>
    <dialog ref={modal} aria-label={title} onCancel={e => { e.preventDefault(); e.stopPropagation(); leave(); }}
      className="m-auto max-h-[92dvh] w-[min(44rem,95vw)] overflow-y-auto overscroll-contain rounded-xl border bg-background p-0 text-sm text-foreground shadow-xl backdrop:bg-black/70">
      <div className="sticky top-0 z-10 flex items-center justify-between gap-2 border-b bg-background px-4 py-2">
        {active && !target ? <button type="button" disabled={busy} onClick={() => leave(true)} className={action}>← All questions</button> :
          <h2 className="font-semibold">{title}</h2>}
        <button type="button" disabled={busy} onClick={() => leave()} className={action}>Close</button>
      </div>
      {active ? <>
        <fieldset disabled={busy} className="min-w-0 space-y-4 p-4 [overflow-wrap:anywhere]">
          <div>
            <p className="font-semibold">{active.item.symbol} · Review v{active.review.version}</p>
            <p className="text-xs text-muted-foreground">Saved {new Date(active.review.saved).toLocaleString()} · no fresh search</p>
            {warnings(active).map(warning => <p key={warning} className="mt-1 text-xs text-amber-400">{warning}</p>)}
          </div>
          <label className="block space-y-1">
            <span className="font-medium">Research question</span>
            <textarea className={field} rows={2} readOnly={status === "Resolved"} value={question} onChange={e => setQuestion(e.target.value)}
              placeholder="Which fact or source do you still need?" />
          </label>
          <div>
            <div className="grid grid-cols-3 gap-1 rounded-lg bg-muted p-1" role="group" aria-label="Question status">
              {questionStates.map(state => <button type="button" key={state} aria-pressed={state === status}
                disabled={state === "Resolved" && active.item.status !== "Resolved" &&
                  (!listed || !chat || active.head <= active.review.version || question !== active.item.question)}
                className="min-h-11 rounded-md disabled:opacity-40 text-xs text-muted-foreground aria-pressed:bg-background aria-pressed:text-foreground"
                onClick={() => { setStatus(state); setError(""); }}>{state === status && <span aria-hidden>✓ </span>}{state}</button>)}
            </div>
            <p className="mt-2 text-xs text-muted-foreground">{status === "Resolved" ? "Closes the follow-up. The claim remains unverified." :
              status === "Pending" ? "Waiting for evidence. This stays on your unresolved list." : "Ready to investigate. Nothing will run automatically."}</p>
            {status !== "Resolved" && active.item.status !== "Resolved" && <p className="mt-1 text-xs text-muted-foreground">
              {!listed || question !== active.item.question ? "Save the question before resolving it." :
                !chat ? "To resolve, open the original chat and return to Library." :
                active.head <= active.review.version ? "To resolve, save a later review with new evidence in this chat, then reopen Library." :
                "Choose Resolved to cite a later saved review from this chat."}
            </p>}
            {status === "Resolved" && !closing && <p className="mt-1 text-xs">Save as Open to revise the question or its resolution.</p>}
          </div>
          {closing && <div className="space-y-3 rounded-lg border p-3">
            <p className="text-xs text-muted-foreground">Original claim · {active.review.claim}</p>
            <label className="block space-y-1">
              <span className="font-medium">Choose evidence from this chat</span>
              <select className={field} value={choices?.version ?? ""} onChange={e => void chooseVersion(Number(e.target.value))}>
                <option value="" disabled>Select a later saved review</option>
                {Array.from({ length: active.head - active.review.version }, (_, i) =>
                  <option key={i} value={active.head - i}>Review v{active.head - i}</option>)}
              </select>
            </label>
            {choices && <fieldset className="min-w-0 space-y-2">
              <legend className="py-1 text-xs text-muted-foreground">Pick one passage new to the original review. Check the subject, date and measure against the question. A quote alone cannot verify a claim.</legend>
              {choices.evidence.map(([p, scope], i) => {
                const issue = resolutionIssue(active.review, [p, scope], chat?.passages() ?? []);
                return <label key={i} className="flex gap-2 rounded-lg border bg-card p-3">
                  <input type="radio" name="citation" aria-label={`Passage ${i + 1} · ${recordLabel(p)}`}
                    disabled={!!issue} checked={index === i} onChange={() => { setIndex(i); setReason(""); setImpact(""); }} />
                  <span className="min-w-0 space-y-1">
                    <span className="block text-xs">{recordLabel(p)} · {scope}</span>
                    {issue && <span className="block text-xs text-amber-400">Cannot cite · {issue}</span>}
                    {p.warning && <span className="block text-xs text-amber-400">{p.warning}</span>}
                    <span className="block whitespace-pre-wrap">{p.words}</span>
                    <span className="block break-all font-mono text-[11px] text-muted-foreground">Record {p.pin.record_id}</span>
                  </span>
                </label>;
              })}
              {!choices.evidence.some(pair => !resolutionIssue(active.review, pair, chat?.passages() ?? [])) &&
                <p>No eligible passage in this version. Try another version or leave the question open.</p>}
            </fieldset>}
            {index >= 0 && <>
              <label className="block space-y-1">
                <span>My assessment</span>
                <select className={field} value={impact} onChange={e => setImpact(e.target.value)}>
                  <option disabled value="">Choose an outcome</option>
                  {impacts.map(value => <option key={value}>{value}</option>)}
                </select>
              </label>
              <label className="block space-y-1">
                <span>How did this affect your conclusion?</span>
                <textarea className={field} value={reason} rows={3} onChange={e => setReason(e.target.value)}
                  placeholder="Which assumption held or failed, and why?" />
              </label>
            </>}
          </div>}
          {status === "Resolved" && !closing && <DecisionView item={active.item} loaded={chat} />}

          <label className="block space-y-1">
            <span>Follow-up note (optional)</span>
            <textarea className={field} rows={2} placeholder={status === "Open" ? "What would you check next?" :
              status === "Pending" ? "What are you waiting for?" : "What did you learn?"} value={note} onChange={e => setNote(e.target.value)} />
          </label>
          <div className="rounded-lg border bg-card p-3">
            <p className="text-xs text-muted-foreground">Original claim</p>
            <p className="mt-1 whitespace-pre-wrap">{active.review.claim}</p>
            <details key={active.review.id} className="mt-2 border-t">
              <summary className="cursor-pointer pt-3">Original evidence · {active.review.evidence.length}</summary>
              <p className="mt-3 text-xs text-muted-foreground">What would change my mind?</p>
              <p className="whitespace-pre-wrap">{active.review.check || "No check recorded."}</p>
              {active.review.evidence.map(([p, scope], i) => <div key={i} className="mt-3 space-y-1 border-t pt-3">
                <p className="text-xs font-medium">{passageLabels[p.pin.kind]} · revision {p.pin.revision} · {scope}</p>
                {p.warning && <p className="text-xs text-amber-400">{p.warning}</p>}
                <p className="whitespace-pre-wrap">{p.words}</p>
                <p className="break-all font-mono text-[11px] text-muted-foreground">Record {p.pin.record_id}</p>
              </div>)}
            </details>
            {onRevisit && <button type="button" disabled={dirty} className="mt-2 min-h-10 text-xs underline disabled:opacity-50"
              onClick={() => { leave(); onRevisit(active.thread); }}>Open original chat</button>}
          </div>
          {!!active.item.history?.length && <details className="rounded-lg border p-3">
            <summary className="cursor-pointer">Question history · {active.item.history.length} earlier</summary>
            {active.item.history.slice().reverse().map(past => <div className="mt-3 space-y-2 border-t pt-3" key={past.revision}>
              <p className="text-xs text-muted-foreground">{past.status} · {new Date(past.updated).toLocaleString()}</p>
              <p className="whitespace-pre-wrap">{past.question}</p>
              {past.note && <p className="whitespace-pre-wrap text-xs">{past.note}</p>}
              <DecisionView item={past} loaded={chat} />
            </div>)}
          </details>}
          <p className="text-xs text-muted-foreground">Export includes this question’s saved history and cited passages.</p>
          <p className="text-xs text-muted-foreground">Only in this browser profile. Tracking is separate from showing a review in other chats. Nothing goes to AI.</p>
          {listed && <button type="button" disabled={dirty} onClick={() => void save(false)}
            className="text-xs text-muted-foreground underline disabled:opacity-40">Stop tracking in library</button>}
        </fieldset>
        <div className="sticky bottom-0 border-t bg-background p-3">
          {error && <p role="alert" className="mb-2">{error}</p>}
          {!dirty && notice && <p role="status" className="mb-2 text-xs">{notice}</p>}
          <div className="flex flex-wrap justify-between gap-2">
            {listed && <button type="button" disabled={dirty || busy} className={action}
              onClick={() => exportQuestion(active, chat)}>Export question</button>}
            <button type="button" disabled={busy || !question.trim() || (closing && !canClose) || (listed && !dirty)} className={primary}
              onClick={() => void save()}>{busy ? "Saving…" : closing ? "Save resolution" : listed ? "Save changes" : "Track in library"}</button>
          </div>
        </div>
      </> : <div className="space-y-4 p-4">
        {error ? <p role="alert">{error}</p> : busy ? <p>Opening local reviews…</p> : !rows.length ?
          <p>No questions tracked. Open a saved review and choose <strong>Track a question</strong>. Only questions you select appear here.</p> : <>
          {!target && <ResearchComparisons owner={owner} loaded={loaded} />}
          <input type="search" aria-label="Search library" placeholder="Search library and evidence" className={field}
            value={query} onChange={e => setQuery(e.target.value)} />
          <div className="grid grid-cols-2 gap-2">
            <select className={field} aria-label="Question filter" value={filter} onChange={e => setFilter(e.target.value as Filter)}>
              {["Unresolved", ...questionStates, "All"].map(value => <option key={value}>{value}</option>)}
            </select>
            <select className={field} aria-label="Sort questions" value={sort} onChange={e => setSort(e.target.value)}>
              {["Oldest first", "Newest first", "Subject"].map(value => <option key={value}>{value}</option>)}
            </select>
          </div>
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="text-xs text-muted-foreground">{visible.length} of {rows.length} tracked</span>
            {next && <button type="button" className={primary} onClick={() => edit(next)}>Revisit next open</button>}
          </div>
          {visible.length === 0 && <p>No questions match these filters.</p>}
          {visible.map(row => <button key={row.review.id} type="button" onClick={() => edit(row)}
            className="block w-full space-y-2 rounded-lg border bg-card p-3 text-left [overflow-wrap:anywhere] hover:border-foreground/50">
            <span className="flex flex-wrap items-center justify-between gap-1 text-xs">
              <span>{row.item.symbol} · v{row.review.version} · {new Date(row.item.updated).toLocaleDateString()}</span>
              <span className="rounded-full bg-muted px-2 py-1">{row.item.status}</span>
            </span>
            <span className="block font-medium">{row.item.question}</span>
            {row.item.note && <span className="block text-xs text-muted-foreground">{row.item.note}</span>}
            {warnings(row).map(w => <span key={w} className="block text-xs text-amber-400">{w}</span>)}
          </button>)}
          <p className="text-xs text-muted-foreground">Only questions you track in this browser. Revisit opens the first open question in the displayed order.</p>
        </>}
      </div>}
    </dialog>
  </>;
}
