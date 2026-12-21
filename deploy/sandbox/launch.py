"""systemd entrypoint for the rework sandbox: api on 127.0.0.1:8180, frontend on 127.0.0.1:3180.

Sandbox settings are forced here, after the environment file, so the file can never undo them.
"""

import json
import os
from pathlib import Path
import sys

RELEASE = Path(__file__).resolve().parents[2]
STATE = Path("/var/lib/tradejournal-sandbox")
API_PORT, WEB_PORT = "8180", "3180"


def main() -> None:
    service = sys.argv[1]
    metadata = json.loads((RELEASE / "release.json").read_text())
    os.environ["TRADEJOURNAL_RELEASE"] = metadata["release_id"]
    os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
    os.environ["TJ_SANDBOX"] = "true"
    for name in [n for n in os.environ if n.startswith("TJ_ACCESS") or n.startswith("TJ_OWNER_LOCK") or n == "TJ_GATEWAY_KEY"]:
        os.environ.pop(name)
    if service == "frontend":
        os.chdir(RELEASE / "frontend")
        os.environ.update(HOSTNAME="127.0.0.1", PORT=WEB_PORT, API_INTERNAL_URL=f"http://127.0.0.1:{API_PORT}",
                          API_PROXY_TARGET=f"http://127.0.0.1:{API_PORT}")
        command = [str(RELEASE / "bin/node"), "server.js"]
    elif service == "api":
        url = os.environ.get("DATABASE_URL", "")
        if not url.rstrip("/").endswith("/tradejournal_sandbox"):
            raise SystemExit("The sandbox only runs against the tradejournal_sandbox database")
        os.environ.pop("MIGRATION_DATABASE_URL", None)
        os.environ["PYTHONPATH"] = str(RELEASE / "deploy/sandbox")
        os.environ.update(JOB_EXECUTION_MODE="external", JOB_LOCK_DIR=str(STATE / "job-locks"),
                          CAPTURE_MODEL_DIR=str(STATE / "models"), TJ_SANDBOX_AI_DIR=str(STATE / "ai-replay"),
                          TJ_PLAN_REVIEW_DIR=str(STATE / "plan-reviews"))
        os.chdir(RELEASE / "backend")
        command = [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", API_PORT]
    else:
        raise SystemExit("Expected api or frontend")
    os.execv(command[0], command)


if __name__ == "__main__":
    main()
