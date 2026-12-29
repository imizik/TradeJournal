import { useEffect, useRef, useState } from "react";
import { eventCodes, listenForReviewChanges, readLibrary, type Question, type ReviewSubject, type Version, type Passage } from "./reviewHistory";

// This only offers a side-by-side reading of the owner's selected note. Never infer
// a recurring error or let a matching URL or an unrelated version select a note.
const terms = (s: string) => new Set(s.replace(/https?:\/\/\S+/g, "").toLowerCase().match(/\b[a-z]{5,}\b/g)
  ?.filter(w => !/^(about|after|before|count|could|first|other|report|their|these|there|would|which|where|until)$/.test(w)));
export function notePair(note: string, prior: Passage, later: Passage, claim: string) {
  const [code, extra] = eventCodes(claim);
  if (!code || extra || !eventCodes(prior.words).has(code) || !eventCodes(later.words).has(code) ||
      [...eventCodes(note)].some(other => other !== code)) return;
  if (prior.pin.record_id !== later.pin.record_id || later.pin.revision <= prior.pin.revision ||
      later.pin.state !== "unchanged" || prior.pin.state === "unavailable") return;
  const old = terms(prior.words), current = terms(later.words), own = [...terms(note)];
  const a = own.find(w => old.has(w) && !current.has(w));
  const b = own.find(w => current.has(w) && !old.has(w));
  if (a && b) return [a, b];
}

export default function ReviewNote({ subject, latest, prior, later }: {
  subject: ReviewSubject; latest: Version; prior: Passage; later: Passage;
}) {
  const [match, setMatch] = useState<Question | null>();
  const [error, setError] = useState(false);
  const request = useRef(0);
  useEffect(() => {
    const invalidate = () => { request.current++; };
    const stop = listenForReviewChanges(() => { invalidate(); setMatch(undefined); setError(false); });
    return () => { invalidate(); stop(); };
  }, []);
  async function compare() {
    const checking = ++request.current;
    setError(false);
    try {
      const [row] = await readLibrary(subject.owner, { ...subject, review: latest, head: latest.version });
      if (request.current !== checking) return;
      const current = row && row.head === latest.version && row.item.listed && row.item.status !== "Resolved";
      setMatch(current && notePair(row.item.note, prior, later, latest.claim) ? row.item : null);
    } catch { if (request.current === checking) setError(true); }
  }
  return <div className="text-xs [overflow-wrap:anywhere]">
    <button type="button" className="min-h-11 text-sm font-medium underline underline-offset-4" onClick={() =>
      match !== undefined ? setMatch(undefined) : void compare()}>{match !== undefined ? "Hide comparison" : "Compare my note"}</button>
    <span className="ml-2 text-muted-foreground">Original v{latest.version} and new passage · only in this browser</span>
    <div role="status">
      {error ? "Couldn’t check local notes." : match === null ? "No matching tracked note for both passages. To read a saved note yourself, open Track a question in review history." :
        match && <div className="space-y-1 rounded-lg border p-3">
          <p>Possible connection · {notePair(match.note, prior, later, latest.claim)?.join(" / ")} · {new Date(match.updated).toLocaleString()}</p>
          <p className="whitespace-pre-wrap text-sm">{match.note}</p>
          <p className="text-muted-foreground">Only a wording match. Decide whether it applies here.</p>
        </div>}
    </div>
  </div>;
}
