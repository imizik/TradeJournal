#!/usr/bin/env bash
# Fast UI loop: this checkout's frontend with hot reload, on the sandbox's real data.
# An ssh tunnel brings the VPS sandbox API (127.0.0.1:8180 there) to 127.0.0.1:8180 here.
# Open http://localhost:3190, or http://<this Mac's tailnet name>:3190 from the phone.
#   bash deploy/sandbox/local.sh          (Ctrl+C stops both)
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
PORT="${REWORK_PORT:-3190}"
[[ -x "$HOME/.local/node/bin/node" ]] && export PATH="$HOME/.local/node/bin:$PATH"
[[ -d "$ROOT/frontend/node_modules" ]] || (cd "$ROOT/frontend" && npm ci --no-audit --no-fund)
ssh -N -o ExitOnForwardFailure=yes -o ServerAliveInterval=30 -L 8180:127.0.0.1:8180 tradejournal-isolated &
TUNNEL=$!
trap 'kill $TUNNEL 2>/dev/null' EXIT
sleep 2
cd "$ROOT/frontend"
env NEXT_PUBLIC_API_URL=/api/backend API_INTERNAL_URL=http://127.0.0.1:8180 API_PROXY_TARGET=http://127.0.0.1:8180 \
  NEXT_TELEMETRY_DISABLED=1 npx next dev -H 0.0.0.0 -p "$PORT"
