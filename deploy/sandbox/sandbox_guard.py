"""The rework sandbox's network guard and AI record/replay layer.

1. Hard-off hosts. Name lookups for phone pings (Telegram, ntfy), Robinhood, Gmail/Google APIs,
   brokers (Webull, moomoo, Alpaca trading) and health-check pingers fail inside the process,
   whatever library asks. Market data (Alpaca data, Tradier, Polygon, news feeds) still works.
2. AI calls (api.anthropic.com, api.openai.com) never leave directly. Each request is keyed by a
   hash of its method, path and JSON body (minus metadata):
     - a saved response for that exact request is replayed;
     - otherwise, while today's live budget lasts, the call goes out for real and is saved;
     - otherwise the newest saved response from the same call site (model + system prompt +
       tools) is replayed, so the screen still shows a real answer's shape;
     - otherwise the app gets a 400 saying the sandbox has nothing saved.
   TJ_SANDBOX_AI_MODE: replay (default, as above), offline (never live), live (always live, capped).
   TJ_SANDBOX_AI_LIVE_PER_DAY caps live calls per New York day (default 40).
   Saved responses live in TJ_SANDBOX_AI_DIR and survive snapshot refreshes.
"""

from __future__ import annotations

import base64
import datetime as dt
import fcntl
import hashlib
import json
import os
import socket
import tempfile
from pathlib import Path

BLOCKED_SUFFIXES = (
    "telegram.org", "t.me", "ntfy.sh", "robinhood.com",
    "googleapis.com", "accounts.google.com", "gmail.com", "mail.google.com",
    "hc-ping.com", "healthchecks.io", "duckdns.org",
    "webull.com", "webullbroker.com", "webullfintech.com", "moomoo.com", "futunn.com", "futuhk.com",
    "api.alpaca.markets", "paper-api.alpaca.markets", "broker-api.alpaca.markets",
    "api.twilio.com", "discord.com", "slack.com", "pushover.net",
)
AI_HOSTS = {"api.anthropic.com", "api.openai.com"}
DROP_HEADERS = {"content-encoding", "content-length", "transfer-encoding", "connection"}


def blocked(host) -> bool:
    if isinstance(host, bytes):
        host = host.decode("ascii", "ignore")
    host = str(host or "").lower().rstrip(".")
    return any(host == suffix or host.endswith("." + suffix) for suffix in BLOCKED_SUFFIXES)


def install() -> None:
    _orig_getaddrinfo = socket.getaddrinfo

    def guarded_getaddrinfo(host, *args, **kwargs):
        if blocked(host):
            raise socket.gaierror(socket.EAI_NONAME, f"sandbox: {host} is switched off here")
        return _orig_getaddrinfo(host, *args, **kwargs)

    socket.getaddrinfo = guarded_getaddrinfo
    _install_ai_replay()
    os.environ["TJ_SANDBOX_GUARD"] = "on"


# ---------------------------------------------------------------- AI record/replay

def _store() -> Path:
    root = Path(os.environ.get("TJ_SANDBOX_AI_DIR", "/var/lib/tradejournal-sandbox/ai-replay"))
    (root / "responses").mkdir(parents=True, exist_ok=True)
    (root / "sites").mkdir(parents=True, exist_ok=True)
    return root


def _keys(request) -> tuple[str, str]:
    body = request.content or b""
    try:
        payload = json.loads(body) if body else {}
    except ValueError:
        payload = None
    if isinstance(payload, dict):
        payload = {k: v for k, v in payload.items() if k != "metadata"}
        canon = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
        tools = sorted(str(t.get("name", t.get("type", ""))) for t in payload.get("tools") or [] if isinstance(t, dict))
        site = json.dumps([request.url.host, request.url.path, payload.get("model"), payload.get("system"),
                           payload.get("instructions"), payload.get("text"), tools, bool(payload.get("stream"))], sort_keys=True, default=str).encode()
    else:
        canon = body
        site = f"{request.url.host}{request.url.path}".encode()
    exact = hashlib.sha256(request.method.encode() + b" " + str(request.url.host).encode()
                           + str(request.url.path).encode() + b"\n" + canon).hexdigest()
    return exact, hashlib.sha256(site).hexdigest()


def _write(path: Path, data: bytes) -> None:
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as handle:
        handle.write(data)
    os.replace(handle.name, path)


def _load(root: Path, key: str):
    path = root / "responses" / f"{key}.json"
    if not path.is_file():
        return None
    return json.loads(path.read_text())


def _save(root: Path, exact: str, site: str, request, response, body: bytes) -> None:
    record = {
        "status": response.status_code,
        "headers": [[k, v] for k, v in response.headers.items() if k.lower() not in DROP_HEADERS],
        "body": base64.b64encode(body).decode(),
        "recorded_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        "path": request.url.path,
    }
    _write(root / "responses" / f"{exact}.json", json.dumps(record).encode())
    _write(root / "sites" / site, exact.encode())


def _ny_day() -> str:
    try:
        from zoneinfo import ZoneInfo
        return dt.datetime.now(ZoneInfo("America/New_York")).date().isoformat()
    except Exception:
        return dt.date.today().isoformat()


def _take_live_call(root: Path) -> bool:
    """Count one live call against today's cap; False once the cap is spent."""
    cap = int(os.environ.get("TJ_SANDBOX_AI_LIVE_PER_DAY", "40"))
    path = root / f"live-{_ny_day()}.count"
    with open(path, "a+") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        handle.seek(0)
        used = int(handle.read().strip() or 0)
        if used >= cap:
            return False
        handle.seek(0)
        handle.truncate()
        handle.write(str(used + 1))
    return True


def _response(httpx, request, record, how: str):
    headers = [tuple(h) for h in record["headers"]] + [("x-tj-sandbox-ai", how)]
    return httpx.Response(record["status"], headers=headers, content=base64.b64decode(record["body"]), request=request)


def _refusal(httpx, request):
    body = json.dumps({"type": "error", "error": {"type": "invalid_request_error",
                       "message": "sandbox: no saved AI answer for this call and the live budget is spent"}}).encode()
    return httpx.Response(400, headers=[("content-type", "application/json"), ("x-tj-sandbox-ai", "refused")],
                          content=body, request=request)


def _plan(request):
    """What to do before any network: ('replay', record) | ('live', None) | ('fallback', record) | ('refuse', None)."""
    root = _store()
    exact, site = _keys(request)
    mode = os.environ.get("TJ_SANDBOX_AI_MODE", "replay")
    if mode != "live":
        record = _load(root, exact)
        if record is not None:
            return "replay", record, root, exact, site
    if mode != "offline" and _take_live_call(root):
        return "live", None, root, exact, site
    latest = root / "sites" / site
    if latest.is_file():
        record = _load(root, latest.read_text().strip())
        if record is not None:
            return "fallback", record, root, exact, site
    return "refuse", None, root, exact, site


def _install_ai_replay() -> None:
    try:
        import httpx
    except ImportError:
        return
    orig_send = httpx.Client.send
    orig_asend = httpx.AsyncClient.send

    def send(self, request, *args, **kwargs):
        if request.url.host not in AI_HOSTS:
            return orig_send(self, request, *args, **kwargs)
        request.read()
        action, record, root, exact, site = _plan(request)
        if action in ("replay", "fallback"):
            return _response(httpx, request, record, action)
        if action == "refuse":
            return _refusal(httpx, request)
        response = orig_send(self, request, *args, **kwargs)
        body = response.read()
        response.close()
        record = {"status": response.status_code,
                  "headers": [[k, v] for k, v in response.headers.items() if k.lower() not in DROP_HEADERS],
                  "body": base64.b64encode(body).decode()}
        if response.status_code < 300:
            _save(root, exact, site, request, response, body)
        return _response(httpx, request, record, "live")

    async def asend(self, request, *args, **kwargs):
        if request.url.host not in AI_HOSTS:
            return await orig_asend(self, request, *args, **kwargs)
        await request.aread()
        action, record, root, exact, site = _plan(request)
        if action in ("replay", "fallback"):
            return _response(httpx, request, record, action)
        if action == "refuse":
            return _refusal(httpx, request)
        response = await orig_asend(self, request, *args, **kwargs)
        body = await response.aread()
        await response.aclose()
        record = {"status": response.status_code,
                  "headers": [[k, v] for k, v in response.headers.items() if k.lower() not in DROP_HEADERS],
                  "body": base64.b64encode(body).decode()}
        if response.status_code < 300:
            _save(root, exact, site, request, response, body)
        return _response(httpx, request, record, "live")

    httpx.Client.send = send
    httpx.AsyncClient.send = asend
