# Google Drive Context Sync (Gemini & Google AI Studio)

This repository includes a bundler ([`scripts/export_drive_context.py`](../scripts/export_drive_context.py)) and GitHub Actions workflow ([`.github/workflows/sync-drive-context.yml`](../.github/workflows/sync-drive-context.yml)) that export clean, curated Markdown snapshots of TradeJournal into Google Drive for ideation in **Google AI Studio** and **Gemini web chats**.

## What gets exported (and what never does)

The exporter reads git-tracked files only and explicitly excludes `.git/`, `node_modules/`, `.venv/`, `tests/`, `e2e/`, `fixtures/`, lockfiles, databases (`*.db`, `*.sqlite*`), and any `.env` / secret / key files.

Files are grouped into modular Markdown bundles sized for AI Studio's 1M-token context window:
- `00-overview-and-roadmap.md` — Always attach this first. Contains the bundle index (with token estimates), repo directory map, `README.md`, `CLAUDE.md`, and all product roadmaps.
- `01-docs-agent-contracts.md` — Architecture & engineering contracts from `docs/agent/`.
- `02-docs-feature-specs.md` — Feature specs, broker audits, and design docs from `docs/`.
- `03-backend-api-models-ai.md` — FastAPI app, SQLAlchemy models, routers, jobs, and `backend/app/ai/`.
- `04-backend-engine-part*.md` — Core engines in `backend/app/engine/`, split into balanced parts.
- `05-frontend-app-and-lib.md` — Next.js routes (`frontend/app/`) and shared client libraries (`frontend/lib/`).
- `06-frontend-components-part*.md` — React components in `frontend/components/`, split into balanced parts.
- `07-research-and-scripts.md` — Research notes/scripts and repo automation.

## One-time setup for automatic sync on push to `main`

Personal Gmail Google Drive does not support Service Account uploads (0 GB quota), so the workflow uses `rclone` with an OAuth config stored in a single GitHub Actions secret.

1. **Install `rclone` locally** (macOS):
   ```bash
   brew install rclone
   ```
2. **Create a Drive remote named `gdrive`**:
   ```bash
   rclone config
   ```
   Choose: `n` (new remote) → name `gdrive` → storage `drive` (Google Drive) → leave client_id/secret blank (or use your own) → scope `1` (Full access) → complete the browser OAuth prompt.
3. **Copy your `rclone.conf` into a GitHub Actions secret**:
   - Run `cat ~/.config/rclone/rclone.conf`
   - In GitHub: **Settings → Secrets and variables → Actions → New repository secret**
   - Name: `RCLONE_CONF`
   - Value: paste the `[gdrive]` block from `rclone.conf`
   - *(Optional)* Add a repository **Variable** `GDRIVE_CONTEXT_FOLDER` if you want a folder name other than `TradeJournal-Context`.
4. **Test it**: Push to `main` or run **Actions → Sync Repo Context to Google Drive → Run workflow**.

> Because `rclone sync` updates existing files in place, Google Drive file IDs and links stay stable across syncs.

## Running locally

```bash
python3 scripts/export_drive_context.py --out /tmp/tradejournal-context
```
