"""Exercise the Actions resolver on a real throwaway merge with no network."""
import runpy
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / ".github/scripts/land.py"


def conflict(root, base=""):

    def git(*args, check=True):
        return subprocess.run(["git", *args], cwd=root, check=check, capture_output=True)

    git("init", "-q", "-b", "feature")
    git("config", "user.email", "test@example.com")
    git("config", "user.name", "Test")
    path = root / "items.py"
    path.write_text("items = [\n" + base + "]\n")
    git("add", ".")
    git("commit", "-qm", "base")
    git("checkout", "-qb", "origin/main")
    path.write_text('items = [\n    "lemon",\n]\n')
    git("commit", "-qam", "main")
    git("checkout", "-q", "feature")
    path.write_text('items = [\n    "orange",\n]\n')
    git("commit", "-qam", "branch")
    assert git("-c", "merge.conflictStyle=diff3", "merge", "origin/main", check=False).returncode == 1
    return path


@pytest.mark.parametrize("orders", [["manual"], [], ["branch_first", "main_first"], ["injected"], ["main_first"]])
def test_orders_only(monkeypatch, tmp_path, orders):
    path = conflict(tmp_path)
    before = path.read_bytes()
    monkeypatch.chdir(tmp_path)
    resolve = runpy.run_path(str(SCRIPT))["resolve"]
    monkeypatch.setitem(resolve.__globals__, "decide", lambda hunks, key: orders)
    if orders == ["main_first"]:
        resolve("fixture")
        assert path.read_text() == 'items = [\n    "lemon",\n    "orange",\n]\n'
        assert not subprocess.check_output(["git", "ls-files", "-u"])
    else:
        with pytest.raises(ValueError):
            resolve("fixture")
        assert path.read_bytes() == before


def test_replacements_never_reach_model(monkeypatch, tmp_path):
    path = conflict(tmp_path, '    "pear",\n')
    before = path.read_bytes()
    monkeypatch.chdir(tmp_path)
    resolve = runpy.run_path(str(SCRIPT))["resolve"]
    monkeypatch.setitem(resolve.__globals__, "decide", lambda *_: pytest.fail("sent a replacement"))
    with pytest.raises(ValueError, match="Unexpected conflict format"):
        resolve("fixture")
    assert path.read_bytes() == before
