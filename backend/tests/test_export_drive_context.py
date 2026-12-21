from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

SCRIPT_PATH = Path(__file__).resolve().parents[2] / "scripts" / "export_drive_context.py"
SPEC = importlib.util.spec_from_file_location("export_drive_context", SCRIPT_PATH)
assert SPEC is not None and SPEC.loader is not None
export_drive_context = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = export_drive_context
SPEC.loader.exec_module(export_drive_context)


def test_export_bundles_excludes_secrets_and_tests(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    (repo / "docs" / "agent").mkdir(parents=True)
    (repo / "backend" / "app" / "routers").mkdir(parents=True)
    (repo / "backend" / "tests").mkdir(parents=True)
    (repo / "frontend" / "app").mkdir(parents=True)

    (repo / "README.md").write_text("# Demo Repo\n", encoding="utf-8")
    (repo / "docs" / "product-roadmap.md").write_text("# Roadmap\n", encoding="utf-8")
    (repo / "docs" / "agent" / "guide.md").write_text("# Guide\n", encoding="utf-8")
    (repo / "backend" / "app" / "main.py").write_text("app = object()\n", encoding="utf-8")
    (repo / "backend" / "app" / "routers" / "health.py").write_text("ok = True\n", encoding="utf-8")
    (repo / "frontend" / "app" / "page.tsx").write_text("export default function Page() {}\n", encoding="utf-8")

    # Files that must never be exported.
    (repo / ".env").write_text("API_KEY=super-secret\n", encoding="utf-8")
    (repo / "backend" / "app" / "client_secret.json").write_text('{"secret": 1}\n', encoding="utf-8")
    (repo / "backend" / "tests" / "test_ignore.py").write_text("assert True\n", encoding="utf-8")

    out_dir = tmp_path / "out"
    stats = export_drive_context.export_bundles(repo, out_dir)
    names = {s.filename for s in stats}

    assert "00-overview-and-roadmap.md" in names
    assert "01-docs-agent-contracts.md" in names
    assert "03-backend-api-models-ai.md" in names
    assert "05-frontend-app-and-lib.md" in names

    combined = "\n".join(p.read_text(encoding="utf-8") for p in out_dir.glob("*.md"))
    assert "super-secret" not in combined
    assert "client_secret.json" not in combined
    assert "test_ignore.py" not in combined
    assert "backend/app/main.py" in combined
    assert "frontend/app/page.tsx" in combined
