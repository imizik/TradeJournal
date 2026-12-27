"use client";

import { startTransition, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import {
  AlertCircle,
  CheckCircle2,
  ChevronDown,
  Clock3,
  Database,
  History,
  Hourglass,
  Loader2,
  Play,
  RefreshCw,
  RotateCcw,
  Settings2,
  X,
} from "lucide-react";
import { api, SyncJob, SyncRun, SyncSummary } from "@/lib/api";
import { timeET } from "@/lib/format";

type EnrichRange = "day" | "week" | "month" | "all";
type Tab = "jobs" | "history" | "advanced";

const ENRICHMENT_JOBS = new Set(["polygon_enrich", "alpaca_enrich", "trade_path"]);

function fmtRelative(value: string | null | undefined) {
  if (!value) return "Never synced";
  const diff = Date.now() - new Date(value).getTime();
  if (diff < 60_000) return "Synced just now";
  if (diff < 3_600_000) return `Synced ${Math.max(1, Math.round(diff / 60_000))}m ago`;
  if (diff < 86_400_000) return `Synced ${Math.round(diff / 3_600_000)}h ago`;
  return `Synced ${Math.round(diff / 86_400_000)}d ago`;
}

function fmtTime(value: string | null | undefined) {
  if (!value) return "-";
  return timeET(value);
}

function fmtDuration(seconds: number | null) {
  if (seconds == null) return "-";
  if (seconds < 60) return `${Math.round(seconds)}s`;
  return `${Math.round(seconds / 60)}m`;
}

function fmtRemaining(seconds: number) {
  if (seconds < 60) return `~${Math.max(1, Math.round(seconds))}s left`;
  if (seconds < 3600) return `~${Math.max(1, Math.round(seconds / 60))}m left`;
  return `~${(seconds / 3600).toFixed(seconds < 7200 ? 1 : 0)}h left`;
}

function unitLabel(unit: string, count: number) {
  const normalized = unit || "item";
  return count === 1 ? normalized : `${normalized}s`;
}

function activeWaitSeconds(job: SyncJob, now = Date.now()) {
  if (job.phase !== "waiting_api" || !job.wait_until) return null;
  const remaining = Math.ceil((new Date(job.wait_until).getTime() - now) / 1000);
  return remaining > 0 ? remaining : null;
}

function estimatedSecondsLeft(job: SyncJob, now = Date.now()) {
  if (!job.running || !job.started_at || job.done <= 0 || job.done >= job.total) return null;
  const elapsed = (now - new Date(job.started_at).getTime()) / 1000;
  if (!Number.isFinite(elapsed) || elapsed < 8) return null;
  const seconds = (job.total - job.done) / (job.done / elapsed);
  return Number.isFinite(seconds) && seconds > 0 ? seconds : null;
}

function waitDescription(job: SyncJob) {
  const provider = job.wait_provider ?? job.api_provider ?? "Data provider";
  if (job.wait_reason === "provider_429") return `${provider} asked us to slow down (HTTP 429).`;
  if (job.wait_reason === "network_retry") return `${provider} request failed; waiting before a safe retry.`;
  return `Pacing requests to stay inside the ${provider} API limit.`;
}

function statusClass(status: string) {
  if (status === "running" || status === "queued") return "border-border bg-secondary text-foreground";
  if (status === "waiting_api") return "border-amber-500/30 bg-amber-500/10 text-amber-200";
  if (status === "succeeded") return "border-emerald-500/30 bg-emerald-500/10 text-emerald-300";
  if (status === "failed") return "border-red-500/30 bg-red-500/10 text-red-300";
  return "border-border bg-secondary text-muted-foreground";
}

function StatusBadge({ status }: { status: string }) {
  return (
    <span className={`rounded-full border px-2 py-0.5 text-[11px] font-medium capitalize ${statusClass(status)}`}>
      {status === "succeeded" ? "success" : status === "waiting_api" ? "API wait" : status}
    </span>
  );
}

function SyncStatusIndicator({ summary }: { summary: SyncSummary | null }) {
  if (!summary) {
    return (
      <span className="hidden items-center gap-1.5 rounded border border-border px-2.5 py-1.5 text-xs text-muted-foreground sm:inline-flex">
        <Clock3 className="h-3.5 w-3.5" />
        Checking sync
      </span>
    );
  }

  if (summary.errors_count > 0 && !summary.running) {
    return (
      <span className="hidden items-center gap-1.5 rounded border border-red-500/30 bg-red-500/10 px-2.5 py-1.5 text-xs text-red-300 sm:inline-flex">
        <AlertCircle className="h-3.5 w-3.5" />
        {summary.errors_count} sync error{summary.errors_count === 1 ? "" : "s"}
      </span>
    );
  }

  if (summary.running && summary.active_job) {
    const job = summary.active_job;
    const waitSeconds = activeWaitSeconds(job);
    const pct = job.total > 0 ? Math.min(100, Math.round((job.done / job.total) * 100)) : null;
    if (waitSeconds != null) {
      return (
        <span className="hidden max-w-[360px] items-center gap-1.5 rounded border border-amber-500/30 bg-amber-500/10 px-2.5 py-1.5 text-xs text-amber-200 sm:inline-flex">
          <Hourglass className="h-3.5 w-3.5" />
          <span className="truncate">{job.wait_provider ?? "API"} pacing · next request in {waitSeconds}s</span>
        </span>
      );
    }
    return (
      <span className="hidden max-w-[320px] items-center gap-1.5 rounded border border-border bg-secondary px-2.5 py-1.5 text-xs text-foreground sm:inline-flex">
        <Loader2 className="h-3.5 w-3.5 animate-spin" />
        <span className="truncate">{job.label}{pct == null ? "" : ` · ${pct}%`}</span>
      </span>
    );
  }

  return (
    <span className="hidden items-center gap-1.5 rounded border border-border px-2.5 py-1.5 text-xs text-muted-foreground sm:inline-flex">
      {summary.last_success_at
        ? <CheckCircle2 className="h-3.5 w-3.5 text-emerald-400" />
        : <Clock3 className="h-3.5 w-3.5" />}
      {fmtRelative(summary.last_success_at)}
    </span>
  );
}

export default function DashboardActions() {
  const router = useRouter();
  const [open, setOpen] = useState(false);
  const [initialJob, setInitialJob] = useState<string | null>(null);
  const search = useSearchParams();
  const [summary, setSummary] = useState<SyncSummary | null>(null);
  const pollRef = useRef<ReturnType<typeof setInterval> | null>(null);
  const refreshAfterSyncRef = useRef(false);

  function handleSummaryChange(nextSummary: SyncSummary) {
    setSummary(nextSummary);

    if (refreshAfterSyncRef.current && !nextSummary.running) {
      refreshAfterSyncRef.current = false;
      startTransition(() => router.refresh());
    }
  }

  // `?sync=open` (from a Dashboard Attention item) opens the Sync Center once,
  // then drops the parameter so a reload or Back does not reopen it.
  useEffect(() => {
    const url = new URL(window.location.href);
    if (url.searchParams.get("sync") !== "open") return;
    setInitialJob(url.searchParams.get("job"));
    setOpen(true);
    url.searchParams.delete("sync");
    url.searchParams.delete("job");
    window.history.replaceState(window.history.state, "", `${url.pathname}${url.search}${url.hash}`);
  }, [search]);

  async function refreshSummary() {
    try {
      handleSummaryChange(await api.syncSummary());
    } catch {
      // Keep the toolbar quiet if the backend is still booting.
    }
  }

  useEffect(() => {
    refreshSummary();
    // Fast cadence only while a sync is actually running; idle polling is
    // slow and skips hidden tabs (each request is metered on hosted Postgres).
    pollRef.current = setInterval(() => {
      if (!document.hidden) refreshSummary();
    }, summary?.running ? 2500 : 60000);
    return () => {
      if (pollRef.current) clearInterval(pollRef.current);
    };
  }, [summary?.running]);

  return (
    <div className="flex items-center gap-2">
      <SyncStatusIndicator summary={summary} />
      {/* Sync runs by itself now; this opens the Sync Center for a manual run, so it stays quiet. */}
      <button
        onClick={() => setOpen(true)}
        aria-label="Sync / Update Data"
        title="Open the Sync Center to update data now"
        className="inline-flex min-h-11 items-center gap-1.5 rounded border px-2.5 py-1.5 text-xs font-medium text-muted-foreground md:min-h-0 transition-colors hover:bg-secondary hover:text-foreground"
      >
        <RefreshCw className="h-3.5 w-3.5" />
        Sync
      </button>
      <SyncCenterDrawer
        key={initialJob ?? "sync"}
        initialJob={initialJob}
        open={open}
        onClose={() => { setOpen(false); setInitialJob(null); }}
        onSummaryChange={handleSummaryChange}
        onSyncQueued={() => {
          refreshAfterSyncRef.current = true;
        }}
      />
    </div>
  );
}

const SYNC_OPEN_EVENT = "desk-sync-open";
/** Opens the desk's Sync Center (Data health's "Data sync", ⌘K's "Data sync"). */
export const openSyncCenter = () => window.dispatchEvent(new Event(SYNC_OPEN_EVENT));

/**
 * The same Data Sync Center drawer the Dashboard opens, mounted once on the desk and opened by ``openSyncCenter``. Every
 * action and confirmation is the drawer's own: Rebuild All and Resync All still ask first, and Resync All still asks
 * for the database's name where the backend requires it.
 */
export function DeskSyncCenter() {
  const [open, setOpen] = useState(false);
  useEffect(() => {
    const show = () => setOpen(true);
    window.addEventListener(SYNC_OPEN_EVENT, show);
    return () => window.removeEventListener(SYNC_OPEN_EVENT, show);
  }, []);
  // Over the desk: focus moves into the drawer, and Escape closes it before any desk key sees it.
  useEffect(() => {
    if (!open) return;
    const frame = requestAnimationFrame(() => document.querySelector<HTMLElement>('[aria-label="Close Sync Center"]')?.focus());
    // A native dialog opened above it (⌘K's palette) keeps its own Escape.
    const key = (event: KeyboardEvent) => { if (event.key === "Escape" && !document.querySelector("dialog[open], [data-testid=desk-journal]")) { event.stopImmediatePropagation(); event.preventDefault(); setOpen(false); } };
    window.addEventListener("keydown", key, true);
    return () => { cancelAnimationFrame(frame); window.removeEventListener("keydown", key, true); };
  }, [open]);
  // Only while open, so the desk carries no hidden drawer.
  return open ? <SyncCenterDrawer initialJob={null} open onClose={() => setOpen(false)} onSummaryChange={() => undefined} onSyncQueued={() => undefined} /> : null;
}

function SyncCenterDrawer({
  initialJob, open,
  onClose,
  onSummaryChange,
  onSyncQueued,
}: {
  initialJob: string | null;
  open: boolean;
  onClose: () => void;
  onSummaryChange: (summary: SyncSummary) => void;
  onSyncQueued: () => void;
}) {
  const [tab, setTab] = useState<Tab>("jobs");
  const [jobs, setJobs] = useState<SyncJob[]>([]);
  const [runs, setRuns] = useState<SyncRun[]>([]);
  const [summary, setSummary] = useState<SyncSummary | null>(null);
  const [range, setRange] = useState<EnrichRange>("week");
  const [forceAll, setForceAll] = useState(false);
  const [details, setDetails] = useState<string | null>(initialJob);
  const jobToReveal = useRef(initialJob);
  const [message, setMessage] = useState<string | null>(null);
  const [busyAction, setBusyAction] = useState<string | null>(null);
  const pollRef = useRef<ReturnType<typeof setInterval> | null>(null);

  const running = useMemo(() => jobs.some((job) => job.running) || Boolean(summary?.running), [jobs, summary]);

  async function refresh() {
    const [nextSummary, nextJobs] = await Promise.all([api.syncSummary(), api.syncJobs()]);
    setSummary(nextSummary);
    setJobs(nextJobs);
    onSummaryChange(nextSummary);
    if (tab === "history") {
      setRuns(await api.syncRuns());
    }
  }

  useEffect(() => {
    if (!open) {
      if (pollRef.current) clearInterval(pollRef.current);
      pollRef.current = null;
      return;
    }

    refresh().catch((e) => setMessage((e as Error).message));
    pollRef.current = setInterval(() => {
      refresh().catch(() => {});
    }, running ? 2000 : 10000);

    return () => {
      if (pollRef.current) clearInterval(pollRef.current);
      pollRef.current = null;
    };
  }, [open, tab, running]);

  useEffect(() => {
    if (!open || !jobToReveal.current || !jobs.length) return;
    const row = document.getElementById(`sync-job-${jobToReveal.current}`);
    row?.scrollIntoView({ block: "center" });
    row?.focus({ preventScroll: true });
    jobToReveal.current = null;
  }, [jobs, open]);

  async function runPipeline() {
    setBusyAction("pipeline");
    setMessage(null);
    try {
      await api.runSyncPipeline();
      onSyncQueued();
      setMessage("Full sync pipeline queued.");
      await refresh();
    } catch (e) {
      setMessage((e as Error).message);
    } finally {
      setBusyAction(null);
    }
  }

  async function connectGmail() {
    setBusyAction("gmail_auth");
    setMessage("Opening Gmail authorization...");
    try {
      const { auth_url } = await api.startGmailAuth();
      window.location.assign(auth_url);
    } catch (e) {
      setMessage((e as Error).message);
      setBusyAction(null);
    }
  }

  async function runJob(job: SyncJob) {
    setBusyAction(job.job_type);
    setMessage(null);
    try {
      const effectiveRange = forceAll && job.job_type === "alpaca_enrich" ? "all" : range;
      await api.runSyncJob(job.job_type, effectiveRange, forceAll && ENRICHMENT_JOBS.has(job.job_type));
      onSyncQueued();
      setMessage(`${job.label} queued.`);
      await refresh();
    } catch (e) {
      setMessage((e as Error).message);
    } finally {
      setBusyAction(null);
    }
  }

  async function runAdvanced(kind: "rebuild" | "resync") {
    const text =
      kind === "rebuild"
        ? "Rebuild All will delete derived trade rows and recreate FIFO trades from existing fills. Continue?"
        : "Resync All will overwrite imported fills with what their Gmail emails say, undoing any edits to them, and rebuild trades. Manual fills stay. Continue?";
    if (!window.confirm(text)) return;

    // Resync overwrites fills. On a hosted database the backend refuses unless
    // the request names the target, so ask which database the user thinks
    // they are on rather than letting them find out from a 400. The generic
    // confirm above never says whether this is a dev branch or production.
    let confirmIdentity: string | undefined;
    if (kind === "resync") {
      try {
        const { environment } = await api.health();
        if (environment.destructive_requires_confirmation) {
          const typed = window.prompt(
            `This will delete imported fills on ${environment.identity} ` +
              `(environment "${environment.name}").\n\n` +
              "Type the database name exactly to confirm:",
          );
          if (typed === null) return;
          confirmIdentity = typed.trim();
        }
      } catch {
        // Health unreachable: send no confirmation and let the backend decide.
      }
    }

    setBusyAction(kind);
    setMessage(null);
    try {
      if (kind === "rebuild") {
        await api.advancedRebuildAll();
      } else {
        await api.advancedResyncAll(confirmIdentity);
      }
      onSyncQueued();
      setMessage(kind === "rebuild" ? "Advanced rebuild queued." : "Advanced resync queued.");
      await refresh();
    } catch (e) {
      setMessage((e as Error).message);
    } finally {
      setBusyAction(null);
    }
  }

  return (
    <>
      <div
        className={`fixed inset-0 z-40 bg-black/50 backdrop-blur-sm transition-opacity ${
          open ? "opacity-100" : "pointer-events-none opacity-0"
        }`}
        onClick={onClose}
      />
      <aside
        className={`fixed right-0 top-0 z-50 flex h-screen w-full max-w-3xl flex-col border-l border-border bg-background shadow-2xl transition-transform duration-200 ${
          open ? "translate-x-0" : "translate-x-full"
        }`}
      >
        <header className="border-b border-border px-5 py-4">
          <div className="flex items-start justify-between gap-4">
            <div>
              <div className="flex items-center gap-2">
                <Database className="h-4 w-4 text-muted-foreground" />
                <h2 className="text-base font-semibold text-foreground">Data Sync Center</h2>
              </div>
              <p className="mt-1 text-xs text-muted-foreground">
                Run the full pipeline or manage each sync and enrichment job separately.
              </p>
            </div>
            <button
              onClick={onClose}
              className="inline-flex min-h-11 min-w-11 items-center justify-center rounded p-1.5 text-muted-foreground transition-colors hover:bg-secondary hover:text-foreground md:min-h-0 md:min-w-0"
              aria-label="Close Sync Center"
            >
              <X className="h-4 w-4" />
            </button>
          </div>

          <div className="mt-4 flex flex-wrap items-center justify-between gap-3">
            <SyncStatusIndicator summary={summary} />
            <button
              onClick={runPipeline}
              disabled={!!busyAction || !!running}
              className="inline-flex min-h-11 items-center gap-2 rounded bg-emerald-500 px-3 py-1.5 md:min-h-0 text-xs font-semibold text-emerald-950 transition-colors hover:bg-emerald-400 disabled:opacity-50"
            >
              {busyAction === "pipeline" ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Play className="h-3.5 w-3.5" />}
              Sync Everything
            </button>
          </div>

          {message && (
            <div className="mt-3 rounded border border-border bg-card px-3 py-2 text-xs text-muted-foreground">
              {message}
            </div>
          )}

          {summary?.running && summary.active_job && (
            <div className="mt-3 rounded-lg border bg-secondary p-3">
              <div className="flex items-start justify-between gap-3">
                <div className="min-w-0">
                  <p className="text-[10px] font-semibold uppercase tracking-wider text-muted-foreground">Active now</p>
                  <p className="mt-0.5 truncate text-sm font-medium text-foreground">{summary.active_job.label}</p>
                  {summary.active_job.message && (
                    <p className="mt-1 truncate text-xs text-muted-foreground">{summary.active_job.message}</p>
                  )}
                </div>
                <StatusBadge status={activeWaitSeconds(summary.active_job) != null ? "waiting_api" : summary.active_job.status} />
              </div>
              <JobProgress job={summary.active_job} compact />
            </div>
          )}
        </header>

        <div className="flex border-b border-border px-5">
          <TabButton active={tab === "jobs"} onClick={() => setTab("jobs")} icon={<RefreshCw className="h-3.5 w-3.5" />}>
            Jobs
          </TabButton>
          <TabButton active={tab === "history"} onClick={() => setTab("history")} icon={<History className="h-3.5 w-3.5" />}>
            History
          </TabButton>
          <TabButton active={tab === "advanced"} onClick={() => setTab("advanced")} icon={<Settings2 className="h-3.5 w-3.5" />}>
            Advanced
          </TabButton>
        </div>

        <main className="flex-1 overflow-y-auto px-5 py-5">
          {tab === "jobs" && (
            <div className="space-y-4">
              <div className="flex flex-wrap items-center gap-3 rounded-lg border border-border bg-card p-3">
                <label className="flex items-center gap-2 text-xs text-muted-foreground">
                  Range
                  <span className="relative">
                    <select
                      value={range}
                      onChange={(e) => setRange(e.target.value as EnrichRange)}
                      suppressHydrationWarning
                      className="min-h-11 appearance-none rounded border border-border bg-background py-1 pl-2 pr-7 text-xs md:min-h-0 text-foreground focus:outline-none"
                    >
                      <option value="day">1d</option>
                      <option value="week">1w</option>
                      <option value="month">1mo</option>
                      <option value="all">All</option>
                    </select>
                    <ChevronDown className="pointer-events-none absolute right-1.5 top-1/2 h-3 w-3 -translate-y-1/2 text-muted-foreground" />
                  </span>
                </label>
                <label className="flex items-center gap-2 text-xs text-muted-foreground">
                  <input
                    type="checkbox"
                    checked={forceAll}
                    onChange={(e) => setForceAll(e.target.checked)}
                    className="h-5 w-5 accent-emerald-500 md:h-auto md:w-auto"
                    suppressHydrationWarning
                  />
                  Force re-run existing enrichment/path metrics
                </label>
                <button
                  onClick={connectGmail}
                  disabled={!!busyAction}
                  className="inline-flex min-h-11 items-center gap-1.5 rounded border border-border px-2.5 py-1 text-xs text-muted-foreground md:min-h-0 transition-colors hover:bg-secondary hover:text-foreground disabled:opacity-50"
                >
                  {busyAction === "gmail_auth" ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : null}
                  Connect Gmail
                </button>
              </div>

              <div className="grid gap-3">
                {jobs.map((job) => (
                  <SyncJobRow
                    key={job.job_type}
                    job={job}
                    busy={busyAction === job.job_type}
                    disabled={!!busyAction || (running && !job.running)}
                    detailsOpen={details === job.job_type}
                    onDetails={() => setDetails(details === job.job_type ? null : job.job_type)}
                    onRun={() => runJob(job)}
                  />
                ))}
              </div>
            </div>
          )}

          {tab === "history" && (
            <SyncHistory runs={runs} onRefresh={async () => setRuns(await api.syncRuns())} />
          )}

          {tab === "advanced" && (
            <AdvancedSyncActions
              disabled={!!busyAction || !!running}
              busyAction={busyAction}
              onRun={runAdvanced}
            />
          )}
        </main>
      </aside>
    </>
  );
}

function TabButton({
  active,
  onClick,
  icon,
  children,
}: {
  active: boolean;
  onClick: () => void;
  icon: ReactNode;
  children: ReactNode;
}) {
  return (
    <button
      onClick={onClick}
      className={`inline-flex items-center gap-1.5 border-b-2 px-3 py-3 text-xs font-medium transition-colors ${
        active
          ? "border-foreground text-foreground"
          : "border-transparent text-muted-foreground hover:text-foreground"
      }`}
    >
      {icon}
      {children}
    </button>
  );
}

function JobProgress({ job, compact = false }: { job: SyncJob; compact?: boolean }) {
  const total = Math.max(0, job.total);
  const done = Math.min(Math.max(0, job.done), total || job.done);
  const remaining = Math.max(0, total - done);
  const pct = total > 0 ? Math.min(100, Math.round((done / total) * 100)) : 0;
  const waitSeconds = activeWaitSeconds(job);
  const eta = estimatedSecondsLeft(job);
  const unit = job.progress_unit || "item";
  const failed = job.status === "failed";
  const complete = job.status === "succeeded";
  const waiting = waitSeconds != null;
  const barColor = failed ? "bg-red-500" : waiting ? "bg-amber-400" : complete ? "bg-emerald-500" : "bg-muted-foreground";

  return (
    <div className={compact ? "mt-2" : "mt-3"}>
      {waiting && (
        <div className="mb-2 flex items-start gap-2 rounded-md border border-amber-500/25 bg-amber-500/10 px-2.5 py-2 text-amber-100">
          <Hourglass className="mt-0.5 h-3.5 w-3.5 shrink-0" />
          <div className="min-w-0 text-[11px] leading-relaxed">
            <p className="font-medium">{waitDescription(job)} Next request in {waitSeconds}s.</p>
            {job.rate_limit_per_minute != null && (
              <p className="text-amber-100/60">
                Expected pacing at {job.rate_limit_per_minute.toLocaleString(undefined, { maximumFractionDigits: 1 })} requests/min; the job is healthy.
              </p>
            )}
          </div>
        </div>
      )}

      <div
        className="h-2 overflow-hidden rounded-full bg-secondary"
        role="progressbar"
        aria-label={`${job.label} progress`}
        aria-valuemin={0}
        aria-valuemax={total || undefined}
        aria-valuenow={total ? done : undefined}
      >
        {total > 0 ? (
          <div
            className={`h-full rounded-full transition-[width] duration-700 ${barColor} ${waiting ? "animate-pulse" : ""}`}
            style={{ width: `${pct}%` }}
          />
        ) : job.running ? (
          <div className="h-full w-1/3 animate-pulse rounded-full bg-muted-foreground" />
        ) : null}
      </div>

      <div className="mt-1.5 flex flex-wrap items-start justify-between gap-x-4 gap-y-1 text-[11px] text-muted-foreground">
        <div className="flex flex-wrap gap-x-2">
          {total > 0 ? (
            <>
              <span className="font-medium tabular-nums text-foreground/80">{pct}% complete</span>
              <span className="tabular-nums">
                {done.toLocaleString()} of {total.toLocaleString()} {unitLabel(unit, total)}
              </span>
              {remaining > 0 && (
                <span className={failed ? "text-red-300" : ""}>
                  {remaining.toLocaleString()} {failed ? "not completed" : "remaining"}
                </span>
              )}
            </>
          ) : (
            <span>{job.running ? "Calculating the amount of work…" : "No work was needed"}</span>
          )}
        </div>
        <div className="shrink-0 text-right tabular-nums">
          {eta != null && <span title="Estimated from completed work and elapsed wall time">Est. {fmtRemaining(eta)}</span>}
          {eta == null && job.running && done === 0 && total > 0 && !waiting && <span>Estimating time remaining…</span>}
          {!job.running && job.items_processed > 0 && <span>{job.items_processed.toLocaleString()} items reported</span>}
          {job.errors_count > 0 && <span className="ml-2 text-red-300">{job.errors_count} error{job.errors_count === 1 ? "" : "s"}</span>}
        </div>
      </div>
    </div>
  );
}

function SyncJobRow({
  job,
  busy,
  disabled,
  detailsOpen,
  onDetails,
  onRun,
}: {
  job: SyncJob;
  busy: boolean;
  disabled: boolean;
  detailsOpen: boolean;
  onDetails: () => void;
  onRun: () => void;
}) {
  const waiting = activeWaitSeconds(job) != null;

  return (
    <section id={`sync-job-${job.job_type}`} tabIndex={-1} className="rounded-lg border border-border bg-card p-3">
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2">
            <StatusBadge status={waiting ? "waiting_api" : job.status} />
            <h3 className="text-sm font-semibold text-foreground">{job.label}</h3>
          </div>
          <p className="mt-1 text-xs text-muted-foreground">{job.description}</p>
          <p className={`mt-2 break-words text-xs ${job.status === "failed" ? "text-red-300" : "text-muted-foreground/80"}`}>
            {job.message ?? "Idle. No recent message."}
          </p>
        </div>
        <div className="flex shrink-0 items-center gap-2">
          <button
            onClick={onDetails}
            className="rounded border border-border px-2.5 py-1 text-xs text-muted-foreground transition-colors hover:bg-secondary hover:text-foreground"
          >
            Details
          </button>
          <button
            onClick={onRun}
            disabled={disabled || job.running}
            className="inline-flex min-w-16 items-center justify-center gap-1.5 rounded bg-secondary px-2.5 py-1 text-xs font-medium text-foreground transition-colors hover:bg-secondary/80 disabled:opacity-50"
          >
            {busy || job.running ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <RotateCcw className="h-3.5 w-3.5" />}
            {job.status === "failed" ? "Retry" : "Run"}
          </button>
        </div>
      </div>

      {(job.running || job.total > 0) && <JobProgress job={job} />}

      {detailsOpen && (
        <div className="mt-3 grid gap-2 rounded border border-border bg-background p-3 text-xs text-muted-foreground sm:grid-cols-2">
          <Detail label="Last run" value={fmtTime(job.last_run_at)} />
          <Detail label="Started" value={fmtTime(job.started_at)} />
          <Detail label="Finished" value={fmtTime(job.finished_at)} />
          <Detail label="Last progress" value={fmtTime(job.updated_at)} />
          <Detail label="Work updated" value={job.items_processed.toLocaleString()} />
          <Detail label="Current phase" value={(job.phase ?? "-").replaceAll("_", " ")} />
          <Detail label="Latest error" value={job.error_summary ?? "-"} />
        </div>
      )}
    </section>
  );
}

function Detail({ label, value }: { label: string; value: string }) {
  return (
    <div>
      <p className="text-[10px] font-semibold uppercase tracking-wide text-muted-foreground/60">{label}</p>
      <p className="mt-0.5 break-words text-foreground">{value}</p>
    </div>
  );
}

function SyncHistory({ runs, onRefresh }: { runs: SyncRun[]; onRefresh: () => void }) {
  return (
    <div className="space-y-3">
      <div className="flex items-center justify-between">
        <h3 className="text-sm font-semibold text-foreground">Sync History</h3>
        <button
          onClick={onRefresh}
          className="inline-flex items-center gap-1.5 rounded border border-border px-2.5 py-1 text-xs text-muted-foreground hover:bg-secondary hover:text-foreground"
        >
          <RefreshCw className="h-3.5 w-3.5" />
          Refresh
        </button>
      </div>
      <div className="overflow-hidden rounded-lg border border-border">
        <table className="w-full text-left text-xs">
          <thead className="bg-secondary text-muted-foreground">
            <tr>
              <th className="px-3 py-2 font-medium">Timestamp</th>
              <th className="px-3 py-2 font-medium">Job</th>
              <th className="px-3 py-2 font-medium">Duration</th>
              <th className="px-3 py-2 font-medium">Status</th>
              <th className="px-3 py-2 font-medium">Items</th>
              <th className="px-3 py-2 font-medium">Errors</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-border bg-card">
            {runs.map((run) => (
              <tr key={run.id}>
                <td className="px-3 py-2 text-muted-foreground">{fmtTime(run.started_at ?? run.created_at)}</td>
                <td className="px-3 py-2 text-foreground">{run.label}</td>
                <td className="px-3 py-2 text-muted-foreground">{fmtDuration(run.duration_seconds)}</td>
                <td className="px-3 py-2"><StatusBadge status={run.status} /></td>
                <td className="px-3 py-2 tabular-nums text-muted-foreground">{run.items_processed.toLocaleString()}</td>
                <td className="px-3 py-2 text-muted-foreground">{run.error_summary ?? run.errors_count}</td>
              </tr>
            ))}
            {runs.length === 0 && (
              <tr>
                <td className="px-3 py-6 text-center text-muted-foreground" colSpan={6}>
                  No sync history yet.
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
    </div>
  );
}

function AdvancedSyncActions({
  disabled,
  busyAction,
  onRun,
}: {
  disabled: boolean;
  busyAction: string | null;
  onRun: (kind: "rebuild" | "resync") => void;
}) {
  return (
    <div className="space-y-3">
      <section className="rounded-lg border border-amber-500/30 bg-amber-500/10 p-4">
        <h3 className="text-sm font-semibold text-amber-200">Rebuild All</h3>
        <p className="mt-1 text-xs leading-relaxed text-amber-100/80">
          Deletes derived trade, trade-fill, tag, and path rows, then reconstructs trades from the current fill history.
          Fill rows are preserved.
        </p>
        <button
          onClick={() => onRun("rebuild")}
          disabled={disabled}
          className="mt-3 inline-flex items-center gap-2 rounded border border-amber-400/40 px-3 py-1.5 text-xs font-medium text-amber-100 hover:bg-amber-400/10 disabled:opacity-50"
        >
          {busyAction === "rebuild" ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <RotateCcw className="h-3.5 w-3.5" />}
          Run Rebuild All
        </button>
      </section>

      <section className="rounded-lg border border-red-500/30 bg-red-500/10 p-4">
        <h3 className="text-sm font-semibold text-red-200">Resync All</h3>
        <p className="mt-1 text-xs leading-relaxed text-red-100/80">
          Reads every execution email again, corrects imported fills that differ, adds missing ones, and rebuilds trades.
          Manual fills stay; edits to imported fills are undone.
          Use this only when import history needs repair.
        </p>
        <button
          onClick={() => onRun("resync")}
          disabled={disabled}
          className="mt-3 inline-flex items-center gap-2 rounded border border-red-400/40 px-3 py-1.5 text-xs font-medium text-red-100 hover:bg-red-400/10 disabled:opacity-50"
        >
          {busyAction === "resync" ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <AlertCircle className="h-3.5 w-3.5" />}
          Run Resync All
        </button>
      </section>
    </div>
  );
}
