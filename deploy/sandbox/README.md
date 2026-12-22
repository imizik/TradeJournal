# Rework sandbox

A copy of production for reworking the UI fast: real data, real market feeds, nothing that can
reach the phone, a broker, Robinhood or production.

- **URL:** `https://vps-c6302cfc.tail978c2e.ts.net:9443` (tailnet only, like production; no sign-in).
- **Deploys:** every push to the `rework` branch. `.github/workflows/sandbox.yml` builds a
  `sandbox-r<run>` prerelease; the VPS timer `tradejournal-sandbox-deploy.timer` installs the newest
  one (push to live is about 4 min). No review or test gate.
- **Refresh the data:** `ssh tradejournal-isolated sudo tradejournal-sandbox refresh`
  (database + `/var/lib/tradejournal/data` minus research-studio; `--skip-data` for the database only, `--with-research` to include it). Production is
  only read: `pg_dump`, `rsync` from its data folder, a filtered copy of `backend.env`.
- **Fast UI loop (local):** `bash deploy/sandbox/local.sh` runs this checkout's frontend with hot reload on http://localhost:3190, talking to the sandbox API through an ssh tunnel. Push to `rework` only to update the shared sandbox.
- **Status:** `ssh tradejournal-isolated sudo tradejournal-sandbox status`.

## What is off, and how

1. **Filtered credentials.** Refresh keeps the OpenAI API key, excludes the Anthropic key and leaves the sandbox provider preference independent of production. The sandbox settings are production's `backend.env` minus everything that sends,
   signs in or names production (`DENY` in `sandboxctl.py`): no Telegram/ntfy, Robinhood, Gmail,
   Webull/moomoo, TradingView, access keys, database URL. `alerts.env` is never read.
2. **No background loops.** `TJ_SANDBOX=true` makes `app/main.py` skip every listener and loop
   (pings, fill sync, Radar, paper runner, companion, self-check...). No workers or timers exist.
3. **Network guard.** `sitecustomize.py` loads `sandbox_guard.py` in the sandbox API: name lookups
   for Telegram, ntfy, Robinhood, Google APIs, brokers and health pingers fail. The API refuses to
   start in sandbox mode without the guard.
4. **Own Linux user and database.** `tj-sandbox` cannot read `/etc/tradejournal` or
   `/var/lib/tradejournal`; role `tj_sandbox` owns only `tradejournal_sandbox`. Ports 8180 (API)
   and 3180 (web), CPU and memory capped so production comes first.

## AI calls: record and replay

Every Anthropic/OpenAI request is keyed by a hash of its body. A saved answer for the exact request
is replayed. A new request goes out live (same key as production) while the day's budget lasts
(`TJ_SANDBOX_AI_LIVE_PER_DAY`, default 40) and is saved. Past the budget, the newest saved answer
from the same call site (model + system prompt + tools) is replayed; with none, the app gets a
400. `TJ_SANDBOX_AI_MODE=offline` never calls live. Saved answers live in
`/var/lib/tradejournal-sandbox/ai-replay` and survive refreshes. Live answers arrive whole, not
streamed. Responses carry `x-tj-sandbox-ai: replay|live|fallback|refused`.

## Keeping `rework` mergeable

Merge `main` into `rework` now and then. A refresh copies production's schema; if `main` gained a
migration that `rework` lacks, the sandbox API refuses to start until `rework` catches up.
