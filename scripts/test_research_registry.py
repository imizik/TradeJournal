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
        return self.request({"action": "check", "question": "ORB"})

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
        self.assertEqual(
            self.request({"action": "check", "question": "fixture"})["runs"][0][0], run
        )

    def test_distinctive_terms_beat_recent_noise(self):
        for q in ["ORB reversal"] + [f"exit fixture {i}" for i in range(12)]:
            receipt = self.request({"action": "check", "question": q})["receipt"]
            self.request(
                {
                    "action": "begin",
                    "question": q,
                    "receipt": receipt,
                    "difference": "synthetic comparison",
                }
            )
        hits = self.request({"action": "check", "question": "ORB reversal exit"})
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
                self.assertEqual(
                    reg.remote({"action": "check", "question": "orb"})["catalog"][0][1],
                    "P04",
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
