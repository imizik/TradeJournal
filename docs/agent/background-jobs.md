# Background jobs on one server

The API commits requests to `job_run`. With `JOB_EXECUTION_MODE=external`,
separate workers execute them. This supports a single Linux or macOS host with
SQLite or a hosted PostgreSQL, including the VPS database production now uses.
It does not change database credentials or move the database.

## Output health check

A job that runs without error can still produce nothing: on December 3, 2026 an
audit found the Friday week review held by a shared budget 5 weeks of 5, the
desk's futures line always empty, every outside-list checkpoint `unavailable`
and the desk value line saving nothing, all with green tests and switches on.
`backend/app/engine/job_health.py` (`JOB_HEALTH_ENABLED=true`) looks at each
job's output at 10:45 and 19:00 New York: outbox rows sent or skipped, dated
files present and `ok`, Radar passes usable, timer jobs succeeded since their
slot, the API's background loops still running, loops that are alive but were
found failing at every five-minute look for 15 minutes (`PASS_ERRORS` and the Robinhood fills
poller), the Level 2 depth recorder's public heartbeat (its newest written
row must be within 15 minutes of the sweep, or of the regular close for a
sweep after it), and CPU, memory and disk. New
problems go to the phone in one `job_health` ping; a clean sweep is silent and
Sunday evening adds a one-line weekly summary. `python -m app.engine.job_health`
prints today's due checks without sending anything.

**Every new background job registers here.** Add it to `COVERAGE` in that
module with the `Check` that proves its output (or a reason it has none);
`backend/tests/test_job_health.py` fails for any `_maybe_start_*` starter or
loop in `app/main.py`, or timer in `deploy/systemd`, that is not listed.

A service that is "active" proves nothing: on December 10, 2026 the depth
recorder had been refused by its provider for a month while systemd showed it
running and each nightly upload succeeded with nothing to move. A long-running
service outside the API needs an output check too; when its files are private
to another user, it publishes a small heartbeat the API can read, as the
recorder does (`/run/tradejournal-depth-status/heartbeat.json`). Jobs still
covered only by the loop check are those that owe nothing on a given day and
keep no record of a pass that found nothing (the Sunday leak bill and notes
digest, the morning glance, the voice journal, thesis watch, market watch).

## Ownership and recovery

`backend/app/engine/job_runtime.py` claims a queued row atomically and records
its executor, hostname and lock directory. A kernel file lock covers the entire
execution, including network calls. Another process cannot run the same job or
declare its owner dead while that lock is held. There is no heartbeat timeout
that could mistake a slow provider request for a crashed worker.

Every process for one database must run on the **same host**, with the **same
absolute `JOB_LOCK_DIR` on local disk** and the same database endpoint spelling.
The directory must survive releases and be writable by the service account.
Containers would need the same bind mount and hostname. Multiple hosts and
network filesystems are unsupported. Never delete lock files while executors
are running; unlinking them defeats mutual exclusion. A job from a different
host or lock directory is left untouched for operator investigation.

Six execution lanes have separate locks:

| Lane | Work |
|---|---|
| `sync` | Gmail import/push, Gmail watch renewal, fill check, rebuild, pipelines, Alpaca, path metrics, outcomes, requested daily review, confirmed resync, the after-close options snapshot, the morning relative-volume history and Company Research refreshes (`company_research_refresh`) |
| `polygon` | Polygon enrichment, which can continue after a pipeline completes |
| `webull` | The persistent Webull listener |
| `gmail` | The persistent Gmail Pub/Sub listener, which only queues `gmail_push` and `gmail_watch_renew` work for `sync` |
| `capture` | Transcribing a voice plan (Charts C3.5, `capture_transcribe`), so a recording never waits behind a broker sync or enrichment |
| `practice` | Finite A3 daily preparation (`practice_prepare`), separate from import and transcription deadlines |

Pipeline children execute inside the parent's sync lane. Polygon is queued
independently, so provider pacing cannot block pipeline completion. Additional
workers in the same lane provide no extra concurrency. This serializes queued
job execution; direct synchronous API mutations are outside this mechanism.
The options snapshot paces itself to Tradier's options budget, so after the
close it can hold the sync lane for about ten minutes (on the order of 300
requests at 30 a minute since the factory's 18 names joined its scope); a
Gmail push that arrives meanwhile waits for it. An interrupted snapshot keeps every expiration it
committed, and the next run fetches only the rest. The relative-volume
history (06:00 and 08:40 New York) holds the lane for about a minute each
morning; its first run, 20 sessions for each watchlist name at 30 requests a
minute, stops after ten minutes and the next run continues.

The full sync pipeline (Sync Everything, and the `tradejournal-sync-pipeline`
timer at 08:00 and 17:00 New York) runs seven steps: Gmail import, the fill check, the trade
rebuild (when the import saved new fills, an expired option is still open or
fills or newly matchable rolls remain unmatched), Polygon enrichment (queued,
not waited on), Alpaca enrichment, path metrics, then `compute_outcomes`
(`app/engine/outcomes.py`, [definitions](../analytics.md#outcomes)). The last
step reads only the journal, the Radar file, stored minute sessions and the
cached market calendar: no price provider or model call, nothing sent. It computes at most 400 new or incomplete
subjects a run, new ones first, and a failure there is recorded on its own run
row without failing the pipeline. The Sync Center can also run it alone.

On worker startup and each idle poll:

- Queued requests remain eligible, including requests committed just before an
  API crash. Gmail push notifications are queued even while another sync runs.
- A running request whose local owner has died becomes **failed**, with an
  explanation that partial work may already be committed. It is never replayed
  automatically. This also applies to confirmed resyncs and paid reviews.
- Live owners are left alone. API restarts in external mode do not recover or
  execute jobs at all. Embedded mode uses the same ownership locks.
- Legacy running rows without ownership require the explicit migration step
  below. A stop request for an unclaimed Webull listener cancels it.

After an interrupted import or pipeline, inspect the failed run. Import again
if needed, then explicitly **Rebuild trades / FIFO matching** before enrichment:
fills may have committed before the interrupted pipeline reached its rebuild.
An ordinary pipeline skips rebuilding when its own import saves no new fills,
no open option is past its expiration and there are no unmatched fills or
newly matchable rolls. The API's level alert monitor also queues a
`trade_rebuild` by itself, at most one at a time, for those expired options
(from 16:30 New York on its last day) or unmatched fills/rolls.
Existing fill dedupe keys and FIFO rules are unchanged. A resync
requires a new confirmed request; it is not a generic retry operation. Daily
reviews may already have incurred provider charges before an interruption.

## Rollout and commands

1. Stop all old API and job processes before upgrading from code without
   ownership. Old executors cannot participate in the new locks.
2. From `backend/`, run `.venv/bin/python scripts/check_database.py` and verify
   the target. Apply `.venv/bin/python -m alembic upgrade head` using the
   existing migration credentials. The new revision adds nullable ownership
   fields; neither the API nor workers migrate automatically.
3. Configure these values for the API and **every** worker. Provision the lock
   directory for the service account before launching:

   ```bash
   export JOB_EXECUTION_MODE=external
   export JOB_LOCK_DIR=/var/lib/tradejournal/job-locks
   ```

4. Only for the first upgrade, after all old executors have stopped, mark old
   running rows as interrupted, without executing queued work:

   ```bash
   .venv/bin/python -m app.jobs.worker --lane sync --recover-unowned --recover-only
   .venv/bin/python -m app.jobs.worker --lane polygon --recover-unowned --recover-only
   .venv/bin/python -m app.jobs.worker --lane webull --recover-unowned --recover-only
   .venv/bin/python -m app.jobs.worker --lane gmail --recover-unowned --recover-only
   .venv/bin/python -m app.jobs.worker --lane capture --recover-unowned --recover-only
   .venv/bin/python -m app.jobs.worker --lane practice --recover-unowned --recover-only
   ```

5. Run each command as a separate supervised process, from `backend/`, with
   the same application database configuration and integration credentials:

   ```bash
   .venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8080
   .venv/bin/python -m app.jobs.worker --lane sync
   .venv/bin/python -m app.jobs.worker --lane polygon
   .venv/bin/python -m app.jobs.worker --lane webull
   .venv/bin/python -m app.jobs.worker --lane gmail
   .venv/bin/python -m app.jobs.worker --lane capture
   .venv/bin/python -m app.jobs.worker --lane practice
   ```

A transcription job is queued when a voice plan is saved and never retried
by itself: after a failure or an interrupted worker, the plan shows the error
and only the user's **Retry transcript** queues another, and a second tap
while one waits reuses it. The capture worker keeps the Whisper model loaded
between jobs (a few hundred MB of memory).

The Webull worker consumes a listener request made by the existing Start route
or `WEBULL_LISTENER_AUTOSTART=true` on API startup. It does not invent a
subscription or restart a failed listener automatically. Existing bounded
transport reconnects and credential failures remain visible as failed runs.

The Gmail worker differs on purpose. With `GMAIL_LISTENER_ENABLED=true` and a
subscription and key configured, it queues its own `gmail_listener` request
before each poll whenever none is queued or running, backing off 10 s, 30 s,
2 min, 10 min, then 30 min after consecutive failures. Pub/Sub has no
connection cap to protect, and an API-side autostart would race deploys: the
API starts before the workers and would still see the dead run as running.
SIGTERM sets `job_runtime.shutdown_requested`, so the listener ends as
succeeded ("Stopped for shutdown") within seconds instead of waiting out the
kill timeout. Stream errors resubscribe in place; credential and subscription
errors fail the run with the setting to check. The listener never calls Gmail.
It queues `gmail_watch_renew` in the sync lane daily and whenever the watch
is within 48 hours of Gmail's seven-day expiry, and then `GMAIL_WATCH_AUTOSTART`
is ignored. Push requests coalesce: at most one `gmail_push` waits at a time,
and one is re-queued behind a running push because that run may already have
read the history cursor.

Workers poll every five seconds (`--poll-seconds` adjusts this). This keeps a
hosted database awake: it is not a scale-to-zero design. SIGTERM stops claiming
new work and allows current work to finish. Configure a supervisor shutdown
timeout appropriate to provider waits; a forced kill releases the locks and
the next worker records the interruption. A Webull stream may need that timeout
because its existing subscriber checks cancellation between messages.

For development, the default `JOB_EXECUTION_MODE=embedded` keeps API-owned
background threads. On startup it recovers interrupted owned runs and dispatches
queued work. Its default lock directory is under `backend/data/`; set a common
explicit directory when multiple checkouts target the same database.

`python -m app.jobs.run --job-id <uuid>` remains available for one queued job.
It cannot replay a completed or failed row or steal a running job. Its existing
`--type` options create new enrichment or listener requests.

## Remaining work and evidence

Gmail watch renewal when the Gmail listener is disabled
(`GMAIL_WATCH_AUTOSTART`, development only), is still an API-owned background
thread. The TradingView analysis worker was retired with C5.2; stored alert rows
are now read-only. The level alert monitor (Charts C5.1) is an API-owned
asyncio task beside the chart stream, not a job: its durable state is the
`level_alert` and `level_alert_event` rows (progress, one row per firing, and
a delivery outbox claimed by an update), so an API restart resumes it without
a `job_run`. `LEVEL_ALERTS_AUTOSTART=false` keeps it off, as the test suite
does. Copilot Lab's research queue (`research_queue.QueueRunner`, off unless
`RESEARCH_QUEUE_ENABLED=true`) is likewise an API-owned asyncio task, not a
job: its state is the `research_job` rows, and a job left running by a
shutdown or crash goes back to the queue when the runner starts again
([research queue](../copilot-lab.md#research-queue)). Thesis watch
(`thesis_watch.ThesisWatch`, off unless `THESIS_WATCH_ENABLED=true`) is another
API-owned asyncio task: its dedupe state is the `thesis_watch_trigger` rows, so
a restart never fires a trigger twice ([thesis watch](../copilot-lab.md#thesis-watch)). The shadow book
(`shadow_book.ShadowBook`, off unless `SHADOW_BOOK_ENABLED=true`) is another: its state is the
`shadow_book_decision` and `shadow_book_event` rows, and a turn cut off by a restart is recorded as an error, never
retried ([shadow book](../radar.md#shadow-book-off-by-default)). The desk Feed's chatter reader
(`chatter.Chatter`, started only when `CHATTER_WSB_SOURCE` or `CHATTER_NYT_ENABLED` is set up) is another: it
reads ApeWisdom's r/wallstreetbets counts and NYT every 15 minutes and keeps its state in `backend/data/chatter/*.json`, no table
([chatter](../copilot-lab.md#chatter)). TradingView already has its own database claim/recovery
mechanism, separate from `job_run`. Direct request-time review/import endpoints
also remain request-time operations. The [Ubuntu deployment package](../../deploy/README.md)
now provides systemd services for the six lanes and the private API/frontend.
It does not alter Webull reconnection policy or move the remaining API threads
to supervised worker lanes.

`backend/tests/test_job_runtime.py` exercises competing real processes, API
lifespan restarts during execution, forced process death, persisted queue
consumption, nested pipelines, and import retry/dedupe with FIFO reconstruction.
Provider traffic is stubbed. The suite does not exercise live Gmail, Webull,
Alpaca, or Polygon. The separate Ubuntu deployment workflow exercises systemd
with a packaged application and disposable Postgres; real-VPS reboot and live
provider checks remain operator work. Those checks and Postgres-specific tests
are separate from the local verification script.

## Nightly plan reviews

`app.jobs.plan_reviews` is a finite systemd oneshot
(`tradejournal-plan-reviews.timer`, opt-in), not a `job_run` lane: it reviews
only the latest trading day (and, on its first run of a month, last month as
a whole) and writes its review rows directly, holds
its own file lock in `TJ_PLAN_REVIEW_DIR` so two runs never overlap, and
records its outcome in a status file in that directory
(`GET /daily-review/runner`). It uses the [selected API](../copilot-lab.md#choosing-the-ai-provider) through
`app.ai.api_runner`. After a failed or interrupted
run, the next run tries that day again.

## A3 finite daily preparation

`practice_prepare` uses its own `practice` lane, separate from sync and capture.
The packaged worker handles manual requests through the normal ownership locks;
`app.jobs.practice_schedule` is the finite optional systemd entrypoint. Its
08:50 America/New_York timer is installed but never enabled by the release
controller. `PRACTICE_SCHEDULE_ENABLED` defaults off. Before 08:50 a persistent
catch-up is skipped; after the 09:00 deadline a durable late/missed record is
created without market/model calls. The calendar determines closed sessions.

Agent execution separately defaults off via `PRACTICE_AGENT_ENABLED`. One daily
reservation survives model timeout/process death; uncertain completion is not
retried. Interrupted jobs retain contexts and require an explicit linked
assisted revision. Neither job failure nor disabled preparation changes the
API-owned A2 watcher. See [the A3 contract](a3-implementation-contract.md).

### SPY/QQQ first-pullback phone alert

Set `FIRST_PULLBACK_ALERTS_ENABLED=true` on the private backend and restart it to
enable this watcher. It uses the shared live Tradier chart feed, exchange
calendar and configured Telegram or ntfy destination. With the flag off it
performs no reads. It runs independently of an open chart or position.

The watcher checks the first trend and pullback per ETF using the
[frozen signal rules](../../research/notes/spy-qqq-scalp-v1/spec.md).
It can notify on either ETF, including both if both confirm. It checks fresh
completed candles from 09:47 to 10:59 New York time, allowing 30 seconds for
the bar to settle. Each alert identifies CALL or PUT, the trigger close, the ETF
stop at the pullback extreme, and a 1.5R target measured from the trigger close.
The actual entry and option premium are unknown. Expired signals are skipped.
The phone policy records a unique claim per ETF/day before sending. A crash
after the claim or an uncertain send can lose a ping but cannot repeat it.
