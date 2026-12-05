#!/usr/bin/env python3
"""Export curated, AI Studio & Gemini-friendly Markdown context bundles.

Packs git-tracked source and documentation files (never secrets, .env files,
databases, tests, or build artifacts) into modular Markdown bundles sized to
fit cleanly inside Google AI Studio and Gemini chat context windows.

Usage:
    python3 scripts/export_drive_context.py --out /tmp/tradejournal-context
"""

from __future__ import annotations

import argparse
import datetime as dt
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent

ALLOWED_EXTENSIONS = {
    ".py",
    ".ts",
    ".tsx",
    ".js",
    ".jsx",
    ".mjs",
    ".md",
    ".sql",
    ".sh",
    ".yml",
    ".yaml",
    ".toml",
    ".json",
    ".css",
}

EXCLUDED_DIRS = {
    ".git",
    "node_modules",
    ".venv",
    "venv",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    ".next",
    "dist",
    "build",
    "coverage",
    "playwright-report",
    "test-results",
    "tests",
    "__tests__",
    "e2e",
    "fixtures",
}

EXCLUDED_FILENAMES = {
    "package-lock.json",
    "yarn.lock",
    "pnpm-lock.yaml",
    "uv.lock",
    "poetry.lock",
}

SECRET_NAME_RE = re.compile(
    r"(^|/)\.env(\.|$)|secret|credential|\.pem$|\.key$|\.p12$|\.pfx$|\.sqlite|\.db$",
    re.IGNORECASE,
)

# Max single file size to inline (bytes); larger files get a stub note instead.
MAX_INLINE_BYTES = 600_000

# Target max size per part when auto-splitting large bundles (~420k tokens).
TARGET_PART_BYTES = 1_700_000

OVERVIEW_FILES = [
    "README.md",
    "CLAUDE.md",
    "AGENTS.md",
    "docs/product-roadmap.md",
    "docs/workflow-consolidation-roadmap.md",
    "docs/charts-roadmap.md",
    "docs/agentic-trading-roadmap.md",
    "docs/advisor-roadmap.md",
    "docs/strategy-workbench-roadmap.md",
    "docs/swing-strategy-roadmap.md",
    "docs/symbol-info-roadmap.md",
]

LANG_BY_EXT = {
    ".py": "python",
    ".ts": "ts",
    ".tsx": "tsx",
    ".js": "js",
    ".jsx": "jsx",
    ".mjs": "js",
    ".md": "markdown",
    ".sql": "sql",
    ".sh": "bash",
    ".yml": "yaml",
    ".yaml": "yaml",
    ".toml": "toml",
    ".json": "json",
    ".css": "css",
}


@dataclass(frozen=True)
class BundleStats:
    filename: str
    description: str
    file_count: int
    size_bytes: int

    @property
    def est_tokens(self) -> int:
        return self.size_bytes // 4


def _git_output(repo_root: Path, *args: str) -> str | None:
    try:
        proc = subprocess.run(
            ["git", *args],
            cwd=repo_root,
            capture_output=True,
            text=True,
            check=True,
        )
        return proc.stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return None


def list_candidate_files(repo_root: Path) -> list[str]:
    """Return sorted repo-relative POSIX paths for safe text files."""
    tracked = _git_output(repo_root, "ls-files")
    if tracked:
        raw_paths = [line.strip() for line in tracked.splitlines() if line.strip()]
    else:
        raw_paths = []
        for dirpath, dirnames, filenames in os.walk(repo_root):
            dirnames[:] = sorted(d for d in dirnames if d not in EXCLUDED_DIRS)
            for name in sorted(filenames):
                rel = Path(dirpath, name).relative_to(repo_root).as_posix()
                raw_paths.append(rel)

    selected: list[str] = []
    for rel in sorted(set(raw_paths)):
        parts = rel.split("/")
        if any(part in EXCLUDED_DIRS for part in parts[:-1]):
            continue
        filename = parts[-1]
        if filename in EXCLUDED_FILENAMES:
            continue
        if SECRET_NAME_RE.search(rel):
            continue
        if Path(filename).suffix.lower() not in ALLOWED_EXTENSIONS:
            continue
        full_path = repo_root / rel
        if not full_path.is_file():
            continue
        selected.append(rel)
    return selected


def build_repo_tree(rel_paths: list[str], max_depth: int = 3) -> str:
    """Build a compact directory tree summary up to max_depth."""
    counts: dict[str, int] = {}
    top_files: list[str] = []
    for rel in rel_paths:
        parts = rel.split("/")
        if len(parts) == 1:
            top_files.append(rel)
            continue
        prefix = "/".join(parts[: min(len(parts) - 1, max_depth)])
        counts[prefix] = counts.get(prefix, 0) + 1

    lines = ["```text", "TradeJournal/"]
    for f in sorted(top_files):
        lines.append(f"  {f}")
    for folder in sorted(counts):
        lines.append(f"  {folder}/ ({counts[folder]} files)")
    lines.append("```")
    return "\n".join(lines)


def _fence_for(content: str) -> str:
    """Pick a markdown fence longer than any backtick run in content."""
    longest = 0
    for match in re.finditer(r"`+", content):
        longest = max(longest, len(match.group(0)))
    return "`" * max(3, longest + 1)


def render_file_section(repo_root: Path, rel_path: str) -> str:
    full_path = repo_root / rel_path
    size = full_path.stat().st_size
    if size > MAX_INLINE_BYTES:
        return (
            f"## `{rel_path}`\n\n"
            f"_Omitted from inline bundle ({size:,} bytes exceeds {MAX_INLINE_BYTES:,}-byte cap)._\n\n"
        )
    try:
        text = full_path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        return f"## `{rel_path}`\n\n_Omitted (non-UTF-8 file)._\n\n"

    ext = Path(rel_path).suffix.lower()
    lang = LANG_BY_EXT.get(ext, "")
    fence = _fence_for(text)
    body = text if text.endswith("\n") else text + "\n"
    return f"## `{rel_path}`\n\n{fence}{lang}\n{body}{fence}\n\n"


def split_balanced(
    repo_root: Path, rel_paths: list[str], target_bytes: int = TARGET_PART_BYTES
) -> list[list[str]]:
    """Split paths into contiguous chunks roughly under target_bytes each."""
    if not rel_paths:
        return []
    chunks: list[list[str]] = []
    current: list[str] = []
    current_bytes = 0
    for rel in rel_paths:
        size = min((repo_root / rel).stat().st_size, MAX_INLINE_BYTES)
        if current and current_bytes + size > target_bytes:
            chunks.append(current)
            current = []
            current_bytes = 0
        current.append(rel)
        current_bytes += size
    if current:
        chunks.append(current)
    return chunks


def _write_bundle(
    out_dir: Path,
    filename: str,
    title: str,
    description: str,
    header_extra: str,
    repo_root: Path,
    rel_paths: list[str],
    meta_lines: list[str],
) -> BundleStats:
    parts = [f"# {title}\n\n", *meta_lines, "\n"]
    if header_extra:
        parts.append(header_extra.rstrip() + "\n\n")
    parts.append(f"**Included files ({len(rel_paths)}):**\n\n")
    for rel in rel_paths:
        parts.append(f"- `{rel}`\n")
    parts.append("\n---\n\n")
    for rel in rel_paths:
        parts.append(render_file_section(repo_root, rel))

    content = "".join(parts)
    dest = out_dir / filename
    dest.write_text(content, encoding="utf-8")
    return BundleStats(
        filename=filename,
        description=description,
        file_count=len(rel_paths),
        size_bytes=len(content.encode("utf-8")),
    )


def export_bundles(repo_root: Path, out_dir: Path) -> list[BundleStats]:
    out_dir.mkdir(parents=True, exist_ok=True)
    # Remove stale generated markdown files from previous runs.
    for old in out_dir.glob("*.md"):
        old.unlink()

    all_files = list_candidate_files(repo_root)
    all_set = set(all_files)

    sha = _git_output(repo_root, "rev-parse", "--short", "HEAD") or "unknown"
    branch = _git_output(repo_root, "rev-parse", "--abbrev-ref", "HEAD") or "unknown"
    generated_at = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    meta_lines = [
        f"> Generated from TradeJournal (`{branch}` @ `{sha}`) on {generated_at}.\n",
    ]

    overview_paths = [p for p in OVERVIEW_FILES if p in all_set]
    overview_set = set(overview_paths)

    docs_agent = [p for p in all_files if p.startswith("docs/agent/") and p.endswith(".md")]
    docs_features = [
        p
        for p in all_files
        if p.startswith("docs/")
        and not p.startswith("docs/agent/")
        and p not in overview_set
        and p.endswith(".md")
    ]
    backend_api = [
        p
        for p in all_files
        if p.startswith("backend/app/")
        and not p.startswith("backend/app/engine/")
        and p.endswith((".py", ".sql", ".md"))
    ]
    backend_engine = [
        p
        for p in all_files
        if p.startswith("backend/app/engine/") and p.endswith((".py", ".sql", ".md"))
    ]
    frontend_app_lib = [
        p
        for p in all_files
        if (
            p in {"frontend/package.json", "frontend/next.config.js", "frontend/proxy.ts"}
            or p.startswith("frontend/app/")
            or p.startswith("frontend/lib/")
        )
    ]
    frontend_components = [
        p for p in all_files if p.startswith("frontend/components/")
    ]
    research_and_scripts = [
        p
        for p in all_files
        if (p.startswith("research/") or p.startswith("scripts/"))
        and p.endswith((".md", ".py", ".sql", ".sh"))
    ]

    stats: list[BundleStats] = []

    def add_group(
        base_name: str,
        title: str,
        description: str,
        paths: list[str],
        header_extra: str = "",
        allow_split: bool = True,
    ) -> None:
        if not paths:
            return
        chunks = split_balanced(repo_root, paths) if allow_split else [paths]
        if len(chunks) == 1:
            stats.append(
                _write_bundle(
                    out_dir=out_dir,
                    filename=f"{base_name}.md",
                    title=title,
                    description=description,
                    header_extra=header_extra,
                    repo_root=repo_root,
                    rel_paths=chunks[0],
                    meta_lines=meta_lines,
                )
            )
            return
        for idx, chunk in enumerate(chunks, start=1):
            stats.append(
                _write_bundle(
                    out_dir=out_dir,
                    filename=f"{base_name}-part{idx}.md",
                    title=f"{title} (Part {idx}/{len(chunks)})",
                    description=f"{description} — part {idx} of {len(chunks)}",
                    header_extra=header_extra if idx == 1 else "",
                    repo_root=repo_root,
                    rel_paths=chunk,
                    meta_lines=meta_lines,
                )
            )

    repo_tree = "## Repository Map\n\n" + build_repo_tree(all_files)
    add_group(
        "01-docs-agent-contracts",
        "TradeJournal — Agent & Architecture Contracts",
        "Engineering contracts, domain rules, and subsystem guides in docs/agent/",
        docs_agent,
    )
    add_group(
        "02-docs-feature-specs",
        "TradeJournal — Feature Specs & Research Docs",
        "Feature specifications, broker audits, charts & radar design docs in docs/",
        docs_features,
    )
    add_group(
        "03-backend-api-models-ai",
        "TradeJournal — Backend API, Models, Jobs & AI",
        "FastAPI entrypoint, SQLAlchemy models, routers, background jobs, and AI modules",
        backend_api,
    )
    add_group(
        "04-backend-engine",
        "TradeJournal — Backend Engine",
        "Core trading, reconciliation, market data, charting, radar, and strategy engines",
        backend_engine,
    )
    add_group(
        "05-frontend-app-and-lib",
        "TradeJournal — Frontend Routes & Libraries",
        "Next.js pages/routes, API clients, hooks, and shared TypeScript utilities",
        frontend_app_lib,
    )
    add_group(
        "06-frontend-components",
        "TradeJournal — Frontend Components",
        "React UI components across charts, journal, radar, and research workspaces",
        frontend_components,
    )
    add_group(
        "07-research-and-scripts",
        "TradeJournal — Research & Scripts",
        "Research notes, notebooks/scripts, and automation tooling",
        research_and_scripts,
    )

    # Build 00-overview last so it includes the exact manifest table of all bundles.
    manifest_lines = [
        "## Bundle Index (Attach Only What You Need)",
        "",
        "| Bundle | Contents | Files | Est. Tokens |",
        "|---|---|---:|---:|",
    ]
    for item in stats:
        manifest_lines.append(
            f"| `{item.filename}` | {item.description} | {item.file_count} | ~{item.est_tokens:,} |"
        )
    manifest_lines.extend(["", repo_tree])

    overview_stat = _write_bundle(
        out_dir=out_dir,
        filename="00-overview-and-roadmap.md",
        title="TradeJournal — Overview, Repo Map & Roadmaps",
        description="Always-attach overview: bundle index, repo map, README, CLAUDE.md, and roadmaps",
        header_extra="\n".join(manifest_lines),
        repo_root=repo_root,
        rel_paths=overview_paths,
        meta_lines=meta_lines,
    )
    return [overview_stat, *stats]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Export curated TradeJournal Markdown bundles for Google Drive / AI Studio."
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=REPO_ROOT / "tmp" / "drive-context",
        help="Output directory for generated Markdown bundles.",
    )
    parser.add_argument(
        "--repo-root",
        type=Path,
        default=REPO_ROOT,
        help="Repository root directory.",
    )
    args = parser.parse_args(argv)

    stats = export_bundles(args.repo_root.resolve(), args.out.resolve())
    total_bytes = sum(s.size_bytes for s in stats)
    print(f"Exported {len(stats)} bundles to {args.out.resolve()} ({total_bytes / 1024 / 1024:.2f} MB, ~{total_bytes // 4:,} tokens total):")
    for s in stats:
        print(f"  - {s.filename:36s} {s.file_count:3d} files  {s.size_bytes / 1024:7.1f} KB  (~{s.est_tokens:,} tokens)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
