from __future__ import annotations

import asyncio
import json
import uuid
from dataclasses import dataclass, asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, Optional


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


@dataclass
class ApprovalDecisionRecord:
    decision: str
    actor: str
    note: str | None
    decided_at: str


@dataclass
class ApprovalPayload:
    approval_id: str
    scenario: str
    message: str
    raw_params: Dict[str, Any]
    created_at: str
    codex_event_id: str
    codex_tool_call_id: str
    codex_changes: Dict[str, Any]
    codex_reason: str | None
    codex_grant_root: str | None
    state: str = "pending"
    decision: Optional[ApprovalDecisionRecord] = None

    def to_dashboard_dict(self) -> Dict[str, Any]:
        data = asdict(self)
        data["codex_changes"] = self.codex_changes
        return data


class ApprovalManager:
    """Coordinates pending approval requests and decisions."""

    def __init__(self, agent_root: Path, on_update: Callable[[Dict[str, Any]], None] | None = None):
        self._agent_root = agent_root
        self._approvals_dir = agent_root / "approvals"
        self._approvals_dir.mkdir(parents=True, exist_ok=True)
        self._pending_path = self._approvals_dir / "pending.json"
        self._history_log = agent_root / "logs" / "approvals.jsonl"
        self._history_log.parent.mkdir(parents=True, exist_ok=True)
        self._pending: Dict[str, ApprovalPayload] = {}
        self._waiters: Dict[str, asyncio.Future[str]] = {}
        self._on_update = on_update
        self._load_pending()

    def _load_pending(self) -> None:
        if not self._pending_path.exists():
            return
        try:
            raw = json.loads(self._pending_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            return
        for item in raw:
            payload = ApprovalPayload(
                approval_id=item["approval_id"],
                scenario=item.get("scenario", "unknown"),
                message=item.get("message", ""),
                raw_params=item.get("raw_params", {}),
                created_at=item.get("created_at", utc_now_iso()),
                codex_event_id=item.get("codex_event_id", ""),
                codex_tool_call_id=item.get("codex_tool_call_id", ""),
                codex_changes=item.get("codex_changes", {}),
                codex_reason=item.get("codex_reason"),
                codex_grant_root=item.get("codex_grant_root"),
                state=item.get("state", "pending"),
                decision=None,
            )
            self._pending[payload.approval_id] = payload

    def _write_pending(self) -> None:
        data = [payload.to_dashboard_dict() for payload in self._pending.values()]
        self._pending_path.write_text(json.dumps(data, indent=2), encoding="utf-8")

    def list_pending(self) -> list[dict[str, Any]]:
        return [payload.to_dashboard_dict() for payload in self._pending.values()]

    def register(
        self,
        params: Dict[str, Any],
        scenario: str,
        message: str,
        changes: Dict[str, Any],
    ) -> tuple[ApprovalPayload, asyncio.Future[str]]:
        approval_id = params.get("codex_event_id") or str(uuid.uuid4())
        payload = ApprovalPayload(
            approval_id=approval_id,
            scenario=scenario,
            message=message,
            raw_params=params,
            created_at=utc_now_iso(),
            codex_event_id=params.get("codex_event_id", approval_id),
            codex_tool_call_id=params.get("codex_mcp_tool_call_id", ""),
            codex_changes=changes,
            codex_reason=params.get("codex_reason"),
            codex_grant_root=params.get("codex_grant_root"),
        )
        loop = asyncio.get_running_loop()
        future: asyncio.Future[str] = loop.create_future()
        self._pending[payload.approval_id] = payload
        self._waiters[payload.approval_id] = future
        self._write_pending()
        self._log({"event": "requested", "payload": payload.to_dashboard_dict()})
        self._notify_listeners(payload.to_dashboard_dict())
        return payload, future

    async def resolve(self, approval_id: str, decision: str, actor: str, note: str | None = None) -> bool:
        payload = self._pending.get(approval_id)
        if not payload:
            return False
        payload.state = "decided"
        payload.decision = ApprovalDecisionRecord(
            decision=decision,
            actor=actor,
            note=note,
            decided_at=utc_now_iso(),
        )
        self._pending.pop(approval_id, None)
        self._write_pending()
        self._log(
            {
                "event": "decided",
                "payload": payload.to_dashboard_dict(),
            }
        )
        future = self._waiters.pop(approval_id, None)
        if future and not future.done():
            future.set_result(decision)
        self._notify_listeners(payload.to_dashboard_dict())
        return True

    def fail(self, approval_id: str, reason: str) -> None:
        payload = self._pending.pop(approval_id, None)
        if not payload:
            return
        self._write_pending()
        self._log({"event": "failed", "payload": payload.to_dashboard_dict(), "reason": reason})
        future = self._waiters.pop(approval_id, None)
        if future and not future.done():
            future.set_exception(RuntimeError(reason))
        self._notify_listeners(payload.to_dashboard_dict())

    def _log(self, entry: dict[str, Any]) -> None:
        entry = {"timestamp": utc_now_iso(), **entry}
        with self._history_log.open("a", encoding="utf-8") as fp:
            fp.write(json.dumps(entry) + "\n")

    def set_update_handler(self, handler: Callable[[Dict[str, Any]], None]) -> None:
        self._on_update = handler

    def _notify_listeners(self, payload: dict[str, Any]) -> None:
        if not self._on_update:
            return
        try:
            self._on_update({"type": "approval_update", "payload": payload})
        except Exception:  # pragma: no cover
            pass
