import { phraseCue } from "./phraseCue";
import type { LabMessage } from "@/lib/copilot";

export type Passage = {
  pin: NonNullable<LabMessage["claims"]>[number];
  turn: string;
  words: string;
  answer: number;
  warning: string;
};
export const scopes = ["Unclear", "Same scope", "Different scope"] as const;
export type Scope = typeof scopes[number];
export type Review = { reviewEvent?: ReviewEvent; comparisonNote?: string; claim: string; check: string; evidence: [Passage, Scope][] };
export type Version = Review & { schema: 1; id: string; version: number; saved: string };

/** Exact event identifiers in prose, never in a reference URL. */
export function eventCodes(words: string) {
  return new Set(words.replace(/https?:\/\/\S+/g, "").match(/(?<![\w-])[A-Z]-[1-9]\d{1,7}(?![\w-])/g));
}

export function samePassage(a: Passage, b: Passage) {
  return !!a.turn && a.turn === b.turn && a.pin.record_id === b.pin.record_id &&
    a.pin.revision === b.pin.revision && a.words === b.words;
}

// Indices belong to the immutable version that recorded the comparison.
// Its id also identifies the concern. Never look up a quote by its current record id.
type ReviewEvent = { kind: "check"; left: number; right: number; track: boolean; note: string }
  | { kind: "close"; origin: string; reason: string };
export type Concern = {
  origin: Version; pair: Review["evidence"]; note: string;
  closed?: { version: number; reason: string };
};

export function concernsAt(history: Version[], index: number) {
  const concerns = new Map<string, Concern>();
  const legacy: number[] = [];
  for (const row of history.slice(0, index + 1)) {
    const event = row.reviewEvent;
    if (!event) {
      if (row.comparisonNote) legacy.push(row.version);
    } else if (event.kind === "check") {
      if (event.track) concerns.set(row.id, {
        origin: row, pair: [row.evidence[event.left], row.evidence[event.right]], note: event.note,
      });
    } else {
      const concern = concerns.get(event.origin);
      if (concern && !concern.closed) concern.closed = { version: row.version, reason: event.reason };
    }
  }
  return { items: [...concerns.values()], legacy };
}

export function concernHeading(c: Concern) {
  return (c.closed ? "Closed in v" + c.closed.version : "Open concern") + " · from v" + c.origin.version;
}

export function concernText({ items, legacy }: ReturnType<typeof concernsAt>) {
  return [
    ...legacy.map(v => "v" + v + " · Concern status not recorded. Check the original comparison."),
    ...items.flatMap(c => [concernHeading(c), c.note,
      ...c.pair.flatMap(([p, scope]) => [
        recordLabel(p) + " · " + scope, "Record " + p.pin.record_id + " · turn " + p.turn + " · line " + p.pin.line,
        p.words, p.warning || "No warning shown at origin",
      ]),
      c.closed ? "Closure reason · " + c.closed.reason : "Original pair only. No later reconciliation assumed.", "",
    ]),
  ].join("\n");
}

function validEvent(row: Version) {
  const e = row.reviewEvent;
  if (e === undefined) return true;
  if (e?.kind === "close") return typeof e.origin === "string" && typeof e.reason === "string" && !!e.reason.trim();
  return e?.kind === "check" && typeof e.note === "string" && typeof e.track === "boolean" && e.left !== e.right &&
    [e.left, e.right].every(i => Number.isInteger(i) && i >= 0 && i < row.evidence.length);
}


const store = "versions";
export class ReviewConflict extends Error {}

/** One range per owner and conversation. A tab may append only to the version it actually opened. */
async function transact<T>(key: string, mode: IDBTransactionMode, run: (
  rows: IDBObjectStore, range: IDBKeyRange, result: (value: T) => void,
) => void): Promise<T> {
  const db = await new Promise<IDBDatabase>((resolve, reject) => {
    const request = indexedDB.open("tradejournal-copilot-reviews", 1);
    let blocked = false;
    request.onupgradeneeded = () => request.result.createObjectStore(store);
    request.onblocked = () => { blocked = true; reject(new Error("Storage blocked")); };
    request.onerror = () => reject(request.error);
    request.onsuccess = () => blocked ? request.result.close() : resolve(request.result);
  });
  try {
    return await new Promise<T>((resolve, reject) => {
      const tx = db.transaction(store, mode);
      let value: T;
      tx.onabort = () => reject(tx.error);
      tx.oncomplete = () => resolve(value);
      run(tx.objectStore(store), IDBKeyRange.bound([key, 1], [key, Number.MAX_SAFE_INTEGER]), v => { value = v; });
    });
  } finally {
    db.close();
  }
}

function validReview(v: Version) {
  return v.schema === 1 && (v.comparisonNote === undefined || typeof v.comparisonNote === "string") && typeof v.id === "string" &&
    typeof v.claim === "string" && typeof v.check === "string" && Number.isFinite(Date.parse(v.saved)) &&
    Array.isArray(v.evidence) && validEvent(v) && v.evidence.every(([entry, scope]) => entry?.pin?.record_id && entry.turn &&
      typeof entry.words === "string" && typeof entry.warning === "string" && scopes.includes(scope));
}

export async function readReviews(key: string) {
  const history = await transact<Version[]>(key, "readonly", (rows, range, result) => {
    const read = rows.getAll(range);
    read.onsuccess = () => result(read.result);
  });
  if (!history.every((v, i) => validReview(v) && v.version === i + 1)) {
    throw new Error("Unreadable review history");
  }
  return history;
}

export async function appendReview(key: string, parent: Version | undefined, draft: Review) {
  const version = (parent?.version ?? 0) + 1;
  const row: Version = { ...draft, schema: 1, id: crypto.randomUUID(), version, saved: new Date().toISOString() };
  const saved = await transact<boolean>(key, "readwrite", (rows, range, result) => {
    const read = rows.openCursor(range, "prev");
    read.onsuccess = () => {
      const latest = read.result?.value;
      if (latest?.id !== parent?.id || latest?.version !== parent?.version) return result(false);
      rows.add(row, [key, version]);
      result(true); // Only transaction completion resolves the promise, including on quota failure.
    };
  });
  if (!saved) throw new ReviewConflict();
  invalidate();
  return row;
}

// Subject pointers have four string key components. Existing [notebook, numeric version]
// scans cannot include them. They hold no claim text and never refer to "whatever is latest".
export type ReviewSubject = { owner: string; symbol: string; thread: string };
const channel = "copilot-review-change";
function invalidate() {
  // Notification only. The authoritative check always runs against the IndexedDB head.
  try {
    const bus = new BroadcastChannel(channel);
    bus.postMessage(null);
    bus.close();
  } catch { /* A restricted browser may lack cross-tab notifications. */ }
}

export function listenForReviewChanges(clear: () => void) {
  let bus: BroadcastChannel | undefined;
  try { bus = new BroadcastChannel(channel); bus.onmessage = clear; } catch { /* Recheck on next open. */ }
  const hide = () => { if (document.hidden) clear(); };
  document.addEventListener("visibilitychange", hide);
  window.addEventListener("pagehide", clear);
  return () => {
    bus?.close();
    document.removeEventListener("visibilitychange", hide);
    window.removeEventListener("pagehide", clear);
  };
}

const tag = "subject-v1";
const notebook = (owner: string, thread: string) => JSON.stringify([owner, thread]);
const pointer = ({ owner, symbol, thread }: ReviewSubject) => [tag, owner, symbol, thread];

export async function reviewVisibility(subject: ReviewSubject, id: string, enable?: boolean) {
  const value = await transact<boolean | null>(notebook(subject.owner, subject.thread),
    enable === undefined ? "readonly" : "readwrite", (rows, range, result) => {
      const read = rows.openCursor(range, "prev");
      read.onsuccess = () => {
        if (read.result?.value.id !== id) return result(null);
        const key = pointer(subject);
        if (enable === undefined) {
          const grant = rows.get(key);
          grant.onsuccess = () => result(grant.result === id);
        } else {
          rows.put(enable ? id : null, key);
          result(enable);
        }
      };
    });
  if (value === null) throw new ReviewConflict();
  if (enable !== undefined) invalidate();
  return value;
}

export async function pastReviews({ owner, symbol, thread }: ReviewSubject) {
  if (!owner || !symbol) return [];
  const prefix = [tag, owner, symbol];
  const found = await transact<Version[]>(notebook(owner, thread), "readonly", (rows, _, result) => {
    const matches: Version[] = [];
    const read = rows.openCursor(IDBKeyRange.bound([...prefix, ""], [...prefix, []]));
    read.onsuccess = () => {
      const cursor = read.result;
      if (!cursor) return result(matches);
      const other = (cursor.key as string[])[3];
      const id = cursor.value;
      if (other !== thread && typeof id === "string" && id) {
        const key = notebook(owner, other);
        const head = rows.openCursor(IDBKeyRange.bound([key, 1], [key, Number.MAX_SAFE_INTEGER]), "prev");
        head.onsuccess = () => {
          const row = head.result?.value;
          if (row?.id === id && validReview(row)) matches.push(row);
          cursor.continue();
        };
      } else cursor.continue();
    };
  });
  return found.sort((a, b) => b.saved.localeCompare(a.saved));
}

export const passageLabels = { quoted: "Quoted report", related: "Related only", ambiguous: "Conflicting evidence",
  unsupported: "Insufficient support", correction: "Correction notice" };

export function recordLabel({ pin, answer }: Passage) {
  return `Answer ${answer} · ${passageLabels[pin.kind]} · revision ${pin.revision}`;
}

export function sourceTimes({ pin }: Passage) {
  const time = pin.timing;
  return "Published " + (time?.published || "unknown") + " · Revision stored " + (time?.available || "unknown") +
    " · Answer as of " + (time?.checked || "unknown");
}

export function reviewText(claim: string, check: string, chosen: Map<Passage, Scope>, repeated: boolean) {
  return ["Research review", "Original saved excerpts. Source status as shown when opened. No fresh search.",
    ...(repeated ? ["Repeated report. Check revisions before treating the excerpts as independent."] : []),
    "", "My working claim", claim || "(open)", "", "What would change my mind", check || "(open)",
    ...Array.from(chosen, ([entry, scope], i) => [
      "", `[${i + 1}] ${recordLabel(entry)}`, "Research record " + entry.pin.record_id, sourceTimes(entry),
      "Observed · " + (entry.warning || "No warning shown"), "My scope check · " + scope, "", entry.words,
    ]).flat(), ""].join("\n");
}

export function versionText(viewing: Version, concerns?: ReturnType<typeof concernsAt>) {
  return [
    `Version ${viewing.version} · saved ${viewing.saved}`, "Status as observed when saved. No later changes included.",
    ...(concerns ? [concernText(concerns)] : ["Earlier concern history excluded. Check the original review."]),
    ...(viewing.comparisonNote ? [viewing.comparisonNote, ""] : []),
    reviewText(viewing.claim, viewing.check, new Map(viewing.evidence),
      new Set(viewing.evidence.map(([p]) => p.pin.record_id)).size < viewing.evidence.length),
  ].join("\n");
}

export function downloadText(name: string, content: string) {
  const href = URL.createObjectURL(new Blob([content], { type: "text/plain;charset=utf-8" }));
  const anchor = document.createElement("a");
  anchor.href = href;
  anchor.download = name;
  anchor.click();
  setTimeout(() => URL.revokeObjectURL(href), 1000);
}

// A library entry names one saved review, independently of permission to surface it in other chats.
// The original words and citations live only in the version row.
const library = "question-v1";
export const questionStates = ["Open", "Pending", "Resolved"] as const;
export type QuestionState = typeof questionStates[number];
export type QuestionSnapshot = {
  question: string; status: QuestionState; note: string; updated: string; revision: string;
  resolution?: Resolution;
};
export type Question = QuestionSnapshot & {
  symbol: string; version: number; listed: boolean; history?: QuestionSnapshot[];
};
export const impacts = ["Changed my conclusion", "Kept my conclusion", "Claim still unsupported"] as const;
export type Resolution = {
  reviewId: string; version: number; saved: string; passage: Passage;
  scope: "Same scope"; impact: typeof impacts[number]; reason: string;
};
export type LoadedReview = ReviewSubject & { passages: () => Passage[] };
export type Decision = {
  reviewId: string; version: number; head: number; index: number; reason: string; impact: string; loaded: LoadedReview;
};

export function matchesChat(owner: string, row: LibraryEntry, loaded?: LoadedReview): loaded is LoadedReview {
  return !!loaded && loaded.owner === owner && loaded.thread === row.thread && loaded.symbol === row.item.symbol;
}

export function sourceIssue(p: Passage, loaded: Passage[]) {
  const matches = loaded.filter(e => samePassage(e, p));
  if (matches.length !== 1) return "No unique match in the loaded chat";
  const current = matches[0];
  if (current.pin.state === "changed") return current.pin.current_revision && current.pin.current_revision !== p.pin.revision
    ? "Source changed to revision " + current.pin.current_revision : "Source content changed";
  if (current.pin.state !== "unchanged" || current.pin.current_revision !== p.pin.revision) return "Source revision unavailable";
  if (current.pin.kind !== p.pin.kind || current.pin.line !== p.pin.line) return "Passage classification or position changed";
  return "";
}

const excerpt = (words: string) => words.split("” https://")[0].normalize("NFKC").toLowerCase().replace(/[\s“”"']/g, "");

export function resolutionIssue(original: Version, [p, scope]: [Passage, Scope], loaded: Passage[]) {
  if (p.pin.kind !== "quoted" && p.pin.kind !== "correction") return passageLabels[p.pin.kind] || "Unsupported evidence";
  if (scope !== "Same scope") return "Scope must match the claim";
  if (!p.words.trim() || !Number.isSafeInteger(p.pin.revision) || p.pin.revision < 1 ||
      p.pin.state !== "unchanged" || p.pin.current_revision !== p.pin.revision) return "No unchanged source revision";
  if (original.evidence.some(([old]) => old.pin.record_id === p.pin.record_id && old.pin.revision >= p.pin.revision))
    return "Already cited or older revision";
  if (original.evidence.some(([old]) => excerpt(old.words) === excerpt(p.words))) return "Repeated excerpt";
  return sourceIssue(p, loaded);
}

// Read only the requested version, and only when the owner asks to inspect its evidence.
export async function resolutionChoices(owner: string, entry: LibraryEntry, loaded: LoadedReview, version: number) {
  if (!matchesChat(owner, entry, loaded) || version <= entry.review.version) throw new ReviewConflict();
  const key = notebook(owner, entry.thread);
  const row = await transact<Version>(key, "readonly", (rows, _, result) => {
    const read = rows.get([key, version]);
    read.onsuccess = () => result(read.result);
  });
  if (!row || !validReview(row) || row.version !== version) throw new ReviewConflict();
  return { id: row.id, version: row.version, evidence: row.evidence };
}
export type LibraryEntry = { thread: string; review: Version; head: number; item: Question };
export type LibraryTarget = { thread: string; symbol: string; review: Version; head: number };

export async function readLibrary(owner: string, target?: LibraryTarget) {
  if (!owner) throw new Error("Owner required");
  const scope = target ? IDBKeyRange.only([library, owner, target.thread, target.review.id]) :
    IDBKeyRange.bound([library, owner, ""], [library, owner, []]);
  return transact<LibraryEntry[]>(notebook(owner, ""), "readonly", (rows, _, result) => {
    const found: LibraryEntry[] = [];
    const read = rows.openCursor(scope);
    read.onsuccess = () => {
      const cursor = read.result;
      if (!cursor) return result(found);
      const [, , thread, id] = cursor.key as string[];
      const item: Question = cursor.value;
      if (!item?.listed && !target) return cursor.continue();
      if (!item || typeof item.question !== "string" || !questionStates.includes(item.status) ||
          !Number.isSafeInteger(item.version) || typeof item.note !== "string" || !item.revision ||
          typeof item.symbol !== "string" || (target && item.symbol !== target.symbol)) return rows.transaction.abort();
      const key = notebook(owner, thread);
      const exact = rows.get([key, item.version]);
      exact.onsuccess = () => {
        const review = exact.result;
        if (!review || review.id !== id || review.version !== item.version || !validReview(review)) return rows.transaction.abort();
        // Inspect keys only. A later review was never selected for this library item.
        const head = rows.openKeyCursor(IDBKeyRange.bound([key, item.version], [key, Number.MAX_SAFE_INTEGER]), "prev");
        head.onsuccess = () => {
          const latest = head.result?.key as [string, number];
          found.push({ thread, review, item, head: latest[1] });
          cursor.continue();
        };
      };
    };
  });
}

export async function saveQuestion(owner: string, entry: LibraryEntry,
  changes: Pick<Question, "question" | "status" | "note" | "listed">, decision?: Decision) {
  const { thread, review, item } = entry;
  if (!owner || !thread || !item.symbol || !changes.question.trim() || !questionStates.includes(changes.status)) {
    throw new Error("Incomplete question");
  }
  const key = notebook(owner, thread);
  const address = [library, owner, thread, review.id];
  const saved = await transact<Question | null>(key, "readwrite", (rows, range, result) => {
    const exact = rows.get([key, review.version]);
    exact.onsuccess = () => {
      const original: Version = exact.result;
      if (!original || original.id !== review.id || !validReview(original)) return result(null);
      const previous = rows.get(address);
      previous.onsuccess = () => {
        const prior: Question | undefined = previous.result;
        if ((prior?.revision ?? "") !== item.revision || (prior && prior.symbol !== item.symbol)) return result(null);
        const write = (resolution?: Resolution) => {
          const history = [...(prior?.history ?? [])];
          if (prior && (prior.status !== changes.status || prior.note !== changes.note || prior.question !== changes.question)) {
            const { question, status, note, updated, revision, resolution } = prior;
            history.push({ question, status, note, updated, revision, resolution });
          }
          const next: Question = { question: changes.question, note: changes.note, status: changes.status, listed: changes.listed, symbol: item.symbol, version: review.version, history, resolution,
            updated: new Date().toISOString(), revision: crypto.randomUUID() };
          rows.put(next, address);
          result(next);
        };
        if (changes.status !== "Resolved") return write();
        // A resolved question must be reopened before its wording or decision can change.
        if (!prior || changes.question !== prior.question) return result(null);
        if (prior.status === "Resolved") return write(prior.resolution);
        if (!changes.listed || !prior.listed || !decision || !decision.reason.trim() || !matchesChat(owner, entry, decision.loaded))
          return result(null);
        const impact = impacts.find(value => value === decision.impact);
        if (!impact) return result(null);
        let current = false;
        const head = rows.openKeyCursor(range, "prev");
        head.onsuccess = () => {
          current = (head.result?.key as [string, number])?.[1] === decision.head;
        };
        const read = rows.get([key, decision.version]);
        read.onsuccess = () => {
          const selected: Version = read.result;
          if (!current || !selected || selected.id !== decision.reviewId || selected.version !== decision.version ||
              selected.version <= original.version || !validReview(selected)) return result(null);
          const picked = selected.evidence[decision.index];
          if (!picked || resolutionIssue(original, picked, decision.loaded.passages())) return result(null);
          write({ reviewId: selected.id, version: selected.version, saved: selected.saved, passage: picked[0],
            scope: "Same scope", reason: decision.reason.trim(), impact });
        };
      };
    };
  });
  if (!saved) throw new ReviewConflict();
  invalidate();
  return saved;
}

// Comparisons have their own owner range. Only two explicitly chosen resolutions are retained.
// Never spread an entire library row here: it contains other excerpts, checks and private notes.
const comparisonKey = "comparison-v1";
export const dimensions = ["Subject", "Period", "Measure", "Unit", "Scope"] as const;
export type Checks = Partial<Record<typeof dimensions[number], "Same" | "Different" | "Unsure">>;
export type Side = {
  thread: string; symbol: string; reviewId: string; version: number; claim: string; question: string;
  revision: string; head: number; resolution: Resolution;
};
export type AssumptionChoice = "Uncertain" | "Confirmed by you" | "Dismissed by you";
export type Comparison = {
  id: string; saved: string; prior: Side; current: Side; checks: Checks;
  finding: string; why: string; question: string;
  assumption?: { cue: string; choice: AssumptionChoice; manual?: boolean };
};

export function asSide({ thread, item, review, head }: LibraryEntry): Side | null {
  if (!item.listed || item.status !== "Resolved" || !item.resolution) return null;
  const { resolution } = item;
  return { thread, symbol: item.symbol, reviewId: review.id, version: review.version, claim: review.claim,
    question: item.question, revision: item.revision, head, resolution };
}

export const wording = (s: string) => s.trim().replace(/\s+/g, " ").toLowerCase();
export const repeatedClaim = (a: Side, b: Side) => !!a.claim.trim() && wording(a.claim) === wording(b.claim);

export function assumptionCue(a: Side, b: Side) {
  if (a.thread === b.thread || !a.symbol || a.symbol !== b.symbol || repeatedClaim(a, b)) return;
  return phraseCue(a.claim, b.claim);
}

// A decision concerns one pair of snapshots in either order, never every occurrence of these words.
export function pairKey(a: Side, b: Side) {
  return JSON.stringify([a, b].map(s => JSON.stringify([s.thread, s.reviewId, s.revision, s.head])).sort());
}

export function compareEvidence(a: Side, b: Side, checks: Checks, issue = "") {
  const left = a.resolution.passage, right = b.resolution.passage;
  const sameRecord = left.pin.record_id === right.pin.record_id;
  const identityUnknown = [left, right].some(p => !p.pin.record_id || !Number.isSafeInteger(p.pin.revision) || p.pin.revision < 1);
  const provenance = identityUnknown ? "Source identity uncertain" : sameRecord ? (left.pin.revision === right.pin.revision ?
    "Same report and revision" : "Different revisions of one report") :
    excerpt(left.words) === excerpt(right.words) ? "Repeated excerpt" : "Different records. Independence unknown.";
  const differences = dimensions.filter(key => checks[key] === "Different" || (key === "Subject" && a.symbol !== b.symbol));
  const unknown = dimensions.filter(key => checks[key] !== "Same" && !differences.includes(key));
  const blocked = issue || (a.thread === b.thread ? "Same chat" :
    identityUnknown ? provenance :
    differences.length ? "Different " + differences.join(", ").toLowerCase() :
    sameRecord || excerpt(left.words) === excerpt(right.words) ? provenance :
    [a, b].some(s => s.head > s.resolution.version) ? "Later review available" :
    [a, b].some(s => s.resolution.impact === "Claim still unsupported") ? "Claim still unsupported" :
    [left, right].some(p => p.warning || p.pin.state !== "unchanged" || p.pin.current_revision !== p.pin.revision ||
      !["quoted", "correction"].includes(p.pin.kind)) ? "Evidence needs checking" :
    unknown.length ? "Uncertain · check " + unknown.join(", ").toLowerCase() : "");
  const question = differences.length ? "How would the findings compare after matching " + differences.join(", ").toLowerCase() + "?" :
    !identityUnknown && sameRecord && left.pin.revision !== right.pin.revision ? "Which version of the report applies to both questions, and what changed?" :
    identityUnknown ? "Which exact reports and revisions do these excerpts come from?" :
    unknown.length ? "Do both reports use the same " + unknown.join(", ").toLowerCase() + "?" :
    "What independent evidence would test “" + a.claim + "” in both investigations?";
  return { provenance, blocked, question };
}

export function observedIssue(s: Side, loaded?: LoadedReview) {
  if (!loaded || loaded.thread !== s.thread || loaded.symbol !== s.symbol) return "";
  return sourceIssue(s.resolution.passage, loaded.passages());
}

export function sideChange(s: Side, rows: LibraryEntry[]) {
  const present = rows.find(r => r.thread === s.thread && r.review.id === s.reviewId && r.item.symbol === s.symbol);
  if (!present) return "Not tracked";
  if (present.item.revision !== s.revision) return "Question changed since comparison";
  return present.head !== s.head ? "Review added since comparison" : "";
}

export async function readComparisons(owner: string) {
  if (!owner) throw new Error("Owner required");
  return transact<Comparison[]>(notebook(owner, ""), "readonly", (rows, _, result) => {
    const read = rows.getAll(IDBKeyRange.bound([comparisonKey, owner, ""], [comparisonKey, owner, []]));
    read.onsuccess = () => result(read.result);
  });
}

export async function saveComparison(owner: string, prior: Side, current: Side, checks: Checks,
  conflict: boolean, why: string, question: string, loaded?: LoadedReview, choice: AssumptionChoice = "Uncertain", manual = "") {
  if (!owner || prior.thread === current.thread || !question.trim() || (conflict && !why.trim())) throw new ReviewConflict();
  return transact<Comparison>(notebook(owner, ""), "readwrite", (rows, _, result) => {
    const sides: Side[] = [];
    for (const ref of [prior, current]) {
      const key = notebook(owner, ref.thread);
      const tracked = rows.get([library, owner, ref.thread, ref.reviewId]);
      const pinned = rows.get([key, ref.version]);
      const latest = rows.openKeyCursor(IDBKeyRange.bound([key, 1], [key, Number.MAX_SAFE_INTEGER]), "prev");
      // Requests run in order in this transaction. Reconstruct each snapshot from the owner's rows.
      latest.onsuccess = () => {
        const head = (latest.result?.key as [string, number])?.[1];
        const item: Question = tracked.result;
        const review: Version = pinned.result;
        if (item?.revision !== ref.revision || item.symbol !== ref.symbol || item.version !== ref.version ||
            head !== ref.head || review?.id !== ref.reviewId || !validReview(review)) return rows.transaction.abort();
        const side = asSide({ item, thread: ref.thread, review, head });
        if (!side) return rows.transaction.abort();
        sides.push(side);
        if (sides.length !== 2) return;
        const [a, b] = sides;
        const chat = loaded?.owner === owner ? loaded : undefined;
        const { blocked } = compareEvidence(a, b, checks, observedIssue(a, chat) || observedIssue(b, chat));
        const automatic = assumptionCue(a, b);
        const authored = !automatic && manual.trim() && !repeatedClaim(a, b) && a.symbol === b.symbol;
        const cue = automatic || (authored ? manual.trim() : "");
        if ((blocked && (conflict || choice === "Confirmed by you")) || (!cue && choice !== "Uncertain") ||
            (authored && choice !== "Confirmed by you"))
          return rows.transaction.abort();
        const record: Comparison = { prior: a, current: b, id: crypto.randomUUID(), saved: new Date().toISOString(),
          ...(cue ? { assumption: { cue, choice, manual: !!authored } } : {}),
          checks, finding: blocked || (conflict ? "Possible conflict · your assessment" : "Comparable · no conflict confirmed"),
          question: question.trim(), why: conflict ? why.trim() : "" };
        rows.add(record, [comparisonKey, owner, record.id]);
        result(record);
      };
    }
  });
}
