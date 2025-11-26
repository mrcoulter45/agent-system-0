from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

REPO_ROOT = Path(__file__).resolve().parents[1]
STATE_PATH = REPO_ROOT / ".agent" / "state.json"
KNOWLEDGE_CATALOG_PATH = REPO_ROOT / ".agent" / "knowledge_catalog.json"


@dataclass
class PlannedChange:
    identifier: str
    summary: str
    files: list[str] = field(default_factory=list)
    docs: list[str] = field(default_factory=list)
    validations: list[str] = field(default_factory=list)
    notes: str | None = None


@dataclass
class WorkflowState:
    planned_change_version: int = 0
    planned_changes: list[PlannedChange] = field(default_factory=list)
    pending_fix_plan: dict[str, Any] | None = None
    queue: list[str] = field(default_factory=list)
    knowledge_snapshot: dict[str, str] = field(default_factory=dict)
    metadata: dict[str, Any] = field(default_factory=dict)


def load_workflow_state() -> WorkflowState:
    if not STATE_PATH.exists():
        return WorkflowState()
    try:
        data = json.loads(STATE_PATH.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return WorkflowState()

    planned_changes = [
        PlannedChange(
            identifier=entry.get("identifier", f"pc-{idx}"),
            summary=entry.get("summary", ""),
            files=entry.get("files", []) or [],
            docs=entry.get("docs", []) or [],
            validations=entry.get("validations", []) or [],
            notes=entry.get("notes"),
        )
        for idx, entry in enumerate(data.get("planned_changes", []))
    ]

    return WorkflowState(
        planned_change_version=data.get("planned_change_version", 0),
        planned_changes=planned_changes,
        pending_fix_plan=data.get("pending_fix_plan"),
        queue=data.get("queue", []) or [],
        knowledge_snapshot=data.get("knowledge_snapshot", {}) or {},
        metadata=data.get("metadata", {}) or {},
    )


def save_workflow_state(state: WorkflowState) -> None:
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "planned_change_version": state.planned_change_version,
        "planned_changes": [asdict(change) for change in state.planned_changes],
        "pending_fix_plan": state.pending_fix_plan,
        "queue": state.queue,
        "knowledge_snapshot": state.knowledge_snapshot,
        "metadata": state.metadata,
    }
    STATE_PATH.write_text(json.dumps(payload, indent=2), encoding="utf-8")


def write_knowledge_catalog(snapshot: dict[str, str]) -> None:
    """Persist the hashed knowledge catalog so MaintenanceAgent can read it deterministically."""
    KNOWLEDGE_CATALOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    entries = [
        {"path": path, "hash": digest}
        for path, digest in sorted(snapshot.items(), key=lambda item: item[0])
    ]
    payload = {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
        "entries": entries,
        "entry_count": len(entries),
    }
    KNOWLEDGE_CATALOG_PATH.write_text(json.dumps(payload, indent=2), encoding="utf-8")


def hash_files(paths: Iterable[Path]) -> dict[str, str]:
    """Return sha256 hashes for the provided files (relative paths)."""
    snapshot: dict[str, str] = {}
    for path in paths:
        try:
            content = path.read_bytes()
        except (FileNotFoundError, IsADirectoryError):
            continue
        digest = hashlib.sha256(content).hexdigest()
        snapshot[str(path.relative_to(REPO_ROOT))] = digest
    return snapshot


def capture_knowledge_snapshot() -> dict[str, str]:
    """Hash relevant knowledge artifacts to detect drift between runs."""
    knowledge_roots = [REPO_ROOT / ".agent" / "docs", REPO_ROOT / ".agent" / "knowledge"]
    files: list[Path] = []
    for root in knowledge_roots:
        if not root.exists():
            continue
        for candidate in root.rglob("*"):
            if candidate.is_file():
                files.append(candidate)
    return hash_files(files)
