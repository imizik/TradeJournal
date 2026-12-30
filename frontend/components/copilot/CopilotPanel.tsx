"use client";

import { memo, useCallback, useEffect, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import {
  AUTO_WEEK_REVIEW_TITLE, answerParts, asOfText, datedReadings, evidenceWarning, verdictPending, copilotStatus, pickedModel, rememberModel, PROVIDER_CHANGED, createInvestigation, fromSaved, getInvestigation, getPractice, listInvestigations, saveOutcome, saveRating, streamTurn, toSaved, planOrigin, updateInvestigation, WHAT_CHANGED, visibleQuestion, IMAGE_PREFILL, MAX_IMAGES, imageUrl, spokenText, uploadImage,
  type Compare, type CopilotStatus, type LinkOrigin, type Findings, type Investigation, type InvestigationSummary, type LabMessage, type LevelHistory, type Proposal, type ProposalOutcome, type Rating, type ToolEvent, type TradePlan, type TurnMetrics, type OptionCandidates, type DrawnPlan,
  appendMainExchange, mainPlanThread, openDailyMain, tradePlanLine, BRIEFING_TITLE, CONTEXT_MAX, historyAnswer, INTERRUPTED, type TurnSource,
} from "@/lib/copilot";
import Link from "next/link";
import AiProvider from "@/components/AiProvider";
import { chartDraftThread, draftKey, readDraft, rememberChartDraft, storeDraft, type CopilotDraft } from "@/lib/copilotDraft";
import { Eye, ImagePlus, Loader2, MoreHorizontal, Plus, Reply, ThumbsDown, ThumbsUp, X } from "lucide-react";
import MarkPlanDone from "@/components/copilot/MarkPlanDone";
import { useAppAccess } from "@/components/AccessProvider";
import ExitLessons from "@/components/copilot/ExitLessons";
import LongHolds from "@/components/copilot/LongHolds";
import LinkedActivity from "@/components/copilot/LinkedActivity";
import ProposalCard from "@/components/copilot/ProposalCard";
import DeskActionCard from "@/components/copilot/DeskActionCard";
import PaperOrderCard from "@/components/copilot/PaperOrderCard";
import { markArrived } from "@/lib/deskAction";
import ResearchLibrary from "./ResearchLibrary";
import PastReviews from "./PastReviews";
import ResearchReview, { passages, passageLabels, revisionWarning } from "./ResearchReview";
import ResearchDeeper from "@/components/copilot/ResearchDeeper";
import { DayRead } from "@/components/copilot/DayRead";
import { DeskRead } from "@/components/copilot/DeskRead";
import TradePlanCard from "@/components/copilot/TradePlanCard";
import { useSpeakAnswer } from "@/components/copilot/SpeakAnswer";
import { useVoiceInput } from "@/components/copilot/VoiceInput";
import { newClientId, type CaptureOrigin } from "@/lib/captures";
import { getDeskPicture, nyDay, threadInUrl, type DeskHooks } from "@/lib/desk";
import { cn } from "@/lib/utils";

/** This browser only: which saved investigation to reopen. The server copy is the source of truth. */
const CURRENT_KEY = "tradejournal.copilot-lab.current.v2";
/** The New York day it was last open: the desk reopens it that day only; the next day starts on Main. */
const CURRENT_DAY_KEY = "tradejournal.copilot-lab.current-day.v1";
type Current = Pick<Investigation, "id" | "symbol" | "revision" | "title" | "status" | "conclusion" | "source" | "findings" | "created_at" | "main_day" | "main_at_capacity" | "message_count">;
export const remember = (id: string | null) => {
  try {
    if (id) { window.localStorage.setItem(CURRENT_KEY, id); window.localStorage.setItem(CURRENT_DAY_KEY, nyDay()); }
    else { window.localStorage.removeItem(CURRENT_KEY); window.localStorage.removeItem(CURRENT_DAY_KEY); }
  } catch { /* convenience only */ }
};
export const rememberedThread = () => { try { return window.localStorage.getItem(CURRENT_KEY); } catch { return null; } };
const shortTime = (iso: string) => new Date(iso).toLocaleString("en-US", { timeZone: "America/New_York", month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });
/** What went wrong, in words: a dropped connection arrives as the browser's own "TypeError: Failed to fetch". */
const why = (error: unknown, fallback: string) =>
  error instanceof TypeError ? "TradeJournal could not be reached." : error instanceof Error ? error.message : fallback;
// The picker may finish after its chart dock is closed. A remounted editor can join the same upload.
const uploads = new Map<string, Promise<void>>();
const MAX_CHARS = 4000, MAX_MESSAGES = 23, MAX_TOTAL = 38_000;
const TOOL_LABEL: Record<string, string> = {
  get_group_comparison: "Group comparison", get_peer_moves: "Peer moves", get_symbol_news: "News",
  get_symbol_events: "Earnings", get_quotes: "Quotes", get_saved_research: "Saved research", propose_plan: "Proposal", desk_action: "Desk action", draft_paper_order: "Paper order", get_investigation_changes: "What changed",
  get_chart_context: "Chart", get_positions: "Positions", get_trades: "Trades", get_memories: "Memories",
  owner_context: "Your context", get_owner_context: "Your context", get_trade_review: "Trade review",
  get_week_review: "Week review", get_level_history: "Your history here", get_option_candidates: "Option candidates",
  get_moment: "That moment", web_search: "Web search", get_macro: "Macro (FRED)", get_base_rates: "Base rates",
  get_breadth: "Breadth", get_positioning: "Options positioning",
};

/** The turn's latest get_option_candidates result for an options plan's symbol and view, when the model asked for it. */
function candidatesFor(tools: ToolEvent[], plan: TradePlan): OptionCandidates | null {
  if (plan.instrument === "stock") return null;
  const row = [...tools].reverse().find(t => t.name === "get_option_candidates" && t.status === "ok" && t.candidates
    && t.candidates.symbol === plan.symbol && t.candidates.direction === plan.direction);
  return row?.candidates ?? null;
}

/** The turn's get_level_history result for the plan's drafted invalidation, when the model asked for it. */
function historyFor(tools: ToolEvent[], plan: TradePlan): LevelHistory | null {
  const row = tools.find(t => t.name === "get_level_history" && t.status === "ok" && t.history
    && t.history.symbol === plan.symbol && t.history.level === plan.invalidation.price);
  return row?.history ?? null;
}

function inline(text: string) {
  return text.split(/(\*\*[^*]+\*\*)/g).map((part, i) =>
    part.startsWith("**") && part.endsWith("**") ? <strong key={i} className="font-semibold text-foreground">{part.slice(2, -2)}</strong> : part);
}

const BULLET = /^\s*[-*] /;
const NOTE = /^_\(([\s\S]*)\)_$/; // a label the server adds ("Simulated model …"), shown quietly

/** The message box's words for disputing one line of an answer: the line quoted, the owner's reason still to write. */
const pushBackText = (line: string) => `Push back on "${line.replace(/\*\*/g, "").trim().slice(0, 300)}": `;

/** A small reply button after a line of an answer: puts that line in the message box to dispute, unsent. With a mouse it
 * shows while its line is hovered (or the button has focus); a touch screen always shows it. */
function PushBack({ line, onPushBack }: { line: string; onPushBack?: (line: string) => void }) {
  if (!onPushBack) return null;
  return (
    <button type="button" aria-label="Push back on this" title="Push back on this" onClick={() => onPushBack(line)}
      className="relative ml-1 inline-flex size-6 items-center justify-center rounded align-middle after:absolute after:-inset-2.5 after:content-[''] sm:after:hidden text-muted-foreground/60 hover:bg-muted hover:text-foreground focus-visible:text-foreground focus-visible:opacity-100 sm:size-5 [@media(hover:hover)]:opacity-0 [@media(hover:hover)]:[*:hover>&]:opacity-100">
      <Reply className="size-3.5" aria-hidden />
    </button>
  );
}

/** Paragraphs and bullet lists; a run of bullet lines is a list even under a heading line in the same block. With
 * ``onPushBack``, each bullet gets a Push back button. */
function Prose({ text, onPushBack }: { text: string; onPushBack?: (line: string) => void }) {
  const runs: { list: boolean; lines: string[] }[] = [];
  for (const block of text.split(/\n{2,}/)) {
    let fresh = true;
    for (const line of block.split("\n")) {
      const list = BULLET.test(line);
      const last = runs[runs.length - 1];
      if (!fresh && last && last.list === list) last.lines.push(line);
      else runs.push({ list, lines: [line] });
      fresh = false;
    }
  }
  return (
    <div className="space-y-2 text-sm leading-relaxed text-foreground/90">
      {runs.map((run, i) => run.list
        ? <ul key={i} className="list-disc space-y-1 pl-5">{run.lines.map((line, j) => (
          <li key={j}>{inline(line.replace(BULLET, ""))}<PushBack line={line.replace(BULLET, "")} onPushBack={onPushBack} /></li>
        ))}</ul>
        : NOTE.test(run.lines.join("\n"))
          ? <p key={i} className="text-xs text-muted-foreground">{run.lines.join("\n").replace(NOTE, "($1)")}</p>
          : <p key={i} className="whitespace-pre-wrap">{inline(run.lines.join("\n"))}</p>)}
    </div>
  );
}

/** Two choices side by side: the scenario names as headers, the row labels on the left. Where the answer is narrower
 * than 28rem (a phone, the chart's side panel) it is one line that opens two labelled cards, A then B.
 * With ``onPushBack``, each cell gets a Push back button. */
function CompareBlock({ compare, onPushBack }: { compare: Compare; onPushBack?: (line: string) => void }) {
  const sides = [{ key: "A", name: compare.a, cell: (row: Compare["rows"][number]) => row.a },
    { key: "B", name: compare.b, cell: (row: Compare["rows"][number]) => row.b }];
  const push = (side: (typeof sides)[number], row: Compare["rows"][number]) =>
    <PushBack line={`${row.label} (${side.name}): ${side.cell(row)}`} onPushBack={onPushBack} />;
  return (
    <div data-testid="copilot-compare" className="[container-type:inline-size]">
      <div role="table" aria-label={`Compare ${compare.a} and ${compare.b}`} data-testid="copilot-compare-grid"
        className="hidden grid-cols-[auto_minmax(0,1fr)_minmax(0,1fr)] overflow-hidden rounded border text-sm [@container(min-width:28rem)]:grid">
        <div role="row" className="contents">
          <span role="columnheader" className="border-b bg-muted/40 px-2 py-1" />
          {sides.map(side => (
            <span key={side.key} role="columnheader" className="break-words border-b border-l bg-muted/40 px-2 py-1 font-semibold text-foreground">{side.name}</span>
          ))}
        </div>
        {compare.rows.map((row, i) => (
          <div key={row.label} role="row" className="contents">
            <span role="rowheader" className={cn("px-2 py-1 text-xs font-medium text-muted-foreground", i > 0 && "border-t")}>{row.label}</span>
            {sides.map(side => (
              <span key={side.key} role="cell" className={cn("break-words border-l px-2 py-1 text-foreground/90", i > 0 && "border-t")}>{side.cell(row)}{push(side, row)}</span>
            ))}
          </div>
        ))}
      </div>
      {/* Narrow, the two cards would push the rest of the answer off the screen: one line, opened with a tap. */}
      <details data-testid="copilot-compare-cards" className="group [@container(min-width:28rem)]:hidden">
        <summary className="flex min-h-11 cursor-pointer list-none items-center gap-1.5 rounded border px-2 text-sm text-foreground [&::-webkit-details-marker]:hidden">
          <span className="min-w-0 break-words">Compare <span className="font-semibold">{compare.a}</span> with <span className="font-semibold">{compare.b}</span></span>
          <span aria-hidden className="ml-auto text-muted-foreground group-open:rotate-90">▸</span>
        </summary>
        <div className="mt-2 space-y-2">
        {sides.map(side => (
          <section key={side.key} aria-label={`${side.key}: ${side.name}`} className="rounded border px-2 py-1.5 text-sm">
            <h4 className="break-words font-semibold text-foreground"><span className="text-muted-foreground">{side.key}</span> {side.name}</h4>
            <dl className="mt-1 space-y-0.5">
              {compare.rows.map(row => (
                <div key={row.label} className="flex gap-2">
                  <dt className="w-16 shrink-0 text-xs font-medium leading-5 text-muted-foreground">{row.label}</dt>
                  <dd className="min-w-0 break-words text-foreground/90">{side.cell(row)}{push(side, row)}</dd>
                </div>
              ))}
            </dl>
          </section>
        ))}
        </div>
      </details>
    </div>
  );
}

const EVIDENCE_NOTE = "\n\nEvidence note · ";
const SEPARATE_READINGS = "Separate readings · ";

function SnapshotNote({ text }: { text: string }) {
  // A two-clock reference makes no judgment about the writer's claim. An older or
  // incomplete note must remain fully visible, including any separate caveat.
  const pair = text.slice(SEPARATE_READINGS.length).match(
    /^Pair at (\d{4}-\S+(?: \(prior session\))?) — ([A-Z0-9.-]+ led [A-Z0-9.-]+ by \d+\.\d\d percentage points?)\. Quote at (\d{4}-\S+) — ([A-Z0-9.-]+ 0%, no paired [A-Z0-9.-]+ reading)\. ([A-Z0-9.-]+ [+-]\d+\.\d\d%, [A-Z0-9.-]+ [+-]\d+\.\d\d% vs the previous close\.) (Two snapshots alone cannot establish the path, close or cause\.)$/,
  );
  if (pair) return (<>
    <details aria-label="Timed readings" className="group mb-2 rounded-lg border border-border/70 bg-muted/30 px-3 text-xs leading-relaxed">
      <summary className="flex min-h-11 cursor-pointer list-none items-start gap-2 py-2 [&::-webkit-details-marker]:hidden">
        <span aria-hidden className="text-muted-foreground group-open:rotate-90">▸</span>
        <span className="min-w-0 grow space-y-1.5 break-words">
          {[1, 3].map(i => <span className="block" key={i}>
            <span className="block text-muted-foreground tabular-nums" title={pair[i]}>{datedReadings(pair[i])}</span>
            <span className="font-medium">{pair[i + 1]}</span>
          </span>)}
          <span className="block text-muted-foreground">{pair[6]}</span>
        </span>
      </summary>
      <p className="border-t border-border/70 py-2 text-muted-foreground">{pair[5]}</p>
    </details>
    <p className="mb-1 text-xs font-medium text-muted-foreground">Unverified interpretation</p>
  </>);
  return <aside aria-label="Separate readings" title={text} className="mb-2 break-words border-l-2 border-amber-500/60 pl-3 text-sm text-amber-800 dark:text-amber-200">{datedReadings(text)}</aside>;
}

function ReadingAnswer({ text, original }: { text: string; original: string }) {
  const [headline, ...basis] = datedReadings(text).split("\n\n");
  return (
    <section aria-label="Comparison" className="break-words text-sm leading-relaxed">
      <p className="font-semibold">{headline}</p>
      <p className="mt-1 whitespace-pre-wrap text-muted-foreground" title={text}>{basis.join("\n\n")}</p>
      <details className="group mt-1">
        <summary className="flex min-h-11 w-fit cursor-pointer list-none items-center gap-1.5 text-xs font-medium text-foreground/80 [&::-webkit-details-marker]:hidden">
          <span aria-hidden className="group-open:rotate-90">▸</span>
          <span className="group-open:hidden">Show original wording</span>
          <span className="hidden group-open:inline">Hide original wording</span>
        </summary>
        <div className="border-l-2 border-amber-500/60 pl-3">
          <p className="mb-1 text-xs font-medium text-amber-800 dark:text-amber-200">Unverified wording. The readings may refer to different times.</p>
          <p className="whitespace-pre-wrap">{original}</p>
        </div>
      </details>
    </section>
  );
}

function Answer({ text, claims, original, onPushBack }: { text: string; claims?: LabMessage["claims"]; original?: string; onPushBack?: (line: string) => void }) {
  const at = text.lastIndexOf(EVIDENCE_NOTE);
  const body = at < 0 ? text : text.slice(0, at);
  const main = original ? <ReadingAnswer text={body} original={original} /> : <AnswerBody text={body} onPushBack={onPushBack} />;
  if (at < 0) return main;
  const [allNotes, ...passages] = text.slice(at + EVIDENCE_NOTE.length).split("\n");
  const [snapshot, ...rest] = allNotes.startsWith(SEPARATE_READINGS)
    ? allNotes.slice(SEPARATE_READINGS.length).split(" · ") : ["", allNotes];
  const note = rest.join(" · ");
  // Only the server's short, dated pair can fold. Keep old notes, source limitations and uncertain readings visible.
  const sample = !original && snapshot.match(
    /^Sample at (\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?(?:Z|[+-]\d\d:\d\d)(?: \(prior session\))?) — ([A-Z0-9.-]+ [+-]\d+\.\d\d%, [A-Z0-9.-]+ [+-]\d+\.\d\d% vs the previous close\.)$/,
  );
  // Pins count lines in the entire saved message. Never match repeated excerpts by their wording.
  const firstLine = body.split("\n").length + 2;
  return (
    <div className="space-y-3">
      {snapshot && !sample && <SnapshotNote text={SEPARATE_READINGS + snapshot} />}
      {main}
      {sample && (
        <details className="group break-words text-xs text-muted-foreground">
          <summary className="flex min-h-11 w-fit cursor-pointer list-none items-center gap-1.5 hover:text-foreground [&::-webkit-details-marker]:hidden">
            <span aria-hidden className="group-open:rotate-90">▸</span>
            Paired sample · {datedReadings(sample[1])}
          </summary>
          <p className="text-sm text-foreground/90">{sample[2]}</p>
        </details>
      )}
      {(note || passages.length > 0) && <aside aria-label="Evidence note" className="space-y-2 border-l-2 border-amber-500/60 pl-3 text-sm">
        {note && <p className="break-words text-amber-800 dark:text-amber-200">{note}</p>}
        {passages.map((line, i) => {
          if (!line) return null;
          const pin = claims?.find(p => p.line === firstLine + i);
          return (
            <div className="break-words text-muted-foreground" key={i}>
              <p>{line.replace(/^- /, "")}</p>
              {pin && <PassageDetails pin={pin} />}
            </div>
          );
        })}
      </aside>}
    </div>
  );
}

/** An answer in the copilot's format (docs/copilot-lab.md § How the copilot reasons): the verdict and the headline, the
 * thesis · timing · contract read, the body, the case against set off, and a plain Changes if line. An answer without the format reads as plain text, as before. */
function AnswerBody({ text, onPushBack }: { text: string; onPushBack?: (line: string) => void }) {
  const parts = answerParts(text);
  if (!parts) return <Prose text={text} onPushBack={onPushBack} />;
  return (
    <div className="space-y-2" data-testid="copilot-answer">
      <p className="flex items-baseline gap-2 border-l-2 border-primary/70 pl-2.5">
        <span data-testid="copilot-verdict" className="shrink-0 rounded bg-primary/15 px-1.5 py-0.5 text-[11px] font-semibold uppercase tracking-wide text-primary">
          {parts.verdict}
        </span>
        <strong className="text-sm font-semibold leading-snug text-foreground">{parts.headline}<PushBack line={parts.headline} onPushBack={onPushBack} /></strong>
      </p>
      {parts.read && (
        <p data-testid="copilot-read" className="grid grid-cols-3 gap-1.5 text-xs text-muted-foreground">
          {parts.read.map((part, i) => (
            <span key={part.label} className="rounded-md bg-secondary px-2 py-1"><span className="sr-only">{i > 0 && " · "}</span>{part.label} <span className="block font-medium text-foreground">{part.value}</span></span>
          ))}
        </p>
      )}
      {parts.body && <Prose text={parts.body} onPushBack={onPushBack} />}
      {parts.compare && <CompareBlock compare={parts.compare} onPushBack={onPushBack} />}
      {parts.against && (
        <p data-testid="copilot-against" className="border-l-2 border-amber-300/60 pl-2 text-sm">
          <span className="font-medium text-amber-300">Against</span> {parts.against}<PushBack line={`Against: ${parts.against}`} onPushBack={onPushBack} />
        </p>
      )}
      {parts.changesIf && <p className="text-sm text-muted-foreground"><span className="font-medium text-foreground">Changes if</span> {parts.changesIf}</p>}
      {parts.evidenceNote && <aside aria-label="Evidence note" className="break-words border-l-2 border-amber-500/60 pl-3 text-sm text-amber-800 dark:text-amber-200">
        {parts.evidenceNote}
      </aside>}
    </div>
  );
}

/** What the answer read, folded into one line. The line still says what was unavailable, stale, partial, simulated or a
 * replay; opening it lists each source and the turn's model, timings and cost. */
/** One-tap verdict under a finished answer: tap to choose, tap the other to switch, tap the chosen one to clear. */
function RateAnswer({ rating, onRate, ask, small = false, children }: { rating?: Rating; onRate: (next: Rating | null) => void; ask?: boolean;
  /** The desk: two small icon buttons (their names stay for a screen reader and on hover) and ``children`` beside them. */
  small?: boolean; children?: ReactNode }) {
  const button = (value: Rating, label: string) => small ? (
    <button type="button" aria-pressed={rating === value} aria-label={label} title={label === "Helped" ? "Helped" : "Didn't help"} onClick={() => onRate(rating === value ? null : value)}
      className={cn("inline-flex min-h-11 min-w-11 items-center justify-center rounded sm:min-h-7 sm:min-w-7",
        rating === value ? "bg-secondary text-foreground" : "text-muted-foreground/70 hover:bg-secondary hover:text-foreground")}>
      {value === "helped" ? <ThumbsUp size={13} aria-hidden /> : <ThumbsDown size={13} aria-hidden />}
    </button>
  ) : (
    <button type="button" aria-pressed={rating === value} onClick={() => onRate(rating === value ? null : value)}
      className={`min-h-11 rounded border px-2 py-0.5 text-xs sm:min-h-0 sm:px-3 sm:py-1 sm:text-sm ${rating === value ? "border-foreground/40 bg-secondary text-foreground" : "text-muted-foreground hover:text-foreground"}`}>{label}</button>
  );
  return (
    <div className={cn("mt-1 flex flex-wrap items-center", small ? "gap-x-1 gap-y-1" : "gap-1.5")}>
      <div role="group" aria-label="Rate this answer" className={cn("flex items-center", small ? "gap-0.5" : "gap-1.5")}>
        {!small && ask && rating === undefined && <span aria-hidden className="mr-1 text-xs text-muted-foreground">Did this help?</span>}
        {button("helped", "Helped")}{button("didnt", "Didn't")}
      </div>
      {children}
    </div>
  );
}

function PassageDetails({ pin, preview }: { pin: NonNullable<LabMessage["claims"]>[number]; preview?: string }) {
  const warning = pin.state !== "unchanged";
  return (
    <details className="group text-xs" data-testid="passage-source">
      <summary className="cursor-pointer py-1 text-muted-foreground hover:text-foreground">
        <span className="text-foreground">{passageLabels[pin.kind]}</span> · revision {pin.revision}
        {warning && <span className="text-amber-300"> · {revisionWarning(pin)}</span>}
        {preview && <span className="mt-1 block truncate group-open:hidden">{preview.split(" https://")[0]}</span>}
      </summary>
      <div className="mb-2 break-words rounded bg-muted/40 p-2 leading-relaxed">
        {preview && <p className="whitespace-pre-wrap">{preview}</p>}
        <p className="mt-1 break-all text-muted-foreground">Research record {pin.record_id} · revision {pin.revision}</p>
        <p className="text-muted-foreground">Saved passage only. {warning ? "Recheck the source before relying on it." : "This does not verify the interpretation."}</p>
      </div>
    </details>
  );
}

function PassageSources({ message }: { message: LabMessage }) {
  if (message.content.includes(EVIDENCE_NOTE)) return null; // already beside each saved excerpt
  if (!message.claims?.length) {
    return message.tools?.some(t => t.name === "get_saved_research") ?
      <p className="mt-2 text-xs text-muted-foreground">No verified passage revision for this answer.</p> : null;
  }
  const lines = message.content.split("\n");
  return (
    <div className="mt-3 space-y-1 border-l border-border pl-3 text-xs" aria-label="Saved passages">
      {message.claims.map(pin => {
        const quote = lines[pin.line];
        return quote?.startsWith("- “") ? <PassageDetails key={pin.line} pin={pin} preview={quote.slice(2)} /> : null;
      })}
    </div>
  );
}

function Sources({ tools, metrics }: { tools: ToolEvent[]; metrics?: TurnMetrics }) {
  const read = tools.filter(tool => tool.name !== "propose_plan" && tool.name !== "desk_action" && tool.name !== "draft_paper_order"); // a card is not a source
  if (!read.length && !metrics) return null;
  const missing = (tool: ToolEvent) => evidenceWarning(tool) === "unavailable";
  const count = (test: (tool: ToolEvent) => boolean) => read.filter(test).length;
  const unavailable = count(missing), stale = count(t => !missing(t) && t.provenance?.state === "stale");
  const partial = count(t => !missing(t) && t.provenance?.state === "partial"), reading = count(t => t.status === "running");
  const unknown = count(t => t.provenance?.state === "unknown");
  const kinds = new Set(read.map(t => t.provenance?.kind));
  const looked = read.flatMap(t => t.looked_at ?? []);
  const line = [`Sources · ${read.length || "none"}`, unavailable && `${unavailable} unavailable`, stale && `${stale} stale`,
    partial && `${partial} partial`, unknown && `${unknown} unknown`, kinds.has("simulated") && "simulated", kinds.has("replay") && "replay", reading && "reading…"]
    .filter(Boolean).join(" · ");
  return (
    <>
    {read.length > 0 && unavailable === read.length && !reading && (
      <p role="status" className="mt-2 border-l-2 border-amber-300 pl-2 text-sm text-amber-300">
        All listed sources were unavailable. Check this answer independently.
      </p>
    )}
    <details className="group mt-2 text-xs" data-testid="copilot-sources">
      <summary className="inline-flex min-h-11 cursor-pointer list-none items-center gap-1 text-muted-foreground hover:text-foreground sm:min-h-0">
        {line}<span aria-hidden className="group-open:rotate-90">▸</span>
      </summary>
      <ul className="mt-1.5 space-y-1 border-l pl-3 text-muted-foreground">
        {read.map(tool => (
          <li key={tool.id}>
            <span className={missing(tool) ? "text-rose-300" : evidenceWarning(tool) ? "text-amber-300" : "text-foreground"}>
              {TOOL_LABEL[tool.name] ?? tool.name} · {tool.status === "running" ? "reading" : evidenceWarning(tool) ?? tool.provenance?.kind}
            </span>
            {tool.provenance?.state === "unknown" && " · status unknown"}
            {tool.input ? ` (${Object.values(tool.input).flat().join(", ")})` : ""}
            {tool.summary && `: ${tool.summary}`}
            {tool.provenance && <> · {tool.provenance.source} · as of {asOfText(tool.provenance.as_of)}</>}
            {tool.ms !== undefined && <> · {tool.ms} ms</>}
            {tool.links && tool.links.length > 0 && (
              <ul className="mt-0.5 space-y-0.5 pl-3">
                {tool.links.map(link => (
                  <li key={link.url} className="truncate">
                    <a href={link.url} target="_blank" rel="noopener noreferrer" className="underline decoration-dotted hover:text-foreground">{link.title}</a>
                    {link.page_age && <> · {link.page_age}</>}
                  </li>
                ))}
              </ul>
            )}
          </li>
        ))}
        {looked.length > 0 && <li>Looked at: {looked.join(", ")}</li>}
      </ul>
      {metrics && <Metrics metrics={metrics} />}
    </details>
    </>
  );
}

const waiting = (tools: ToolEvent[]) =>
  !tools.length ? "Thinking…" : tools.some(t => t.status === "running") ? "Reading evidence…" : "Weighing the evidence…";

function FindingsView({ findings, source, createdAt }: { findings: Findings; source: Current["source"]; createdAt: string }) {
  const list = (label: string, items: string[]) => items.length > 0 && (
    <div><p className="font-medium text-foreground">{label}</p><ul className="list-disc space-y-0.5 pl-5">{items.map((item, i) => <li key={i}>{item}</li>)}</ul></div>
  );
  return (
    <section aria-label="Findings" className="space-y-2 rounded border bg-card/40 p-3 text-sm text-foreground/90">
      <p className="text-xs text-muted-foreground">
        {source === "research_job" ? "Background research result" : source === "jo" ? "Jo's research (OpenAI, saved by Jo)" : "Saved findings"} · saved {shortTime(createdAt)} ET · text, not live data
      </p>
      {findings.report ? <p className="whitespace-pre-wrap">{findings.report}</p> : <p>{findings.summary}</p>}
      {list("Key findings", findings.key_findings)}
      {list("Counterpoints", findings.counterpoints)}
      {list("What would change the view", findings.what_would_change)}
      {findings.citations.length > 0 && (
        <ul className="space-y-0.5 text-xs text-muted-foreground">
          {findings.citations.map((c, i) => (
            <li key={i}>
              <a href={c.url} target="_blank" rel="noopener noreferrer" className="underline hover:text-foreground">{c.title || c.url}</a>
              {c.publisher ? ` · ${c.publisher}` : ""}{c.published_at ? ` · ${asOfText(c.published_at)}` : ""}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

const seconds = (ms: number | null) => ms === null ? "—" : ms < 1000 ? `${ms} ms` : `${(ms / 1000).toFixed(1)} s`;

function Metrics({ metrics }: { metrics: TurnMetrics }) {
  const u = metrics.usage;
  const input = u.input_tokens + u.cache_read_input_tokens + u.cache_creation_input_tokens;
  const tokens = input + u.output_tokens;
  return (
    <p className="mt-1 text-[11px] text-muted-foreground">
      {metrics.model}
      {metrics.first_feedback_ms !== undefined && <> · first feedback {seconds(metrics.first_feedback_ms)}</>}
      {" "}· first text {seconds(metrics.first_text_ms)} · total {seconds(metrics.total_ms)}
      {metrics.max_silence_ms !== undefined && <> · longest wait {seconds(metrics.max_silence_ms)}</>}{" "}
      · {metrics.tool_calls.length} tool{metrics.tool_calls.length === 1 ? "" : "s"}
      {tokens > 0 && <> · {input.toLocaleString()} in{u.cache_read_input_tokens ? ` (${u.cache_read_input_tokens.toLocaleString()} cache read)` : ""} / {u.output_tokens.toLocaleString()} out</>}
      {metrics.cost_usd !== null && <> · ${metrics.cost_usd.toFixed(4)}{metrics.backend === "fake" ? " (no API call)" : metrics.backend === "plan" ? " API-equivalent · Claude plan" : " est."}</>}
    </p>
  );
}

/** The lab's backing and evidence as two chips, or (``quiet``, the desk) one small line. On the desk the engineering
 * detail (the model's name, the backend and model pickers, the follow-up model) folds behind a small "Model ▸" toggle,
 * and only what is unusual stays in view: a simulated model or market data, a replay, spend past half the budget, no key.
 * The page's own description says what the lab may and may not do. */


// "claude-haiku-5-5" -> "Haiku 5.5"; anything else as sent.
const followupLabel = (id: string) => {
  const m = /^claude-([a-z]+)-(\d+)-(\d+)$/.exec(id);
  return m ? `${m[1][0].toUpperCase()}${m[1].slice(1)} ${m[2]}.${m[3]}` : id;
};

function StatusLine({ status, error, model, onModel, quiet = false }: { status: CopilotStatus | null; error: string | null; quiet?: boolean;
  model: string | null; onModel: (model: string | null) => void }) {
  const [shown, setShown] = useState(false); // the desk's "Model ▸": closed until he opens it
  if (error) return <p role="alert" className="rounded border border-rose-500/30 bg-rose-500/5 px-3 py-2 text-sm text-rose-300">{error}</p>;
  if (!status) return <p className="text-sm text-muted-foreground">Checking Copilot Lab…</p>;
  if (!status.enabled) return <p className="rounded border px-3 py-2 text-sm text-muted-foreground">{status.reason}</p>;
  const simulated = status.backend === "fake";
  const effective = status.backend;
  // A chip's tone; on the desk's quiet line every part is plain text, a dot between each.
  const chip = (tone: string) => quiet ? undefined : cn("rounded px-1.5 py-0.5", tone);
  const pick = quiet ? "min-h-11 rounded border-0 bg-transparent text-[11px] text-muted-foreground hover:text-foreground sm:min-h-0"
    : "min-h-11 rounded border bg-background px-1.5 text-xs text-foreground sm:min-h-0";
  const pickers = (status.models?.length ?? 0) > 1;
  // What answers: the model's name (the desk names it once, in its picker when there is one). A simulated model is a
  // warning and always shows.
  const named = !simulated && !(quiet && pickers) && (
    <span key="named" className={chip("bg-emerald-500/10 text-emerald-300")}>{`${effective === "openai" ? "Codex" : "Claude"} API · ${model ?? status.model}`}</span>
  );
  const backendPick = !simulated && status.ai_provider && <AiProvider key="provider" initial={status.ai_provider} />;
  // The desk shows the day's spend once it passes half the budget.
  const spend = !simulated && status.spend_today_usd != null && status.daily_budget_usd != null && (!quiet || status.spend_today_usd >= status.daily_budget_usd / 2) && (
    <span key="spend" className={status.spend_today_usd >= status.daily_budget_usd ? cn(chip("bg-rose-500/10"), "text-rose-300") : chip("bg-muted")}>
      API today ${status.spend_today_usd.toFixed(2)} of ${status.daily_budget_usd.toFixed(2)}
    </span>
  );
  const modelPick = !simulated && pickers && (
    <label key="model" className="inline-flex items-center gap-1">
      <span className="sr-only">Model</span>
      <select aria-label="Model" value={model ?? status.model} onChange={e => onModel(e.target.value === status.model ? null : e.target.value)}
        className={pick}>
        {status.models!.map(m => <option key={m} value={m}>{m}{m === status.model ? " (default)" : ""}</option>)}
      </select>
    </label>
  );
  // Follow-ups on carried evidence run on their own model unless one is picked above.
  const followups = !simulated && effective === "anthropic" && status.followup_model && !model && (
    <span key="followups" data-testid="copilot-followup-model">follow-ups on {followupLabel(status.followup_model)}</span>
  );
  const evidence = status.evidence === "replay" ? (
    <span key="evidence" className={status.replay && "error" in status.replay ? cn(chip("bg-rose-500/10"), "text-rose-300") : chip("bg-secondary text-foreground")}>
      {!status.replay ? "Replay" : "error" in status.replay ? `Replay unavailable: ${status.replay.error}`
        : `Replay · clock frozen at ${new Date(status.replay.at).toLocaleString("en-US", { timeZone: "America/New_York", weekday: "short", month: "short", day: "numeric", hour: "numeric", minute: "2-digit" })} ET · recorded Radar data`}
    </span>
  ) : quiet && status.evidence !== "fixture" ? null : (
    <span key="evidence" className={chip(status.evidence === "fixture" ? "bg-amber-500/10 text-amber-300" : "bg-secondary text-foreground")}>
      {status.evidence === "fixture" ? "Simulated market data" : "Read-only TradeJournal data"}
    </span>
  );
  const noKey = !simulated && !status.key_configured && <span key="key" className="text-rose-300">API key not set</span>;
  const fake = simulated && (
    <span key="fake" className={chip("bg-amber-500/10 text-amber-300")}>Simulated model — no API calls</span>
  );
  if (!quiet) {
    return (
      <p data-testid="copilot-status" className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
        {fake}{named}{backendPick}{spend}{modelPick}{followups}{evidence}{noKey}
      </p>
    );
  }
  // The desk: warnings in view; the routine detail behind "Model ▸" (nothing to open for a simulated model).
  const detail = [named, backendPick, modelPick, followups].filter(Boolean);
  return (
    <p data-testid="copilot-status" data-open={shown || undefined}
      className="flex min-w-0 flex-wrap items-center gap-x-1.5 text-[11px] text-muted-foreground [&>*+*]:before:mr-1.5 [&>*+*]:before:content-['·']">
      {detail.length > 0 && (
        <button type="button" data-testid="copilot-model-toggle" aria-expanded={shown} onClick={() => setShown(open => !open)}
          title={shown ? "Hide the model and its settings" : "Show the model, the backend and follow-ups"}
          className="inline-flex min-h-11 items-center gap-0.5 rounded hover:text-foreground sm:min-h-0">
          Model<span aria-hidden>{shown ? "▾" : "▸"}</span>
        </button>
      )}
      {fake}{shown && detail}{spend}{evidence}{noKey}
    </p>
  );
}

/** ``origin``: what prompted the conversation (a Radar event, a ping, a page's Plan a trade); a confirmed plan records it.
 * ``image``: a screenshot the phone's share sheet stored, attached to the first message and not sent. */
export type PanelLink = { symbol: string; context: string; investigation: string | null; origin?: LinkOrigin | null; plan?: DrawnPlan | null; image?: string | null;
  /** A Radar hit's event id: the desk opens on its decision. */
  radar?: string | null };
/** What the page's home (``home``) can do: start a conversation about no symbol with one prompt, or open a saved one. */
export type HomeActions = { ask(prompt: string): void; open(id: string): void; home(): void };
/** What a page's strip above the panel's conversation (``strip``) can do: start a new conversation on the panel's
 * symbol with ``context`` as its context line (unsent, like a deep link), or open a saved one; neither while a turn runs.
 * ``chart``: that conversation's first Send also attaches the page's chart (``look``), within the two-image cap. */
export type PanelActions = { busy: boolean; start(context: string, origin?: LinkOrigin | null, plan?: DrawnPlan | null, chart?: boolean): void; open(id: string): void };
/** A page's own chart for "Look at my chart" (``look``): its image and one line of what it shows. */
export type ChartLook = { image: Blob; line: string };

/** A suggestion chip above the desk's message box. */
type Suggestion = { label: string; title?: string; run(): void };

/** The message box's toolbar look for the voice hooks' own buttons: borderless icons, compact on a wide screen. */
const TOOL = "[&>button]:rounded-lg [&>button]:border-transparent [&>button:hover]:bg-secondary md:[&>button]:min-h-9 md:[&>button]:min-w-9";

/** How tall a scroller's content and its view are: a change means a scroll event may be the browser's own. */
const sizeOf = (el: Element) => `${el.scrollHeight}/${el.clientHeight}`;
/** How close to the bottom (px) still counts as reading the end of the conversation. */
const FOLLOW_PX = 80;
/** Scroll events this soon (ms) after the panel scrolled itself are its own, not the reader's. */
const AUTO_MS = 150;
const LAND_ROOM = 96; // px of the latest question that must show above the message box, or the desk scrolls to it

/** The element that scrolls the conversation: a dock or drawer's own scroller, or null for the page itself. */
function scrollParent(node: HTMLElement | null): HTMLElement | null {
  for (let el = node?.parentElement ?? null; el; el = el.parentElement) {
    const { overflowY } = getComputedStyle(el);
    if (overflowY === "auto" || overflowY === "scroll") return el;
  }
  return null;
}

/** A new conversation's name, set once on its first save: its ticker and purpose, then a few of the owner's own words
 * ("NBIS · plan", "AAPL · question: is the group confirming"). A plan is one started from Plan a trade (its context
 * line) or one whose answer proposed a trade plan. Never the copilot's headline: that names its answer, not the thread. */
export function threadTitle(messages: LabMessage[], symbol = ""): string {
  const first = messages.find(m => m.role === "user")?.content ?? "";
  const lines = first.split("\n").map(line => line.trim()).filter(Boolean);
  const plan = /^(Context: )?Plan (a trade|this position)/i.test(lines[0] ?? "")
    || messages.some(m => m.proposals?.some(p => p.kind === "trade_plan"));
  const own = (lines.find(line => !line.startsWith("Context:")) ?? "").replace(/^Plan a trade:?\s*/i, "").replace(/[?.!:;,\s]+$/, "");
  const ticker = symbol.trim().toUpperCase();
  const head = ticker ? `${ticker} · ${plan ? "plan" : "question"}` : plan ? "Plan" : "Question";
  if (!own) return head;
  const words = own.split(/\s+/);
  const few = words.slice(0, 7).join(" ");
  const said = few.length > 48 ? `${few.slice(0, 47).replace(/\s+\S*$/, "")}…` : words.length > 7 ? `${few}…` : few;
  return `${head}: ${/^[A-Z][a-z]/.test(said) ? said.charAt(0).toLowerCase() + said.slice(1) : said}`;
}

/** What is saved for a conversation: its title, symbol, status, conclusion, text and evidence references. */
function savedFields(messages: LabMessage[], current: Current | null, symbol: string,
  next: Partial<Pick<Current, "status" | "conclusion">> = {}) {
  return { title: current?.title ?? threadTitle(messages, symbol),
    symbol: symbol.trim().toUpperCase() || null, status: next.status ?? current?.status ?? "open",
    conclusion: next.conclusion !== undefined ? next.conclusion : current?.conclusion ?? null, ...toSaved(messages) };
}

/**
 * One copilot conversation with its proposals, research and linked activity. ``variant="page"`` is the full
 * Copilot Lab (Recent, symbol, history, deep links). ``variant="panel"`` sits beside a page: it follows
 * ``pageSymbol``, resumes that symbol's latest open investigation, opens with ``pageContext`` as its context
 * line, offers (never forces) a switch when the page's symbol changes, and renders nothing unless the owner has
 * the lab on. ``link`` (a deep link, or Radar's drawer) starts a new investigation, prefilled and not sent.
 * ``home`` (page only) renders above an empty conversation while the lab is on and no investigation is open.
 * ``strip`` (panel only) renders above the conversation: the page's own view of its symbol (Charts' loop).
 * ``look`` (panel only) offers "Look at my chart": the page's chart goes out as an image with its line, in one turn.
 * ``desk`` (page only) is the Copilot desk's hand-off: its thread list opens investigations or asks through
 * ``command``, the open investigation goes up through ``onThread``, and its activity shows in the desk's inspector.
 */
function CopilotPanel({ link = null, variant = "page", pageSymbol, pageContext, onClose, home, strip, look, desk, daily = false, rightNow = null, replyPreview }: {
  link?: PanelLink | null; variant?: "page" | "panel"; pageSymbol?: string; pageContext?: string; onClose?(): void;
  home?: (actions: HomeActions) => ReactNode; strip?: (actions: PanelActions) => ReactNode; look?: () => Promise<ChartLook>;
  desk?: DeskHooks; daily?: boolean;
  /** The desk's Right now (``DeskRightNow``): in place of the hint while the conversation has no word in it. */
  rightNow?: ReactNode;
  /** Local, opt-in preview for the latest completed reply in the originating panel. */
  replyPreview?: (text: string, offerDraft: ((text: string) => void) | null) => ReactNode;
}) {
  const panel = variant === "panel";
  const [openingMain, setOpeningMain] = useState(daily || !!link?.investigation);
  // Where this question is asked from, recorded with its turn: the desk page, the Charts dock, a Radar drawer, or another panel.
  const source: TurnSource = !panel ? "desk" : link?.origin?.kind === "radar_event" ? "radar" : pageSymbol ? "charts" : "panel";
  const { owner, identifier } = useAppAccess();
  const opening = link?.context && !link.investigation ? `Context: ${link.context}\n\n` : panel && pageContext ? `Context: ${pageContext}\n\n` : "";
  const [status, setStatus] = useState<CopilotStatus | null>(null);
  const [statusError, setStatusError] = useState<string | null>(null);
  const [symbol, setSymbol] = useState(link?.symbol || pageSymbol || (desk ? "" : "NBIS"));
  // The conversation's origin, from its link; a new or another investigation is the lab's own.
  const [origin, setOrigin] = useState<CaptureOrigin>(() => planOrigin(link?.origin, link?.context));
  // The levels the owner drew for this conversation's plan (Charts' "Plan this"), shown beside the plan card's prices.
  const [drawn, setDrawn] = useState<DrawnPlan | null>(link?.plan ?? null);
  const [messages, setMessages] = useState<LabMessage[]>([]);
  const [draft, setDraft] = useState(link?.image ? `${opening}${IMAGE_PREFILL}` : opening);
  // Screenshots for the next message: the server's id and this browser's thumbnail.
  const [attached, setAttached] = useState<{ id: string; url: string }[]>(() => link?.image ? [{ id: link.image, url: imageUrl(link.image) }] : []);
  const [attaching, setAttaching] = useState<{ state: "busy" | "error"; message?: string } | null>(null);
  const picker = useRef<HTMLInputElement | null>(null);
  const [spoken, setSpoken] = useState(false); // the draft ends with words just heard, waiting for review
  const box = useRef<HTMLTextAreaElement | null>(null);
  // The page symbol the owner chose not to follow; a later change offers again.
  const [kept, setKept] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [answered, setAnswered] = useState(0); // turns whose done event arrived: each is read aloud when the speaker is on
  // The model for this browser's turns, when the server offers more than one; the metrics line shows what answered.
  const [model, setModel] = useState<string | null>(null);
  useEffect(() => {
    let active = true;
    function refresh(event: Event) {
      if (event instanceof StorageEvent && event.key !== PROVIDER_CHANGED) return;
      copilotStatus(event.type !== PROVIDER_CHANGED).then(next => {
        if (!active) return;
        setStatus(next);
        setModel(pickedModel(next));
        setStatusError(null);
      }).catch(() => { if (active) setStatusError("Couldn’t refresh the AI provider. Reload to try again."); });
    }
    window.addEventListener(PROVIDER_CHANGED, refresh);
    window.addEventListener("storage", refresh);
    window.addEventListener("focus", refresh);
    return () => {
      active = false;
      window.removeEventListener(PROVIDER_CHANGED, refresh);
      window.removeEventListener("storage", refresh);
      window.removeEventListener("focus", refresh);
    };
  }, []);
  const abort = useRef<AbortController | null>(null);
  const end = useRef<HTMLDivElement | null>(null);
  const answerStart = useRef<HTMLDivElement | null>(null);
  // What the view holds as the conversation grows: "start", the latest answer from its first line (after a send, and as
  // a side panel opens); "end", its last line, once the reader has scrolled there himself; null, wherever he left it.
  // Only a send or another conversation goes back to "start". The page opens a thread at its top (header and decision first).
  const following = useRef<"start" | "end" | null>(variant === "panel" ? "start" : null);
  const autoAt = useRef(0); // when the panel last scrolled itself
  const autoSize = useRef(""); // and how tall the view and what it scrolls were then
  const landing = useRef<number[]>([]); // the desk's pending landings on the latest turn
  const stopLanding = useCallback(() => { landing.current.forEach(window.clearTimeout); landing.current = []; }, []);
  /** What scrolls the conversation now: its own scroller, else the page; null while it is not on screen (the desk's sheet,
   * closed on a phone), when it must never move the page under the cockpit. Read each time: the sheet opens and closes. */
  const scrollTarget = useCallback((): HTMLElement | Window | null => {
    if (!end.current?.getClientRects().length) return null;
    return scrollParent(end.current) ?? window;
  }, []);
  useEffect(() => stopLanding, [stopLanding]);
  const holdTop = useRef(false);
  const composer = useRef<HTMLDivElement>(null);
  const [composing, setComposing] = useState(false); // the desk's message box in use: it opens to its full size
  const root = useRef<HTMLDivElement | null>(null);
  const [current, setCurrent] = useState<Current | null>(null);
  const [recent, setRecent] = useState<InvestigationSummary[]>([]);
  const [saveState, setSaveState] = useState<{ state: "saving" | "saved" | "error"; message?: string } | null>(null);
  const [conclusion, setConclusion] = useState("");
  const [linkedKey, setLinkedKey] = useState(0);
  // The desk's composer: the thread menu (conclusion, Close), typing a symbol for the scope chip, a phone's "+" tray.
  const [menu, setMenu] = useState(false);
  const [scoping, setScoping] = useState(false);
  const [tray, setTray] = useState(false);
  const menuBox = useRef<HTMLDivElement | null>(null);
  const lesson = useRef<HTMLInputElement | null>(null);
  const unsaved = useRef(false);
  const persisting = useRef(false);
  // Card outcomes recorded while their card may not be saved yet (a turn running, or its save in flight): sent once
  // the save lands. Keyed by card id; a switch to another conversation drops them (its messages carried them).
  const pendingOutcomes = useRef(new Map<string, ProposalOutcome>());
  // Ratings tapped (by answer index) while the conversation may not be saved yet; sent once the save lands.
  const pendingRatings = useRef(new Map<number, Rating | null>());
  // What an awaited follow re-checks when it resolves, since the owner may have typed or sent meanwhile.
  const turns = useRef(0); // sends so far
  const running = useRef(false);
  const shown = useRef(0); // messages on screen
  const typed = useRef(false); // the draft holds the owner's own words
  const lookOnSend = useRef(false); // the next Send attaches the page's chart (a strip's start with ``chart``)
  const [draftSlot, setDraftSlot] = useState<string | null>(null);
  const activeSlot = useRef<string | null>(null);
  const selection = useRef(0);
  const edits = useRef(0);
  useEffect(() => () => { activeSlot.current = null; selection.current++; }, []);
  const keyFor = (target: string, id?: string | null, entry?: PanelLink | null) =>
    draftKey(identifier, target, id, entry && (entry.context || entry.image || entry.radar || entry.plan || entry.origin || entry.investigation)
      // Keep the original tab's draft key even if its alert was clipped in the middle of the generated suffix.
      ? JSON.stringify(entry.investigation ? { ...entry, context: entry.context.slice(0, CONTEXT_MAX) } : entry) : "");

  function draftSnapshot(): CopilotDraft {
    return { text: draft, images: attached, typed: typed.current, spoken, origin, drawn, captureChart: lookOnSend.current };
  }

  function activateDraft(key: string, text = "", entry?: PanelLink | null) {
    const saved = readDraft(key);
    selection.current++;
    activeSlot.current = key;
    setDraftSlot(key);
    const clipped = entry?.investigation && text.length > CONTEXT_MAX && !saved?.typed && saved?.text === text.slice(0, CONTEXT_MAX);
    const initial = clipped ? text : saved?.text ?? text;
    setDraft(entry?.investigation && !saved?.typed ? visibleQuestion(initial, entry.investigation) : initial);
    setAttached(saved?.images ?? (entry?.image ? [{ id: entry.image, url: imageUrl(entry.image) }] : []));
    typed.current = saved?.typed ?? false;
    setSpoken(saved?.spoken ?? false);
    const pending = uploads.get(key);
    if (pending) watchUpload(key, pending); else setAttaching(null);
    setOrigin(saved?.origin ?? planOrigin(entry?.origin, entry?.context));
    setDrawn(saved?.drawn ?? entry?.plan ?? null);
    lookOnSend.current = saved?.captureChart ?? false;
  }

  // Commit the editor to its own slot before a navigation can unmount it. A pristine chart hint
  // is regenerated from the next chart; a sent message has no draft to restore.
  useLayoutEffect(() => {
    if (!draftSlot || !owner || !status?.enabled) return;
    const keep = attached.length || (draft && (typed.current || spoken || drawn || lookOnSend.current || origin.kind !== "copilot"));
    storeDraft(draftSlot, keep ? draftSnapshot() : null);
    if (keep && panel && pageSymbol === symbol) rememberChartDraft(identifier, symbol, current?.id ?? null);
  }, [draftSlot, owner, status?.enabled, draft, attached, spoken, origin, drawn, panel, pageSymbol, symbol, identifier, current?.id]); // eslint-disable-line react-hooks/exhaustive-deps -- the refs are changed with the editor

  // The newest conversation, for saving it if the panel is closed mid-turn.
  const latest = useRef<{ messages: LabMessage[]; current: Current | null; symbol: string }>({ messages: [], current: null, symbol: "" });
  useEffect(() => {
    shown.current = messages.length;
    holdTop.current = !!desk?.holdTop;
    latest.current = { messages, current, symbol };
  });

  const refreshRecent = useCallback(() => { void listInvestigations().then(setRecent).catch(() => { /* the list is a convenience */ }); }, []);

  /** The desk opens a saved conversation on its latest question, or at the top while something there asks for an answer.
   * Tried again as what sits above the conversation reads in; the reader's own scroll or send stops it. */
  function landOnLatest() {
    stopLanding();
    landing.current = [0, 300, 800, 2000].map(ms => window.setTimeout(() => {
      const turn = root.current?.querySelector("[data-turn=latest]");
      const target = scrollTarget();
      if (!target) return; // the closed sheet: the cockpit stays where the owner put it
      if (ms === 0 || holdTop.current) target.scrollTo({ top: 0 });
      if (holdTop.current || !turn || !composer.current) return;
      if (turn.getBoundingClientRect().top + LAND_ROOM <= composer.current.getBoundingClientRect().top) return;
      // Its own scroller moves (the desk's copilot column); scrollIntoView would also move every box around it.
      const box = target === window ? null : target as HTMLElement;
      if (box) box.scrollTo({ top: box.scrollTop + turn.getBoundingClientRect().top - box.getBoundingClientRect().top - 56 });
      else turn.scrollIntoView({ block: "start" });
    }, ms));
  }

  function open(saved: Investigation, entry?: PanelLink | null) {
    setOpeningMain(false);
    activateDraft(keyFor(saved.symbol ?? "", saved.id, entry), entry?.investigation ? entry.context || WHAT_CHANGED : "", entry);
    following.current = panel ? "start" : null;
    if (desk && (saved.symbol || saved.title !== BRIEFING_TITLE)) landOnLatest();
    setMenu(false);
    pendingOutcomes.current.clear();
    pendingRatings.current.clear();
    setMessages(fromSaved(saved));
    setSymbol(saved.symbol ?? "");
    setCurrent(saved);
    setConclusion(saved.conclusion ?? "");
    setSaveState(null);
    remember(saved.id);
    if (saved.title.startsWith(AUTO_WEEK_REVIEW_TITLE)) void savedPractice(saved.id);
  }

  /** An automatic week review keeps the practice it proposed: its card returns under the answer until confirmed. */
  async function savedPractice(id: string) {
    let card: Proposal | null | undefined;
    try { card = (await getPractice(undefined, id)).proposed; } catch { return; /* the card is extra */ }
    if (!card) return;
    const shown = card;
    setMessages(list => {
      if (latest.current.current?.id !== id) return list;  // another conversation opened meanwhile
      const at = list.map(m => m.role).lastIndexOf("assistant");
      // Already kept with the conversation (in any answer, maybe with what was done with it): not added again.
      if (at < 0 || list.some(m => m.proposals?.some(p => p.id === shown.id))) return list;
      return list.map((m, i) => i === at ? { ...m, proposals: [...(m.proposals ?? []), shown] } : m);
    });
  }

  /**
   * A panel's symbol: its latest open investigation, or a fresh conversation with the page's context line. The
   * reads take a moment; if the owner sends (or, when ``automatic``, the panel gets a conversation) before they
   * answer, the result is dropped rather than replacing a conversation mid-turn.
   */
  async function follow(target: string, signal?: AbortSignal, automatic = false) {
    const request = ++selection.current;
    const edited = edits.current;
    const asked = turns.current;
    const stale = () => request !== selection.current || signal?.aborted || running.current || turns.current !== asked
      || (automatic && (shown.current > 0 || edits.current !== edited));
    const last = chartDraftThread(identifier, target);
    if (last && (uploads.has(keyFor(target, last)) || readDraft(keyFor(target, last)))) {
      try {
        const saved = await getInvestigation(last);
        if (stale()) return;
        if (saved.symbol === target) { open(saved); return; }
      } catch { /* A removed thread no longer owns this chart's editor. */ }
    }
    if (uploads.has(keyFor(target)) || readDraft(keyFor(target))) { if (!stale()) fresh(target); return; }
    let found: InvestigationSummary | undefined;
    try { found = (await listInvestigations(target)).find(item => item.status === "open" && item.symbol === target); } catch { /* start fresh */ }
    if (stale()) return;
    if (found) {
      try {
        const saved = await getInvestigation(found.id);
        if (!stale()) open(saved);
        return;
      } catch { /* start fresh */ }
    }
    if (!stale()) fresh(target);
  }

  /** A new conversation on ``target``, with the page's context line ready, unless the owner has typed their own. */
  function fresh(target: string) {
    following.current = panel ? "start" : null;
    stopLanding();
    pendingOutcomes.current.clear();
    pendingRatings.current.clear();
    setMessages([]);
    setCurrent(null);
    setConclusion("");
    setSaveState(null);
    setSymbol(target);
    activateDraft(keyFor(target), pageContext ? `Context: ${pageContext}\n\n` : "");
    remember(null);
  }

  async function resume(id: string, text?: string, originalLink?: PanelLink | null) {
    if (busy) return;
    const request = ++selection.current;
    desk?.onOpening?.(id);
    try {
      const saved = await getInvestigation(id);
      if (request !== selection.current) return;
      // A linked investigation has its own draft slot. Revisit that slot only
      // for the exact original chat and an existing draft, never a fresh prompt.
      const restore = originalLink?.investigation === saved.id && saved.id === id
        && readDraft(keyFor(saved.symbol ?? "", id, originalLink));
      open(saved, restore ? originalLink : null);
      if (text) fill(text);
    } catch (error) {
      if (request !== selection.current) return;
      desk?.onOpening?.(null);
      setSaveState({ state: "error", message: why(error, "Could not open that investigation.") });
    }
  }

  useEffect(() => {
    const controller = new AbortController();
    copilotStatus().then(next => {
      if (controller.signal.aborted) return;
      setStatus(next);
      setModel(pickedModel(next));
      if (!next.enabled || !owner) return;
      if (panel && !link) {
        // Mark this destination before the asynchronous follow so early typing stays with the visible symbol.
        activateDraft(keyFor(symbol), opening);
        void follow(pageSymbol || symbol, controller.signal, true);
        return;
      }
      if (daily && !threadInUrl()) {
        const request = ++selection.current;
        openDailyMain(controller.signal).then(saved => {
          if (!controller.signal.aborted && request === selection.current) open(saved);
        }).catch(() => {
          if (controller.signal.aborted) return;
          // Main chat would not open: the box still asks, as a new conversation, rather than waiting for it.
          setOpeningMain(false);
          setSaveState({ state: "error", message: "Main chat could not be opened. Ask here and it starts a new one." });
        });
        return;
      }
      activateDraft(keyFor(symbol, null, link), link?.image ? opening + IMAGE_PREFILL : opening, link);
      if (panel) return; // Radar's drawer: a new investigation from its link
      void refreshRecent();
      let id: string | null = null;
      try { id = window.localStorage.getItem(CURRENT_KEY); } catch { /* start fresh */ }
      if (link?.investigation) id = link.investigation; // ?investigation=<id> opens that one
      else if (desk && !link) { // the desk's address names its thread; else the last one, if it was open today
        id = threadInUrl();
        if (!id) remember(null);
      }
      else if (link) id = null; // a symbol or context link starts fresh rather than reopening the last investigation
      if (link && !link.investigation) remember(null);
      else if (id) {
        setOpeningMain(true);
        const request = ++selection.current;
        getInvestigation(id).then(saved => {
          if (!controller.signal.aborted && request === selection.current) open(saved, link?.investigation ? link : null);
        }).catch(() => { if (!controller.signal.aborted && request === selection.current) setSaveState({ state: "error", message: "Could not open this conversation." }); });
      }
    }).catch(error => {
      if (!controller.signal.aborted) setStatusError(why(error, "Copilot Lab is unavailable."));
    });
    return () => controller.abort();
  }, []); // eslint-disable-line react-hooks/exhaustive-deps -- mount only; the page remounts the lab per deep link

  /** Save the whole investigation: created on its first answer, then updated against the revision it was read at. */
  async function persist(next: Partial<Pick<Current, "status" | "conclusion">> = {}) {
    if (!messages.length) return;
    const slotAtSave = activeSlot.current;
    const fields = savedFields(messages, current, symbol, next);
    setSaveState({ state: "saving" });
    persisting.current = true;
    try {
      const saved = current?.main_day ? await appendMainExchange(current.id, savedFields(messages.slice(-2), null, ""))
        : current ? await updateInvestigation(current.id, current.revision, fields) : await createInvestigation(fields);
      if (activeSlot.current !== slotAtSave) return;
      if (!current && slotAtSave) {
        // Words typed during the first save now belong to the assigned investigation.
        storeDraft(slotAtSave, null);
        activeSlot.current = keyFor(saved.symbol ?? "", saved.id);
        setDraftSlot(activeSlot.current);
      }
      if (current?.main_day) {
        if (saved.id !== current.id && slotAtSave) {
          const nextSlot = keyFor("", saved.id);
          const pending = readDraft(slotAtSave);
          if (pending) { storeDraft(nextSlot, pending); storeDraft(slotAtSave, null); }
          activateDraft(nextSlot);
        }
        const live = new Map(messages.filter(m => m.exchange_id).map(m => [m.exchange_id, m]));
        const server = fromSaved(saved).map(m => {
          const earlier = m.exchange_id && live.get(m.exchange_id);
          return earlier ? { ...m, tools: earlier.tools, carry: earlier.carry } : m;
        });
        const last = messages.at(-1)!;
        // Keep this turn's live evidence and follow-up context, but use the committed card IDs and answer index.
        const placed = server.findIndex(m => m.exchange_id === last.exchange_id);
        if (placed > 0) {
          server[placed - 1] = messages.at(-2)!;
          server[placed] = { ...server[placed], ...last, rating: server[placed].rating, proposals: server[placed].proposals };
        }
        setMessages(server);
      } else if (saved.transcript.some(m => m.claims) || messages.some(m => m.claims)) {
        // Trust only the server's committed references. Preserve live tools, timing and any newer turn.
        setMessages(list => list.map((m, i) => {
          const stored = saved.transcript[i];
          const turn = m.turnId ?? m.savedMetrics?.turn_id;
          return turn && stored?.metrics?.turn_id === turn && stored.content === m.content
            ? { ...m, claims: stored.claims } : m;
        }));
      }
      setCurrent(saved);
      remember(saved.id);
      setSaveState({ state: "saved" });
      void refreshRecent();
      const pending = [...pendingOutcomes.current];
      pendingOutcomes.current.clear();
      for (const [id, outcome] of pending) sendOutcome(saved.id, id, outcome);
      const ratings = [...pendingRatings.current];
      pendingRatings.current.clear();
      for (const [index, rating] of ratings) sendRating(saved.id, index, rating);
    } catch (error) {
      setSaveState({ state: "error", message: why(error, "Saving failed.") });
    } finally {
      persisting.current = false;
    }
  }

  // Closed mid-turn (a dock tab, a sheet, Radar's drawer, leaving the page): stop the turn, which stops it on the
  // server too, and save what had arrived, so neither the answer so far nor the spend is lost from view.
  useEffect(() => () => {
    if (!abort.current) return;
    abort.current.abort();
    const { messages: kept, current: saved, symbol: about } = latest.current;
    if (!kept.length) return;
    // The answer on its way is cut off here: saved as interrupted, so a later visit says so instead of waiting on it.
    const last = kept[kept.length - 1];
    const said = last.role === "assistant" && !last.metrics && !last.error ? [...kept.slice(0, -1), { ...last, error: { code: INTERRUPTED, message: "This answer was interrupted." } }] : kept;
    const fields = savedFields(said, saved, about);
    if (saved?.main_day && said.length <= saved.message_count) return;
    void (saved?.main_day ? appendMainExchange(saved.id, savedFields(said.slice(-2), null, "")) : saved ? updateInvestigation(saved.id, saved.revision, fields) : createInvestigation(fields)).catch(() => { /* best effort */ });
  }, []);

  useEffect(() => {
    if (busy || !unsaved.current) return;
    unsaved.current = false;
    void persist();
  }, [busy]); // eslint-disable-line react-hooks/exhaustive-deps -- save once per finished turn, with that render's messages

  // A panel scrolls its own list, never the page around it.
  // Any scroll of the reader's lets go of the answer's first line; only back at the end does the view follow again, there.
  // Wheel, touch, the scrollbar and paging keys let go at once (a scroll event can arrive after the next chunk already
  // moved the view); down lets go only when there is something below, so a reader at the end keeps following it. Their own send follows again, as does opening a conversation in a side panel.
  // Listened for on the document, since what scrolls the conversation changes as the desk's sheet opens and closes; each
  // event counts only from that scroller (or the page), and nothing while the conversation is off screen.
  useEffect(() => {
    const mine = (event: Event) => {
      const target = scrollTarget();
      return !!target && (target === window || (target as HTMLElement).contains(event.target as Node));
    };
    const read = (event: Event) => {
      if (performance.now() - autoAt.current < AUTO_MS) return; // our own scroll, not the reader's
      const target = scrollTarget();
      if (!target || (target !== window ? event.target !== target : event.target !== document)) return;
      const el = target !== window ? target as HTMLElement : document.scrollingElement;
      // Something above the conversation, or the window, changed height while he waits for the first words: the browser
      // moved the view, not he, so the answer still opens on its first line.
      if (el && following.current === "start" && autoSize.current !== sizeOf(el)) return;
      if (el) following.current = el.scrollHeight - el.scrollTop - el.clientHeight < FOLLOW_PX ? "end" : null;
    };
    const down = () => {
      const target = scrollTarget();
      const el = target === window ? document.scrollingElement : target as HTMLElement | null;
      if (!el) return;
      if (el.scrollHeight - el.scrollTop - el.clientHeight > 1) following.current = null;
      // Already at the end with the answer's first line above the view: he is reading the end.
      else if (following.current === "start" && answerStart.current && answerStart.current.getBoundingClientRect().top
        < (target === window ? 0 : el.getBoundingClientRect().top)) following.current = "end";
    };
    const wheel = (event: WheelEvent) => { if (!mine(event)) return; stopLanding(); if (event.deltaY < 0) following.current = null; else if (event.deltaY > 0) down(); };
    const touch = (event: Event) => { if (!mine(event)) return; stopLanding(); following.current = null; };
    const press = (event: PointerEvent) => { // on the scrollbar: the scroller itself, at its right edge
      const target = scrollTarget();
      const el = target === window ? document.documentElement : target as HTMLElement | null;
      const right = target === window ? window.innerWidth : el?.getBoundingClientRect().right ?? 0;
      if (el && event.target === el && event.clientX >= right - 16) { stopLanding(); following.current = null; }
    };
    const key = (event: KeyboardEvent) => {
      const at = event.target as HTMLElement | null;
      if (at?.closest?.("textarea, input, select") || (event.key === " " && at?.closest?.("button, summary, a"))) return;
      const up = ["ArrowUp", "PageUp", "Home"].includes(event.key) || (event.key === " " && event.shiftKey);
      if (!up && !["ArrowDown", "PageDown", "End", " "].includes(event.key)) return;
      stopLanding();
      if (up) following.current = null; else down();
    };
    document.addEventListener("scroll", read, { capture: true, passive: true });
    document.addEventListener("wheel", wheel, { passive: true });
    document.addEventListener("touchmove", touch, { passive: true });
    document.addEventListener("pointerdown", press, { passive: true });
    window.addEventListener("keydown", key);
    return () => {
      document.removeEventListener("scroll", read, { capture: true });
      document.removeEventListener("wheel", wheel);
      document.removeEventListener("touchmove", touch);
      document.removeEventListener("pointerdown", press);
      window.removeEventListener("keydown", key);
    };
  }, [stopLanding, scrollTarget, status?.enabled]); // the conversation renders once the status read says the lab is on
  // On the desk the idle message box is one line, in the same row as its tools; a word in it, or a tap, opens it.
  const small = !!desk && !composing && !draft.trim() && !attached.length && !attaching && !tray;
  useEffect(() => {
    if (!composing) return;
    // After the click, not on the press: the page shifts as the box shrinks, and a click must land where it was aimed.
    const outside = (event: MouseEvent) => { if (!composer.current?.contains(event.target as Node)) setComposing(false); };
    document.addEventListener("click", outside);
    return () => document.removeEventListener("click", outside);
  }, [composing]);
  // The message box grows with what is typed, up to a cap (a dock's share of its height, 40% of the page), then scrolls.
  useLayoutEffect(() => {
    const el = box.current;
    if (!el) return;
    el.style.height = "auto";
    const cap = panel ? 224 : Math.round(window.innerHeight * 0.4);
    el.style.height = `${Math.min(el.scrollHeight, cap)}px`;
    el.style.overflowY = el.scrollHeight > cap ? "auto" : "hidden";
  }, [draft, panel, small, status?.enabled]);
  // Holds what ``following`` says as the conversation grows or the message box changes size.
  const pin = useCallback(() => {
    if (!following.current) return;
    const target = scrollTarget();
    if (!target) return; // off screen (the desk's closed sheet): never the page under the cockpit
    autoAt.current = performance.now();
    const box = target === window ? null : target as HTMLElement;
    autoSize.current = sizeOf(box ?? document.documentElement);
    // An answer taller than the screen stops with its first line (the verdict) at the top: the call is read first and
    // the rest is one scroll down, instead of the end showing and the call scrolled away.
    if (following.current === "start" && answerStart.current) {
      const by = answerStart.current.getBoundingClientRect().top - LAND_ROOM - (box ? box.getBoundingClientRect().top : 0);
      const el = box ?? document.documentElement;
      if (el.scrollTop + by < el.scrollHeight - el.clientHeight) {
        el.scrollTo({ top: Math.max(0, el.scrollTop + by) });
        return;
      }
    }
    // To the very end, so the newest line sits above the pinned message box instead of under it.
    if (box) box.scrollTop = box.scrollHeight;
    else if (panel) end.current?.scrollIntoView({ block: "nearest" }); // a panel never scrolls the page around it
    else window.scrollTo({ top: document.documentElement.scrollHeight });
  }, [panel, scrollTarget]);
  useEffect(pin, [messages, pin]);
  // What grows after the last chunk (the finished answer's cards, the suggestions, the message box's rows) is held
  // the same way.
  useEffect(() => {
    const node = root.current;
    if (!node || typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(() => pin());
    observer.observe(node);
    return () => observer.disconnect();
  }, [pin, status?.enabled]);

  // The page's symbol changed: an empty panel simply follows; a conversation is never retargeted, only offered.
  const engaged = messages.length > 0 || current !== null || (typed.current && !!draft.trim()) || attached.length > 0;
  const offer = panel && !link && !!pageSymbol && status?.enabled === true && pageSymbol !== symbol && kept !== pageSymbol;
  useEffect(() => {
    if (!offer || engaged || busy || !pageSymbol) return;
    const controller = new AbortController();
    void follow(pageSymbol, controller.signal, true);
    return () => controller.abort();
  }, [pageSymbol]); // eslint-disable-line react-hooks/exhaustive-deps -- only a change of the page's symbol moves an empty panel

  /** A desk link followed in place (a position picked in the book): a new conversation on it, exactly as the page's first
   * read of that link starts one, without remounting the desk. A read still opening another conversation is dropped. */
  function enter(entry: PanelLink) {
    stopLanding();
    pendingOutcomes.current.clear();
    pendingRatings.current.clear();
    following.current = panel ? "start" : null;
    setOpeningMain(false);
    setMenu(false);
    setMessages([]);
    setCurrent(null);
    setConclusion("");
    setSaveState(null);
    setSymbol(entry.symbol);
    activateDraft(keyFor(entry.symbol, null, entry), entry.context ? `Context: ${entry.context}\n\n` : "", entry);
    remember(null);
    scrollTarget()?.scrollTo({ top: 0 });
  }

  /** Now in place: today's Main chat, opened as the desk's bare address opens it. The conversation being left goes at
   * once; should Main chat not open, the box asks as a new conversation, as on a page load. */
  function openNow() {
    stopLanding();
    pendingOutcomes.current.clear();
    pendingRatings.current.clear();
    following.current = panel ? "start" : null;
    setMenu(false);
    setMessages([]);
    setCurrent(null);
    setConclusion("");
    setSaveState(null);
    setSymbol("");
    activateDraft(keyFor(""));
    remember(null);
    setOpeningMain(true);
    const request = ++selection.current;
    openDailyMain().then(saved => { if (request === selection.current) open(saved); }).catch(error => {
      if (request !== selection.current) return;
      setOpeningMain(false);
      setSaveState({ state: "error", message: why(error, "Main chat could not be opened.") });
    });
  }

  // The two palette presets send immediately. Keep the palette open while Send would discard
  // the request. A later chat load must never trigger a delayed send.
  const unsavedMain = !!current?.main_day && messages.length > current.message_count;
  const askBlocked = !status?.enabled ? (status || statusError ? "Copilot unavailable" : "Opening conversation…")
    : openingMain ? "Opening conversation…" : busy ? "Waiting for the answer…"
    : unsavedMain ? "Save the last answer first" : current?.main_at_capacity ? "Open a new conversation first"
    : attaching?.state === "busy" ? "Attaching image…" : null;
  const onAskBlocked = desk?.onAskBlocked;
  useLayoutEffect(() => { onAskBlocked?.(askBlocked); }, [onAskBlocked, askBlocked]);

  // The desk's thread list: open a saved investigation or ask across everything, never while a turn runs. A link waits for
  // the running turn (and the lab's status) instead: the desk already shows its address.
  const handled = useRef(0);
  useEffect(() => {
    const command = desk?.command;
    if (!command || command.n === handled.current) return;
    const ready = !busy && status?.enabled === true;
    if ((command.kind === "link" || command.kind === "now") && !ready) return;
    handled.current = command.n;
    // ⌘K's ask while a turn runs, or while the Main chat still opens or saves the last answer (nothing sends then): its
    // words wait in the message box, unsent, rather than being lost.
    const held = openingMain || unsavedMain;
    if (!ready || (held && command.kind === "ask" && command.here)) {
      if (command.kind === "ask" && command.here) fill(command.text);
      else if (command.kind === "open") desk?.onOpening?.(null);
      return;
    }
    if (command.kind === "open") void resume(command.id, command.text);
    else if (command.kind === "fill") fill(command.text);
    else if (command.kind === "home") startNew("");
    else if (command.kind === "link") enter(command.link);
    else if (command.kind === "now") openNow();
    else if (command.here) void send(command.text);
    else if (!askBlocked) { setSymbol(""); void send(command.text, ""); }
  }, [desk?.command, busy, status?.enabled]); // eslint-disable-line react-hooks/exhaustive-deps -- each command acts once

  // The desk's inspector follows the open investigation.
  const onThread = desk?.onThread;
  useEffect(() => {
    onThread?.(current ? { id: current.id, symbol: symbol || null, title: current.title, refreshKey: linkedKey, mainDay: current.main_day } : null);
  }, [onThread, current?.id, current?.title, current?.main_day, symbol, linkedKey]); // eslint-disable-line react-hooks/exhaustive-deps -- the reported fields, not the whole record

  // The thread menu closes on a press outside it or Escape.
  useEffect(() => {
    if (!menu) return;
    const away = (event: PointerEvent) => { if (!menuBox.current?.contains(event.target as Node)) setMenu(false); };
    const escape = (event: KeyboardEvent) => { if (event.key === "Escape") setMenu(false); };
    document.addEventListener("pointerdown", away);
    document.addEventListener("keydown", escape);
    return () => { document.removeEventListener("pointerdown", away); document.removeEventListener("keydown", escape); };
  }, [menu]);

  /** Words in the message box, unsent, with the cursor after them (the decision bar's Ask why, a suggestion). */
  function fill(text: string) {
    edits.current++;
    typed.current = true;
    setDraft(text.slice(0, 4000));
    window.setTimeout(() => { const el = box.current; if (el) { el.focus(); el.setSelectionRange(el.value.length, el.value.length); } }, 0);
  }

  const update = (fn: (last: LabMessage) => LabMessage) =>
    setMessages(current => [...current.slice(0, -1), fn(current[current.length - 1])]);

  /** A card was confirmed or dismissed: the conversation keeps it, and a saved investigation records it at once. A card
   * that may not be saved yet (its turn running or its save still to land) is recorded once that save lands. */
  function recordOutcome(id: string, outcome: ProposalOutcome) {
    setMessages(list => list.map(m => m.proposals?.some(p => p.id === id)
      ? { ...m, proposals: m.proposals.map(p => p.id === id ? { ...p, outcome } : p) } : m));
    if (!current || (!current.main_day && (running.current || unsaved.current || persisting.current))) pendingOutcomes.current.set(id, outcome);
    else sendOutcome(current.id, id, outcome);
  }
  const sendOutcome = (investigation: string, id: string, outcome: ProposalOutcome) =>
    void saveOutcome(investigation, id, outcome).catch(() => setSaveState({ state: "error",
      message: "What you did with that card was not saved, so after a reload it may offer Confirm again (a retried Confirm does not save a plan or memory twice)." }));

  /** Helped / Didn't on answer ``index``: kept in the conversation, and saved at once when the conversation is saved. */
  function rateAnswer(index: number, rating: Rating | null) {
    setMessages(list => list.map((m, i) => i === index ? { ...m, rating: rating ?? undefined } : m));
    if (!current || (!current.main_day && (running.current || unsaved.current || persisting.current))) pendingRatings.current.set(index, rating);
    else sendRating(current.id, index, rating);
  }
  const sendRating = (investigation: string, index: number, rating: Rating | null) =>
    void saveRating(investigation, index, rating).catch(() => setSaveState({ state: "error", message: "That rating was not saved." }));

  /** One turn about ``about`` (the symbol box unless given; empty means no symbol). */
  async function send(text: string, about = symbol, shots = attached) {
    const content = text.trim() || (shots.length ? IMAGE_PREFILL : "");
    if (askBlocked || !content || running.current) return;
    selection.current++;
    desk?.onOpening?.(null); // a conversation still loading gives way to this message
    stopLanding();
    following.current = "start"; // the owner's own message: show it, then the answer from its first line
    setComposing(false); // the box gives its room to the answer; a word typed opens it again
    if (lookOnSend.current && look && shots.length < MAX_IMAGES) {
      lookOnSend.current = false;
      running.current = true; // a second press while the chart is read sends nothing
      setBusy(true); // nor can another conversation open under it
      setAttaching({ state: "busy" });
      try {
        const { image } = await look();
        const stored = await uploadImage(image);
        shots = [...shots, { id: stored.id, url: URL.createObjectURL(image) }];
        setAttaching(null);
      } catch { // the words still go out: the chart is context, not the question
        setAttaching({ state: "error", message: "The chart could not be attached, so your message went without it." });
      }
      running.current = false;
    }
    lookOnSend.current = false;
    // Text-only (each answer's cards as one line each, with what the owner did), alternating history within the server's limits (24 messages, 4,000 characters each,
    // 40,000 in all): the newest whole pairs are kept, long answers clipped, a failed empty answer left out.
    // Paired from the end, so a transcript that opens with an unanswered question (a research result) stays aligned.
    const pairs: { role: "user" | "assistant"; content: string }[][] = [];
    for (let i = messages.length - 1; i > 0;) {
      const [question, answer] = [messages[i - 1], messages[i]];
      if (question.role === "user" && answer.role === "assistant") {
        if (answer.content.trim())
          pairs.push([{ role: "user", content: spokenText(question).slice(0, MAX_CHARS) },
            { role: "assistant", content: historyAnswer(answer.content, answer.proposals, MAX_CHARS) }]); // + one line per card
        i -= 2;
      } else i -= 1;
    }
    const history: { role: "user" | "assistant"; content: string }[] = [{ role: "user", content: spokenText({ content, images: shots.map(s => s.url) }) }];
    let total = content.length;
    for (const pair of pairs) {
      const size = pair[0].content.length + pair[1].content.length;
      if (history.length + 2 > MAX_MESSAGES || total + size > MAX_TOTAL) break;
      history.unshift(...pair);
      total += size;
    }
    // The evidence the latest answer read, kept on the server: the copilot reuses it for a follow-up instead of reading again.
    const carry = [...messages].reverse().find(m => m.role === "assistant" && m.carry)?.carry ?? null;
    turns.current += 1;
    running.current = true;
    typed.current = false;
    const exchangeId = current?.main_day ? newClientId() : null;
    setMessages(list => [...list, { role: "user", content, ...(shots.length ? { images: shots.map(s => s.url) } : {}) },
      { role: "assistant", content: "", tools: [], ...(exchangeId ? { exchange_id: exchangeId } : {}) }]);
    setDraft("");
    setAttached([]);
    setSpoken(false);
    setBusy(true);
    const controller = new AbortController();
    abort.current = controller;
    try {
      await streamTurn(history, about.trim().toUpperCase() || null, event => {
        if (event.type === "draft") update(last => ({ ...last, streaming: (last.streaming ?? "") + event.delta }));
        else if (event.type === "text") update(last => ({ ...last, streaming: undefined, content: last.content + event.delta,
          original_wording: event.original_wording ?? last.original_wording }));
        else if (event.type === "progress") update(last => ({ ...last, progress: event.text }));
        // Each card gets its one id for its replayable saves here, and keeps it in the saved investigation. Its id is
        // made unique in the conversation, which keeps its outcome: the plan backend numbers calls per turn.
        else if (event.type === "proposal") setMessages(list => {
          const taken = new Set(list.flatMap(m => m.proposals ?? []).map(p => p.id));
          let id = event.id;
          for (let n = 2; taken.has(id); n += 1) id = `${event.id}.${n}`;
          const last = list[list.length - 1];
          const client_id = newClientId();
          if (event.kind === "desk_action") markArrived(client_id); // arrived live: a view change applies itself once
          return [...list.slice(0, -1), { ...last, proposals: [...(last.proposals ?? []), { ...event, id, client_id }] }];
        });
        else if (event.type === "tool") update(last => {
          const tools = last.tools ?? [];
          const at = tools.findIndex(t => t.id === event.id);
          // A note introduces the calls it precedes; once a result is back it is stale.
          return { ...last, streaming: undefined, progress: event.status === "running" ? last.progress : undefined,
            tools: at < 0 ? [...tools, event] : tools.map((t, i) => i === at ? { ...t, ...event } : t) };
        });
        else if (event.type === "error") update(last => ({ ...last, streaming: undefined, error: { code: event.code, message: event.message } }));
        else if (event.type === "done") { update(last => ({ ...last, streaming: undefined, progress: undefined, metrics: event.metrics, carry: event.carry_id ?? undefined, turnId: event.turn_id ?? undefined })); setAnswered(n => n + 1); }
      }, controller.signal, model, shots.map(s => s.id), null, carry, source, current?.id ?? null);
    } catch (error) {
      update(last => ({ ...last, streaming: undefined, error: controller.signal.aborted ? { code: "stopped", message: "Stopped." }
        : { code: "network", message: error instanceof Error && error.message ? "Copilot Lab could not be reached." : "Copilot Lab failed." } }));
    } finally {
      unsaved.current = true;
      running.current = false;
      setBusy(false);
      abort.current = null;
    }
  }

  function watchUpload(slot: string, upload: Promise<void>) {
    setAttaching({ state: "busy" });
    const finish = (failure?: string) => {
      if (activeSlot.current !== slot) return;
      const saved = readDraft(slot);
      if (saved) { setAttached(saved.images); setDraft(saved.text); }
      setAttaching(failure ? { state: "error", message: failure } : null);
    };
    void upload.then(() => finish(), error => finish(why(error, "The screenshot could not be attached.")));
  }

  /** Keep the selection with the editor that started the upload, even if the dock unmounts meanwhile. */
  function attach(files: File[]) {
    const room = files.slice(0, MAX_IMAGES - attached.length);
    const slot = activeSlot.current;
    if (!slot || !room.length || uploads.has(slot)) return;
    edits.current++;
    const initial = draftSnapshot();
    if (panel && pageSymbol === symbol) rememberChartDraft(identifier, symbol, current?.id ?? null);
    const upload = (async () => {
      const images: CopilotDraft["images"] = [];
      try {
        for (const file of room) {
          const stored = await uploadImage(file);
          images.push({ id: stored.id, url: URL.createObjectURL(file) });
        }
      } finally {
        // Read the latest words when the uploads land: the owner may still be typing.
        if (images.length) {
          const saved = readDraft(slot) ?? { ...initial, text: initial.typed ? "" : initial.text, images: [] };
          const text = saved.text.replace(/^Context: [^\n]*\n+/, "").trim() ? saved.text : saved.text + IMAGE_PREFILL;
          storeDraft(slot, { ...saved, text, images: [...saved.images, ...images].slice(0, MAX_IMAGES) });
        }
      }
    })().finally(() => uploads.delete(slot));
    uploads.set(slot, upload);
    watchUpload(slot, upload);
  }

  /** "Look at my chart": the page's chart joins any attached screenshot (two at most) and goes out at once, with the
   * owner's own words from the box when there are some. */
  async function lookAtChart(see = look) {
    if (!see || busy) return;
    const slot = activeSlot.current;
    if (attached.length >= MAX_IMAGES) { setAttaching({ state: "error", message: "Two screenshots are attached; remove one to add the chart." }); return; }
    setAttaching({ state: "busy" });
    try {
      const { image, line } = await see();
      if (activeSlot.current !== slot) return;
      const stored = await uploadImage(image);
      if (activeSlot.current !== slot) return;
      setAttaching(null);
      const own = draft.replace(/^Context: [^\n]*\n+/, "").trim();
      await send(own ? `Context: ${line}.\n\n${own}` : `Context: ${line}. What do you see?`, symbol,
        [...attached, { id: stored.id, url: URL.createObjectURL(image) }]);
    } catch (error) {
      if (activeSlot.current === slot) setAttaching({ state: "error", message: why(error, "The chart could not be read.") });
    }
  }

  // A shared screenshot's thumbnail from this browser's own copy: the server deletes it once the turn that sends it ends.
  useEffect(() => {
    const id = link?.image;
    if (!id) return;
    const controller = new AbortController();
    fetch(imageUrl(id), { cache: "no-store", signal: controller.signal }).then(r => r.ok ? r.blob() : Promise.reject(new Error("gone")))
      .then(blob => { const url = URL.createObjectURL(blob); setAttached(list => list.map(a => a.id === id ? { ...a, url } : a)); })
      .catch(() => { if (!controller.signal.aborted) { setAttached(list => list.filter(a => a.id !== id)); setAttaching({ state: "error", message: "The shared screenshot is no longer stored; attach it again." }); } });
    return () => controller.abort();
  }, []); // eslint-disable-line react-hooks/exhaustive-deps -- mount only; the page remounts the lab per deep link

  /** The desk's "Look at my chart": the Context pane's picture of the thread's symbol today, with the plan's lines. */
  async function deskChart(): Promise<ChartLook> {
    if (!current) throw new Error("The chart needs a saved conversation.");
    const picture = await getDeskPicture(current.id);
    if ("reason" in picture) throw new Error(picture.reason);
    let image: Blob;
    try { image = await fetch(picture.url).then(r => r.blob()); } finally { URL.revokeObjectURL(picture.url); }
    return { image, line: `${symbol} today's minute chart, with the plan's entry and invalidation lines` };
  }

  function startNew(target = symbol) {
    if (busy) return;
    activateDraft(keyFor(target));
    setSymbol(target);
    setMenu(false);
    setMessages([]);
    setCurrent(null);
    setConclusion("");
    setSaveState(null);
    remember(null);
  }

  /** From the page's strip: a new conversation on the page's symbol, ``context`` ready in the box and nothing sent.
   * Words the owner typed stay under the new context line. */
  function begin(context: string, from?: LinkOrigin | null, plan?: DrawnPlan | null, chart = false) {
    if (busy) return;
    turns.current += 1; // like a send: a follow still reading drops its result rather than replacing this one
    const own = typed.current && (!pageSymbol || pageSymbol === symbol) ? draft.replace(/^Context: [^\n]*\n+/, "") : "";
    setKept(null);
    fresh(pageSymbol || symbol);
    typed.current = !!own.trim();
    setDraft(`Context: ${context}\n\n${own}`.slice(0, 4000));
    setSpoken(false);
    setOrigin(planOrigin(from, context));
    setDrawn(plan ?? null);
    lookOnSend.current = chart && !!look;
    box.current?.focus();
  }

  /** A new conversation about a finished research result: its symbol, and the result as the opening context. */
  async function discuss(id: string) {
    if (busy) return;
    // A later selection, send or edit owns the editor, even if this result arrives last.
    const request = ++selection.current;
    const edited = edits.current;
    const stale = () => request !== selection.current || edited !== edits.current;
    desk?.onOpening?.(null);
    try {
      const result = await getInvestigation(id);
      if (stale()) return;
      startNew(result.symbol ?? symbol);
      const gist = result.conclusion || result.findings?.summary || "";
      setDraft(`Context: background research "${result.title}" (saved ${shortTime(result.created_at)} ET)${gist ? `: ${gist}` : ""}`.slice(0, 600) + "\n\n");
    } catch (error) {
      if (stale()) return;
      setSaveState({ state: "error", message: why(error, "Could not open that result.") });
    }
  }

  function changeScope(target: string) {
    if (!current && target !== symbol) activateDraft(keyFor(target));
    setSymbol(target);
  }

  // The question a deeper job starts from: the latest one asked here, without its pasted context line.
  const topic = (messages.filter(m => m.role === "user").at(-1)?.content.replace(/^Context: [^\n]*\n+/, "").trim() || current?.title || "").slice(0, 500);

  // Spoken words join whatever is in the box (a context line, or what was typed) and, with auto-send on and no turn
  // running, go straight out; otherwise they wait in the box for a look and Send.
  const voice = useVoiceInput({ status, disabled: status?.enabled !== true, onText: (text, now) => {
    edits.current++;
    const next = `${draft}${draft && !/\s$/.test(draft) ? " " : ""}${text}`.slice(0, 4000);
    typed.current = true;
    if (now && !busy) { void send(next); return; }
    setDraft(next);
    setSpoken(true);
    box.current?.focus();
  } });

  const last = messages.at(-1);
  // The desk's Context pane follows the latest finished turn: its question, then its answer.
  const lastAnswer = messages.findLastIndex(m => m.role === "assistant" && !!m.content);
  const turnText = lastAnswer > 0 ? `${messages[lastAnswer - 1]?.role === "user" ? messages[lastAnswer - 1].content : ""}\n${messages[lastAnswer].content}` : null;
  const onAnswer = desk?.onAnswer;
  useEffect(() => { if (!busy) onAnswer?.(turnText); }, [busy, turnText, onAnswer]);
  const speak = useSpeakAnswer({ ready: status !== null, turn: answered, message: last?.role === "assistant" ? last : null, busy, listening: voice.listening, disabled: status?.enabled !== true });

  const enabled = status?.enabled === true;
  // An answer that did not finish and is not on its way: cut off live, or saved that way (``fromSaved``), or an older
  // saved reply with no words. Only the answer streaming now shows a progress line.
  const cutOff = (m: LabMessage, i: number) => m.role === "assistant" && !(busy && i === messages.length - 1) && !m.plan_context
    && (m.error?.code === INTERRUPTED || (!m.content.trim() && !m.proposals?.length && (!m.error || m.error.code === "stopped") && !m.metrics && !m.savedMetrics));
  // Ask again: the latest answer's question, sent again as a new turn.
  const askAgain = (i: number) => {
    const question = messages[i - 1];
    // Main chat sends only once the previous exchange is saved (``send``'s guard): until then Retry saving shows instead.
    const saving = !!current?.main_day && messages.length > current.message_count;
    return !busy && !saving && i === messages.length - 1 && question?.role === "user" && question.content.trim() ? question.content : null;
  };
  // Beside another page the panel is the owner's, and only while the lab is on: otherwise it is not there at all.
  if (panel && (!owner || !enabled)) return null;
  const saving = saveState && (
    <span role={saveState.state === "error" ? "alert" : undefined}
      className={cn("text-xs", saveState.state === "error" ? "text-rose-300" : "text-muted-foreground")}>
      {saveState.state === "saving" ? "Saving…" : saveState.state === "saved" ? "Saved" : saveState.message}
    </span>
  );
  const reviewSubject = owner && identifier && enabled && /^[A-Z][A-Z0-9.-]{0,9}$/.test(symbol) &&
    !scoping && !openingMain && (current ? current.source === "copilot" && !current.main_day && current.symbol === symbol
      : desk || pageSymbol || link?.symbol)
    ? { owner: identifier, symbol, thread: current?.id ?? "" } : undefined;
  const research = current && <ResearchDeeper key={`research-${current.id}`} investigationId={current.id} symbol={symbol} topic={topic} link={!!desk}
    onFinished={refreshRecent} onOpenResult={id => void resume(id)} onDiscuss={id => void discuss(id)} />;
  // Deep read: the same thread's next turn, on this symbol's fact sheet and catalysts, with the deep turn's room. Live,
  // in the chat, in a minute; Research deeper beside it is the background job for questions that need minutes.
  const deepRead = desk && symbol && (
    <button type="button" onClick={() => void send(`Deep read ${symbol}`)} disabled={busy || !enabled || openingMain}
      className="min-h-11 px-1 text-xs text-muted-foreground underline-offset-2 hover:text-foreground hover:underline disabled:opacity-40 sm:min-h-7">Deep read</button>
  );
  // The desk's answer row: the last answer that shows its rating carries Deep read and Research deeper.
  const rated = (m: (typeof messages)[number], i: number) => m.role === "assistant" && !!m.content && !m.plan_context && (!current?.main_day || i < current.message_count)
    && !(busy && i === messages.length - 1);
  const lastRated = messages.reduce((last, m, i) => rated(m, i) ? i : last, -1);
  const messageBox = (
    <textarea ref={box} value={draft} onClick={() => setComposing(true)} onChange={e => { edits.current++; typed.current = true; if (!e.target.value.trim()) setSpoken(false); setDraft(e.target.value.slice(0, 4000)); }} rows={small ? 1 : 3} wrap={small ? "off" : undefined} disabled={!enabled || openingMain || current?.main_at_capacity}
      onKeyDown={e => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); void send(draft); } }}
      placeholder={!status ? "" : !enabled ? "Copilot Lab is off" : openingMain ? "Opening conversation…" : current?.main_day ? "Message Main chat…" : "Ask, challenge, or ask for a plan…"} aria-label="Message"
      className={cn("block w-full resize-none bg-transparent px-3 text-base", small ? "min-h-[2.625rem] min-w-0 flex-1 py-2" : "min-h-[4.75rem] pb-1 pt-2.5", " leading-relaxed text-foreground outline-none placeholder:text-muted-foreground disabled:opacity-50 sm:text-sm")} />
  );
  const sendButton = busy
    ? <button type="button" onClick={() => abort.current?.abort()} className="min-h-11 rounded-lg border px-4 text-sm md:min-h-9">Stop</button>
    : <button type="submit" disabled={!enabled || attaching?.state === "busy" || (!draft.trim() && !attached.length)} className={cn("min-h-11 rounded-lg bg-primary px-4 text-sm font-medium text-primary-foreground disabled:opacity-40 md:min-h-9", small && "max-md:hidden")}>Send</button>;
  const attachButton = (
    <button type="button" aria-label="Attach a screenshot" title="Attach a screenshot (up to 2)" data-testid="copilot-attach"
      onClick={() => picker.current?.click()} disabled={!enabled || busy || attaching?.state === "busy" || attached.length >= MAX_IMAGES}
      className="flex min-h-11 min-w-11 shrink-0 items-center justify-center rounded-lg text-muted-foreground hover:bg-secondary hover:text-foreground disabled:opacity-40 md:min-h-9 md:min-w-9">
      {attaching?.state === "busy" ? <Loader2 className="h-[18px] w-[18px] animate-spin" /> : <ImagePlus className="h-[18px] w-[18px]" />}
    </button>
  );
  const pickerInput = (
    <input ref={picker} type="file" accept="image/*" multiple hidden aria-label="Screenshot file" data-testid="copilot-image-input"
      onChange={e => { void attach([...(e.target.files ?? [])]); e.target.value = ""; }} />
  );
  // The answer being read stops the moment the mic is pressed, before it starts listening.
  // On the desk it is round, the main button on a phone.
  const mic = (
    <span onPointerDownCapture={speak.stop} onKeyDownCapture={speak.stop} className={cn("contents", TOOL, desk
      && "max-md:[&>button]:h-12 max-md:[&>button]:w-12 max-md:[&>button]:rounded-full max-md:[&>button[aria-pressed=false]]:border-primary/50 max-md:[&>button[aria-pressed=false]]:text-primary")}>
      {voice.button}
    </span>
  );
  // The desk's next steps from the thread's state, two to five of them; each sends one turn, fills the box or opens the menu.
  const planned = messages.some(m => m.proposals?.some(p => p.kind === "trade_plan"));
  const lastMessage = messages[messages.length - 1];
  const moreReady = !busy && lastMessage?.role === "assistant" && !!lastMessage.content.trim();
  // The cockpit's three asks lead, each one turn in this conversation about its symbol (or across everything).
  const about = symbol || null;
  // As chips only on an empty conversation (the calm pass); once there is an answer they wait in the thread's ⋯ menu
  // (Next steps), where Close with a lesson already lives.
  const holding = !!about && !!desk?.held?.split(" ").includes(about);
  const offered: (Suggestion | false | null | undefined | "")[] = !desk || !enabled ? [] : [
    holding && { label: "Cut or hold?", title: "One copilot turn: your position against its cut line and your plan's exit",
      run: () => void send(`${about}: cut or hold?`) },
    { label: "Why is it moving?", title: "One copilot turn: what is moving the price today, from read-only evidence",
      run: () => void send(about ? `Why is ${about} moving today?` : "Why is the market moving today?") },
    { label: "What changed since I looked?", title: "One copilot turn: what changed since this conversation was last discussed",
      run: () => void send(current && messages.length > 0 ? WHAT_CHANGED : about ? `What changed on ${about} today?` : "What changed today across my positions and watches?") },
    { label: "What does my plan say?", title: "One copilot turn: the saved plan's entry, invalidation and time stop against where price is now",
      run: () => void send(about ? `What does my plan say on ${about}, against where it is now?` : "What do my plans say, against where each is now?") },
    planned && { label: "Size it", title: "Put a sizing question in the box, unsent: you add the dollars at risk",
      run: () => fill("Size it: with this plan's entry and invalidation, how many shares or contracts keep the loss at the invalidation to $") },
    moreReady && { label: "More", title: "One copilot turn: the full reasoning behind the last answer",
      run: () => void send("More: the full reasoning behind that answer.") },
    current && symbol && { label: "Look at my chart", title: `Send today's ${symbol} chart from the centre and ask what the copilot sees`,
      run: () => void lookAtChart(deskChart) },
    !current?.main_day && current?.status === "open" && messages.length > 0 && { label: "Close with a lesson", title: "Write the one-line lesson, then close the thread",
      run: () => { setMenu(true); window.setTimeout(() => lesson.current?.focus(), 0); } },
  ];
  // The three asks, then at most two of the thread's own next steps (the thread menu keeps Close with a lesson); Cut or
  // hold? leads them on a ticker he holds and takes no one's place.
  const steps = offered.filter((item): item is Suggestion => !!item).slice(0, holding ? 6 : 5);
  const streamingLast = last?.role === "assistant" && !last.metrics && !last.error;
  const suggestions = messages.length > 0 ? [] : steps;
  const nextSteps = messages.length > 0 ? steps.filter(item => item.label !== "Close with a lesson") : [];
  const handoffPending = busy || attaching?.state === "busy" || saveState?.state === "saving" || (!current && messages.length > 0);
  const library = owner && identifier && enabled && !panel && <ResearchLibrary key={identifier} owner={identifier}
    loaded={reviewSubject && !handoffPending && saveState?.state !== "error" ?
      { ...reviewSubject, passages: () => passages(messages) } : undefined}
    onRevisit={handoffPending || saveState?.state === "error" ? undefined : id => { if (current?.id !== id) void resume(id, undefined, link); }} />;
  return (
    <div className={panel ? "space-y-2 p-2 text-sm" : "space-y-3"} ref={root} data-testid={panel ? "copilot-panel" : undefined}>
      {panel && (
        <div className="flex flex-wrap items-center gap-2">
          <h2 className="text-sm font-semibold text-foreground">Copilot · {symbol}</h2>
          {saving}
          <span className="ml-auto flex items-center gap-1">
            <button type="button" onClick={() => { if (!busy) { setKept(null); fresh(pageSymbol || symbol); } }} disabled={busy || (!messages.length && !current)}
              title="Leave this conversation saved and start fresh" className="min-h-11 rounded border px-2 py-0.5 text-xs text-muted-foreground hover:text-foreground disabled:opacity-40 sm:min-h-0">New</button>
            {!pageSymbol ? <Link href={current ? `/copilot-lab?investigation=${current.id}` : "/copilot-lab"}
              className="inline-flex min-h-11 items-center rounded border px-2 py-0.5 text-xs text-muted-foreground hover:text-foreground sm:min-h-0">Open in lab</Link>
            : handoffPending ? <button type="button" disabled title="The conversation must finish saving before it can open in Desk."
              className="min-h-11 rounded border px-2 py-0.5 text-xs text-muted-foreground opacity-50 sm:min-h-0">Continue in Desk</button>
            : <Link href={current ? `/copilot-lab?thread=${encodeURIComponent(current.id)}` : `/copilot-lab?symbol=${encodeURIComponent(symbol)}`}
              onClick={() => {
                // Transfer the current unsent editor, including pristine chart context, to the ordinary Desk entry.
                if (draft.trim() || attached.length) storeDraft(keyFor(symbol, current?.id), { ...draftSnapshot(), typed: true });
              }}
              className="inline-flex min-h-11 items-center rounded border px-2 py-0.5 text-xs text-muted-foreground hover:text-foreground sm:min-h-0">Continue in Desk</Link>}
            {onClose && <button type="button" onClick={onClose} aria-label="Close copilot" className="inline-flex min-h-11 items-center rounded border px-1.5 text-muted-foreground hover:text-foreground sm:min-h-0"><X size={14} /></button>}
          </span>
        </div>
      )}
      {desk ? (
        // The desk: one quiet line (what answers, what data), then New and the thread's menu.
        <div className="flex items-center gap-2">
          <StatusLine quiet status={status} error={statusError} model={model} onModel={next => { setModel(next); rememberModel(next); }} />
          <span className="ml-auto flex shrink-0 items-center gap-1 text-[11px] text-muted-foreground">
            {saveState?.state !== "error" && saving}
            {library}
            {current?.status === "closed" && <span>Closed</span>}
            <button type="button" onClick={() => startNew()} disabled={busy || (!messages.length && !current)} title="Leave this conversation saved and start a new one"
              className="min-h-11 rounded px-2 hover:text-foreground disabled:opacity-40 sm:min-h-7">New</button>
            {current && !current.main_day && (
              <div ref={menuBox} className="relative">
                <button type="button" onClick={() => setMenu(open => !open)} aria-expanded={menu} aria-haspopup="true" aria-label="Thread actions"
                  className="flex min-h-11 min-w-11 items-center justify-center rounded hover:text-foreground sm:min-h-7 sm:min-w-7">
                  <MoreHorizontal size={16} />
                </button>
                {menu && (
                  <div role="group" aria-label="Thread actions" className="absolute right-0 top-full z-20 mt-1 w-72 max-w-[calc(100vw-2rem)] space-y-2 rounded border bg-card p-2 text-xs shadow-lg">
                    <input ref={lesson} value={conclusion} onChange={e => setConclusion(e.target.value.slice(0, 280))} disabled={busy}
                      onKeyDown={e => {
                        if (e.key !== "Enter") return;
                        e.preventDefault();
                        if ((conclusion.trim() || null) !== current.conclusion) void persist({ conclusion: conclusion.trim() || null });
                        setMenu(false);
                      }}
                      placeholder="One-line conclusion or lesson" aria-label="Conclusion"
                      className="w-full rounded border bg-background px-2 py-1 text-base text-foreground sm:text-xs" />
                    <div className="flex justify-end gap-1.5">
                      <button type="button" disabled={busy || (conclusion.trim() || null) === current.conclusion}
                        onClick={() => { void persist({ conclusion: conclusion.trim() || null }); setMenu(false); }}
                        className="min-h-11 rounded border px-2 text-muted-foreground hover:text-foreground disabled:opacity-40 sm:min-h-7">Save</button>
                      <button type="button" disabled={busy}
                        onClick={() => { void persist({ status: current.status === "open" ? "closed" : "open", conclusion: conclusion.trim() || null }); setMenu(false); }}
                        className="min-h-11 rounded border px-2 text-foreground hover:bg-muted disabled:opacity-40 sm:min-h-7">{current.status === "open" ? "Close thread" : "Reopen"}</button>
                    </div>
                    {desk?.planDone && (
                      <MarkPlanDone investigationId={current.id} symbol={desk.planDone.symbol} onDone={() => { setMenu(false); desk.planDone?.done(); }} />
                    )}
                    {nextSteps.length > 0 && (
                      <div role="group" aria-label="Next steps" className="flex flex-wrap gap-1.5 border-t pt-2">
                        {nextSteps.map(item => (
                          <button key={item.label} type="button" disabled={busy} title={item.title} onClick={() => { setMenu(false); item.run(); }}
                            className="min-h-11 rounded-full border px-2.5 text-muted-foreground hover:text-foreground disabled:opacity-40 sm:min-h-7">{item.label}</button>
                        ))}
                      </div>
                    )}
                  </div>
                )}
              </div>
            )}
          </span>
        </div>
      ) : (
        <StatusLine status={status} error={statusError} model={model} onModel={next => { setModel(next); rememberModel(next); }} />
      )}
      {/* A failed save says so on its own line, where a long message can wrap. */}
      {desk && saveState?.state === "error" && saving}
      {current?.main_day && messages.length > current.message_count && saveState?.state === "error" && <button type="button" className="text-sm underline" onClick={() => { if (!persisting.current) void persist(); }}>Retry saving this exchange</button>}
      {openingMain && saveState?.state === "error" && <button type="button" className="text-sm underline" onClick={() => window.location.reload()}>Retry opening chat</button>}
      {current?.main_at_capacity && <a className="text-sm underline" href="/copilot-lab">This conversation is full. Continue in today’s Main chat →</a>}
      {offer && engaged && pageSymbol && (
        <div role="status" aria-label="Symbol changed" className="flex flex-wrap items-center gap-2 rounded border border-amber-500/30 bg-amber-500/5 p-2 text-xs">
          <span className="text-foreground">The page is now on {pageSymbol}; this conversation is about {symbol}.</span>
          <button type="button" disabled={busy} onClick={() => { setKept(null); void follow(pageSymbol); }}
            className="min-h-11 rounded border px-2 py-0.5 hover:text-foreground disabled:opacity-40 sm:min-h-0">Switch to {pageSymbol}</button>
          <button type="button" onClick={() => setKept(pageSymbol)}
            className="min-h-11 rounded border px-2 py-0.5 text-muted-foreground hover:text-foreground sm:min-h-0">Keep {symbol}</button>
          {busy && <span className="text-muted-foreground">after this answer</span>}
        </div>
      )}
      {!panel && !desk && <div className="flex flex-wrap items-center gap-2">
        <label className="flex items-center gap-2 text-sm text-muted-foreground">
          Symbol
          <input value={symbol} onChange={e => changeScope(e.target.value.toUpperCase().replace(/[^A-Z0-9.\-]/g, "").slice(0, 10))}
            className="w-24 rounded border bg-background px-2 py-1 text-base uppercase text-foreground sm:text-sm" aria-label="Investigation symbol" />
        </label>
        <button type="button" onClick={() => startNew()} disabled={busy || (!messages.length && !current)}
          className="min-h-11 rounded border px-2 py-1 text-xs text-muted-foreground hover:text-foreground disabled:opacity-40 sm:min-h-0">New investigation</button>
        {library}
        {saving}
      </div>}

      {!panel && !desk && recent.length > 0 && (
        <nav aria-label="Recent investigations" className="flex flex-wrap items-center gap-1.5 text-xs">
          <span className="text-muted-foreground">Recent</span>
          {recent.map(item => (
            <button key={item.id} type="button" onClick={() => void resume(item.id)} disabled={busy}
              aria-current={item.id === current?.id ? "true" : undefined}
              className={cn("min-h-11 max-w-[16rem] truncate rounded border px-2 py-0.5 text-left disabled:opacity-40 sm:min-h-0",
                item.id === current?.id ? "border-primary/60 text-foreground" : "text-muted-foreground hover:text-foreground")}
              title={`${item.title}${item.conclusion ? ` — ${item.conclusion}` : ""} · ${shortTime(item.updated_at)}`}>
              {item.symbol ? `${item.symbol} · ` : ""}{item.source === "research_job" ? "research · " : item.source === "jo" ? "Jo · " : ""}{item.status === "closed" ? "closed · " : ""}{item.title}
            </button>
          ))}
        </nav>
      )}

      {panel && strip?.({ busy, start: begin, open: id => { setKept(null); void resume(id); } })}

      {current && !desk && (
        <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
          <span className={cn("rounded px-1.5 py-0.5", current.status === "open" ? "bg-emerald-500/10 text-emerald-300" : "bg-muted")}>{current.status}</span>
          <input value={conclusion} onChange={e => setConclusion(e.target.value.slice(0, 280))} disabled={busy}
            onBlur={() => { if ((conclusion.trim() || null) !== current.conclusion) void persist({ conclusion: conclusion.trim() || null }); }}
            onKeyDown={e => { if (e.key === "Enter") e.currentTarget.blur(); }}
            placeholder="One-line conclusion (optional)" aria-label="Conclusion"
            className="min-w-[12rem] flex-1 rounded border bg-background px-2 py-1 text-base text-foreground sm:text-xs" />
          <button type="button" disabled={busy} onClick={() => void persist({ status: current.status === "open" ? "closed" : "open" })}
            className="min-h-11 rounded border px-2 py-1 hover:text-foreground disabled:opacity-40 sm:min-h-0">{current.status === "open" ? "Close" : "Reopen"}</button>
          {messages.length > 0 && (
            <button type="button" disabled={busy || !enabled} onClick={() => void send(WHAT_CHANGED)}
              title="One copilot turn: what changed since this investigation was last discussed"
              className="min-h-11 rounded border px-2 py-1 hover:text-foreground disabled:opacity-40 sm:min-h-0">What changed?</button>
          )}
        </div>
      )}
      {/* The desk keeps Research deeper after the conversation, beside the next step, not above the question. */}
      {!desk && research}

      {current && !desk && <LinkedActivity key={`linked-${current.id}`} investigationId={current.id} refreshKey={linkedKey} />}

      {current?.findings && <FindingsView findings={current.findings} source={current.source} createdAt={current.created_at} />}

      {!panel && home && enabled && !current && !messages.length && home({
        // Across everything: no symbol, so the saved conversation has none either.
        ask: prompt => { if (!busy) { setSymbol(""); void send(prompt, ""); } },
        open: id => void resume(id),
        home: startNew,
      })}

      <div className={panel ? "space-y-4 py-1" : "space-y-5 py-2"} aria-live="polite">
        {/* The day read: after the close, a few lines on his day above the day's conversation or none. */}
        {desk && !panel && enabled && (!current || current.main_day) && !openingMain && !scoping && (
          <DayRead render={text => <Answer text={text} />}
            onAskMore={(text, at, facts) => fill(`Context: the desk's read of my day${at ? ` at ${at} ET` : ""}:\n${text}\n\nThe day report's facts it was written from:\n${facts}\n\n`)} />
        )}
        {/* The desk read: a selected ticker with no conversation open gets a few lines without his typing. */}
        {desk && !panel && enabled && symbol && !current && !messages.length && !openingMain && !scoping && (
          <DeskRead symbol={symbol} render={text => <Answer text={text} />}
            onAskMore={(text, at) => fill(`Context: the desk's read of ${symbol}${at ? ` at ${at} ET` : ""}:\n${text}\n\n`)} />
        )}
        {!messages.length && !current?.findings && !openingMain && rightNow}
        {!messages.length && !current?.findings && !openingMain && !rightNow && (
          <p className="text-sm text-muted-foreground">
            {current?.main_day ? "What’s on your mind today?" : <>Ask about an opportunity, push back on the read, then ask for a plan. Try: “{symbol || "NBIS"} looks like it might recover. Is the whole group confirming?”</>}
          </p>
        )}
        {messages.map((message, i) => message.role === "user" ? (
          <div key={i} data-turn={i === messages.map(m => m.role).lastIndexOf("user") ? "latest" : undefined} className={cn("ml-auto scroll-mt-10 w-fit whitespace-pre-wrap rounded-xl rounded-br-sm bg-secondary px-3 py-2 text-sm text-foreground", desk ? "max-w-[60ch]" : "max-w-[85%]")}>
            {message.images?.length ? (
              <span className="mb-1.5 flex flex-wrap justify-end gap-1.5">
                {/* eslint-disable-next-line @next/next/no-img-element -- a local object URL */}
                {message.images.map((src, j) => <img key={j} src={src} alt="Shared screenshot" className="max-h-32 rounded border" />)}
              </span>
            ) : null}
            {current ? visibleQuestion(message.content, current.id) : message.content}
          </div>
        ) : (
          <div key={i} className={desk ? "max-w-[60ch]" : "max-w-[95%]"}
            ref={i === messages.length - 1 ? answerStart : null}>
            {message.content && !(busy && i === messages.length - 1 && verdictPending(message.content)) ? <Answer key={current?.id} text={message.content} original={message.original_wording} claims={message.error ? undefined : message.claims}
              onPushBack={busy && i === messages.length - 1 ? undefined : line => fill(pushBackText(line))} /> : !message.error && !message.metrics && busy && i === messages.length - 1 && (
              message.streaming ? <>
                {message.tools?.map(t => t.name === "owner_context" && t.fact?.startsWith(SEPARATE_READINGS)
                  ? <SnapshotNote key={t.id} text={t.fact} /> : null)}
                <p className="whitespace-pre-wrap break-words text-sm leading-relaxed" aria-label="Writing answer">{message.streaming}</p>
              </> : <>
                <p className="text-sm italic text-muted-foreground" aria-label="Progress">{message.progress || waiting(message.tools ?? [])}</p>
                {/* Until the answer's first text: each read's fact as it lands, built by the server from the result itself. */}
                {!message.content && (message.tools ?? []).filter(t => t.status === "ok" && t.fact).map(t => (
                  <p key={t.id} data-testid="copilot-progress-fact" className="mt-0.5 break-words text-xs text-muted-foreground">{t.name === "owner_context" && t.fact ? datedReadings(t.fact) : t.fact}</p>
                ))}
              </>
            )}
            {replyPreview && !busy && !message.error && message.metrics && i === messages.length - 1 &&
              symbol === link?.symbol && replyPreview(message.content, draft || attached.length || attaching || voice.listening ? null : fill)}
            {cutOff(message, i) ? (
              // Cut off before it finished (a restart, a dropped connection, a sleeping tab): a quiet line and the question again.
              <p data-testid="copilot-interrupted" className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 text-sm text-muted-foreground">
                {message.error?.code === "stopped" ? "Stopped." : "This answer was interrupted."}
                {askAgain(i) && <button type="button" disabled={!enabled} onClick={() => void send(askAgain(i)!, symbol, [])}
                  className="inline-flex min-h-11 items-center rounded-md border px-2.5 text-xs text-muted-foreground hover:bg-secondary hover:text-foreground disabled:opacity-40 sm:min-h-8">Ask again</button>}
              </p>
            ) : message.error && <p role="alert" className="mt-1 text-sm text-rose-300">{message.error.message}</p>}
            {(message.tools ?? []).filter(t => t.lessons).slice(-1).map(t => <ExitLessons key={t.id} lessons={t.lessons!} />)}
            {(message.tools ?? []).filter(t => t.long_holds).slice(-1).map(t => <LongHolds key={t.id} holds={t.long_holds!} />)}
            {(!current?.main_day || i < current.message_count) && message.proposals?.map(proposal => proposal.kind === "trade_plan" && current?.main_day ? (
              <button key={proposal.id} type="button" disabled={busy} className="my-2 block min-h-11 max-w-full rounded-md border border-primary/30 bg-card px-3 py-2 text-left text-sm hover:bg-secondary disabled:opacity-50"
                onClick={() => { const selected = ++selection.current; void mainPlanThread(current.id, proposal.id)
                  .then(plan => {
                    if (selected !== selection.current) return;
                    open(plan);
                    // The saved references do not contain premiums/level history. Retain the live tools in this tab.
                    if (message.tools?.length) setMessages(list => list.map(m => m.plan_context ? { ...m, tools: message.tools } : m));
                  })
                  .catch(() => { if (selected === selection.current) setSaveState({ state: "error", message: "Could not open that plan thread. Try again." }); }); }}>
                <span className="block font-medium text-foreground">Review {proposal.symbol} plan in its own thread →</span>
                <span className="mt-0.5 block text-xs text-muted-foreground">{tradePlanLine(proposal)}</span>
              </button>
            ) : proposal.kind === "desk_action" ? (
              <DeskActionCard key={proposal.id} proposal={proposal} onOutcome={outcome => recordOutcome(proposal.id, outcome)} />
            ) : proposal.kind === "paper_order" ? (
              <PaperOrderCard key={proposal.id} proposal={proposal} onOutcome={outcome => recordOutcome(proposal.id, outcome)} />
            ) : proposal.kind === "trade_plan" ? (
              <TradePlanCard key={proposal.id} plan={proposal} investigationId={current?.id ?? null} origin={origin} drawn={drawn}
                history={historyFor(message.tools ?? [], proposal)} candidates={candidatesFor(message.tools ?? [], proposal)}
                alertsSupported={status?.enabled === true && !!status.capabilities?.copilot_alerts} onDone={() => setLinkedKey(key => key + 1)}
                onOutcome={outcome => recordOutcome(proposal.id, outcome)} />
            ) : (
              <ProposalCard key={proposal.id} proposal={proposal} investigationId={current?.id ?? null}
                alertsSupported={status?.enabled === true && !!status.capabilities?.copilot_alerts} onDone={() => setLinkedKey(key => key + 1)}
                onOutcome={outcome => recordOutcome(proposal.id, outcome)} />
            ))}
            {!message.error && (message.claims || i < (current?.message_count ?? 0)) && <PassageSources message={message} />}
            <Sources tools={message.tools ?? []} metrics={message.metrics} />
            {/* On the desk, one row under an answer: the rating as two small icons and, under the last one, Research deeper. */}
            {message.content && !message.plan_context && (!current?.main_day || i < current.message_count) && !(busy && i === messages.length - 1) && <RateAnswer ask={i === messages.length - 1} rating={message.rating} onRate={next => rateAnswer(i, next)} small={!!desk}>
              {desk && i === lastRated && deepRead}{desk && i === lastRated && research}
            </RateAnswer>}
          </div>
        ))}
        {owner && identifier && current?.source === "copilot" && !current.main_day && (
          <ResearchReview key={JSON.stringify([identifier, current.id])} notebook={JSON.stringify([identifier, current.id])}
            subject={reviewSubject} messages={messages} conclusion={current.conclusion} busy={busy || saveState?.state === "saving"} />
        )}
        {reviewSubject && (
          <PastReviews key={JSON.stringify(reviewSubject)} subject={reviewSubject} messages={messages} draft={draft} busy={busy} />
        )}
        <div ref={end} />
      </div>

      {/* On the desk the box stays in reach while the conversation scrolls; a phone keeps it above the tab bar. */}
      <div ref={composer} onFocus={e => { if ((e.target as HTMLElement) === box.current) setComposing(true); }}
        onBlur={e => { if (e.relatedTarget && !e.currentTarget.contains(e.relatedTarget)) setComposing(false); }}
        data-composer className={cn("space-y-1", panel && "sticky bottom-0 bg-card py-1",
        desk && "sticky bottom-[calc(4.5rem+env(safe-area-inset-bottom))] z-10 bg-background py-2 md:bottom-0")}>
      {/* With the message box, which stays in view: under the answer it would be off screen while the first line is held. */}
      {busy && streamingLast && (
        <p role="status" className="w-fit rounded border border-amber-500/40 bg-background px-2 py-1 text-xs font-medium text-amber-800 dark:text-amber-200">
          Draft · Answer may change
        </p>
      )}
      {voice.banner}
      {(attached.length > 0 || attaching) && (
        <div className="flex flex-wrap items-center gap-2" aria-label="Attached screenshots">
          {attached.map(shot => (
            <span key={shot.id} className="relative">
              {/* eslint-disable-next-line @next/next/no-img-element -- a local object URL or the private API */}
              <img src={shot.url} alt="Attached screenshot" className="h-14 w-auto max-w-[8rem] rounded border object-cover" />
              <button type="button" onClick={() => setAttached(list => list.filter(a => a.id !== shot.id))} disabled={busy}
                aria-label="Remove screenshot" className="absolute -right-2 -top-2 flex h-6 w-6 items-center justify-center rounded-full border bg-background text-muted-foreground hover:text-foreground">
                <X size={12} />
              </button>
            </span>
          ))}
          {attaching?.state === "busy" && <span className="text-xs text-muted-foreground">Attaching…</span>}
          {attaching?.state === "error" && <span role="alert" className="text-xs text-rose-300">{attaching.message}</span>}
        </div>
      )}
      {/* No answer to sit under yet (a job queued from an earlier one still shows its status here). */}
      {desk && lastRated < 0 && (deepRead || research) && <div className="flex flex-wrap items-center gap-x-1">{deepRead}{research}</div>}
      {look && (
        <button type="button" onClick={() => void lookAtChart()} data-testid="copilot-look"
          disabled={!enabled || busy || attaching?.state === "busy" || (!!pageSymbol && symbol !== pageSymbol)}
          title={pageSymbol && symbol !== pageSymbol ? `This conversation is about ${symbol}; the chart shows ${pageSymbol}.` : "Send the chart as you see it, with your levels, and ask what the copilot sees"}
          className="inline-flex min-h-11 items-center gap-1.5 rounded border px-2.5 text-xs text-muted-foreground hover:text-foreground disabled:opacity-40 sm:min-h-0 sm:py-1">
          <Eye size={14} /> Look at my chart
        </button>
      )}
      {suggestions.length > 0 && (
        <div role="group" aria-label="Suggestions" className="-mx-1 flex gap-1.5 overflow-x-auto px-1 [scrollbar-width:none] max-md:pr-8 max-md:[mask-image:linear-gradient(to_right,black_calc(100%-2.5rem),transparent)]">
          {suggestions.map(item => (
            <button key={item.label} type="button" onClick={item.run} disabled={busy} title={item.title}
              className="min-h-11 shrink-0 rounded-full border px-3 text-xs text-muted-foreground hover:border-primary/50 hover:text-foreground disabled:opacity-40 md:min-h-7">
              {item.label}
            </button>
          ))}
        </div>
      )}
      {/* One box: (on the desk, what the conversation is about,) the text, then a toolbar inside it. Idle, what it is about
          takes its own slim row, so the text and Send keep the width (a 1280 px desk had cut both to a sliver). The text area gets the
          full width at every size, even in a narrow dock; a phone desk keeps attach and read-aloud behind "+". */}
      {lookOnSend.current && !look && <p className="text-xs text-muted-foreground">Your chart context is in the draft. Send from Charts to include its image.</p>}
      <form onSubmit={e => { e.preventDefault(); void send(draft); }}
        className={cn("rounded-xl border bg-background transition-colors focus-within:border-primary/50", small && "flex flex-wrap items-center")}>
        {desk && !current?.main_day && (
            <div className={cn("flex min-h-7 items-center px-2 text-xs", small ? cn("basis-full pt-1", !symbol && !scoping && "max-md:hidden") : "pt-1.5")}>
              {symbol ? (
                <span className="inline-flex items-center gap-0.5 rounded-full bg-muted py-0.5 pl-2 pr-0.5 text-foreground" data-testid="copilot-scope">
                  About {symbol}
                  <button type="button" onClick={() => changeScope("")} disabled={busy} aria-label="Ask across everything"
                    title={`Ask across everything, not just ${symbol}`}
                    className="relative inline-flex h-6 w-6 items-center justify-center rounded-full text-muted-foreground after:absolute after:-inset-2.5 after:content-[''] hover:text-foreground disabled:opacity-40 sm:after:hidden">
                    <X size={12} />
                  </button>
                </span>
              ) : scoping ? (
                <input autoFocus aria-label="Investigation symbol" placeholder="Symbol" disabled={busy}
                  onBlur={e => { changeScope(e.target.value); setScoping(false); }}
                  onKeyDown={e => { if (e.key === "Enter") { e.preventDefault(); box.current?.focus(); } if (e.key === "Escape") { e.currentTarget.value = ""; setScoping(false); } }}
                  onChange={e => { e.target.value = e.target.value.toUpperCase().replace(/[^A-Z0-9.\-]/g, "").slice(0, 10); }}
                  className="w-24 rounded border bg-background px-2 py-0.5 text-base uppercase text-foreground sm:text-xs" />
              ) : (
                <button type="button" onClick={() => setScoping(true)} disabled={busy} data-testid="copilot-scope"
                  className="rounded-full px-1 text-muted-foreground hover:text-foreground disabled:opacity-40">Across everything · add a symbol</button>
              )}
            </div>
        )}
        {messageBox}
        <div className={cn("flex items-center gap-1 px-1.5", small ? "shrink-0" : "pb-1.5")}>
          {desk && (
            <button type="button" onClick={() => setTray(open => !open)} aria-expanded={tray} aria-label="More: attach, read aloud"
              className="flex min-h-11 min-w-11 items-center justify-center rounded-lg text-muted-foreground hover:bg-secondary hover:text-foreground md:hidden">
              <Plus className={cn("h-5 w-5 transition-transform", tray && "rotate-45")} />
            </button>
          )}
          {/* While an answer is read aloud its Stop stays in view on a phone. */}
          <span className={cn("items-center gap-1", desk ? cn("md:flex", tray ? "flex" : "hidden") : "flex")}>{attachButton}</span>
          <span className={cn("items-center", TOOL, desk ? cn("md:flex", tray || speak.speaking ? "flex" : "hidden") : "flex")}>{speak.button}</span>
          <span className="flex-1" />
          {mic}
          {sendButton}
        </div>
        {pickerInput}
      </form>
      {desk && !small && <p className="px-1 text-[11px] text-muted-foreground">Research on read-only evidence. No orders: a plan, watch or revisit exists only once you confirm it.</p>}
      {(voice.available || speak.available) && !small && (
        <div className="flex flex-wrap items-center justify-between gap-x-3">
          {spoken ? <span role="status" className="text-xs text-foreground">Heard you. Review the message, then Send.</span> : <span />}
          <span className={cn("flex flex-wrap items-center gap-x-3", desk && !tray && "max-md:hidden")}>{voice.setting}{speak.setting}</span>
        </div>
      )}
      </div>
    </div>
  );
}

/** Memoized: the page around it (Charts' refreshes) re-renders the conversation only when its props change. */
export default memo(CopilotPanel);
