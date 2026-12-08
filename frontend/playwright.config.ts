import { defineConfig, devices } from "@playwright/test";
import { existsSync, mkdtempSync } from "node:fs";
import os from "node:os";
import path from "node:path";

/**
 * Browser smoke tests against a seeded backend.
 *
 * These exist because typecheck, lint and build all pass on a component that
 * is broken at runtime. Nothing else in this repo proves a page renders.
 *
 * Dedicated ports (8099 / 3099) so a running dev session on 8080 / 3000 is
 * left alone, and a dedicated database (backend/data/e2e_seed.db) so real
 * trading history is never involved.
 */

const ROOT = path.resolve(__dirname, "..");
const BACKEND = path.join(ROOT, "backend");
const E2E_DB = path.join(BACKEND, "data", "e2e_seed.db");
const MANUAL_FILLS_BACKUP = path.join(mkdtempSync(path.join(os.tmpdir(), "tj-e2e-manual-fills-")), "manual_fills.json");

const BACKEND_PORT = Number(process.env.E2E_BACKEND_PORT || 8099);
const FRONTEND_PORT = Number(process.env.E2E_FRONTEND_PORT || 3099);
if (![BACKEND_PORT, FRONTEND_PORT].every((port) => Number.isInteger(port) && port > 0 && port <= 65535) || BACKEND_PORT === FRONTEND_PORT) {
  throw new Error("E2E_BACKEND_PORT and E2E_FRONTEND_PORT must be different valid TCP ports.");
}
const API_URL = `http://127.0.0.1:${BACKEND_PORT}`;

// Prefer the project venv so the servers match what scripts/setup.sh built.
const VENV_PYTHON = path.join(BACKEND, ".venv", "bin", "python");
const PYTHON = existsSync(VENV_PYTHON) ? VENV_PYTHON : "python3";

// Seeding runs as part of the backend command rather than in globalSetup, so
// the database is guaranteed to exist before uvicorn's lifespan touches it
// regardless of how Playwright orders setup against webServer startup.
const backendCommand = [
  `"${PYTHON}" scripts/seed_dev_data.py --database-url "sqlite:///${E2E_DB}"`,
  `"${PYTHON}" -m uvicorn e2e.fixtures.dashboard_backend:app --app-dir "${__dirname}" --host 127.0.0.1 --port ${BACKEND_PORT}`,
].join(" && ");

export default defineConfig({
  testDir: "./e2e",
  testIgnore: "**/*.auth.ts",
  // Pages read from one shared backend, so parallel workers would race on
  // mutations. Each CI shard starts a separate backend, however, and
  // fullyParallel lets Playwright distribute individual tests between those
  // isolated runners. One worker still keeps each shard deterministic.
  workers: 1,
  fullyParallel: true,
  forbidOnly: !!process.env.CI,
  retries: 0,
  reporter: process.env.CI ? [["github"], ["list"]] : [["list"]],
  timeout: 30_000,
  expect: { timeout: 10_000 },

  use: {
    baseURL: `http://127.0.0.1:${FRONTEND_PORT}`,
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
    // The desk's specs were written for its full Desk seat; the laptop now opens on the Chart seat (thesis v2, tab 1).
    // Practice and lab (paper, replay, the scorecard, the day call) now wait behind ⌘K; the older specs open with it on.
    // desk-seats.spec.ts checks the new defaults with this cleared.
    storageState: { cookies: [], origins: [{ origin: `http://127.0.0.1:${FRONTEND_PORT}`, localStorage: [{ name: "desk.seat.v1", value: '"desk"' }, { name: "desk.lab.v1", value: "true" },
      // Dec 8, 2026 (the desk the owner picked): the position card's Details, Watch, and Practice and rules are folded by
      // default and the copilot column starts folded on the Chart seat; copilot-desk-risk-badges.spec.ts ("the desk he picked") checks those defaults.
      { name: "desk.position.details.v1", value: "true" }, { name: "desk.watch.v1", value: "true" }, { name: "desk.extras.v1", value: "true" },
      { name: "desk.side.folded.v1", value: "false" }] }] },
  },

  projects: [
    {
      name: "chromium",
      use: {
        ...devices["Desktop Chrome"],
        // Escape hatch for sandboxes that ship a preinstalled browser whose
        // build does not match this Playwright version (agent containers
        // typically do). Normally unset: CI and local machines resolve the
        // browser Playwright installed for itself. scripts/verify.sh sets it
        // when unset, preferring the /opt/pw-browsers/chromium launcher and
        // then a chromium-*/chrome-linux{,64}/chrome binary. By hand:
        //   PLAYWRIGHT_CHROMIUM_PATH=/opt/pw-browsers/chromium npm run e2e
        // A fake microphone (a tone) for voice plans (C3.5); it is used only
        // where a page asks for one and a test grants the permission.
        launchOptions: {
          args: ["--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream"],
          ...(process.env.PLAYWRIGHT_CHROMIUM_PATH ? { executablePath: process.env.PLAYWRIGHT_CHROMIUM_PATH } : {}),
        },
      },
    },
  ],

  webServer: [
    {
      command: backendCommand,
      cwd: BACKEND,
      url: `${API_URL}/health`,
      // Never reuse. NEXT_PUBLIC_* is baked at build time and the backend's
      // seed + CORS origin come from this config's env, so an already-running
      // server can be serving a stale build against a stale database -- which
      // shows up as tests passing on code that is actually broken. Rebuilding
      // each run costs ~15s and is worth it for a check whose whole job is to
      // be trustworthy.
      reuseExistingServer: false,
      timeout: 120_000,
      env: {
        DATABASE_URL: `sqlite:///${E2E_DB}`,
        // Invented Research Studio sidecar is started only by its browser suite.
        TJ_RESEARCH_TOKEN: "research-browser-fixture-token-000000000000",
        TJ_RESEARCH_PORT: process.env.E2E_RESEARCH_PORT || "19097",
        TJ_MANUAL_FILLS_BACKUP: MANUAL_FILLS_BACKUP,
        // Also keep direct-API development requests on the correct origin.
        FRONTEND_PUBLIC_URL: `http://127.0.0.1:${FRONTEND_PORT}`,
        // Background workers would make runs nondeterministic and reach for
        // credentials that are deliberately absent here.
        JO_MORNING_CONFIG: "",
        GMAIL_WATCH_AUTOSTART: "false",
        WEBULL_LISTENER_AUTOSTART: "false",
        // Chart access tests must stay deterministic even with a local .env.
        TRADIER_API_KEY: "",
        ALPACA_API_KEY: "",
        ALPACA_API_SECRET: "",
        // Voice plans (C3.5): recordings in a scratch folder, and no model
        // download or speech engine in the browser run. Transcript states are
        // exercised with fixtures; the engine has its own backend test.
        CAPTURE_STORAGE_DIR: path.join(BACKEND, "data", "e2e_captures"),
        CAPTURE_TRANSCRIBER: "off",
        PRACTICE_AGENT_ENABLED: "false",
        PRACTICE_SCHEDULE_ENABLED: "false",
        // Radar's feed reads this file; the recorder stays idle without a Tradier key.
        RADAR_ENABLED: "true",
        RADAR_STORE: path.join(BACKEND, "data", "e2e_radar.sqlite"),
      },
    },
    {
      // NEXT_PUBLIC_* is inlined at build time, so the build has to happen
      // here with the e2e API URL set; a previously built bundle would point
      // at the wrong backend.
      command: "npm run build && npm run start",
      cwd: __dirname,
      url: `http://127.0.0.1:${FRONTEND_PORT}`,
      // Never reuse. NEXT_PUBLIC_* is baked at build time and the backend's
      // seed + CORS origin come from this config's env, so an already-running
      // server can be serving a stale build against a stale database -- which
      // shows up as tests passing on code that is actually broken. Rebuilding
      // each run costs ~15s and is worth it for a check whose whole job is to
      // be trustworthy.
      reuseExistingServer: false,
      timeout: 180_000,
      // Exercise the same-origin production proxy as well as server-side fetch.
      env: {
        NEXT_PUBLIC_API_URL: "/api/backend",
        API_PROXY_TARGET: API_URL,
        API_INTERNAL_URL: API_URL,
        PORT: String(FRONTEND_PORT),
      },
    },
  ],
});
