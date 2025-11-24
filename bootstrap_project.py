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
import fnmatch
import json
import os
import subprocess
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Iterable, Sequence


def detect_repo_root(script_path: Path) -> Path:
    """Resolve the host project root (parent of agent-system)."""
    agent_system_dir = script_path.resolve().parent
    return agent_system_dir.parent


def _list_files_via_git(root: Path) -> list[Path] | None:
    try:
        result = subprocess.run(
            ["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z"],
            cwd=root,
            check=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
    except (subprocess.CalledProcessError, FileNotFoundError):
        return None
    entries = result.stdout.decode("utf-8", errors="ignore").split("\0")
    paths = []
    for rel in entries:
        if not rel:
            continue
        paths.append(root / rel)
    return paths


def _load_ignore_patterns(root: Path) -> list[str]:
    path = root / ".gitignore"
    if not path.exists():
        return []
    patterns = []
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        patterns.append(line)
    return patterns


def _is_ignored(rel_path: Path, patterns: Sequence[str]) -> bool:
    rel_str = rel_path.as_posix()
    parts = rel_path.parts
    for pattern in patterns:
        if pattern.startswith("!"):
            continue  # unsupported negation
        normalized = pattern.lstrip("/")
        is_dir_pattern = normalized.endswith("/")
        normalized = normalized.rstrip("/")
        if "/" in normalized or pattern.startswith("/"):
            target = rel_str
        else:
            target = parts[-1]
        if fnmatch.fnmatch(target, normalized):
            if not is_dir_pattern or normalized in rel_str:
                return True
        elif "/" not in normalized and target is parts[-1]:
            if "*" not in normalized and "?" not in normalized and normalized in parts:
                return True
    return False


def list_project_files(root: Path, max_files: int = 2000) -> list[Path]:
    files: list[Path]
    git_files = _list_files_via_git(root)
    if git_files is not None:
        files = git_files
    else:
        patterns = _load_ignore_patterns(root)
        files = []
        for path in root.rglob("*"):
            if not path.is_file():
                continue
            rel = path.relative_to(root)
            if ".git" in rel.parts or ".agent" in rel.parts:
                continue
            if _is_ignored(rel, patterns):
                continue
            files.append(path)
    filtered: list[Path] = []
    for path in files:
        rel = path.relative_to(root)
        if any(part in {"agent-system", "agent-information", ".agent", ".git"} for part in rel.parts):
            continue
        filtered.append(path)
        if len(filtered) >= max_files:
            break
    return filtered


def infer_languages(files: Iterable[Path]) -> list[str]:
    ext_map = {
        ".py": "Python",
        ".ts": "TypeScript",
        ".tsx": "TypeScript",
        ".js": "JavaScript",
        ".jsx": "JavaScript",
        ".mjs": "JavaScript",
        ".cjs": "JavaScript",
        ".html": "HTML",
        ".htm": "HTML",
        ".css": "CSS",
        ".scss": "SCSS / Sass",
        ".sass": "SCSS / Sass",
        ".less": "Less CSS",
        ".md": "Markdown",
        ".json": "JSON",
        ".java": "Java",
        ".go": "Go",
        ".rs": "Rust",
        ".rb": "Ruby",
        ".php": "PHP",
        ".cs": "C#",
        ".cpp": "C++",
        ".cxx": "C++",
        ".cc": "C++",
        ".c": "C",
        ".yaml": "YAML / Ansible / Kubernetes",
        ".yml": "YAML / Ansible / Kubernetes",
        ".sh": "Shell",
        ".bash": "Shell",
        ".ksh": "Shell",
        ".zsh": "Shell",
        ".ps1": "PowerShell",
        ".psm1": "PowerShell",
        ".tf": "Terraform / HCL",
        ".tfvars": "Terraform / HCL",
        ".hcl": "Terraform / HCL",
        ".nix": "Nix",
        ".tpl": "Helm",
        ".groovy": "Groovy / Jenkins",
        ".lua": "Lua",
        ".pl": "Perl",
        ".pm": "Perl",
        ".v": "Verilog",
        ".sv": "SystemVerilog",
        ".vhd": "VHDL",
        ".vhdl": "VHDL",
        ".wgsl": "WGSL",
        ".glsl": "GLSL",
        ".vert": "GLSL",
        ".frag": "GLSL",
        ".comp": "GLSL",
        ".hlsl": "HLSL",
        ".cl": "OpenCL C",
        ".sycl": "SYCL",
        ".spirv": "SPIR-V",
        ".spv": "SPIR-V",
        ".dockerfile": "Dockerfile",
    }
    special_filenames = {
        "dockerfile": "Dockerfile",
        "jenkinsfile": "Jenkinsfile / Groovy",
        "makefile": "Makefile",
    }
    counts: Counter[str] = Counter()
    for path in files:
        lang = ext_map.get(path.suffix.lower()) or special_filenames.get(path.name.lower())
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
