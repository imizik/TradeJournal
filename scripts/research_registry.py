"""Owner research registry. SSH only. See docs/research-registry.md."""

import argparse
import hashlib
import json
import os
import re
import shlex
import sqlite3
import subprocess
import sys
import uuid
from pathlib import Path


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def clean(value, limit=500):
    if (
        not isinstance(value, str)
        or not value.strip()
        or len(value) > limit
        or not value.isprintable()
    ):
        raise ValueError("Use a short, single-line metadata field")
    return " ".join(value.split())


def terms(question):
    words = re.findall(r"[^\W_]+", clean(question).casefold())
    stop = {
        "a",
        "an",
        "and",
        "are",
        "can",
        "did",
        "do",
        "does",
        "for",
        "have",
        "has",
        "how",
        "i",
        "in",
        "is",
        "it",
        "of",
        "on",
        "or",
        "research",
        "researched",
        "test",
        "tested",
        "that",
        "the",
        "this",
        "to",
        "we",
        "what",
        "with",
        "yet",
        "already",
    }
    keys = list(dict.fromkeys(w for w in words if w not in stop))
    if not keys:
        raise ValueError("Specify the research subject")
    return keys


def prior(db, question):
    tokens = ['"' + w + '"' for w in terms(question)[:40]]
    sql = (
        "SELECT kind,title,idea,evidence,note,aliases FROM catalog WHERE catalog MATCH ? "
        "ORDER BY bm25(catalog,0,8,6,9,1,1),title LIMIT 12"
    )
    matches = db.execute(sql, (" OR ".join(tokens),)).fetchall()
    # Always check runs separately so a busy catalog cannot hide an exact duplicate.
    key = " ".join(terms(question))
    runs = db.execute(
        "SELECT r.id,r.question,r.state,r.result,r.source FROM runs r JOIN history h ON h.rowid=r.rowid "
        "WHERE history MATCH ? ORDER BY (r.key=?) DESC, "
        "CASE WHEN r.key=? THEN 0 ELSE bm25(history) END,r.rowid DESC LIMIT 12",
        (" OR ".join(tokens), key, key),
    ).fetchall()
    version = db.execute("SELECT fingerprint FROM seed").fetchone()
    if not version:
        raise ValueError("Bootstrap the registry before checking prior work")
    return {
        "catalog": matches,
        "runs": runs,
        "receipt": digest([question, version, matches, runs])[:32],
    }


def ranked(hits, question):
    # FTS scores from separate tables have different scales. Preserve each
    # table's relevance order and use term coverage to merge their candidates.
    keys = set(terms(question))

    def score(item):
        kind, row = item
        title = row[1]
        fields = (*row[1:3], row[5]) if kind == "catalog" else (title, row[3] or "")
        words = re.findall(r"[^\W_]+", " ".join(fields).casefold())
        exact = title.casefold() == question.casefold()
        if kind == "runs":
            exact = exact or terms(title) == terms(question)
        elif question.casefold() in (a.strip().casefold() for a in row[5].split(",")):
            exact = True
        return (exact, len(keys.intersection(words)))

    items = [(k, row) for k in ("runs", "catalog") for row in hits[k]]
    return sorted(items, key=score, reverse=True)


def preview(items, receipt):
    lines = ["receipt " + receipt]
    for n, (kind, row) in enumerate(items[:3], 1):
        if kind == "runs":
            label = f"{row[2]} | {row[1]}"
        elif row[0] == "Family":
            label = f"{row[1]} | {row[2]}"
        elif row[0] == "Factory":
            label = f"{row[4]} | {row[2]}"
        else:
            label = f"{row[0]} | {row[1]}"
        label = " ".join(label.split())
        data = label.encode()
        short = data[:44].decode(errors="ignore") + "..." if len(data) > 47 else label
        lines.append(f"{n}. {short}")
    if not items:
        lines.append("No match. Manual review required.")
    return "\n".join(lines)


def snapshot(db):
    if not db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='seed'"
    ).fetchone():
        return None
    return db.execute("SELECT fingerprint FROM seed").fetchone()


def handle(db, request):
    action = request["action"]
    with db:
        db.execute("BEGIN IMMEDIATE")
        if "fingerprint" in request:
            current = snapshot(db)
            if current != (request["fingerprint"],):
                return {"need_sync": True, "previous": current[0] if current else None}
            if action == "probe":
                return {
                    "count": db.execute("SELECT count(*) FROM catalog").fetchone()[0],
                    "fingerprint": current[0],
                }
        if action == "sync":
            current = snapshot(db)
            if "previous" in request and request["previous"] != (
                current[0] if current else None
            ):
                raise ValueError("Concurrent sync. Run check again")
            rows = request["rows"]
            if not rows or not all(
                len(row) == 6 and all(isinstance(x, str) for x in row) for row in rows
            ):
                raise ValueError("Invalid catalog")
            db.execute("CREATE TABLE IF NOT EXISTS seed(fingerprint TEXT)")
            db.execute(
                "CREATE VIRTUAL TABLE IF NOT EXISTS catalog USING fts5("
                "kind,title,idea,aliases,evidence,note,tokenize='porter unicode61')"
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS runs(id TEXT UNIQUE, key TEXT, question TEXT,"
                "difference TEXT, state TEXT, result TEXT, source TEXT,"
                "started TEXT DEFAULT CURRENT_TIMESTAMP, finished TEXT)"
            )
            db.execute(
                "CREATE VIRTUAL TABLE IF NOT EXISTS history USING fts5(question,result,tokenize='porter unicode61')"
            )
            fingerprint = digest(rows)
            if db.execute("SELECT fingerprint FROM seed").fetchone() != (fingerprint,):
                db.execute("DELETE FROM catalog")
                db.executemany("INSERT INTO catalog VALUES(?,?,?,?,?,?)", rows)
                db.execute("DELETE FROM seed")
                db.execute("INSERT INTO seed VALUES(?)", (fingerprint,))
            stored = db.execute("SELECT * FROM catalog ORDER BY rowid").fetchall()
            if digest(stored) != fingerprint:
                raise ValueError("Catalog verification failed")
            return {"count": len(stored), "fingerprint": fingerprint}
        if action in ("check", "detail", "begin"):
            question = clean(request["question"])
            hits = prior(db, question)
            if action == "check":
                return preview(ranked(hits, question), hits["receipt"])
            if hits["receipt"] != request["receipt"]:
                raise ValueError("Run check again and review changed evidence")
            if action == "detail":
                items = ranked(hits, question)
                pos = request["number"]
                if not 1 <= pos <= len(items):
                    raise ValueError("No match at that position")
                kind, row = items[pos - 1]
                fields = (
                    ("kind", "title", "idea", "evidence", "note")
                    if kind == "catalog"
                    else ("id", "question", "state", "result", "source")
                )
                return {name: row[i] for i, name in enumerate(fields)}
            key = " ".join(terms(question))
            if db.execute(
                "SELECT 1 FROM runs WHERE key=? AND state='open'", (key,)
            ).fetchone():
                raise ValueError("Identical study already open")
            run = str(uuid.uuid4())
            cur = db.execute(
                "INSERT INTO runs(id,key,question,difference,state) VALUES(?,?,?,?,'open')",
                (run, key, question, clean(request["difference"])),
            )
            db.execute(
                "INSERT INTO history(rowid,question) VALUES(?,?)",
                (cur.lastrowid, question),
            )
            return {"id": run}
        if action != "finish":
            raise ValueError("Invalid action")
        run = str(uuid.UUID(request["id"]))
        state = request["state"]
        if state not in ("completed", "failed", "blocked", "inconclusive"):
            raise ValueError("Invalid state")
        outcome = (state, clean(request["result"]), clean(request["source"]))
        old = db.execute(
            "SELECT state,result,source,rowid FROM runs WHERE id=?", (run,)
        ).fetchone()
        if not old or (old[0] != "open" and old[:3] != outcome):
            raise ValueError("Unknown or already finalized run")
        if old[0] == "open":
            db.execute(
                "UPDATE runs SET state=?,result=?,source=?,finished=CURRENT_TIMESTAMP WHERE id=?",
                (*outcome, run),
            )
            db.execute(
                "UPDATE history SET result=? WHERE rowid=?", (outcome[1], old[3])
            )
        return {"id": run, "state": state}


def serve():
    os.umask(0o077)
    root = Path.home() / ".tradejournal-research"
    root.mkdir(mode=0o700, exist_ok=True)
    if (
        root.is_symlink()
        or root.stat().st_mode & 0o077
        or root.stat().st_uid != os.getuid()
    ):
        raise ValueError("Expected a private owner directory")
    path = root / "registry.sqlite"
    if path.is_symlink() or (path.exists() and path.stat().st_mode & 0o077):
        raise ValueError("Expected private registry file")
    with sqlite3.connect(path, timeout=15) as db:
        print(json.dumps(handle(db, json.load(sys.stdin)), ensure_ascii=False))


def remote(request):
    host = os.environ["TJ_RESEARCH_SSH"]
    if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.@-]*", host):
        raise ValueError("Expected a trusted SSH destination")
    code = Path(__file__).read_text()
    ssh = [
        "ssh",
        "-T",
        "-oBatchMode=yes",
        "-oStrictHostKeyChecking=yes",
        "-oConnectTimeout=8",
        host,
        "python3 -I -c " + shlex.quote(code) + " serve",
    ]
    reply = subprocess.run(
        ssh,
        input=json.dumps(request),
        stdout=subprocess.PIPE,
        text=True,
        check=True,
        timeout=40,
    )
    return json.loads(reply.stdout)


def catalog_rows(index):
    with sqlite3.connect(
        index.resolve(strict=True).as_uri() + "?mode=ro", uri=True
    ) as db:
        rows = db.execute(
            "SELECT kind,title,idea,aliases,evidence,note FROM studies ORDER BY rowid"
        ).fetchall()
    if {r[0] for r in rows} != {"Family", "Factory", "Workspace", "Archive"}:
        raise ValueError("Incomplete catalog")
    # Omit local absolute paths. Never transfer study files or outcome payloads.
    rows = [
        [a, b, c, d, "/".join(e.split("/")[-2:]) if a == "Workspace" else e, f]
        for a, b, c, d, e, f in rows
    ]
    return rows


def sync(index, request=None):
    rows = catalog_rows(index)
    expected = {"count": len(rows), "fingerprint": digest(rows)}
    query = dict(request or {"action": "probe"}, fingerprint=expected["fingerprint"])
    reply = remote(query)
    if isinstance(reply, dict) and reply.get("need_sync"):
        if query["action"] not in ("probe", "check") or catalog_rows(index) != rows:
            raise ValueError("Catalog changed. Run check again")
        uploaded = remote(
            {"action": "sync", "rows": rows, "previous": reply["previous"]}
        )
        if uploaded != expected:
            raise ValueError("Remote snapshot mismatch")
        reply = remote(query) if request else uploaded
        if isinstance(reply, dict) and reply.get("need_sync"):
            raise ValueError("Catalog changed during request")
    if not request and reply != expected:
        raise ValueError("Remote snapshot mismatch")
    return reply


def dispatch(request):
    index = os.environ.get("TJ_RESEARCH_INDEX")
    if index and request["action"] in ("begin", "check", "detail"):
        return sync(Path(index), request)
    return remote(request)


def launch(args):
    run = dispatch(
        {
            "action": "begin",
            "question": args.question,
            "receipt": args.receipt,
            "difference": args.difference,
        }
    )["id"]
    print("Registry run", run, flush=True)
    directory = Path.home() / ".tradejournal-research-runs" / str(uuid.UUID(run))
    directory.mkdir(parents=True, mode=0o700)
    output = directory / "result.json"
    pending = directory / "pending.json"
    outcome = {
        "state": "failed",
        "result": "Command interrupted or could not start",
        "source": run,
    }
    try:
        code = subprocess.call(
            args.command, env=dict(os.environ, TJ_RESEARCH_RESULT=str(output))
        )
        if code:
            outcome["result"] = "Nonzero command exit " + str(code)
        else:
            outcome = {
                "state": "inconclusive",
                "result": "Missing or invalid result metadata",
                "source": run,
            }
            if (
                output.is_file()
                and not output.is_symlink()
                and output.stat().st_size < 8192
            ):
                value = json.loads(output.read_text())
                if value["state"] in ("completed", "blocked", "inconclusive"):
                    outcome = {
                        "state": value["state"],
                        "result": clean(value["result"]),
                        "source": clean(value["source"]),
                    }
        return code or (2 if outcome["source"] == run else 0)
    finally:
        payload = dict(outcome, id=run, action="finish")
        pending.write_text(json.dumps(payload))
        try:
            print(remote(payload))
        except Exception:
            print("Delivery failed. Use retry", run, file=sys.stderr)
            raise
        pending.rename(directory / "sent.json")


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("sync").add_argument("index", type=Path)
    sub.add_parser("check").add_argument("question")
    p = sub.add_parser("detail")
    p.add_argument("question")
    p.add_argument("receipt")
    p.add_argument("number", type=int)
    for action in ("begin", "run"):
        p = sub.add_parser(action)
        for name in ("question", "receipt", "difference"):
            p.add_argument(name)
        if action == "run":
            p.add_argument("command", nargs=argparse.REMAINDER)
    p = sub.add_parser("finish")
    for name in ("id", "state", "result", "source"):
        p.add_argument(name)
    sub.add_parser("retry").add_argument("id")
    args = parser.parse_args()
    if args.action == "sync":
        reply = sync(args.index)
    elif args.action == "run":
        if not args.command:
            parser.error("Provide a study command")
        return launch(args)
    elif args.action == "retry":
        run = str(uuid.UUID(args.id))
        path = Path.home() / ".tradejournal-research-runs" / run / "pending.json"
        payload = json.loads(path.read_text())
        if payload.get("action") != "finish" or payload.get("id") != run:
            raise ValueError("Wrong pending file")
        reply = remote(payload)
        path.rename(path.with_name("sent.json"))
    else:
        reply = dispatch(vars(args))
    print(
        reply
        if isinstance(reply, str)
        else json.dumps(reply, indent=2, ensure_ascii=False)
    )


if __name__ == "__main__":
    if sys.argv[1:] == ["serve"]:
        serve()
    else:
        raise SystemExit(main())
