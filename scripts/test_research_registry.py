import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import research_registry as reg


class Registry(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.seed = {
            "action": "sync",
            "rows": [["Family", "P04", "breakout", "orb", "report", "retired"]],
        }
        self.request(self.seed)

    def request(self, request):
        return reg.handle(self.db, request)

    def check(self):
        return reg.prior(self.db, "ORB")

    def begin(self):
        return {
            "action": "begin",
            "question": "ORB",
            "difference": "different evidence",
            "receipt": self.check()["receipt"],
        }

    def test_race_duplicate_and_recovery(self):
        self.assertEqual(self.check()["catalog"][0][1], "P04")
        start = self.begin()
        run = self.request(start)["id"]
        with self.assertRaisesRegex(ValueError, "again"):
            self.request(start)
        with self.assertRaisesRegex(ValueError, "already open"):
            self.request(self.begin())
        finish = {
            "action": "finish",
            "id": run,
            "state": "completed",
            "result": "fixture only",
            "source": "study",
        }
        self.request(finish)
        self.request(finish)
        with self.assertRaisesRegex(ValueError, "finalized"):
            self.request(dict(finish, result="different"))
        self.request(dict(self.seed, rows=self.seed["rows"] * 2))
        self.assertEqual(self.check()["runs"][0][3], "fixture only")
        self.assertEqual(reg.prior(self.db, "fixture")["runs"][0][0], run)

    def test_distinctive_terms_beat_recent_noise(self):
        for q in ["ORB reversal"] + [f"exit fixture {i}" for i in range(12)]:
            receipt = reg.prior(self.db, q)["receipt"]
            self.request(
                {
                    "action": "begin",
                    "question": q,
                    "receipt": receipt,
                    "difference": "synthetic comparison",
                }
            )
        hits = reg.prior(self.db, "ORB reversal exit")
        self.assertEqual(hits["runs"][0][1], "ORB reversal")

    def test_fresh_catalog_required(self):
        with self.assertRaises(sqlite3.OperationalError):
            reg.handle(
                sqlite3.connect(":memory:"), {"action": "check", "question": "ORB"}
            )
        start = self.begin()
        self.request(dict(self.seed, rows=self.seed["rows"] * 2))
        with self.assertRaises(ValueError):
            self.request(start)

    def test_alias_beats_partial_hits(self):
        rows = [["Family", "P25", "calendar", "insider selling", "evidence", "safe"]]
        rows.extend(["Workspace", str(i), "selling", "", "", ""] for i in range(5))
        self.request(dict(self.seed, rows=rows))
        output = self.request({"action": "check", "question": "insider selling"})
        self.assertIn("1. P25", output)

    def test_preview_and_detail(self):
        self.request(
            dict(
                self.seed,
                rows=[
                    ["Family", str(n), "orb " + "한" * 100, "", "evidence", "safe"]
                    for n in range(6)
                ],
            )
        )
        q = {"action": "check", "question": "ORB"}
        preview = self.request(q)
        self.assertLess(len((preview + "\n").encode()), 200)
        self.assertEqual(len(preview.splitlines()), 4)
        detail = dict(q, action="detail", receipt=preview.split()[1], number=1)
        self.assertEqual(self.request(detail)["evidence"], "evidence")
        self.request(self.begin())
        with self.assertRaisesRegex(ValueError, "again"):
            self.request(detail)
        self.assertIn("1. open | ORB", self.request(q))
        self.assertIn("Manual review", self.request(dict(q, question="zzzzz")))

    def test_unchanged_snapshot_never_uploads_rows(self):
        path = self.root / "lookup.db"
        with sqlite3.connect(path) as db:
            db.execute("CREATE TABLE studies(kind,title,idea,aliases,evidence,note)")
            for kind in ["Factory", "Workspace", "Family", "Archive"]:
                db.execute(
                    "INSERT INTO studies VALUES(?, 'orb', '', '', '', '')", (kind,)
                )
        q = {"action": "check", "question": "ORB"}
        with patch.object(reg, "remote", side_effect=self.request) as send:
            reg.sync(path, q)
            self.assertEqual(sum("rows" in c.args[0] for c in send.call_args_list), 1)
            send.reset_mock()
            reg.sync(path, q)
            self.assertEqual(send.call_count, 1)
            self.assertNotIn("rows", send.call_args.args[0])
            with sqlite3.connect(path) as db:
                db.execute("UPDATE studies SET idea='new'")
            reg.sync(path, q)
            self.assertEqual(sum("rows" in c.args[0] for c in send.call_args_list), 1)

    def test_stale_clients_cannot_restore_an_old_receipt(self):
        older = self.seed["rows"]
        start = self.begin()
        self.request(dict(self.seed, rows=older * 2))
        newer = reg.snapshot(self.db)
        with (
            patch.object(reg, "catalog_rows", return_value=older),
            patch.object(reg, "remote", side_effect=self.request) as send,
        ):
            for action in ("begin", "detail"):
                with self.assertRaisesRegex(ValueError, "again"):
                    reg.sync(None, dict(start, action=action, number=1))
            self.assertFalse(any("rows" in c.args[0] for c in send.call_args_list))
        with self.assertRaisesRegex(ValueError, "Concurrent"):
            self.request(dict(self.seed, previous=reg.digest(older)))
        self.assertEqual(reg.snapshot(self.db), newer)
        self.assertFalse(self.check()["runs"])

    def test_transport(self):
        with patch.dict(os.environ, HOME=str(self.root), TJ_RESEARCH_SSH="example"):
            original = subprocess.run
            with patch.object(
                reg.subprocess,
                "run",
                side_effect=lambda cmd, **kw: original(
                    ["/bin/sh", "-c", cmd[-1]], **kw
                ),
            ):
                self.assertEqual(reg.remote(self.seed)["count"], 1)
                self.assertIn(
                    "P04",
                    reg.remote({"action": "check", "question": "orb"}),
                )

    def test_command_and_delivery(self):
        def transport(request):
            if request["action"] == "finish":
                raise OSError("offline")
            return self.request(request)

        command = "import os,json; json.dump(dict(state='completed',result='no difference',source='fixture'),open(os.environ['TJ_RESEARCH_RESULT'],'w'))"
        with patch.dict(os.environ, HOME=str(self.root), clear=True):
            with (
                patch.object(reg, "remote", side_effect=transport),
                patch.object(
                    sys,
                    "argv",
                    [
                        "reg",
                        "run",
                        "ORB",
                        self.check()["receipt"],
                        "new source",
                        "--",
                        sys.executable,
                        "-c",
                        command,
                    ],
                ),
                self.assertRaises(OSError),
            ):
                reg.main()
            run = self.check()["runs"][0][0]
            with patch.object(reg, "remote", side_effect=self.request):
                with patch.object(sys, "argv", ["reg", "retry", run]):
                    reg.main()
                self.assertEqual(self.check()["runs"][0][3], "no difference")
                for study, status in [
                    ("pass", "inconclusive"),
                    ("raise SystemExit(3)", "failed"),
                ]:
                    with patch.object(
                        sys,
                        "argv",
                        [
                            "reg",
                            "run",
                            "ORB",
                            self.check()["receipt"],
                            "new input",
                            "--",
                            sys.executable,
                            "-c",
                            study,
                        ],
                    ):
                        self.assertNotEqual(reg.main(), 0)
                    self.assertEqual(self.check()["runs"][0][2], status)


if __name__ == "__main__":
    unittest.main()
