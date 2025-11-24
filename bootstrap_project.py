#!/usr/bin/env python3
"""
Project bootstrapper.

Usage:
    python agent-system/bootstrap_project.py

This command analyzes the host project (the parent directory of this
script) and produces the artifacts described in
spec/Autonomous-Agent-System-Specification.md:

* project_profile.json   -> snapshot of stack metadata and directories
* context_index.json     -> lightweight map of key files and summaries
* bootstrap-report.md    -> human-readable summary under .agent/docs/
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path
from typing import Iterable


def detect_repo_root(script_path: Path) -> Path:
    """Resolve the host project root (parent of agent-system)."""
    agent_system_dir = script_path.resolve().parent
    return agent_system_dir.parent


def list_project_files(root: Path, max_files: int = 2000) -> list[Path]:
    files: list[Path] = []
    for path in root.rglob("*"):
        if path.is_file() and ".agent" not in path.parts and ".git" not in path.parts:
            files.append(path)
            if len(files) >= max_files:
                break
    return files


def infer_languages(files: Iterable[Path]) -> list[str]:
    ext_map = {
        ".py": "Python",
        ".ts": "TypeScript",
        ".js": "JavaScript",
        ".tsx": "TypeScript",
        ".jsx": "JavaScript",
        ".java": "Java",
        ".go": "Go",
        ".rs": "Rust",
        ".rb": "Ruby",
        ".php": "PHP",
        ".cs": "C#",
        ".cpp": "C++",
        ".c": "C",
        ".html": "HTML",
        ".css": "CSS",
        ".md": "Markdown",
        ".json": "JSON",
        ".yaml": "YAML",
        ".yml": "YAML",
    }
    counts: Counter[str] = Counter()
    for path in files:
        lang = ext_map.get(path.suffix.lower())
        if lang:
            counts[lang] += 1
    return [lang for lang, _ in counts.most_common()]


def build_context_index(files: Iterable[Path], root: Path) -> dict[str, dict[str, str]]:
    index: dict[str, dict[str, str]] = {}
    for path in files:
        rel = path.relative_to(root)
        try:
            with path.open("r", encoding="utf-8", errors="ignore") as f:
                snippet = "".join(f.readline() for _ in range(5)).strip()
        except OSError:
            snippet = ""
        index[str(rel)] = {
            "size_bytes": str(path.stat().st_size),
            "preview": snippet,
        }
    return index


def write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")


def write_report(root: Path, languages: list[str], dirs: list[str], files_index: dict) -> None:
    report = [
        "# Bootstrap Report",
        "",
        f"- Generated: {datetime.utcnow().isoformat()}Z",
        f"- Project root: {root}",
        "",
        "## Languages Detected",
    ]
    report.extend(f"- {lang}" for lang in (languages or ["Unknown"]))
    report.append("")
    report.append("## Key Directories")
    report.extend(f"- {d}" for d in dirs)
    report.append("")
    report.append("## Sample Files")
    for rel, meta in list(files_index.items())[:20]:
        report.append(f"- **{rel}** ({meta['size_bytes']} bytes)")
    report.append("")
    target = root / "agent-information" / "docs" / "bootstrap-report.md"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("\n".join(report), encoding="utf-8")


def bootstrap_project(project_root: Path) -> None:
    files = list_project_files(project_root)
    languages = infer_languages(files)
    dirs = sorted({str(p.relative_to(project_root)) for p in project_root.iterdir() if p.is_dir() and p.name != ".agent"})
    context_index = build_context_index(files[:200], project_root)

    project_profile = {
        "generated_at": datetime.utcnow().isoformat() + "Z",
        "project_root": str(project_root),
        "languages": languages,
        "top_directories": dirs,
        "file_count_sampled": len(files),
    }

    output_root = project_root / "agent-information" / "bootstrap"
    write_json(output_root / "project_profile.json", project_profile)
    write_json(output_root / "context_index.json", context_index)
    write_report(project_root, languages, dirs, context_index)
    print("Bootstrap complete. Artifacts stored under agent-information/bootstrap/ and agent-information/docs/")


def main() -> None:
    parser = argparse.ArgumentParser(description="Bootstrap the host project for the agent system.")
    parser.add_argument("--root", type=Path, default=None, help="Project root (defaults to parent of agent-system).")
    args = parser.parse_args()

    script_path = Path(__file__)
    root = args.root or detect_repo_root(script_path)
    if not root.exists():
        print(f"Project root {root} does not exist.", file=sys.stderr)
        sys.exit(1)
    bootstrap_project(root)


if __name__ == "__main__":
    main()
