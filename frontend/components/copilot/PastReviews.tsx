"use client";

import { useEffect, useRef, useState } from "react";
import type { LabMessage } from "@/lib/copilot";
import { passageLabels, passages } from "./ResearchReview";
import { listenForReviewChanges, pastReviews, type Passage, type ReviewSubject, type Version } from "./reviewHistory";

function compareSource(before: Passage, loaded: Passage[]) {
  const hits = loaded.filter(p => p.pin.record_id === before.pin.record_id);
  if (!hits.length) return "No matching report in this answer";
  if (hits.length !== 1) return "Multiple excerpts from this report · check context";
  const after = hits[0];
  if (after.pin.revision !== before.pin.revision) {
    return `Different revision · saved r${before.pin.revision}, this answer r${after.pin.revision}`;
  }
  return after.words === before.words ? "Same excerpt and report revision" : "Same report revision · different excerpt";
}

function Evidence({ entry }: { entry: Passage }) {
  return <>
    <p className="mt-1 text-xs text-muted-foreground">{passageLabels[entry.pin.kind]}</p>
    <p className="my-1 whitespace-pre-wrap">{entry.words}</p>
    <p className="break-all font-mono text-[11px] text-muted-foreground">Record {entry.pin.record_id} · r{entry.pin.revision}</p>
    {entry.warning && <p className="mt-1 text-xs text-amber-400">{entry.warning}</p>}
  </>;
}

/** Separate from the composer and tool context. Read only when the owner requests a comparison. */
export default function PastReviews({ subject, messages, draft, busy }: {
  subject: ReviewSubject; messages: LabMessage[]; draft: string; busy: boolean;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const epoch = useRef(0);
  const [reviews, setReviews] = useState<Version[]>([]);
  const [useDraft, setUseDraft] = useState(false);
  const [selected, setSelected] = useState(0);
  const [status, setStatus] = useState("");
  const prior = reviews[selected];

  function dismiss() {
    epoch.current++;
    dialog.current?.close();
    setReviews([]);
    setSelected(0);
    setStatus("");
  }

  useEffect(() => listenForReviewChanges(dismiss), []);

  async function compare() {
    const request = ++epoch.current;
    setUseDraft(!messages.length);
    setStatus("Checking this browser…");
    dialog.current?.showModal();
    try {
      const found = await pastReviews(subject);
      if (epoch.current !== request || !dialog.current?.open) return;
      setReviews(found);
      setStatus(found.length ? "" : `No other review is available here. In a saved ${subject.symbol} conversation, open Revisit review and choose “Show in other chats” on the latest version.`);
    } catch {
      if (epoch.current === request) setStatus("Local reviews couldn’t be read. Try again in the browser profile where you saved them.");
    }
  }

  const last = messages.at(-1);
  const priorQuestion = last?.role === "user" ? last : messages.at(-2);
  const hasAnswer = last?.role === "assistant" && priorQuestion?.role === "user";
  const showingDraft = !!draft.trim() && (!hasAnswer || useDraft);
  const question = showingDraft ? draft : hasAnswer ? priorQuestion.content : "";
  const current = !showingDraft && hasAnswer ? passages([last]) : [];
  const shared = prior?.evidence.some(([p]) => current.some(c => c.pin.record_id === p.pin.record_id));
  return (
    <div>
      <button type="button" onClick={compare} disabled={busy}
        className="min-h-11 text-xs text-muted-foreground underline-offset-4 hover:text-foreground hover:underline disabled:opacity-50 sm:min-h-8">
        Check past reviews
      </button>
      <dialog ref={dialog} aria-label="Past reviews" onCancel={e => { e.preventDefault(); dismiss(); }}
        className="m-auto max-h-[92dvh] w-[min(50rem,95vw)] overflow-y-auto overscroll-contain rounded-xl border bg-background p-0 text-foreground shadow-xl backdrop:bg-black/70">
        <div className="sticky top-0 flex items-center justify-between border-b bg-background px-4 py-1.5">
          <h2 className="font-semibold">{subject.symbol} · Past reviews</h2>
          <button type="button" onClick={dismiss} className="min-h-11 px-2 text-sm">Dismiss</button>
        </div>
        <div className="space-y-4 p-4 text-sm [overflow-wrap:anywhere]">
          {status && <p role="status">{status}</p>}
          {prior && <>
            {reviews.length > 1 && <label className="block">Choose a saved claim
              <select className="mt-1 block min-h-11 w-full rounded-lg border bg-card px-2" value={selected}
                onChange={e => setSelected(Number(e.target.value))}>
                {reviews.map((v, i) => <option key={v.id} value={i}>{i + 1}. {v.claim.slice(0, 75)}</option>)}
              </select>
            </label>}
            {hasAnswer && !!draft.trim() && <div role="group" aria-label="Compare with" className="flex gap-1 rounded-lg bg-muted p-1">
              {["Latest answer", "Unsent draft"].map((label, i) => <button key={label} type="button"
                className="min-h-10 flex-1 rounded-md text-muted-foreground aria-pressed:bg-card aria-pressed:text-foreground"
                aria-pressed={showingDraft === !!i} onClick={() => setUseDraft(!!i)}>{label}</button>)}
            </div>}
            <div className="rounded-lg bg-muted p-3">
              <p className="font-medium">{shared ? "Shared report · check revision and context" : "Same symbol only · scope unverified"}</p>
              <p className="mt-1 text-xs text-muted-foreground">Check subject, period and measure. An earlier claim is a hypothesis. Nothing here enters your chat.</p>
            </div>
            <div className="grid gap-4 sm:grid-cols-2">
              <section className="min-w-0 space-y-3">
                <h3 className="font-semibold">Saved claim · v{prior.version}</h3>
                <p className="text-xs text-muted-foreground">{new Date(prior.saved).toLocaleString()} · observations at save</p>
                <p className="whitespace-pre-wrap">{prior.claim}</p>
                <div className="border-l-2 border-primary pl-3">
                  <h4 className="mb-1 text-xs font-medium">What would change my mind?</h4>
                  <p className="whitespace-pre-wrap">{prior.check || "No check recorded."}</p>
                </div>
                {prior.evidence.map(([entry, scope], i) => <div key={i} className="rounded-lg border bg-card p-3">
                  <p className="text-xs font-medium">Saved scope · {scope}</p>
                  <Evidence entry={entry} />
                  {current.length > 0 && <p className="mt-2 border-t pt-2 text-xs">{compareSource(entry, current)}</p>}
                </div>)}
              </section>
              <section className="min-w-0 space-y-3">
                <h3 className="font-semibold">{showingDraft ? "Unsent draft" : "This inquiry"}</h3>
                <p className="whitespace-pre-wrap">{question || "Write a question in this chat to compare it here."}</p>
                {current.length ? current.map((entry, i) => <div key={i} className="rounded-lg border bg-card p-3">
                  <p className="text-xs font-medium">Latest answer · saved excerpt</p>
                  <Evidence entry={entry} />
                </div>) : <p className="text-xs text-muted-foreground">No linked passages for this inquiry. No new search was run.</p>}
              </section>
            </div>
          </>}
        </div>
      </dialog>
    </div>
  );
}
