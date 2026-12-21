#!/usr/bin/env python3
"""Run the rework sandbox on the VPS, next to production. Installed as /usr/local/sbin/tradejournal-sandbox.

  tradejournal-sandbox setup     # once: user, folders, database role, units, tailnet port 8443
  tradejournal-sandbox refresh   # copy production's database + data folder into the sandbox (prod is only read)
  tradejournal-sandbox deploy    # install the newest sandbox-r* build if it is new (the timer runs this)
  tradejournal-sandbox status

Production is only ever read: pg_dump of its database, a copy of /var/lib/tradejournal/data and a
filtered copy of /etc/tradejournal/backend.env. See README.md beside this file.
"""

import argparse
import contextlib
import fcntl
import hashlib
import os
import pwd
import re
import secrets
import shutil
import subprocess
import tarfile
import tempfile
import time
import urllib.request
from pathlib import Path

REPO = "imizik/TradeJournal"
ROOT = Path("/opt/tradejournal-sandbox")
STATE = Path("/var/lib/tradejournal-sandbox")
CONFIG = Path("/etc/tradejournal-sandbox")
PROD_ENV = Path("/etc/tradejournal/backend.env")
PROD_DATA = Path("/var/lib/tradejournal/data")
USER = "tj-sandbox"
DB, ROLE = "tradejournal_sandbox", "tj_sandbox"
PROD_DB = "tradejournal"
UNITS = ["tradejournal-sandbox-api.service", "tradejournal-sandbox-frontend.service"]
TIMER = "tradejournal-sandbox-deploy.timer"
SERVE_PORT = "9443"  # 8443 is taken on this server
LOCK = Path("/run/tradejournal-sandbox.lock")

# Settings that never reach the sandbox: anything that sends, signs in, or points at production.
DENY = re.compile(
    r"DATABASE_URL|MIGRATION|TELEGRAM|NTFY|ROBINHOOD|GMAIL|GOOGLE|PUBSUB|WEBULL|MOOMOO|FUTU|HEALTHCHECK|HC_PING"
    r"|ALERT.*(URL|TOPIC|CHAT|TOKEN)|PUSH|TWILIO|DISCORD|SLACK|SMTP|EMAIL|TJ_SERVICE_KEY|TJ_ACCESS|OWNER_LOCK"
    r"|GATEWAY|AUTH0|SESSION_SECRET|TRADINGVIEW|INGRESS|AUTODEPLOY|OFFSITE|RESTIC|AWS_|B2_|PYTHONPATH|TJ_SANDBOX"
    r"|^JOB_|CAPTURE_MODEL_DIR|TJ_PLAN_REVIEW_DIR|HOOK|_TOKEN$|NOTIFY|PUBLIC_URL"
)
# research-studio (~600 MB) is left out to spare the disk; pass --with-research to copy it.
DATA_EXCLUDES = ["ai-provider", "*token*", "*credential*", "*.key", "*.pem", "oauth/", "job-locks/", "*.lock", "*.sock"]


def run(*command, **kwargs):
    return subprocess.run([str(c) for c in command], check=True, **kwargs)


def psql(sql: str, db: str = "postgres") -> str:
    return run("sudo", "-u", "postgres", "psql", "-X", "-v", "ON_ERROR_STOP=1", "-Atq", "-d", db, "-c", sql,
               capture_output=True, text=True).stdout.strip()


def account():
    return pwd.getpwnam(USER)


def chown_tree(path: Path) -> None:
    run("chown", "-R", f"{USER}:{USER}", path)


def sandbox_url() -> str:
    password = (CONFIG / "db-password").read_text().strip()
    prod_scheme = "postgresql+psycopg"
    for line in PROD_ENV.read_text().splitlines():
        if line.startswith("DATABASE_URL="):
            prod_scheme = line.split("=", 1)[1].strip().strip("'\"").split("://", 1)[0]
    return f"{prod_scheme}://{ROLE}:{password}@127.0.0.1:5432/{DB}"


# ------------------------------------------------------------------ setup

def setup(_args) -> None:
    try:
        account()
    except KeyError:
        run("useradd", "--system", "--user-group", "--home-dir", STATE, "--shell", "/usr/sbin/nologin", USER)
    for directory in (STATE, STATE / "data", STATE / "ai-replay", STATE / "job-locks", STATE / "models",
                      STATE / "plan-reviews", STATE / "frontend-cache", STATE / "shadow"):
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    chown_tree(STATE)
    STATE.chmod(0o700)
    (ROOT / "releases").mkdir(parents=True, exist_ok=True)
    CONFIG.mkdir(parents=True, exist_ok=True, mode=0o700)
    secret = CONFIG / "db-password"
    if not secret.exists():
        secret.write_text(secrets.token_urlsafe(24) + "\n")
        secret.chmod(0o600)
    password = secret.read_text().strip()
    if not psql(f"SELECT 1 FROM pg_roles WHERE rolname = '{ROLE}'"):
        psql(f"CREATE ROLE {ROLE} LOGIN PASSWORD '{password}'")
    else:
        psql(f"ALTER ROLE {ROLE} PASSWORD '{password}'")
    if not psql(f"SELECT 1 FROM pg_database WHERE datname = '{DB}'"):
        psql(f"CREATE DATABASE {DB} OWNER {ROLE}")
    install_self_and_units(Path(__file__).resolve().parents[2])
    run("tailscale", "serve", "--bg", f"--https={SERVE_PORT}", "http://127.0.0.1:3180")
    run("systemctl", "enable", "--now", TIMER)
    print("Setup done. Next: tradejournal-sandbox refresh, then deploy.")


def install_self_and_units(release: Path) -> None:
    source = release / "deploy/sandbox"
    changed = False
    for unit in (source / "systemd").iterdir():
        target = Path("/etc/systemd/system") / unit.name
        if not target.exists() or target.read_bytes() != unit.read_bytes():
            shutil.copyfile(unit, target)
            changed = True
    if changed:
        run("systemctl", "daemon-reload")
    ctl = Path("/usr/local/sbin/tradejournal-sandbox")
    if not ctl.exists() or ctl.read_bytes() != (source / "sandboxctl.py").read_bytes():
        shutil.copyfile(source / "sandboxctl.py", ctl)
        ctl.chmod(0o755)


# ------------------------------------------------------------------ refresh

def write_env() -> list[str]:
    kept, lines = [], []
    for raw in PROD_ENV.read_text().splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name = line.split("=", 1)[0].removeprefix("export ").strip()
        if DENY.search(name) or name in {"ANTHROPIC_API_KEY", "COPILOT_BACKEND"}:
            continue
        line = re.sub(r"/var/lib/tradejournal-shadow\b", str(STATE / "shadow"), line)
        line = re.sub(r"/var/lib/tradejournal(?![-\w])", str(STATE), line)
        kept.append(name)
        lines.append(line)
    origin = f"https://vps-c6302cfc.tail978c2e.ts.net:{SERVE_PORT}"
    lines += ["COPILOT_BACKEND=openai", f"DATABASE_URL={sandbox_url()}", "TJ_SANDBOX=true", f"FRONTEND_PUBLIC_URL={origin}",
              f"BACKEND_PUBLIC_URL={origin}"]
    target = CONFIG / "backend.env"
    target.write_text("\n".join(lines) + "\n")
    target.chmod(0o600)
    return kept


def refresh(args) -> None:
    with locked(wait=True):
        _refresh(args)


def _refresh(args) -> None:
    started = time.time()
    run("systemctl", "stop", *UNITS)
    dump = STATE / "snapshot.dump"
    with open(dump, "wb") as out:
        # Read-only on production: a consistent pg_dump snapshot.
        run("sudo", "-u", "postgres", "pg_dump", "-Fc", "-d", PROD_DB, stdout=out)
    try:
        psql(f"SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = '{DB}'")
        psql(f"DROP DATABASE IF EXISTS {DB}")
        psql(f"CREATE DATABASE {DB} OWNER {ROLE}")
        with open(dump, "rb") as source:
            run("sudo", "-u", "postgres", "pg_restore", "--no-owner", "--no-acl", f"--role={ROLE}", "-d", DB,
                stdin=source)
    finally:
        dump.unlink(missing_ok=True)
    if not args.skip_data:
        patterns = DATA_EXCLUDES + list(args.exclude or []) + ([] if args.with_research else ["research-studio/"])
        excludes = [f"--exclude={pattern}" for pattern in patterns]
        run("rsync", "-a", "--delete", *excludes, f"{PROD_DATA}/", f"{STATE / 'data'}/")
        chown_tree(STATE / "data")
    kept = write_env()
    print("Settings carried over:", ", ".join(sorted(kept)))
    if (ROOT / "current").exists():
        migrate(ROOT / "current")
        run("systemctl", "start", *UNITS)
        health()
    print(f"Refreshed from production in {time.time() - started:.0f}s")


# ------------------------------------------------------------------ deploy

def latest_tag() -> str | None:
    out = run("git", "ls-remote", "--tags", f"https://github.com/{REPO}", "refs/tags/sandbox-r*",
              capture_output=True, text=True).stdout
    tags = [line.split("refs/tags/")[1] for line in out.splitlines() if "^{}" not in line]
    tags = [t for t in tags if re.fullmatch(r"sandbox-r\d+", t)]
    return max(tags, key=lambda t: int(t[9:])) if tags else None


def download(tag: str, name: str, target: Path) -> None:
    url = f"https://github.com/{REPO}/releases/download/{tag}/{name}"
    with urllib.request.urlopen(url, timeout=120) as response, open(target, "wb") as out:
        shutil.copyfileobj(response, out)


def extract(archive: Path) -> Path:
    with tarfile.open(archive) as bundle:
        members = bundle.getmembers()
        roots = {m.name.split("/")[0] for m in members}
        if len(roots) != 1 or not re.fullmatch(r"sandbox-[a-z0-9.-]{1,90}", next(iter(roots))):
            raise SystemExit("Unexpected sandbox package layout")
        destination = ROOT / "releases" / roots.pop()
        if destination.exists():
            return destination
        with tempfile.TemporaryDirectory(dir=ROOT / "releases", prefix=".install-") as staging:
            bundle.extractall(staging, filter="data")
            (Path(staging) / destination.name).rename(destination)
    try:
        backend = destination / "backend"
        (backend / "data").symlink_to(STATE / "data")
        cache = destination / "frontend/.next/cache"
        if cache.exists():
            shutil.rmtree(cache)
        (STATE / "frontend-cache" / destination.name).mkdir(parents=True, exist_ok=True)
        chown_tree(STATE / "frontend-cache")
        cache.symlink_to(STATE / "frontend-cache" / destination.name)
        run("nice", "-n", "19", "/usr/bin/python3.12", "-m", "venv", backend / ".venv")
        run("nice", "-n", "19", backend / ".venv/bin/python", "-m", "pip", "install", "-q", "--no-index",
            "--find-links", destination / "wheels", "trade-journal-backend==0.1.0")
        # Disk is tight on this server: the sandbox needs neither the wheels nor Claude Code.
        shutil.rmtree(destination / "wheels")
        (destination / "bin/claude").unlink(missing_ok=True)
    except BaseException:
        shutil.rmtree(destination, ignore_errors=True)
        raise
    return destination


def env_for_child() -> dict:
    env = {"PATH": "/usr/bin:/bin", "HOME": str(STATE), "LANG": "C.UTF-8", "PYTHONDONTWRITEBYTECODE": "1"}
    for line in (CONFIG / "backend.env").read_text().splitlines():
        if line.startswith("DATABASE_URL="):
            env["DATABASE_URL"] = line.split("=", 1)[1]
    return env


def migrate(release: Path) -> None:
    env = env_for_child()
    env["MIGRATION_DATABASE_URL"] = env["DATABASE_URL"]
    uid = account()
    subprocess.run([str(release / "backend/.venv/bin/python"), "-m", "alembic", "upgrade", "head"],
                   cwd=release / "backend", env=env, check=True, user=uid.pw_uid, group=uid.pw_gid)


def health(timeout: float = 90) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with urllib.request.urlopen("http://127.0.0.1:8180/health", timeout=5) as r:
                if r.status == 200:
                    print("Sandbox API healthy")
                    return
        except Exception:
            time.sleep(3)
    raise SystemExit("Sandbox API did not come up; journalctl -u tradejournal-sandbox-api")


@contextlib.contextmanager
def locked(wait: bool):
    with open(LOCK, "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))
        except BlockingIOError:
            yield False
            return
        yield True


def deploy(args) -> None:
    with locked(wait=False) as ok:
        if not ok:
            print("A sandbox refresh or deploy is running")
            return
        tag = latest_tag()
        marker = STATE / "deployed-tag"
        if tag is None or (not args.force and marker.exists() and marker.read_text().strip() == tag):
            return
        if not (CONFIG / "backend.env").exists():
            raise SystemExit("Run tradejournal-sandbox refresh first")
        print(f"Installing {tag}")
        with tempfile.TemporaryDirectory() as scratch:
            scratch = Path(scratch)
            download(tag, "SHA256SUMS", scratch / "SHA256SUMS")
            download(tag, "sandbox.tar.gz", scratch / "sandbox.tar.gz")
            expected = (scratch / "SHA256SUMS").read_text().split()[0]
            with open(scratch / "sandbox.tar.gz", "rb") as handle:
                if hashlib.file_digest(handle, "sha256").hexdigest() != expected:
                    raise SystemExit("Sandbox package checksum does not match")
            release = extract(scratch / "sandbox.tar.gz")
        install_self_and_units(release)
        migrate(release)
        pending = ROOT / ".current-new"
        pending.unlink(missing_ok=True)
        pending.symlink_to(release)
        pending.replace(ROOT / "current")
        run("systemctl", "enable", *UNITS)
        run("systemctl", "restart", *UNITS)
        health()
        marker.write_text(tag + "\n")
        keep = {release.name}
        old = sorted((p for p in (ROOT / "releases").iterdir() if p.is_dir() and p.name not in keep and not p.name.startswith(".")),
                     key=lambda p: p.stat().st_mtime)
        for path in old:
            shutil.rmtree(path, ignore_errors=True)
            shutil.rmtree(STATE / "frontend-cache" / path.name, ignore_errors=True)
        print(f"Sandbox now runs {tag} ({release.name})")


def status(_args) -> None:
    marker = STATE / "deployed-tag"
    print("deployed:", marker.read_text().strip() if marker.exists() else "none", "| newest:", latest_tag())
    for unit in UNITS + [TIMER]:
        state = subprocess.run(["systemctl", "is-active", unit], capture_output=True, text=True).stdout.strip()
        print(f"{unit}: {state}")
    print("database size:", psql(f"SELECT pg_size_pretty(pg_database_size('{DB}'))"))


def main() -> None:
    if os.geteuid() != 0:
        raise SystemExit("Run with sudo")
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("setup").set_defaults(func=setup)
    r = sub.add_parser("refresh")
    r.add_argument("--skip-data", action="store_true", help="database only")
    r.add_argument("--with-research", action="store_true", help="also copy data/research-studio")
    r.add_argument("--exclude", action="append", help="extra rsync exclude for the data folder")
    r.set_defaults(func=refresh)
    d = sub.add_parser("deploy")
    d.add_argument("--force", action="store_true")
    d.set_defaults(func=deploy)
    sub.add_parser("status").set_defaults(func=status)
    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
