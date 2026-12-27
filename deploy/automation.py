#!/usr/bin/env python3
"""Small localhost-only deployment automations."""

import argparse
import json
import os
import re
import time
from urllib.error import HTTPError
from urllib.request import Request, urlopen

API = "http://127.0.0.1:8080"


def request(path: str, method: str = "GET"):
    request = Request(f"{API}{path}", method=method, headers={"x-tj-service": os.environ["TJ_SERVICE_KEY"]} if os.environ.get("TJ_SERVICE_KEY") else {})
    try:
        with urlopen(request, timeout=15) as response:
            return response.status, json.load(response)
    except HTTPError as exc:
        if exc.code == 409:
            return exc.code, json.load(exc)
        raise


def wait_for_job(job_id: str, timeout: float = 240) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        _, runs = request("/sync/runs?limit=100")
        row = next((run for run in runs if run["id"] == job_id), None)
        if row and row["status"] in {"succeeded", "failed"}:
            if row["status"] == "failed":
                raise RuntimeError(row.get("error_summary") or f"Job failed: {job_id}")
            return row
        time.sleep(1)
    raise TimeoutError(f"Timed out waiting for job: {job_id}")


def start_job(job_type: str, *, retry_conflict: bool = False) -> str | None:
    deadline = time.monotonic() + 240
    while True:
        status, response = request(f"/sync/jobs/{job_type}/run", "POST")
        if status != 409:
            return response["run_id"]
        if not retry_conflict or time.monotonic() >= deadline:
            return None
        time.sleep(5)


def gmail_sync() -> None:
    job_id = start_job("gmail_sync")
    if job_id is None:
        # A non-zero exit has systemd try again in five minutes; the next scheduled slot can be an hour away.
        raise SystemExit("Gmail sync skipped: another sync or enrichment job is active")
    result = wait_for_job(job_id)
    message = result.get("message") or ""
    match = re.search(r"Imported (\d+) new fill", message)
    if not match:
        raise RuntimeError(f"Gmail sync returned an unexpected result: {message}")
    imported = int(match.group(1))
    print(f"Gmail sync succeeded: {message}")
    if not imported:
        return
    rebuild_id = start_job("trade_rebuild", retry_conflict=True)
    if rebuild_id is None:
        raise RuntimeError("Could not queue trade rebuild after importing fills")
    rebuilt = wait_for_job(rebuild_id)
    print(f"Trade rebuild succeeded: {rebuilt.get('message') or ''}")


def sync_pipeline(retry_seconds: float = 600, pause: float = 15) -> None:
    """Queue Sync Everything; wait out a short Gmail import instead of skipping."""
    deadline = time.monotonic() + retry_seconds
    while True:
        status, response = request("/sync/pipeline/run", "POST")
        if status != 409:
            print(f"Sync Everything queued: {response['pipeline_run_id']}")
            return
        if time.monotonic() >= deadline:
            print("Sync Everything skipped: another sync or enrichment job stayed active")
            return
        time.sleep(pause)


def options_snapshot(retry_seconds: float = 600, pause: float = 15) -> None:
    """Queue the options snapshot, waiting out a running sync. A session's open
    interest cannot be recorded later, so failing to queue is a unit failure
    (which alerts.py reports), not a quiet skip."""
    deadline = time.monotonic() + retry_seconds
    while True:
        status, response = request("/sync/jobs/options_snapshot/run", "POST")
        if status != 409:
            print(f"Options snapshot queued: {response['run_id']}")
            return
        if time.monotonic() >= deadline:
            raise SystemExit("Options snapshot not queued: another sync or enrichment job stayed active")
        time.sleep(pause)


def rvol_history(retry_seconds: float = 600, pause: float = 15) -> None:
    """Queue the morning relative-volume history, waiting out a running sync. Missing
    a slot costs only RVol until the next one (08:40, or tomorrow), so it is a skip,
    not a unit failure."""
    deadline = time.monotonic() + retry_seconds
    while True:
        status, response = request("/sync/jobs/rvol_history/run", "POST")
        if status != 409:
            print(f"Relative volume history queued: {response['run_id']}")
            return
        if time.monotonic() >= deadline:
            print("Relative volume history skipped: another sync or enrichment job stayed active")
            return
        time.sleep(pause)


def market_context(retry_seconds: float = 120, pause: float = 15) -> None:
    """Queue the earnings and VIX refresh for Jo's pre-trade check. It runs every 15 minutes, so a busy slot
    is a skip, not a unit failure: the check marks older rows with their age."""
    deadline = time.monotonic() + retry_seconds
    while True:
        status, response = request("/sync/jobs/market_context/run", "POST")
        if status != 409:
            print(f"Earnings and VIX refresh queued: {response['run_id']}")
            return
        if time.monotonic() >= deadline:
            print("Earnings and VIX refresh skipped: another sync or enrichment job stayed active")
            return
        time.sleep(pause)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["gmail-sync", "sync-pipeline", "options-snapshot", "rvol-history", "market-context"])
    args = parser.parse_args()
    if args.action == "gmail-sync":
        gmail_sync()
    elif args.action == "sync-pipeline":
        sync_pipeline()
    elif args.action == "options-snapshot":
        options_snapshot()
    elif args.action == "rvol-history":
        rvol_history()
    elif args.action == "market-context":
        market_context()


if __name__ == "__main__":
    main()
