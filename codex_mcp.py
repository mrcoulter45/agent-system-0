from __future__ import annotations

import asyncio
import asyncio.subprocess
import importlib.util
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import textwrap
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

try:
    from mcp.types import ElicitRequestParams, ElicitResult
except ImportError:  # pragma: no cover
    if not os.getenv("AGENT_SYSTEM_TEST_MODE"):
        raise

    class ElicitRequestParams:  # type: ignore[no-redef]
        def __init__(self, **kwargs):
            self.__dict__.update(kwargs)

        def model_dump(self) -> dict[str, Any]:
            return dict(self.__dict__)

        @property
        def message(self) -> str:
            return self.__dict__.get("message", "")

    class ElicitResult:  # type: ignore[no-redef]
        def __init__(self, action: str, content: Optional[dict[str, Any]] = None):
            self.action = action
            self.content = content

try:
    from typing import Literal
except ImportError:  # Python 3.7 compatibility
    from typing_extensions import Literal

try:
    from dotenv import load_dotenv
except ImportError:  # pragma: no cover
    def load_dotenv(*_args, **_kwargs):
        return False

try:
    from openai import AsyncOpenAI
except ImportError:  # pragma: no cover
    if not os.getenv("AGENT_SYSTEM_TEST_MODE"):
        raise

    class AsyncOpenAI:  # type: ignore[no-redef]
        def __init__(self, *args, **kwargs):
            raise RuntimeError("AsyncOpenAI is unavailable outside AGENT_SYSTEM_TEST_MODE.")
try:
    from pydantic import BaseModel, ConfigDict, RootModel
except ImportError:  # pragma: no cover
    if not os.getenv("AGENT_SYSTEM_TEST_MODE"):
        raise

    class BaseModel:  # type: ignore[no-redef]
        def __init__(self, **kwargs):
            for key, value in kwargs.items():
                setattr(self, key, value)

    class RootModel:  # type: ignore[no-redef]
        def __init__(self, root):
            self.root = root

    class ConfigDict(dict):  # type: ignore[no-redef]
        def __init__(self, **kwargs):
            super().__init__(**kwargs)

FRAMEWORKS_SPEC = importlib.util.spec_from_file_location(
    "agent_system_frameworks", Path(__file__).with_name("frameworks.py")
)
frameworks = importlib.util.module_from_spec(FRAMEWORKS_SPEC)
sys.modules.setdefault("agent_system_frameworks", frameworks)
assert FRAMEWORKS_SPEC.loader is not None
FRAMEWORKS_SPEC.loader.exec_module(frameworks)

LOGGING_SPEC = importlib.util.spec_from_file_location(
    "agent_system_logging", Path(__file__).with_name("agent_logging.py")
)
agent_logging = importlib.util.module_from_spec(LOGGING_SPEC)
sys.modules.setdefault("agent_system_logging", agent_logging)
assert LOGGING_SPEC.loader is not None
LOGGING_SPEC.loader.exec_module(agent_logging)

if os.getenv("AGENT_SYSTEM_VERBOSE_LOGGING", "0").lower() in {"1", "true", "yes"}:
    agent_logging.enable_verbose_stdout_logging()

LOG = agent_logging.get_logger()

HTTPX_AVAILABLE = True
if os.getenv("AGENT_SYSTEM_TEST_MODE"):
    httpx = None  # type: ignore[assignment]
else:
    try:
        import httpx
    except ImportError:  # pragma: no cover
        HTTPX_AVAILABLE = False
        httpx = None  # type: ignore[assignment]

try:
    if __package__:
        from .workflow_state import (  # type: ignore[import-not-found]
            PlannedChange,
            WorkflowState,
            capture_knowledge_snapshot,
            KNOWLEDGE_CATALOG_PATH,
            STATE_PATH,
            load_workflow_state,
            save_workflow_state,
            write_knowledge_catalog,
        )
        from .approvals import ApprovalManager  # type: ignore[import-not-found]
        from .dashboard_server import DashboardRuntime  # type: ignore[import-not-found]
    else:
        raise ImportError
except (ImportError, ValueError):  # pragma: no cover - fallback for script/test loading
    from workflow_state import (
        PlannedChange,
        WorkflowState,
        capture_knowledge_snapshot,
        KNOWLEDGE_CATALOG_PATH,
        STATE_PATH,
        load_workflow_state,
        save_workflow_state,
        write_knowledge_catalog,
    )
    from approvals import ApprovalManager
    from dashboard_server import DashboardRuntime

if os.getenv("AGENT_SYSTEM_TEST_MODE"):
    AgentMCPServerStdio = None  # type: ignore[assignment]
else:  # pragma: no cover - real runtime import
    try:
        if __package__:
            from .mcp_client import AgentMCPServerStdio  # type: ignore[import-not-found]
        else:
            raise ImportError
    except (ImportError, ValueError):
        from mcp_client import AgentMCPServerStdio

REPO_ROOT = Path(__file__).resolve().parent.parent
_ORIGINAL_CWD = Path.cwd().resolve()
_EXPECTED_VENV = REPO_ROOT / "agent-system" / ".venv"
_LAYOUT_GUARD_SKIP = {".git", ".agent", "agent-system", "agent-information", ".env", ".DS_Store"}


def _enforce_repo_root_execution() -> None:
    if _ORIGINAL_CWD != REPO_ROOT.resolve():
        raise RuntimeError(
            "agent-system/codex_mcp.py must be run from the project root. "
            f"Run `cd {REPO_ROOT}` and re-run `python agent-system/codex_mcp.py`."
        )


def _build_project_context_summary() -> str:
    profile_path = REPO_ROOT / "agent-information" / "bootstrap" / "project_profile.json"
    languages: list[str] = []
    directories: list[str] = []
    if profile_path.exists():
        try:
            data = json.loads(profile_path.read_text())
            languages = data.get("languages") or []
            directories = data.get("top_directories") or []
        except Exception:
            languages = []
            directories = []
    if not directories:
        directories = sorted(
            child.name
            for child in REPO_ROOT.iterdir()
            if child.is_dir() and child.name not in _LAYOUT_GUARD_SKIP
        )
    lines = [
        f"- Languages detected: {', '.join(languages) if languages else 'unknown'}",
        f"- Existing directories: {', '.join(directories) if directories else 'none'}",
        "- Guardrail: modify these artifacts in place; do not rebuild or delete them.",
    ]
    return "\n".join(lines)


def _discover_protected_entries() -> list[Path]:
    entries: list[Path] = []
    for child in REPO_ROOT.iterdir():
        if child.name in _LAYOUT_GUARD_SKIP:
            continue
        entries.append(child.relative_to(REPO_ROOT))
    return entries


def _assert_project_layout_intact() -> None:
    if os.getenv("AGENT_SYSTEM_ALLOW_LAYOUT_CHANGES", "").lower() in {"1", "true", "yes"}:
        return
    missing: list[str] = []
    for rel_path in _PROTECTED_ENTRIES:
        if not (REPO_ROOT / rel_path).exists():
            missing.append(rel_path.as_posix())
    if missing:
        joined = ", ".join(missing)
        raise RuntimeError(
            "Protected project entries disappeared during the run. "
            f"Refusing to continue because the existing codebase would be lost: {joined}. "
            "Set AGENT_SYSTEM_ALLOW_LAYOUT_CHANGES=1 to override this guard (not recommended)."
        )


_enforce_repo_root_execution()
# Ensure all agent commands run relative to the host project root, keeping
# agent-system/ read-only and project-agnostic.
os.chdir(REPO_ROOT)
PROJECT_CONTEXT_SUMMARY = _build_project_context_summary()
_PROTECTED_ENTRIES = _discover_protected_entries()
PROJECT_CONTEXT_BLOCK = (
    "Project context:\n"
    f"{PROJECT_CONTEXT_SUMMARY}\n"
    "All tasks are incremental additions. Never delete or recreate existing root directories.\n\n"
)


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _format_utc(timespec: Optional[str] = None) -> str:
    stamp = _utc_now()
    iso = stamp.isoformat(timespec=timespec) if timespec else stamp.isoformat()
    return iso.replace("+00:00", "Z")


def _format_utc_from_timestamp(timestamp: float, timespec: str = "seconds") -> str:
    return datetime.fromtimestamp(timestamp, timezone.utc).isoformat(timespec=timespec).replace("+00:00", "Z")


def _parse_utc(value: Optional[str]) -> Optional[datetime]:
    if not value:
        return None
    text = value.strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        return None



@dataclass
class FixPlanStep:
    identifier: str
    summary: str
    details: str
    targets: list[str]
    validations: list[str]
    risk: str


@dataclass
class FixPlan:
    summary: str
    risk: str
    steps: list[FixPlanStep]


@dataclass
class FixPlanReviewReport:
    status: str
    comments: str
    required_changes: list[str]


@dataclass
class SafetyApprovalDecision:
    status: str
    notes: str


def _extract_json_payload(text: str) -> dict[str, Any]:
    """Best-effort extraction of a JSON object from an LLM response."""
    text = (text or "").strip()
    if not text:
        raise ValueError("Empty response from agent.")
    # Prefer fenced code blocks
    fenced = re.findall(r"```(?:json)?\s*(\{.*?\})```", text, re.DOTALL)
    candidates = fenced if fenced else re.findall(r"\{.*\}", text, re.DOTALL)
    for candidate in candidates:
        try:
            return json.loads(candidate)
        except json.JSONDecodeError:
            continue
    # Final attempt: parse entire text
    return json.loads(text)


def _build_fix_plan(payload: dict[str, Any]) -> FixPlan:
    steps_payload = payload.get("steps") or []
    steps: list[FixPlanStep] = []
    for raw in steps_payload:
        if not isinstance(raw, dict):
            continue
        steps.append(
            FixPlanStep(
                identifier=str(raw.get("id") or raw.get("identifier") or f"step-{len(steps)+1}"),
                summary=raw.get("summary") or raw.get("title") or "No summary provided",
                details=raw.get("details") or raw.get("description") or "",
                targets=[str(t) for t in (raw.get("targets") or raw.get("target_files") or [])],
                validations=[str(v) for v in (raw.get("validations") or raw.get("validation_commands") or [])],
                risk=(raw.get("risk") or "low").lower(),
            )
        )
    if not steps:
        raise ValueError("Fix plan contained no actionable steps.")
    return FixPlan(
        summary=payload.get("summary") or "No summary provided",
        risk=(payload.get("risk") or payload.get("overall_risk") or "low").lower(),
        steps=steps,
    )


def _build_review_report(payload: dict[str, Any]) -> FixPlanReviewReport:
    return FixPlanReviewReport(
        status=(payload.get("status") or "changes_required").lower(),
        comments=payload.get("comments") or payload.get("notes") or "",
        required_changes=[str(item) for item in (payload.get("required_changes") or [])],
    )


def _build_safety_decision(payload: dict[str, Any]) -> SafetyApprovalDecision:
    return SafetyApprovalDecision(
        status=(payload.get("status") or "rejected").lower(),
        notes=payload.get("notes") or payload.get("comments") or "",
    )


def _summarize_failure_output(output: str, limit: int = 1500) -> str:
    text = (output or "").strip()
    if len(text) <= limit:
        return text
    return text[: limit - 3] + "..."


def _format_fix_plan_note(
    plan: FixPlan, review: FixPlanReviewReport, safety: Optional[SafetyApprovalDecision], failure_excerpt: str
) -> str:
    lines = [
        "**Pending Fix Plan**",
        f"Summary: {plan.summary}",
        f"Plan risk: {plan.risk}",
        "Steps:",
    ]
    for step in plan.steps:
        targets = ", ".join(step.targets) if step.targets else "unspecified"
        validations = ", ".join(step.validations) if step.validations else "none listed"
        lines.append(f"- {step.identifier}: {step.summary} (targets: {targets}; validations: {validations})")
    lines.extend(
        [
            f"Review status: {review.status}",
            f"Review comments: {review.comments}" if review.comments else "Review comments: (none)",
        ]
    )
    if review.required_changes:
        lines.append(f"Required adjustments: {', '.join(review.required_changes)}")
    if safety:
        lines.append(f"Safety decision: {safety.status} ({safety.notes or 'no notes'})")
    lines.append(f"Failure excerpt: {failure_excerpt}")
    return "\n".join(lines)


def _record_fix_plan_artifacts(
    iteration: int,
    plan: FixPlan,
    review: FixPlanReviewReport,
    safety: Optional[SafetyApprovalDecision],
    failure_excerpt: str,
) -> Path:
    payload = {
        "run_id": RUN_ID,
        "iteration": iteration,
        "generated_at": _format_utc(),
        "failure_excerpt": failure_excerpt,
        "plan": {
            "summary": plan.summary,
            "risk": plan.risk,
            "steps": [
                {
                    "id": step.identifier,
                    "summary": step.summary,
                    "details": step.details,
                    "targets": step.targets,
                    "validations": step.validations,
                    "risk": step.risk,
                }
                for step in plan.steps
            ],
        },
        "review": {
            "status": review.status,
            "comments": review.comments,
            "required_changes": review.required_changes,
        },
        "safety": {"status": safety.status, "notes": safety.notes} if safety else None,
    }
    target = _FIX_PLAN_DIR / f"{RUN_ID}-it{iteration}-fixplan.json"
    target.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return target


def _plan_to_json(plan: FixPlan) -> str:
    return json.dumps(
        {
            "summary": plan.summary,
            "risk": plan.risk,
            "steps": [
                {
                    "id": step.identifier,
                    "summary": step.summary,
                    "details": step.details,
                    "targets": step.targets,
                    "validations": step.validations,
                    "risk": step.risk,
                }
                for step in plan.steps
            ],
        },
        indent=2,
    )


def _build_fix_planner_agent() -> Agent:
    return Agent(
        name="FixPlanner",
        instructions=(
            f"""{RECOMMENDED_PROMPT_PREFIX}{PROJECT_CONTEXT_BLOCK}"""
            "You are the FixPlanner. Given the workflow task and the latest findings, "
            "produce a JSON plan describing how to remediate the issues. Respond with JSON only.\n"
            "Schema:\n"
            "{\n"
            '  "summary": string,\n'
            '  "risk": "low" | "medium" | "high",\n'
            '  "steps": [\n'
            "    {\n"
            '      "id": string,\n'
            '      "summary": string,\n'
            '      "details": string,\n'
            '      "targets": string[],\n'
            '      "validations": string[],\n'
            '      "risk": "low" | "medium" | "high"\n'
            "    }\n"
            "  ]\n"
            "}\n"
            "Keep steps scoped and reference concrete files/tests."
        ),
        model="gpt-5",
    )


def _build_fix_plan_review_agent() -> Agent:
    return Agent(
        name="FixPlanReview",
        instructions=(
            f"""{RECOMMENDED_PROMPT_PREFIX}{PROJECT_CONTEXT_BLOCK}"""
            "You are FixPlanReview. Inspect the proposed FixPlan JSON for safety, policy, and feasibility. "
            "Respond with JSON only: {\"status\": \"approved\"|\"changes_required\"|\"needs_safety\", "
            "\"comments\": string, \"required_changes\": string[]}. "
            "Use 'needs_safety' if risk is high or the plan impacts critical assets."
        ),
        model="gpt-5",
    )


def _build_safety_approval_agent() -> Agent:
    return Agent(
        name="SafetyApproval",
        instructions=(
            f"""{RECOMMENDED_PROMPT_PREFIX}{PROJECT_CONTEXT_BLOCK}"""
            "You are the SafetyApprovalAgent. Review the FixPlan and reviewer comments. "
            "Respond with JSON only: {\"status\": \"approved\"|\"rejected\", \"notes\": string}. "
            "Reject only when the plan poses unacceptable risk."
        ),
        model="gpt-5",
    )


async def _run_fix_planner_agent(failure_summary: str) -> FixPlan:
    agent = _build_fix_planner_agent()
    prompt = (
        "### Workflow Task\n"
        f"{_BASE_TASK_LIST}\n\n"
        "### Latest Findings\n"
        f"{failure_summary}\n\n"
        "Produce the JSON FixPlan described above."
    )
    result = await Runner.run(agent, prompt, max_turns=6)
    payload = _extract_json_payload(getattr(result, "final_output", "") or "")
    return _build_fix_plan(payload)


async def _run_fix_plan_review_agent(plan: FixPlan, failure_summary: str) -> FixPlanReviewReport:
    agent = _build_fix_plan_review_agent()
    plan_json = _plan_to_json(plan)
    prompt = (
        "### Proposed FixPlan\n"
        f"{plan_json}\n\n"
        "### Findings\n"
        f"{failure_summary}\n\n"
        "Respond with the JSON schema described above."
    )
    result = await Runner.run(agent, prompt, max_turns=4)
    payload = _extract_json_payload(getattr(result, "final_output", "") or "")
    return _build_review_report(payload)


async def _run_safety_approval_agent(
    plan: FixPlan, review: FixPlanReviewReport, failure_summary: str
) -> SafetyApprovalDecision:
    agent = _build_safety_approval_agent()
    review_json = json.dumps(
        {
            "status": review.status,
            "comments": review.comments,
            "required_changes": review.required_changes,
        },
        indent=2,
    )
    prompt = (
        "### Proposed FixPlan\n"
        f"{_plan_to_json(plan)}\n\n"
        "### Review Summary\n"
        f"{review_json}\n\n"
        "### Findings\n"
        f"{failure_summary}\n\n"
        "Respond with the JSON schema described above."
    )
    result = await Runner.run(agent, prompt, max_turns=4)
    payload = _extract_json_payload(getattr(result, "final_output", "") or "")
    return _build_safety_decision(payload)


async def _handle_regression(iteration: int, failure_output: str) -> None:
    summary = _summarize_failure_output(failure_output)
    print("[Codex MCP] Regression detected; synthesizing FixPlan.", flush=True)
    _log_agent_status("FixPlanner", "regression", "detected", summary, extra={"iteration": iteration})
    plan = await _run_fix_planner_agent(summary)
    review = await _run_fix_plan_review_agent(plan, summary)
    safety: Optional[SafetyApprovalDecision] = None
    if review.status == "needs_safety" or plan.risk == "high":
        print("[Codex MCP] FixPlan requires SafetyApproval review.", flush=True)
        safety = await _run_safety_approval_agent(plan, review, summary)
        if safety.status != "approved":
            _log_agent_status(
                "SafetyApproval",
                "regression",
                "rejected",
                detail=safety.notes,
                extra={"iteration": iteration},
            )
            raise RuntimeError("SafetyApprovalAgent rejected the FixPlan; resolve manually before rerunning.")
    artifact = _record_fix_plan_artifacts(iteration, plan, review, safety, summary)
    note = _format_fix_plan_note(plan, review, safety, summary)
    _PENDING_FIX_PLAN_NOTES.append(note)
    print(f"[Codex MCP] FixPlan stored at {artifact}", flush=True)
    _log_agent_status(
        "FixPlanner",
        "regression",
        "planned",
        detail=note,
        findings=[{"summary": summary}],
        extra={"artifact": str(artifact), "iteration": iteration},
    )

MAX_ITERATIONS = int(os.getenv("AGENT_SYSTEM_MAX_ITERATIONS", "3"))
POST_RUN_TEST_SCRIPT = Path("tests/test.sh")
AGENT_ROOT = REPO_ROOT / ".agent"
AGENT_VERSION_FILE = AGENT_ROOT / "version.json"
RELEASE_MANIFEST_FILE = AGENT_ROOT / "release_manifest.json"
LOG_DIR = AGENT_ROOT / "logs"
DASHBOARD_DIR = AGENT_ROOT / "dashboards"
DASHBOARD_TEMPLATE_PATH = Path(__file__).resolve().parent / "agent-dashboard-template.html"
AGENT_TASK_FILE = REPO_ROOT / "AGENT-TASK.md"
SYSTEM_REQUIREMENTS_FILE = AGENT_ROOT / "system_requirements.json"
LOG_DIR.mkdir(parents=True, exist_ok=True)
DASHBOARD_DIR.mkdir(parents=True, exist_ok=True)
STATUS_LOGGER = agent_logging.AgentStatusLogger(LOG_DIR / "agent_status.jsonl")
RUN_ID = _utc_now().strftime("%Y%m%dT%H%M%SZ")
RUN_START_TS = _utc_now()
RUN_LOG_PATH = LOG_DIR / f"{RUN_ID}.jsonl"
LOG_INDEX_PATH = LOG_DIR / "index.json"
RUN_LOG_PATH.touch(exist_ok=True)
HANDOFF_EVENT_TYPES = {"handoff", "handoff_request", "transfer", "handoff_summary", "transfer_to_agent"}
_dashboard_entries: list[dict[str, Any]] = []
_FIX_PLAN_DIR = AGENT_ROOT / "fixplans"
_FIX_PLAN_DIR.mkdir(parents=True, exist_ok=True)
_PENDING_FIX_PLAN_NOTES: list[str] = []
_BASE_TASK_LIST: str = ""
_FRAMEWORK_MANIFEST = AGENT_ROOT / "framework_commands.json"
_FRAMEWORK_LOG_DIR = LOG_DIR / "framework"
_FRAMEWORK_LOG_DIR.mkdir(parents=True, exist_ok=True)
_STAGE_START_TIMES: dict[str, float] = {}


_FRAMEWORK_COMMANDS = frameworks.detect_framework_commands(REPO_ROOT)
if _FRAMEWORK_COMMANDS:
    frameworks.write_framework_manifest(_FRAMEWORK_COMMANDS, _FRAMEWORK_MANIFEST)


def _is_truthy(value: str | None) -> bool:
    if value is None:
        return False
    return value.lower() not in {"0", "false", "no", "off"}


INTERACTIVE_APPROVALS_ENABLED = sys.stdin.isatty() and _is_truthy(
    os.getenv("AGENT_SYSTEM_INTERACTIVE_APPROVALS", "1")
)
AUTO_EXEC_APPROVAL_ENABLED = _is_truthy(os.getenv("AGENT_SYSTEM_AUTO_APPROVE_EXEC", "1"))
DANGEROUS_PATCH_TYPES = {"delete"}
AUTO_PATCH_APPROVAL_ENABLED = _is_truthy(os.getenv("AGENT_SYSTEM_AUTO_APPROVE_PATCH", "1"))
DANGEROUS_EXEC_BINARIES = {"rm", "chmod", "chown"}
INSTALL_BINARIES = {"pip", "pip3", "npm", "pnpm", "yarn", "node"}
SKIP_MAINTENANCE_FLAG = _is_truthy(os.getenv("AGENT_SYSTEM_SKIP_MAINTENANCE", "0"))
MAINTENANCE_SKIP_TTL_SECONDS = int(os.getenv("AGENT_SYSTEM_MAINTENANCE_TTL_SECONDS", "3600"))
MAINTENANCE_COMMAND_BUDGET = os.getenv("AGENT_SYSTEM_MAINTENANCE_COMMAND_BUDGET", "5")
MAINTENANCE_TIME_BUDGET_SECONDS = int(os.getenv("AGENT_SYSTEM_MAINTENANCE_TIME_BUDGET_SECONDS", "90"))


def _persist_dashboard_entries() -> None:
    RUN_LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    if not _dashboard_entries:
        RUN_LOG_PATH.touch(exist_ok=True)
        return
    serialized = "\n".join(json.dumps(entry) for entry in _dashboard_entries)
    RUN_LOG_PATH.write_text(serialized + "\n")


async def _start_dashboard_runtime() -> None:
    global _APPROVAL_MANAGER, _DASHBOARD_RUNTIME
    if _APPROVAL_MANAGER is None:
        _APPROVAL_MANAGER = ApprovalManager(AGENT_ROOT)
    if _DASHBOARD_RUNTIME is None:
        _DASHBOARD_RUNTIME = DashboardRuntime(
            _APPROVAL_MANAGER,
            host=DASHBOARD_HOST,
            port=DASHBOARD_PORT,
            template_path=DASHBOARD_TEMPLATE_PATH,
            log_dir=LOG_DIR,
            run_id=RUN_ID,
            log_index_path=LOG_INDEX_PATH,
        )
        await _DASHBOARD_RUNTIME.start()
        _append_run_index(RUN_ID)


async def _stop_dashboard_runtime() -> None:
    global _DASHBOARD_RUNTIME
    if _DASHBOARD_RUNTIME is not None:
        await _DASHBOARD_RUNTIME.stop()
        _DASHBOARD_RUNTIME = None


def _record_dashboard_event(event_type: str, summary: str, detail: Optional[dict[str, Any]] = None) -> None:
    entry = {
        "timestamp": _format_utc(timespec="seconds"),
        "run_id": RUN_ID,
        "event": event_type,
        "summary": summary,
        "detail": detail or {},
    }
    _dashboard_entries.append(entry)
    _persist_dashboard_entries()
    if _DASHBOARD_RUNTIME:
        try:
            _DASHBOARD_RUNTIME.publish_event({"type": "log", "detail": entry})
        except Exception:  # pragma: no cover
            pass


def _record_stage_event(stage: str, phase: str, detail: Optional[dict[str, Any]] = None) -> None:
    summary = f"{stage} {phase}"
    payload = {"stage": stage, "phase": phase, **(detail or {})}
    if phase == "started":
        _STAGE_START_TIMES[stage] = time.monotonic()
    elif phase in {"completed", "failed"}:
        start = _STAGE_START_TIMES.pop(stage, None)
        if start is not None:
            payload = dict(payload)
            duration = round(time.monotonic() - start, 2)
            payload["duration_seconds"] = duration
            summary += f" ({duration}s)"
    _record_dashboard_event("stage", summary, payload)


def _log_agent_status(
    agent: str,
    stage: str,
    status: str,
    detail: Optional[str] = None,
    findings: Optional[list[dict[str, Any]]] = None,
    extra: Optional[dict[str, Any]] = None,
) -> None:
    global _current_agent
    try:
        if (not agent or agent == "unknown") and _current_agent != "unknown":
            agent = _current_agent
        STATUS_LOGGER.log(
            agent=agent,
            stage=stage,
            status=status,
            detail=detail,
            findings=findings,
            extra=extra,
        )
    except Exception:  # pragma: no cover
        LOG.debug("Failed to write agent status entry.", exc_info=True)


_STATUS_MARKER_RE = re.compile(r"<<AGENT_STATUS(?P<payload>\{.*?\})>>", re.DOTALL)
_PLANNED_CHANGES_RE = re.compile(r"<<PLANNED_CHANGES(?P<payload>\{.*?\})>>", re.DOTALL)
_FIX_PLAN_RE = re.compile(r"<<FIX_PLAN(?P<payload>\{.*?\})>>", re.DOTALL)


def _process_status_markers(text: Optional[str], fallback_agent: str, fallback_stage: str) -> None:
    if not text:
        return
    global _LAST_AGENT_STATUS
    for match in _STATUS_MARKER_RE.finditer(text):
        payload_text = match.group("payload")
        try:
            payload = json.loads(payload_text)
        except json.JSONDecodeError:
            LOG.debug("Failed to parse AGENT_STATUS payload: %s", payload_text)
            continue
        agent = payload.get("agent") or fallback_agent
        stage = payload.get("stage") or fallback_stage
        status = payload.get("status") or "info"
        detail = payload.get("detail") or payload.get("message")
        findings = payload.get("findings")
        if not isinstance(findings, list):
            findings = []
        extra = payload.get("extra")
        if not isinstance(extra, dict):
            extra = {"raw": payload}
        record = {
            "agent": agent,
            "stage": stage,
            "status": status,
            "detail": detail,
            "findings": findings,
            "extra": extra,
        }
        _log_agent_status(agent, stage, status, detail=detail, findings=findings, extra=extra)
        _LAST_AGENT_STATUS = record


def _append_run_index(run_id: str) -> None:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    record = {
        "run_id": run_id,
        "log": f"{run_id}.jsonl",
        "timestamp": RUN_START_TS.isoformat(timespec="seconds").replace("+00:00", "Z"),
    }
    index: list[dict[str, Any]] = []
    if LOG_INDEX_PATH.exists():
        try:
            index = json.loads(LOG_INDEX_PATH.read_text()) or []
        except Exception:
            index = []
    index = [item for item in index if item.get("run_id") != run_id]
    index.append(record)
    index.sort(key=lambda item: item.get("timestamp", ""))
    LOG_INDEX_PATH.write_text(json.dumps(index, indent=2))


def _write_dashboard_html(run_id: str) -> None:
    html = _load_dashboard_template().replace("{{RUN_ID}}", run_id)
    target_dir = DASHBOARD_DIR / run_id
    target_dir.mkdir(parents=True, exist_ok=True)
    dashboard_file = target_dir / "dashboard.html"
    dashboard_file.write_text(html)
    print(f"[Codex MCP] Dashboard written to {dashboard_file}", flush=True)


def _load_dashboard_template() -> str:
    try:
        return DASHBOARD_TEMPLATE_PATH.read_text()
    except FileNotFoundError:
        return "<!doctype html><title>Dashboard template missing</title>"


def _load_task_list() -> str:
    if not AGENT_TASK_FILE.exists():
        raise FileNotFoundError(
            f"Missing AGENT-TASK.md at {AGENT_TASK_FILE}. Create this file with the workflow prompt."
        )
    content = AGENT_TASK_FILE.read_text().strip()
    if not content:
        raise RuntimeError("AGENT-TASK.md is empty. Populate it with the desired task description.")
    return content


def _load_required_commands() -> list[str]:
    if not SYSTEM_REQUIREMENTS_FILE.exists():
        return []
    try:
        data = json.loads(SYSTEM_REQUIREMENTS_FILE.read_text())
    except json.JSONDecodeError as exc:
        raise RuntimeError(
            f"Unable to parse {SYSTEM_REQUIREMENTS_FILE}: {exc}. Fix the JSON before rerunning."
        ) from exc
    commands = data.get("required_commands", [])
    if not isinstance(commands, list):
        raise RuntimeError(
            f"Invalid format in {SYSTEM_REQUIREMENTS_FILE}: 'required_commands' must be a list."
        )
    cleaned: list[str] = []
    for cmd in commands:
        if isinstance(cmd, str) and cmd.strip():
            cleaned.append(cmd.strip())
    return cleaned


def _ensure_required_command(cmd: str) -> None:
    cmd = cmd.strip()
    if not cmd:
        return
    try:
        data = json.loads(SYSTEM_REQUIREMENTS_FILE.read_text()) if SYSTEM_REQUIREMENTS_FILE.exists() else {}
    except json.JSONDecodeError:
        data = {}
    requirements = data.get("required_commands") or []
    if not isinstance(requirements, list):
        requirements = []
    if cmd not in requirements:
        requirements.append(cmd)
        SYSTEM_REQUIREMENTS_FILE.parent.mkdir(parents=True, exist_ok=True)
        SYSTEM_REQUIREMENTS_FILE.write_text(json.dumps({"required_commands": requirements}, indent=2))


def _parse_needed_commands_from_script(script_text: str) -> set[str]:
    commands: set[str] = set()
    pattern = re.compile(r"NEEDED_CMDS\s*=\s*\(([^)]*)\)", re.MULTILINE)
    for match in pattern.finditer(script_text):
        raw = match.group(1)
        for token in shlex.split(raw):
            cleaned = token.strip().strip('"\'')
            if cleaned:
                commands.add(cleaned)
    return commands


def _discover_required_commands() -> set[str]:
    discovered: set[str] = set()
    test_sh = REPO_ROOT / "tests" / "test.sh"
    if test_sh.exists():
        try:
            content = test_sh.read_text()
            discovered |= _parse_needed_commands_from_script(content)
            lowered = content.lower()
            if "npm" in lowered:
                discovered.add("npm")
            if "npx" in lowered or "playwright" in lowered:
                discovered.add("npx")
        except OSError:
            pass

    tests_pkg = REPO_ROOT / "tests" / "package.json"
    if tests_pkg.exists():
        try:
            pkg_data = json.loads(tests_pkg.read_text())
            deps = {
                *(pkg_data.get("dependencies") or {}).keys(),
                *(pkg_data.get("devDependencies") or {}).keys(),
            }
            if any("playwright" in dep for dep in deps):
                discovered.update({"npm", "npx"})
        except Exception:
            discovered.update({"npm", "npx"})

    return discovered


def _register_discovered_commands() -> None:
    for cmd in _discover_required_commands():
        _ensure_required_command(cmd)


def _ensure_framework_requirements() -> None:
    for cmd in _FRAMEWORK_COMMANDS:
        for required in cmd.required_commands:
            _ensure_required_command(required)


def _system_check() -> None:
    missing: list[str] = []
    for cmd in _load_required_commands():
        if not shutil.which(cmd):
            missing.append(cmd)
    if missing:
        joined = ", ".join(missing)
        print(
            "[Codex MCP] System check failed: missing required command(s): "
            f"{joined}. Install them and rerun.",
            file=sys.stderr,
        )
        sys.exit(2)


def _ensure_expected_virtualenv() -> None:
    """Fail fast when the managed venv is not active."""
    resolved_expected = _EXPECTED_VENV.resolve()
    if not resolved_expected.exists():
        return

    def _matches(path_str: Optional[str]) -> bool:
        if not path_str:
            return False
        try:
            return Path(path_str).resolve() == resolved_expected
        except OSError:
            return False

    if _matches(os.environ.get("VIRTUAL_ENV")):
        return
    if _matches(sys.prefix):
        return

    raise RuntimeError(
        "Codex MCP must run inside the repo-managed virtual environment. "
        "Activate it first: `source agent-system/.venv/bin/activate` (or run "
        "`agent-system/.venv/bin/python agent-system/codex_mcp.py`). "
        "No alternate interpreter or entrypoint is supported."
    )


def _auto_bootstrap_if_needed() -> None:
    """Keep the bootstrap/knowledge catalog in lockstep with the repo."""
    flag = os.getenv("AGENT_SYSTEM_AUTO_BOOTSTRAP", "1").lower()
    if flag in {"0", "false", "no"}:
        print("[Codex MCP] Skipping automatic bootstrap (AGENT_SYSTEM_AUTO_BOOTSTRAP disabled).", flush=True)
        return

    bootstrap_script = Path(__file__).resolve().with_name("bootstrap_project.py")
    if not bootstrap_script.exists():
        print("[Codex MCP] Bootstrap script missing; skipping knowledge refresh.", flush=True)
        return

    print("[Codex MCP] Refreshing bootstrap/knowledge catalog via bootstrap_project.py...", flush=True)
    result = subprocess.run(
        [sys.executable, str(bootstrap_script), "--root", str(REPO_ROOT)],
        cwd=REPO_ROOT,
        env=os.environ.copy(),
        text=True,
    )
    if result.returncode != 0:
        raise RuntimeError(
            "Project bootstrap failed. Review the output above, resolve the issue, and rerun Codex MCP."
        )



def _configure_openai_client() -> None:
    """Configure the OpenAI client so agents uses our proxy + TLS options."""
    if not HTTPX_AVAILABLE:  # pragma: no cover
        raise RuntimeError("httpx is required to run codex_mcp.py outside of test mode.")

    api_key = os.getenv("OPENAI_API_KEY")
    if not api_key:
        raise RuntimeError("Missing OPENAI_API_KEY in your environment or .env file.")

    base_url = os.getenv("OPENAI_BASE_URL")
    allow_insecure = os.getenv("OPENAI_ALLOW_INSECURE_TLS", "").lower() in {"1", "true", "yes"}
    ca_bundle = (
        os.getenv("OPENAI_CA_BUNDLE")
        or os.getenv("REQUESTS_CA_BUNDLE")
        or os.getenv("SSL_CERT_FILE")
    )

    client_kwargs: dict[str, object] = {"api_key": api_key}
    if base_url:
        client_kwargs["base_url"] = base_url
        os.environ["OPENAI_BASE_URL"] = base_url
        os.environ.setdefault("OPENAI_API_BASE", base_url)

    http_client: Optional[httpx.AsyncClient] = None
    if allow_insecure:
        http_client = httpx.AsyncClient(verify=False)
        os.environ["OPENAI_ALLOW_INSECURE_TLS"] = "true"
        os.environ.setdefault("NODE_TLS_REJECT_UNAUTHORIZED", "0")
    elif ca_bundle:
        ca_path = Path(ca_bundle).expanduser()
        if not ca_path.exists():
            raise FileNotFoundError(f"Custom CA bundle not found: {ca_path}")
        resolved = str(ca_path)
        http_client = httpx.AsyncClient(verify=resolved)
        os.environ["OPENAI_CA_BUNDLE"] = resolved
        os.environ.setdefault("REQUESTS_CA_BUNDLE", resolved)
        os.environ.setdefault("SSL_CERT_FILE", resolved)
        os.environ.setdefault("NODE_EXTRA_CA_CERTS", resolved)

    if http_client:
        client_kwargs["http_client"] = http_client

    # Disable tracing exports because the proxy key will not work against api.openai.com.
    os.environ["OPENAI_AGENTS_DISABLE_TRACING"] = "true"

    client = AsyncOpenAI(**client_kwargs)
    set_default_openai_client(client, use_for_tracing=False)


def _build_codex_env() -> dict[str, str]:
    """Return the environment we want to pass into the Codex MCP subprocess."""
    env = dict(os.environ)

    if CODEX_TARGET_MODEL:
        env["CODEX_MODEL"] = CODEX_TARGET_MODEL

    api_key = env.get("OPENAI_API_KEY")
    if api_key:
        # Force Codex (and any helper subprocesses) to reuse the orchestrator key so
        # ~/.codex config cannot fall back to stale credentials.
        env["OPENAI_API_KEY"] = api_key
        env["CODEX_API_KEY"] = api_key

    base_url = env.get("OPENAI_BASE_URL")
    if base_url and not env.get("OPENAI_API_BASE"):
        env["OPENAI_API_BASE"] = base_url
    if base_url:
        env.setdefault("CODEX_BASE_URL", base_url)

    ca_bundle = env.get("OPENAI_CA_BUNDLE") or env.get("REQUESTS_CA_BUNDLE") or env.get("SSL_CERT_FILE")
    if ca_bundle:
        resolved = str(Path(ca_bundle).expanduser())
        env["OPENAI_CA_BUNDLE"] = resolved
        env.setdefault("REQUESTS_CA_BUNDLE", resolved)
        env.setdefault("SSL_CERT_FILE", resolved)
        env.setdefault("NODE_EXTRA_CA_CERTS", resolved)

    if env.get("OPENAI_ALLOW_INSECURE_TLS", "").lower() in {"1", "true", "yes"}:
        env.setdefault("NODE_TLS_REJECT_UNAUTHORIZED", "0")

    env.setdefault("OPENAI_AGENTS_DISABLE_TRACING", "true")
    env.setdefault("OPENAI_TRACE_DISABLED", "true")
    env.setdefault("OPENAI_TRACING_DISABLED", "true")
    env.setdefault("OPENAI_TELEMETRY_DISABLED", "true")
    env.setdefault("OTEL_SDK_DISABLED", "true")
    env.setdefault("OTEL_TRACES_EXPORTER", "none")
    env.setdefault("OTEL_METRICS_EXPORTER", "none")
    env.setdefault("OTEL_LOGS_EXPORTER", "none")
    return env


load_dotenv(override=True)
os.environ.setdefault("OPENAI_AGENTS_DISABLE_TRACING", "true")

def _patch_codex_notifications() -> None:
    """Extend the MCP ServerNotification schema to tolerate Codex-specific events."""
    import mcp.shared.session as shared_session
    import mcp.types as mcp_types

    if getattr(_patch_codex_notifications, "_applied", False):
        return

    class CodexEventParams(BaseModel):
        model_config = ConfigDict(extra="allow")
        _meta: Optional[dict[str, Any]] = None
        id: Optional[str] = None
        msg: dict[str, Any]

    class CodexEventNotification(BaseModel):
        method: Literal["codex/event"]
        params: CodexEventParams

    notification_union = (
        mcp_types.CancelledNotification
        | mcp_types.ProgressNotification
        | mcp_types.LoggingMessageNotification
        | mcp_types.ResourceUpdatedNotification
        | mcp_types.ResourceListChangedNotification
        | mcp_types.ToolListChangedNotification
        | mcp_types.PromptListChangedNotification
    )

    class CodexFriendlyServerNotification(RootModel[notification_union | CodexEventNotification]):
        pass

    mcp_types.ServerNotification = CodexFriendlyServerNotification
    shared_session.ServerNotification = CodexFriendlyServerNotification
    _patch_codex_notifications._applied = True


# agents SDK components (imported from submodules because the package does not expose them at top level)
if os.getenv("AGENT_SYSTEM_TEST_MODE"):
    def set_default_openai_client(*args, **kwargs):  # type: ignore[no-redef]
        return None

    class Agent:  # type: ignore[no-redef]
        def __init__(self, *args, **kwargs):
            self.instructions = kwargs.get("instructions")
            self.model = kwargs.get("model")
            self.handoffs = kwargs.get("handoffs", [])

    class ModelSettings:  # type: ignore[no-redef]
        def __init__(self, **kwargs):
            self.kwargs = kwargs

    class Runner:  # type: ignore[no-redef]
        @staticmethod
        async def run(*args, **kwargs):
            raise RuntimeError("Runner.run should be patched in AGENT_SYSTEM_TEST_MODE.")

    class WebSearchTool:  # type: ignore[no-redef]
        def __init__(self, *args, **kwargs):
            pass

    RECOMMENDED_PROMPT_PREFIX = ""

    class MCPServerStdio:  # type: ignore[no-redef]
        pass

    class AgentMCPServerStdio(MCPServerStdio):  # type: ignore[no-redef]
        pass

    class RequestResponder:  # type: ignore[no-redef]
        def __init__(self, request=None):
            self.request = request

    class Reasoning:  # type: ignore[no-redef]
        def __init__(self, **kwargs):
            self.kwargs = kwargs
else:  # pragma: no cover
    from agents._config import set_default_openai_client  # noqa: E402
    from agents.agent import Agent  # noqa: E402
    from agents.model_settings import ModelSettings  # noqa: E402
    from agents.run import Runner  # noqa: E402
    from agents.tool import WebSearchTool  # noqa: E402
    from agents.extensions.handoff_prompt import RECOMMENDED_PROMPT_PREFIX  # noqa: E402
    from agents.mcp import MCPServerStdio  # noqa: E402
    from mcp.client.session import RequestResponder  # noqa: E402
    from openai.types.shared import Reasoning  # noqa: E402

_last_codex_event = time.monotonic()
_current_agent = "unknown"
_LAST_AGENT_STATUS = None  # type: Optional[dict[str, Any]]
_WORKFLOW_STATE: WorkflowState = load_workflow_state()
_LATEST_KNOWLEDGE_SNAPSHOT: dict[str, str] = _WORKFLOW_STATE.knowledge_snapshot.copy()
_KNOWLEDGE_DIFF: dict[str, list[str]] = {"added": [], "removed": [], "changed": []}
_DASHBOARD_RUNTIME = None  # type: Optional[DashboardRuntime]
_APPROVAL_MANAGER = None  # type: Optional[ApprovalManager]
_SPEC_STAGE_SEQUENCE = [
    "MaintenanceAgent",
    "IntakeAgent",
    "PromptImproverAgent",
    "ActionPlanningAgent",
    "SpecificationAgent",
    "ArchitecturePlanningAgent",
    "FixPlanReviewAgent",
    "CodeGenerationAgent",
    "CritiqueRefactorAgent",
    "TestingAgent",
    "UIUXEnhancementAgent",
    "PerformanceAgent",
    "PolishAgent",
    "SafetyApprovalAgent",
    "IntegrationAgent",
]
_IGNORED_EVENT_TYPES = {
    "raw_response_item",
    "token_count",
    "agent_reasoning_delta",
    "agent_reasoning_section_break",
    "reasoning_content_delta",
    "agent_message_delta",
    "agent_message_content_delta",
    "turn_diff",
    "exec_command_output_delta",
}

DASHBOARD_HOST = os.getenv("AGENT_SYSTEM_DASHBOARD_HOST", "127.0.0.1")
DASHBOARD_PORT = int(os.getenv("AGENT_SYSTEM_DASHBOARD_PORT", "8765"))
CODEX_TARGET_MODEL = (
    os.getenv("AGENT_SYSTEM_CODEX_MODEL")
    or os.getenv("CODEX_MODEL")
    or "gpt-5.1-codex"
)
APPROVAL_TIMEOUT_SECONDS = int(os.getenv("AGENT_APPROVAL_TIMEOUT_SECONDS", "0"))


def _summarize_text(text: Optional[str], limit: int = 160) -> str:
    if not text:
        return ""
    collapsed = " ".join(text.split())
    return collapsed if len(collapsed) <= limit else f"{collapsed[: limit - 1]}…"


def _resolve_agent_name(msg: Optional[dict[str, Any]]) -> str:
    if not isinstance(msg, dict):
        return "unknown"
    for key in ("agent_name", "agentName", "agent", "agentId", "name"):
        value = msg.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    stage = msg.get("stage")
    if isinstance(stage, str) and stage.strip():
        return stage.strip()
    return "unknown"


def _remember_agent(agent_name: Optional[str]) -> None:
    global _current_agent
    if isinstance(agent_name, str):
        normalized = agent_name.strip()
        if normalized and normalized != "unknown":
            _current_agent = normalized


def _diff_snapshots(previous: dict[str, str], current: dict[str, str]) -> dict[str, list[str]]:
    prev_keys = set(previous.keys())
    curr_keys = set(current.keys())
    added = sorted(curr_keys - prev_keys)
    removed = sorted(prev_keys - curr_keys)
    changed = sorted(key for key in (prev_keys & curr_keys) if previous.get(key) != current.get(key))
    return {"added": added, "removed": removed, "changed": changed}


def _refresh_knowledge_snapshot(persist: bool = False) -> None:
    global _LATEST_KNOWLEDGE_SNAPSHOT, _KNOWLEDGE_DIFF
    snapshot = capture_knowledge_snapshot()
    _KNOWLEDGE_DIFF = _diff_snapshots(_WORKFLOW_STATE.knowledge_snapshot, snapshot)
    _LATEST_KNOWLEDGE_SNAPSHOT = snapshot
    write_knowledge_catalog(snapshot)
    knowledge_meta = _WORKFLOW_STATE.metadata.setdefault("knowledge", {})
    knowledge_meta.update(
        {
            "last_snapshot_entries": len(snapshot),
            "catalog_path": str(KNOWLEDGE_CATALOG_PATH),
            "last_generated_at": _format_utc(timespec="seconds"),
        }
    )
    if persist:
        _persist_workflow_state()


def _format_knowledge_diff() -> str:
    if not any(_KNOWLEDGE_DIFF.values()):
        return "Knowledge artifacts unchanged since the previous run."
    lines = ["Knowledge snapshot drift detected:"]
    if _KNOWLEDGE_DIFF["added"]:
        lines.append(" - Added: " + ", ".join(_KNOWLEDGE_DIFF["added"]))
    if _KNOWLEDGE_DIFF["removed"]:
        lines.append(" - Removed: " + ", ".join(_KNOWLEDGE_DIFF["removed"]))
    if _KNOWLEDGE_DIFF["changed"]:
        lines.append(" - Changed: " + ", ".join(_KNOWLEDGE_DIFF["changed"]))
    return "\n".join(lines)


def _persist_workflow_state() -> None:
    _WORKFLOW_STATE.knowledge_snapshot = _LATEST_KNOWLEDGE_SNAPSHOT
    save_workflow_state(_WORKFLOW_STATE)


def _resolve_repo_path(path_str: str) -> Path:
    path = Path(path_str)
    if not path.is_absolute():
        path = (REPO_ROOT / path).resolve()
    return path


def _load_fix_plan_payload(plan_path: str) -> Optional[dict[str, Any]]:
    if not plan_path:
        return None
    try:
        resolved = _resolve_repo_path(plan_path)
    except Exception:
        return None
    if not resolved.exists():
        return None
    try:
        return json.loads(resolved.read_text(encoding="utf-8"))
    except Exception:
        return None


def _format_pending_fix_plan_notes() -> str:
    if not _WORKFLOW_STATE.pending_fix_plan:
        return ""
    plan = _WORKFLOW_STATE.pending_fix_plan
    context = {
        "stage": plan.get("stage"),
        "detail": plan.get("detail"),
        "findings": plan.get("findings"),
        "risk": plan.get("risk"),
        "downstream": plan.get("downstream"),
        "status": plan.get("status"),
        "plan_path": plan.get("plan_path"),
        "plan": plan.get("plan_payload"),
        "review": plan.get("review"),
        "safety": plan.get("safety"),
    }
    payload = json.dumps(context, indent=2)
    return "\n\n### Pending Fix Plan Context\n" + payload + "\n"


def _format_exec_changes(changes: dict[str, Any]) -> str:
    command = changes.get("command") or []
    if isinstance(command, list):
        cmd_text = " ".join(shlex.quote(str(part)) for part in command)
    else:
        cmd_text = str(command)
    cwd = changes.get("cwd") or "(unknown)"
    risk = changes.get("risk") or {}
    risk_level = risk.get("risk_level") if isinstance(risk, dict) else None
    description = risk.get("description") if isinstance(risk, dict) else None
    details = [f"Command: {cmd_text}", f"CWD: {cwd}"]
    if risk_level:
        details.append(f"Risk: {risk_level}")
    if description:
        details.append(f"Reason: {description}")
    return "\n".join(details)


def _cwd_requires_manual(cwd: str | None) -> bool:
    if not cwd:
        return False
    try:
        resolved = Path(cwd).resolve()
    except FileNotFoundError:
        return True
    try:
        resolved.relative_to(REPO_ROOT)
        return False
    except ValueError:
        return True


def _arg_points_outside_repo(arg: Any) -> bool:
    if not isinstance(arg, str):
        return False
    if not arg.startswith("/"):
        return False
    try:
        path = Path(arg).resolve()
    except FileNotFoundError:
        return True
    try:
        path.relative_to(REPO_ROOT)
        return False
    except ValueError:
        return True


def _requires_manual_exec(payload: dict[str, Any]) -> bool:
    command = payload.get("codex_command") or []
    if not isinstance(command, list) or not command:
        return True
    binary = Path(str(command[0])).name
    args = [str(arg) for arg in command[1:]]
    rest_lower = " ".join(arg.lower() for arg in args)

    if binary in DANGEROUS_EXEC_BINARIES:
        return True

    if binary in {"pip", "pip3"} and "install" in rest_lower.split():
        return True

    if binary in {"npm", "pnpm", "yarn"} and args and args[0].lower() == "install":
        return True

    if binary == "node" and args and args[0].lower() == "install":
        return True

    if _cwd_requires_manual(payload.get("codex_cwd")):
        return True

    if any(_arg_points_outside_repo(arg) for arg in args):
        return True

    risk = payload.get("codex_risk") or {}
    if isinstance(risk, dict) and risk.get("risk_level") in {"medium", "high"}:
        return True

    return False


def _maybe_auto_accept_exec(payload: dict[str, Any], changes: dict[str, Any]) -> Optional[ElicitResult]:
    if not AUTO_EXEC_APPROVAL_ENABLED:
        return None
    if _requires_manual_exec(payload):
        return None

    summary = _format_exec_changes(changes)
    print(
        "[Codex MCP] Auto-approved exec command:\n"
        + textwrap.indent(summary, "  ")
        + "\n",
        flush=True,
    )
    return ElicitResult(
        action="accept",
        content={
            "auto": "exec",
            "decision": "accept",
            "review_decision": "approved",
        },
    )


def _iter_patch_changes(changes: Any) -> list[tuple[str, dict[str, Any]]]:
    entries: list[tuple[str, dict[str, Any]]] = []
    if isinstance(changes, dict):
        for path, change in changes.items():
            entries.append((str(path), change if isinstance(change, dict) else {}))
    elif isinstance(changes, list):
        for item in changes:
            if not isinstance(item, dict):
                continue
            path = item.get("path") or item.get("file") or item.get("target")
            if not path:
                continue
            entries.append((str(path), item))
    return entries


def _format_patch_changes(changes: dict[str, Any] | list[Any]) -> str:
    lines = []
    for path, change in _iter_patch_changes(changes):
        change_type = "unknown"
        if isinstance(change, dict):
            change_type = change.get("type", "unknown")
        lines.append(f"{path}: {change_type}")
    return "\n".join(lines)


def _resolve_patch_path(path_str: str) -> Optional[Path]:
    try:
        path = Path(path_str)
    except TypeError:
        return None
    if not path.is_absolute():
        candidate = REPO_ROOT / path
    else:
        candidate = path
    try:
        return candidate.resolve(strict=False)
    except FileNotFoundError:
        return candidate


def _path_within_repo(path: Path) -> bool:
    try:
        path.relative_to(REPO_ROOT)
        return True
    except ValueError:
        return False


def _requires_manual_patch(changes: Any) -> tuple[bool, Optional[str]]:
    entries = _iter_patch_changes(changes)
    if not entries:
        return True, "no recognizable file changes"
    for path_str, change in entries:
        resolved = _resolve_patch_path(str(path_str))
        if resolved is None:
            return True, f"unresolvable path: {path_str}"
        if not _path_within_repo(resolved):
            return True, f"path outside repo root: {path_str}"
        change_type = change.get("type") if isinstance(change, dict) else None
        if change_type in DANGEROUS_PATCH_TYPES:
            return True, f"change type '{change_type}' requires manual approval"
    return False, None


def _maybe_auto_accept_patch(payload: dict[str, Any], changes: Any) -> Optional[ElicitResult]:
    if not AUTO_PATCH_APPROVAL_ENABLED:
        return None
    requires_manual, reason = _requires_manual_patch(changes)
    if requires_manual:
        if reason:
            print(f"[Codex MCP] Patch auto-approval skipped: {reason}", flush=True)
        return None
    summary = _format_patch_changes(changes)
    print(
        "[Codex MCP] Auto-approved patch changes:\n"
        + textwrap.indent(summary, "  ")
        + "\n",
        flush=True,
    )
    return ElicitResult(
        action="accept",
        content={
            "auto": "patch",
            "decision": "accept",
            "review_decision": "approved",
        },
    )


def _announce_approval_request(
    approval: ApprovalPayload,
    scenario: str,
    changes: dict[str, Any],
) -> None:
    header = f"[Approval] Pending {scenario} request (id={approval.approval_id})"
    body = approval.message or "Approval required by Codex."
    if scenario == "exec-approval":
        detail = _format_exec_changes(changes)
    else:
        detail = json.dumps(changes, indent=2)
    instructions = textwrap.dedent(
        f"""
        Use the dashboard at http://{DASHBOARD_HOST}:{DASHBOARD_PORT} or run:
          python -m agent_system.cli approvals --list
          python -m agent_system.cli approvals --accept {approval.approval_id}
          python -m agent_system.cli approvals --decline {approval.approval_id}
        """
    ).strip()
    print(
        "\n".join(
            [
                "\n" + header,
                textwrap.indent(body, "  "),
                textwrap.indent(detail, "  "),
                textwrap.indent(instructions, "  "),
                "",
            ]
        ),
        flush=True,
    )


async def _interactive_approval_prompt(
    approval: ApprovalPayload,
    scenario: str,
    changes: dict[str, Any],
    manager: ApprovalManager,
) -> None:
    if not INTERACTIVE_APPROVALS_ENABLED:
        return
    prompt_lines = [
        f"Approve Codex {scenario}? (id={approval.approval_id})",
    ]
    if scenario == "exec-approval":
        prompt_lines.append(_format_exec_changes(changes))
    elif scenario == "patch-approval":
        prompt_lines.append(_format_patch_changes(changes))
    prompt_lines.append("Type 'y' to approve, 'n' to decline, or 'c' to cancel.")
    prompt_text = "\n".join(prompt_lines) + "\n> "
    loop = asyncio.get_running_loop()
    while True:
        try:
            user_input = await loop.run_in_executor(None, lambda: input(prompt_text))
        except (EOFError, KeyboardInterrupt):
            return
        if user_input is None:
            return
        decision = user_input.strip().lower()
        if decision in {"y", "yes", "a", "allow", "approve"}:
            resolved = await manager.resolve(approval.approval_id, "accept", actor="cli", note="interactive")
            if resolved:
                return
        elif decision in {"n", "no", "d", "deny", "decline"}:
            resolved = await manager.resolve(approval.approval_id, "decline", actor="cli", note="interactive")
            if resolved:
                return
        elif decision in {"c", "cancel"}:
            resolved = await manager.resolve(approval.approval_id, "cancel", actor="cli", note="interactive")
            if resolved:
                return
        else:
            print("Please respond with y/n/c.", flush=True)


async def _handle_elicitation_request(params: ElicitRequestParams) -> ElicitResult:
    manager = _APPROVAL_MANAGER
    if manager is None:
        return ElicitResult(action="cancel", content={"reason": "approval manager unavailable"})

    payload = params.model_dump()
    scenario = payload.get("codex_elicitation") or "unknown"

    if scenario == "patch-approval":
        changes = payload.get("codex_changes") or {}
    elif scenario == "exec-approval":
        changes = {
            "command": payload.get("codex_command"),
            "cwd": str(payload.get("codex_cwd") or ""),
            "parsed_command": payload.get("codex_parsed_cmd"),
            "risk": payload.get("codex_risk"),
        }
    else:
        return ElicitResult(action="decline", content={"reason": f"unsupported scenario {scenario}"})

    if scenario == "exec-approval":
        auto_result = _maybe_auto_accept_exec(payload, changes)
        if auto_result:
            return auto_result
    elif scenario == "patch-approval":
        auto_result = _maybe_auto_accept_patch(payload, changes)
        if auto_result:
            return auto_result

    approval, future = manager.register(payload, scenario=scenario, message=params.message, changes=changes)
    _announce_approval_request(approval, scenario, changes)
    if INTERACTIVE_APPROVALS_ENABLED:
        asyncio.create_task(_interactive_approval_prompt(approval, scenario, changes, manager))
    timeout = APPROVAL_TIMEOUT_SECONDS if APPROVAL_TIMEOUT_SECONDS > 0 else None

    try:
        if timeout:
            decision = await asyncio.wait_for(future, timeout=timeout)
        else:
            decision = await future
    except asyncio.TimeoutError:
        manager.fail(approval.approval_id, "approval timeout")
        return ElicitResult(action="cancel", content={"reason": "approval timeout"})
    except Exception as exc:  # pragma: no cover - defensive
        manager.fail(approval.approval_id, str(exc))
        return ElicitResult(action="cancel", content={"reason": "approval failure"})

    result_kwargs: dict[str, Any] = {
        "action": decision,
        "content": {"approval_id": approval.approval_id},
    }

    if scenario in {"exec-approval", "patch-approval"}:
        review_decision = {
            "accept": "approved",
            "decline": "denied",
            "cancel": "abort",
        }.get(decision, "denied")
        result_kwargs["content"]["decision"] = decision
        result_kwargs["content"]["review_decision"] = review_decision

    return ElicitResult(**result_kwargs)


def _read_json_file(path: Path) -> tuple[Optional[dict[str, Any]], Optional[str]]:
    if not path.exists():
        return None, None
    try:
        return json.loads(path.read_text(encoding="utf-8")), None
    except json.JSONDecodeError as exc:
        return None, f"invalid_json: {exc}"


def _run_git_command(args: list[str]) -> Optional[str]:
    try:
        result = subprocess.run(
            ["git", *args],
            cwd=REPO_ROOT,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
    except OSError:
        return None
    if result.returncode != 0:
        return None
    return result.stdout.strip() or None


def _detect_framework_version() -> str:
    env_version = os.getenv("AGENT_SYSTEM_VERSION")
    if env_version:
        return env_version
    version_file = Path(__file__).with_name("VERSION")
    if version_file.exists():
        detected = version_file.read_text(encoding="utf-8").strip()
        if detected:
            return detected
    return "0.0.0-dev"


def _ensure_version_metadata_file() -> None:
    if AGENT_VERSION_FILE.exists():
        return
    git_commit = _run_git_command(["rev-parse", "HEAD"])
    payload = {
        "framework_version": _detect_framework_version(),
        "git_commit": git_commit,
        "generated_at": _format_utc(timespec="seconds"),
    }
    AGENT_VERSION_FILE.parent.mkdir(parents=True, exist_ok=True)
    AGENT_VERSION_FILE.write_text(json.dumps(payload, indent=2), encoding="utf-8")


def _load_version_metadata() -> dict[str, Any]:
    version_data, version_error = _read_json_file(AGENT_VERSION_FILE)
    manifest_data, manifest_error = _read_json_file(RELEASE_MANIFEST_FILE)
    local_version = None
    if version_data:
        local_version = (
            version_data.get("framework_version")
            or version_data.get("version")
            or version_data.get("tag")
        )
    latest_version = (manifest_data or {}).get("latest_version")
    payload: dict[str, Any] = {
        "version_file": str(AGENT_VERSION_FILE),
        "exists": AGENT_VERSION_FILE.exists(),
        "data": version_data,
        "release_manifest": manifest_data,
        "git_commit": _run_git_command(["rev-parse", "HEAD"]),
        "git_tag": _run_git_command(["describe", "--tags"]) or _run_git_command(["rev-parse", "--short", "HEAD"]),
    }
    if version_error:
        payload["version_error"] = version_error
    if manifest_error:
        payload["manifest_error"] = manifest_error
    if latest_version and local_version and latest_version != local_version:
        payload["update_available"] = {"latest": latest_version, "local": local_version}
    return payload


def _build_knowledge_hash_payload() -> dict[str, Any]:
    payload: dict[str, Any] = {
        "catalog_path": str(KNOWLEDGE_CATALOG_PATH),
        "hashes": _LATEST_KNOWLEDGE_SNAPSHOT,
        "diff": _KNOWLEDGE_DIFF,
        "entry_count": len(_LATEST_KNOWLEDGE_SNAPSHOT),
    }
    if KNOWLEDGE_CATALOG_PATH.exists():
        try:
            stat = KNOWLEDGE_CATALOG_PATH.stat()
            payload["catalog_last_modified"] = _format_utc_from_timestamp(stat.st_mtime)
            payload["catalog_size_bytes"] = stat.st_size
        except OSError:
            payload["catalog_stat_error"] = "unavailable"
    else:
        payload["warning"] = "Knowledge catalog missing; run bootstrap."
    return payload


def _build_maintenance_inputs_payload() -> dict[str, Any]:
    return {
        "version": _load_version_metadata(),
        "knowledge_hashes": _build_knowledge_hash_payload(),
        "previous_run": _WORKFLOW_STATE.metadata.get("maintenance") or {},
    }


def _maintenance_inputs_block() -> str:
    payload = _build_maintenance_inputs_payload()
    return "\n### Deterministic Maintenance Inputs\n" + json.dumps(payload, indent=2) + "\n"


def _diff_has_changes(diff: Optional[dict[str, Any]]) -> bool:
    if not diff:
        return False
    for key in ("added", "removed", "changed"):
        values = diff.get(key)
        if isinstance(values, list) and values:
            return True
    return False


def _record_maintenance_skip(reason: str) -> None:
    maintenance_meta = _WORKFLOW_STATE.metadata.setdefault("maintenance", {})
    maintenance_meta.update(
        {
            "last_run": _format_utc(timespec="seconds"),
            "status": "success",
            "skip_reason": reason,
            "knowledge_diff": _KNOWLEDGE_DIFF,
            "snapshot_entries": len(_LATEST_KNOWLEDGE_SNAPSHOT),
        }
    )


def _should_skip_maintenance_stage() -> tuple[bool, Optional[str]]:
    if SKIP_MAINTENANCE_FLAG:
        return True, "AGENT_SYSTEM_SKIP_MAINTENANCE=1"

    meta = _WORKFLOW_STATE.metadata.get("maintenance") or {}
    if meta.get("status") != "success":
        return False, None
    last_run = _parse_utc(meta.get("last_run"))
    if not last_run:
        return False, None
    age_seconds = (datetime.now(timezone.utc) - last_run).total_seconds()
    if age_seconds > MAINTENANCE_SKIP_TTL_SECONDS:
        return False, None
    if _diff_has_changes(meta.get("knowledge_diff")):
        return False, None
    if _diff_has_changes(_KNOWLEDGE_DIFF):
        return False, None
    version_meta = _load_version_metadata()
    if version_meta.get("update_available"):
        return False, None
    reason = f"cached success {int(age_seconds)}s ago"
    return True, reason


def _extract_planned_changes(text: Optional[str]) -> list[PlannedChange]:
    if not text:
        return []
    match = _PLANNED_CHANGES_RE.search(text)
    if not match:
        return []
    try:
        payload = json.loads(match.group("payload"))
    except json.JSONDecodeError:
        return []
    changes = payload.get("planned_changes") or payload.get("changes") or []
    parsed: list[PlannedChange] = []
    for idx, entry in enumerate(changes):
        if not isinstance(entry, dict):
            continue
        identifier = entry.get("identifier") or entry.get("id") or f"pc-{idx+1}"
        summary = entry.get("summary") or entry.get("title") or ""
        files = entry.get("files") or entry.get("targets") or []
        docs = entry.get("docs") or entry.get("documentation") or []
        validations = entry.get("validations") or entry.get("commands") or []
        notes = entry.get("notes") or entry.get("details")
        if not summary:
            continue
        parsed.append(
            PlannedChange(
                identifier=identifier,
                summary=summary,
                files=list(files),
                docs=list(docs),
                validations=list(validations),
                notes=notes,
            )
        )
    return parsed


def _extract_fix_plan_metadata(text: Optional[str]) -> dict[str, Any]:
    if not text:
        return {}
    match = _FIX_PLAN_RE.search(text)
    if not match:
        return {}
    try:
        payload = json.loads(match.group("payload"))
    except json.JSONDecodeError:
        return {}
    return payload


def _update_planned_changes(new_changes: list[PlannedChange]) -> None:
    if not new_changes:
        return
    _WORKFLOW_STATE.planned_changes = new_changes
    _WORKFLOW_STATE.planned_change_version += 1


def _ensure_queue_initialized() -> None:
    if not _WORKFLOW_STATE.queue:
        _WORKFLOW_STATE.queue = list(_SPEC_STAGE_SEQUENCE)


def _enqueue_stages(stage_names: list[str], prepend: bool = True) -> None:
    if not stage_names:
        return
    if prepend:
        _WORKFLOW_STATE.queue = stage_names + _WORKFLOW_STATE.queue
    else:
        _WORKFLOW_STATE.queue.extend(stage_names)


def _remove_stages(stage_names: set[str]) -> None:
    if not stage_names:
        return
    _WORKFLOW_STATE.queue = [stage for stage in _WORKFLOW_STATE.queue if stage not in stage_names]


def _remaining_stages_after(stage: str) -> list[str]:
    try:
        idx = _SPEC_STAGE_SEQUENCE.index(stage)
    except ValueError:
        return []
    return list(_SPEC_STAGE_SEQUENCE[idx + 1 :])


def _enqueue_fix_plan(stage: str, findings: list[Any], detail: Optional[str] = None) -> None:
    downstream = _remaining_stages_after(stage)
    to_remove = set(downstream + ["FixPlannerAgent", "FixPlanReviewAgent", "CodeGenerationAgent", "SafetyApprovalAgent"])
    _remove_stages({name for name in to_remove if name})
    _WORKFLOW_STATE.pending_fix_plan = {
        "stage": stage,
        "findings": findings,
        "detail": detail,
        "downstream": downstream,
        "status": "awaiting_plan",
        "timestamp": _format_utc(),
    }
    _enqueue_stages(["FixPlannerAgent", "FixPlanReviewAgent"], prepend=True)


def _stage_risk_requires_safety(risk: Optional[str]) -> bool:
    if not risk:
        return False
    return risk.lower() in {"medium", "high"}


async def _run_stage(stage: str, codex_mcp_server: AgentMCPServerStdio, task_list: str) -> bool:
    global _LAST_AGENT_STATUS
    pending_plan = _WORKFLOW_STATE.pending_fix_plan
    if stage == "FixPlanReviewAgent" and not pending_plan:
        print(f"[Codex MCP] → Skipping stage: {stage} (no pending fix plan).", flush=True)
        _record_stage_event(stage, "skipped", {"reason": "no pending plan"})
        return True
    if stage == "SafetyApprovalAgent":
        requires_safety = bool((pending_plan or {}).get("requires_safety"))
        risk = (pending_plan or {}).get("risk")
        if not pending_plan or (not requires_safety and not _stage_risk_requires_safety(risk)):
            print(f"[Codex MCP] → Skipping stage: {stage} (no safety review required).", flush=True)
            _record_stage_event(stage, "skipped", {"reason": "safety not required"})
            return True
    if stage == "MaintenanceAgent":
        should_skip, reason = _should_skip_maintenance_stage()
        if should_skip:
            reason_text = reason or "cached success"
            print(f"[Codex MCP] → Skipping stage: {stage} ({reason_text}).", flush=True)
            _record_stage_event(stage, "skipped", {"reason": reason_text})
            _record_maintenance_skip(reason_text)
            return True
    print(f"[Codex MCP] → Running stage: {stage}", flush=True)
    _record_stage_event(stage, "started")
    agent = _build_agent(stage, codex_mcp_server)
    result = await Runner.run(agent, task_list, max_turns=24)
    final_output = getattr(result, "final_output", None)
    if final_output:
        print(final_output)
        _process_status_markers(final_output, stage, stage)
        if stage == "ActionPlanningAgent":
            _update_planned_changes(_extract_planned_changes(final_output))
        if stage == "FixPlannerAgent":
            metadata = _extract_fix_plan_metadata(final_output)
            if metadata:
                if not _WORKFLOW_STATE.pending_fix_plan:
                    _WORKFLOW_STATE.pending_fix_plan = {}
                _WORKFLOW_STATE.pending_fix_plan.update(metadata)
                plan_path = metadata.get("plan_path")
                if plan_path:
                    _WORKFLOW_STATE.pending_fix_plan["plan_path"] = plan_path
                    payload = _load_fix_plan_payload(plan_path)
                    if payload:
                        _WORKFLOW_STATE.pending_fix_plan["plan_payload"] = payload
                        risk = payload.get("risk")
                        if risk:
                            _WORKFLOW_STATE.pending_fix_plan["risk"] = risk
    status = _LAST_AGENT_STATUS or {
        "agent": stage,
        "stage": stage,
        "status": "success",
        "findings": [],
    }
    _LAST_AGENT_STATUS = None
    success = _handle_stage_status(stage, status)
    summary_text = f"Stage {stage} completed successfully." if success else f"Stage {stage} reported failures."
    detail_payload = {
        "success": success,
        "findings": status.get("findings"),
        "detail": status.get("detail"),
    }
    _record_stage_event(stage, "completed" if success else "failed", detail_payload)
    _log_agent_status(stage, stage, "success" if success else "fail", detail=summary_text)
    return success


def _handle_stage_status(stage: str, status: dict[str, Any]) -> bool:
    findings = status.get("findings") or []
    detail = status.get("detail")
    extra = status.get("extra")
    if isinstance(extra, dict):
        raw_extra = extra.get("raw")
        if not isinstance(raw_extra, dict):
            raw_extra = extra
    else:
        raw_extra = {}
    normalized_status = (status.get("status") or "").lower()

    if stage == "MaintenanceAgent":
        maintenance_meta = _WORKFLOW_STATE.metadata.setdefault("maintenance", {})
        maintenance_meta.update(
            {
                "last_run": _format_utc(timespec="seconds"),
                "status": normalized_status or "info",
                "findings": findings,
                "detail": detail,
                "knowledge_diff": _KNOWLEDGE_DIFF,
                "snapshot_entries": len(_LATEST_KNOWLEDGE_SNAPSHOT),
            }
        )

    if stage == "FixPlannerAgent":
        pending = _WORKFLOW_STATE.pending_fix_plan
        if pending is not None:
            pending["status"] = "plan_generated" if normalized_status != "fail" else "plan_failed"
        if normalized_status == "fail":
            _enqueue_stages(["FixPlannerAgent"], prepend=True)
            return True

    if stage == "FixPlanReviewAgent":
        pending = _WORKFLOW_STATE.pending_fix_plan
        if not pending:
            return True
        pending.setdefault("review", {})
        pending["review"].update(
            {
                "status": normalized_status or "info",
                "detail": detail,
                "findings": findings,
                "timestamp": _format_utc(),
            }
        )
        if raw_extra:
            pending["review"]["extra"] = raw_extra
        risk = raw_extra.get("risk") or pending.get("risk")
        if risk:
            pending["risk"] = risk
        requires_safety = bool(raw_extra.get("requires_safety") or pending.get("requires_safety"))
        if raw_extra.get("requires_safety") is not None:
            pending["requires_safety"] = bool(raw_extra["requires_safety"])
        if normalized_status == "fail":
            pending["status"] = "changes_requested"
            _remove_stages({"CodeGenerationAgent"})
            _enqueue_stages(["FixPlannerAgent", "FixPlanReviewAgent"], prepend=True)
            return True
        pending["status"] = "reviewed"
        downstream = pending.get("downstream", [])
        targets: list[str] = []
        if requires_safety or _stage_risk_requires_safety(risk):
            pending["requires_safety"] = True
            targets.append("SafetyApprovalAgent")
        targets.append("CodeGenerationAgent")
        plan_stage = pending.get("stage")
        if plan_stage and plan_stage != "CodeGenerationAgent":
            targets.append(plan_stage)
        targets.extend(downstream)
        _remove_stages(set(targets))
        _enqueue_stages(targets, prepend=True)
        return True

    if stage == "SafetyApprovalAgent":
        pending = _WORKFLOW_STATE.pending_fix_plan
        requires_flag = bool((pending or {}).get("requires_safety"))
        recorded_risk = (pending or {}).get("risk")
        if normalized_status == "fail":
            print("[Codex MCP] Safety approval rejected the plan. Halting.", flush=True)
            return False
        if not _stage_risk_requires_safety(recorded_risk):
            if requires_flag:
                print("[Codex MCP] Safety approval completed per reviewer request.", flush=True)
            else:
                print("[Codex MCP] Safety approval noted: no high-risk plan pending.", flush=True)
        if pending is not None:
            pending.setdefault("safety", {})
            pending["safety"].update(
                {
                    "status": normalized_status or "info",
                    "detail": detail,
                    "timestamp": _format_utc(),
                }
            )

    if stage == "IntegrationAgent" and status.get("status") != "fail":
        _WORKFLOW_STATE.queue.clear()

    needs_fix = normalized_status == "fail" or bool(findings)
    if needs_fix and stage not in {"FixPlannerAgent", "FixPlanReviewAgent", "SafetyApprovalAgent"}:
        _enqueue_fix_plan(stage, findings, detail)

    if (
        _WORKFLOW_STATE.pending_fix_plan
        and stage == _WORKFLOW_STATE.pending_fix_plan.get("stage")
        and not needs_fix
    ):
        _WORKFLOW_STATE.pending_fix_plan = None

    return True


def _collect_text_chunks(content: Any) -> list[str]:
    chunks: list[str] = []
    if isinstance(content, list):
        for part in content:
            if isinstance(part, str) and part:
                chunks.append(part)
            elif isinstance(part, dict):
                text_value = part.get("text") or part.get("input_text")
                if isinstance(text_value, str) and text_value:
                    chunks.append(text_value)
                else:
                    nested = _collect_text_chunks(part.get("content"))
                    if nested:
                        chunks.extend(nested)
            elif isinstance(part, list):
                nested = _collect_text_chunks(part)
                if nested:
                    chunks.extend(nested)
    return chunks


def _extract_text_blob(msg: Any) -> str:
    if isinstance(msg, list):
        chunks = _collect_text_chunks(msg)
        return " ".join(chunks) if chunks else ""
    if isinstance(msg.get("message"), str):
        return msg["message"]
    if isinstance(msg.get("summary"), str):
        return msg["summary"]
    content = msg.get("content")
    content_chunks = _collect_text_chunks(content)
    if content_chunks:
        return " ".join(content_chunks)
    item = msg.get("item")
    if isinstance(item, dict):
        for key in ("message", "summary", "text", "input_text"):
            value = item.get(key)
            if isinstance(value, str):
                return value
        item_chunks = _collect_text_chunks(item.get("content"))
        if item_chunks:
            return " ".join(item_chunks)
    delta = msg.get("delta")
    if isinstance(delta, dict):
        for key in ("message", "summary", "text", "input_text"):
            value = delta.get(key)
            if isinstance(value, str):
                return value
        delta_chunks = _collect_text_chunks(delta.get("content"))
        if delta_chunks:
            return " ".join(delta_chunks)
    text = msg.get("text")
    if isinstance(text, str):
        return text
    return ""


def _describe_codex_event(
    event_type: str,
    msg: dict[str, Any],
    text_blob: Optional[str] = None,
    stage_name: Optional[str] = None,
) -> Optional[str]:
    if event_type in _IGNORED_EVENT_TYPES:
        return None
    if text_blob is None:
        text_blob = _extract_text_blob(msg)
    summarized = _summarize_text(text_blob)

    if event_type == "session_configured":
        model = msg.get("model") or "unknown model"
        return f"Session configured (model: {model})"
    if event_type == "task_started":
        return "Task started"
    if event_type == "task_complete":
        return "Task complete"
    if event_type == "mcp_startup_complete":
        return "Codex MCP ready"
    if event_type == "user_message" and summarized:
        return f"Designer prompt: {summarized}"
    stage_label = stage_name or msg.get("stage") or "Agent"
    if event_type == "agent_reasoning" and summarized:
        return f"{stage_label} reasoning: {summarized}"
    if event_type == "agent_message" and summarized:
        return f"{stage_label} response: {summarized}"
    if event_type == "plan_update":
        plan = msg.get("plan") or {}
        items = plan.get("items") or []
        if isinstance(items, list) and items:
            parts = []
            for item in items:
                if not isinstance(item, dict):
                    continue
                status = item.get("status", "pending")
                desc = _summarize_text(item.get("text") or "")
                parts.append(f"{status}: {desc}")
            if parts:
                return "Plan update → " + " | ".join(parts)
        return "Plan updated"
    if event_type == "exec_command_begin":
        command = msg.get("command") or msg.get("cmd") or msg.get("message") or summarized
        return f"Running command: {command}"
    if event_type == "exec_command_end":
        exit_code = msg.get("exitCode")
        duration = msg.get("duration_ms") or msg.get("durationMs")
        extra = []
        if exit_code is not None:
            extra.append(f"exit {exit_code}")
        if duration is not None:
            extra.append(f"{duration} ms")
        suffix = f" ({', '.join(extra)})" if extra else ""
        return f"Command finished{suffix}"
    if event_type == "patch_apply_begin":
        path = msg.get("path") or msg.get("file") or "unknown file"
        return f"Applying patch to {path}"
    if event_type == "patch_apply_end":
        return "Patch applied"
    if event_type == "item_started":
        item = msg.get("item") or {}
        i_type = item.get("type") or "unknown"
        return f"Started {i_type}"
    if event_type == "item_completed":
        item = msg.get("item") or {}
        i_type = item.get("type") or "unknown"
        return f"Completed {i_type}"
    if event_type == "plan_step_completed":
        return f"Plan step completed: {summarized}"
    if summarized:
        return f"{event_type}: {summarized}"
    return None


def _mark_codex_event() -> None:
    global _last_codex_event
    _last_codex_event = time.monotonic()


async def _codex_heartbeat(stop_event: asyncio.Event) -> None:
    """Print periodic keep-alive messages while Codex is busy."""
    while not stop_event.is_set():
        await asyncio.sleep(5)
        idle = time.monotonic() - _last_codex_event
        if idle >= 12 and not stop_event.is_set():
            print(f"[Codex MCP] still working… ({idle:.0f}s since last event)", flush=True)


async def _log_codex_messages(
    message: RequestResponder | RootModel | Exception,
) -> None:  # pragma: no cover
    """Emit lightweight logs for Codex MCP traffic so runs aren't silent."""
    global _current_agent
    _mark_codex_event()
    try:
        if isinstance(message, RequestResponder):
            root = message.request.root
            name = type(root).__name__
            print(f"[Codex MCP] -> request: {name}", flush=True)
            if any(keyword in name for keyword in ("Handoff", "Transfer")):
                summary = f"{name} initiated"
                payload: dict[str, Any] = {}
                if hasattr(root, "model_dump"):
                    try:
                        payload = root.model_dump()  # type: ignore[attr-defined]
                    except Exception:  # pragma: no cover
                        payload = {}
                _record_dashboard_event("handoff_request", summary, payload)
        elif isinstance(message, Exception):
            print(f"[Codex MCP] ! exception: {message}", flush=True)
        else:
            root = message.root
            method = getattr(root, "method", type(root).__name__)
            if method == "codex/event":
                payload = getattr(root, "params", None)
                msg = payload.msg if payload else {}
                msg_type = msg.get("type", "unknown")
                text_blob = _extract_text_blob(msg)
                agent_name = _resolve_agent_name(msg)
                if agent_name != "unknown":
                    _remember_agent(agent_name)
                agent_for_log = agent_name if agent_name != "unknown" else _current_agent
                stage_name = msg.get("stage") or agent_for_log or msg_type
                described = _describe_codex_event(
                    msg_type,
                    msg,
                    text_blob=text_blob,
                    stage_name=stage_name,
                )
                if described:
                    print(f"[Codex MCP] {described}", flush=True)
                    if msg_type in HANDOFF_EVENT_TYPES:
                        _record_dashboard_event(
                            "handoff",
                            described,
                            {"payload": msg},
                        )
                    elif msg_type in {"agent_reasoning", "agent_message"}:
                        phase = "reasoning" if msg_type == "agent_reasoning" else "response"
                        summary_text = _summarize_text(text_blob)
                        detail_payload = {
                            "stage": stage_name,
                            "summary": summary_text or (text_blob or ""),
                        }
                        _record_stage_event(stage_name or agent_for_log or "unknown", phase, detail_payload)
                    _log_agent_status(agent_for_log or "unknown", stage_name or msg_type, "info", described, extra={"payload": msg})
                else:
                    print(f"[Codex MCP] event: {msg_type}", flush=True)
                    _log_agent_status("unknown", msg_type, "info", detail=msg.get("summary"))
            else:
                print(f"[Codex MCP] <- notification: {method}", flush=True)
            if method == "codex/event":
                fallback_agent = agent_for_log or agent_name or _current_agent or "unknown"
                stage = msg.get("stage") or msg_type or fallback_agent or "agent_message"
                _process_status_markers(text_blob, fallback_agent, stage)
    except Exception as exc:  # pragma: no cover
        print(f"[Codex MCP] logging error: {exc}", flush=True)
        _log_agent_status("Codex", "notification", "error", detail=str(exc))

if os.getenv("AGENT_SYSTEM_TEST_MODE"):
    _mark_codex_event()
else:  # pragma: no cover
    _configure_openai_client()
    _patch_codex_notifications()
    _mark_codex_event()


async def _run_post_iteration_checks(iteration: int) -> bool:
    """Run host-level validation (tests/test.sh) to decide if another iteration is needed."""
    if not POST_RUN_TEST_SCRIPT.exists():
        print(f"[Codex MCP] Iteration {iteration}: no tests/test.sh found; skipping post-run checks.", flush=True)
        _log_agent_status("TestingAgent", "post-run-tests", "skipped", detail="tests/test.sh missing")
        return True

    print(f"[Codex MCP] Iteration {iteration}: running post-run test script {POST_RUN_TEST_SCRIPT}…", flush=True)
    proc = await asyncio.create_subprocess_exec(
        "bash",
        str(POST_RUN_TEST_SCRIPT),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )
    stdout, _ = await proc.communicate()
    decoded_stdout = stdout.decode() if stdout else ""
    if decoded_stdout:
        print(decoded_stdout, end="" if decoded_stdout.endswith("\n") else "\n", flush=True)
    if proc.returncode != 0:
        await _handle_regression(iteration, decoded_stdout or f"tests exited with code {proc.returncode}")
        print(
            f"[Codex MCP] Iteration {iteration}: post-run tests failed (exit {proc.returncode}); "
            "re-queueing agents per adaptive loop policy.",
            flush=True,
        )
        _log_agent_status(
            "TestingAgent",
            "post-run-tests",
            "failed",
            detail=decoded_stdout,
            extra={"iteration": iteration, "exit_code": proc.returncode},
        )
        return False

    print(f"[Codex MCP] Iteration {iteration}: post-run tests passed.", flush=True)
    _log_agent_status("TestingAgent", "post-run-tests", "passed", extra={"iteration": iteration})
    if not await _run_framework_commands(iteration):
        return False
    _PENDING_FIX_PLAN_NOTES.clear()
    return True


async def _run_framework_commands(iteration: int) -> bool:
    if not _FRAMEWORK_COMMANDS:
        return True
    for command in _FRAMEWORK_COMMANDS:
        print(f"[Codex MCP] Running {command.framework} command '{command.name}' → {command.command}", flush=True)
        log_path = _FRAMEWORK_LOG_DIR / f"{RUN_ID}-it{iteration}-{command.name}.log"
        proc = await asyncio.create_subprocess_shell(
            command.command,
            cwd=str(command.cwd or REPO_ROOT),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
        stdout, _ = await proc.communicate()
        output = (stdout or b"").decode()
        log_path.write_text(output, encoding="utf-8")
        if proc.returncode != 0:
            await _handle_regression(iteration, output or f"{command.command} failed with exit {proc.returncode}")
            print(
                f"[Codex MCP] {command.name} failed (exit {proc.returncode}); see {log_path} for details.",
                flush=True,
            )
            _log_agent_status(
                command.framework,
                command.name,
                "failed",
                detail=output,
                extra={"log": str(log_path), "iteration": iteration},
            )
            return False
        print(f"[Codex MCP] {command.name} passed; log saved to {log_path}", flush=True)
        _log_agent_status(
            command.framework,
            command.name,
            "passed",
            detail=f"See {log_path}",
            extra={"log": str(log_path), "iteration": iteration},
        )
    return True


def _agent_status_footer(agent: str, stage: str, files: list[str]) -> str:
    files_json = ",".join(f"\"{path}\"" for path in files)
    return (
        "\n\nStatus reporting:\n"
        f"<<AGENT_STATUS{{\"agent\":\"{agent}\",\"stage\":\"{stage}\","
        "\"status\":\"success\",\"files\":["
        f"{files_json}"
        "],\"findings\":[]}}>>\n"
        "- Update `status` (success|fail), attach touched files, and list findings for blockers.\n"
        "- Do not emit text after the marker.\n"
    )


def _build_agent(stage: str, codex_mcp_server: AgentMCPServerStdio) -> Agent:
    prefix = f"""{RECOMMENDED_PROMPT_PREFIX}{PROJECT_CONTEXT_BLOCK}"""
    if stage == "MaintenanceAgent":
        instructions = (
            prefix
            + "You are the MaintenanceAgent.\n"
            "Your job is to certify the framework health using only the deterministic telemetry provided below.\n"
            "Strict constraints:\n"
            f"- Finish within {MAINTENANCE_TIME_BUDGET_SECONDS} seconds and run no more than {MAINTENANCE_COMMAND_BUDGET} shell commands total.\n"
            "- Use only the JSON under 'Deterministic Maintenance Inputs'; do NOT traverse host-application directories or rerun hashing scripts.\n"
            "- Trust the `knowledge_hashes.hashes` table and `diff` arrays—they were computed for you. Never recompute them with Python.\n"
            "- If `version.update_available` is absent AND every `knowledge_hashes.diff` list is empty, immediately document that everything is up to date and finish.\n"
            "- Only write `/agent-information/docs/maintenance_report.md`; never modify other project files.\n"
            "Tasks:\n"
            "- Compare the local framework version against the release manifest and flag upgrade requirements.\n"
            "- Review the knowledge hash diff for added/removed/changed artifacts and note any missing catalogs.\n"
            "- Emit findings (`maintenance_notice` / `human_gap`) when maintenance actions are required, otherwise record that the system is healthy.\n"
            "- Write `maintenance_report.md` summarizing the checks and recommended follow-ups.\n"
            f"{_format_knowledge_diff()}\n"
            + _maintenance_inputs_block()
            + _agent_status_footer("MaintenanceAgent", "maintenance", ["/agent-information/docs/maintenance_report.md"])
        )
        return Agent(name=stage, instructions=instructions, model="gpt-5", mcp_servers=[codex_mcp_server])

    if stage == "IntakeAgent":
        instructions = (
            prefix
            + "You are the IntakeAgent.\n"
            "Normalize AGENT-TASK.md (or the latest request) into a structured intent:\n"
            "- Summarize the ask, constraints, risks, open questions, and success metrics.\n"
            "- Write `agent-information/docs/intake_summary.md` and `agent-information/docs/open_questions.md`.\n"
            "- If clarification is required, record it in `open_questions.md` and mark the status failed.\n"
            + _agent_status_footer(
                "IntakeAgent",
                "intake",
                ["/agent-information/docs/intake_summary.md", "/agent-information/docs/open_questions.md"],
            )
        )
        return Agent(name=stage, instructions=instructions, model="gpt-5", mcp_servers=[codex_mcp_server])

    if stage == "PromptImproverAgent":
        instructions = (
            prefix
            + "You are PromptImproverExpanderAgent.\n"
            "Treat the intake summary as the raw prompt. Improve it without executing the work:\n"
            "- Produce `agent-information/docs/expanded_prompt.md` with improved wording, assumptions, and clarifications.\n"
            "- Never implement the solution.\n"
            + _agent_status_footer("PromptImproverAgent", "prompt_improvement", ["/agent-information/docs/expanded_prompt.md"])
        )
        return Agent(name=stage, instructions=instructions, model="gpt-5", mcp_servers=[codex_mcp_server])

    if stage == "ActionPlanningAgent":
        instructions = (
            prefix
            + "You are the ActionPlanningAgent.\n"
            "Convert the intake/prompt into structured change bundles per spec Section 3.4:\n"
            "- Identify impacted files, docs, validation commands, owners, and risks.\n"
            "- Update `/agent-information/docs/planned_changes.md` with a human-readable ledger (versioned).\n"
            "- Emit a machine-readable payload at the end of the response using:\n"
            "  <<PLANNED_CHANGES{\"planned_changes\":[{\"identifier\":\"pc-1\",\"summary\":\"...\",\"files\":[...],\"docs\":[...],\"validations\":[...],\"notes\":\"...\"}]}>>\n"
            "- Do NOT rewrite REQUIREMENTS.md / TEST.md / AGENT_TASKS.md; downstream agents consume the structured plan.\n"
            + _agent_status_footer(
                "ActionPlanningAgent",
                "action_planning",
                ["/agent-information/docs/planned_changes.md"],
            )
        )
        return Agent(name=stage, instructions=instructions, model="gpt-5", mcp_servers=[codex_mcp_server])

    if stage == "SpecificationAgent":
        instructions = (
            prefix
            + "You are SpecificationAgent.\n"
            "Create/refresh `/agent-information/docs/product_spec.md` capturing personas, journeys, acceptance criteria, MVP/stretch goals, and UX metrics.\n"
            "- Reference the latest planned changes and expanded prompt.\n"
            + _agent_status_footer("SpecificationAgent", "specification", ["/agent-information/docs/product_spec.md"])
        )
        return Agent(name=stage, instructions=instructions, model="gpt-5", mcp_servers=[codex_mcp_server])

    if stage == "ArchitecturePlanningAgent":
        instructions = (
            prefix
            + "You are ArchitecturePlanningAgent.\n"
            "Produce `/agent-information/docs/tech_plan.md`, `/agent-information/docs/perf_budget.md`, and `/agent-information/docs/threat_model.md` as described in Section 3.6.\n"
            "- Align the plan with the product spec and planned changes.\n"
            + _agent_status_footer(
                "ArchitecturePlanningAgent",
                "architecture",
                [
                    "/agent-information/docs/tech_plan.md",
                    "/agent-information/docs/perf_budget.md",
                    "/agent-information/docs/threat_model.md",
                ],
            )
        )
        return Agent(name=stage, instructions=instructions, model="gpt-5", mcp_servers=[codex_mcp_server])

    if stage == "FixPlannerAgent":
        fix_context = json.dumps(_WORKFLOW_STATE.pending_fix_plan or {}, indent=2)
        instructions = (
            prefix
            + "You are the FixPlannerAgent.\n"
            "Given the latest findings (below), produce a scoped FixPlan JSON file under `.agent/fixplans/`.\n"
            f"Findings context:\n{fix_context}\n"
            "- Output steps with ids, summaries, targets, validations, and risk (low/medium/high).\n"
            "- Write the plan to `.agent/fixplans/<timestamp>-plan.json` and note the path.\n"
            "- Append metadata using `<<FIX_PLAN{\"plan_path\":\"...\",\"risk\":\"medium\"}>>` before the status marker.\n"
            + _agent_status_footer("FixPlannerAgent", "fix_planner", ["/agent-information/docs/fixplan_summary.md"])
        )
        return Agent(name=stage, instructions=instructions, model="gpt-5", mcp_servers=[codex_mcp_server])

    if stage == "FixPlanReviewAgent":
        instructions = (
            prefix
            + "You are FixPlanReviewAgent.\n"
            "Validate the most recent `.agent/fixplans/*plan.json`:\n"
            "- Check policy compliance, schema, and side effects; summarize in `/agent-information/docs/fixplan_review.md`.\n"
            "- Approve, reject, or request human intervention.\n"
            "- Include the assessed plan risk in the status findings/extra payload (e.g., `\"risk\":\"medium\"`).\n"
            "- When the plan requires SafetyApproval, set `\"requires_safety\": true` within the AGENT_STATUS extra payload.\n"
            + _agent_status_footer("FixPlanReviewAgent", "fixplan_review", ["/agent-information/docs/fixplan_review.md"])
        )
        return Agent(name=stage, instructions=instructions, model="gpt-5", mcp_servers=[codex_mcp_server])

    if stage == "CodeGenerationAgent":
        instructions = (
            prefix
            + "You are CodeGenerationAgent.\n"
            "Apply the validated plans/fix plans to the repository using Codex MCP commands:\n"
            "- Modify only host project files (never agent-system/).\n"
            "- Update docs/tests referenced in planned_changes.\n"
            "- Emit `/agent-information/docs/codegen_report.md` describing patches and validations run.\n"
            + _agent_status_footer("CodeGenerationAgent", "code_generation", ["/agent-information/docs/codegen_report.md"])
        )
        return Agent(name=stage, instructions=instructions, model="gpt-5", mcp_servers=[codex_mcp_server])

    if stage == "CritiqueRefactorAgent":
        instructions = (
            prefix
            + "You are CritiqueRefactorAgent.\n"
            "Inspect the updated repo for dead code, cohesion issues, and smells. Document actionable refactors in `/agent-information/docs/refactor_report.md`.\n"
            "- If refactors are needed, describe them and flag findings.\n"
            + _agent_status_footer("CritiqueRefactorAgent", "critique", ["/agent-information/docs/refactor_report.md"])
        )
        return Agent(name=stage, instructions=instructions, model="gpt-5", mcp_servers=[codex_mcp_server])

    if stage == "TestingAgent":
        instructions = (
            prefix
            + "You are TestingAgent.\n"
            "Follow `spec/Cross-Stack-Production-Testing-Playbook.md` to design and execute the required suites.\n"
            "- Update `/tests/TEST_PLAN.md`, `/tests/TEST_REPORT.md`, and any automation under /tests.\n"
            "- Record commands, outputs, and evidence.\n"
            + _agent_status_footer("TestingAgent", "testing", ["/tests/TEST_PLAN.md", "/tests/TEST_REPORT.md"])
        )
        return Agent(name=stage, instructions=instructions, model="gpt-5", mcp_servers=[codex_mcp_server])

    if stage == "UIUXEnhancementAgent":
        instructions = (
            prefix
            + "You are UIUXEnhancementAgent.\n"
            "Perform heuristic and accessibility checks:\n"
            "- Produce `/agent-information/docs/ux_report.md` with findings (contrast, focus order, semantics).\n"
            "- Raise findings for blockers.\n"
            + _agent_status_footer("UIUXEnhancementAgent", "ux", ["/agent-information/docs/ux_report.md"])
        )
        return Agent(name=stage, instructions=instructions, model="gpt-5", mcp_servers=[codex_mcp_server])

    if stage == "PerformanceAgent":
        instructions = (
            prefix
            + "You are PerformanceAgent.\n"
            "Validate the perf budgets defined earlier:\n"
            "- Collect metrics/scripts under `/agent-information/docs/perf_report.md`.\n"
            "- Suggest optimizations when thresholds are exceeded.\n"
            + _agent_status_footer("PerformanceAgent", "performance", ["/agent-information/docs/perf_report.md"])
        )
        return Agent(name=stage, instructions=instructions, model="gpt-5", mcp_servers=[codex_mcp_server])

    if stage == "PolishAgent":
        instructions = (
            prefix
            + "You are the PolishAgent.\n"
            "Capture final copy tweaks, release notes, and documentation polish under `/agent-information/docs/polish_report.md`.\n"
            "- Ensure docs in `.agent/docs/` mirror the updated repo structure.\n"
            + _agent_status_footer("PolishAgent", "polish", ["/agent-information/docs/polish_report.md"])
        )
        return Agent(name=stage, instructions=instructions, model="gpt-5", mcp_servers=[codex_mcp_server])

    if stage == "SafetyApprovalAgent":
        instructions = (
            prefix
            + "You are SafetyApprovalAgent.\n"
            "Review medium/high-risk fix plans before CodeGeneration executes them:\n"
            "- Use `/agent-information/docs/safety_decision.md` to record approval/denial and required mitigations.\n"
            "- If no safety review is needed (risk < medium), reply with that rationale and succeed.\n"
            + _agent_status_footer("SafetyApprovalAgent", "safety", ["/agent-information/docs/safety_decision.md"])
        )
        return Agent(name=stage, instructions=instructions, model="gpt-5", mcp_servers=[codex_mcp_server])

    if stage == "IntegrationAgent":
        instructions = (
            prefix
            + "You are IntegrationAgent.\n"
            "Run final smoke/regression commands (npm build, pytest, etc.), ensure dashboards and `.agent/state.json` snapshots are ready, and summarize release readiness in `/agent-information/docs/integration_report.md`.\n"
            "- Confirm `.agent/dashboards/<run>/dashboard.html` exists and reference it in the report.\n"
            + _agent_status_footer("IntegrationAgent", "integration", ["/agent-information/docs/integration_report.md"])
        )
        return Agent(name=stage, instructions=instructions, model="gpt-5", mcp_servers=[codex_mcp_server])

    raise ValueError(f"Unknown stage {stage}")


async def _execute_workflow_iteration(
    codex_mcp_server: AgentMCPServerStdio, task_list: str, iteration: int
) -> bool:
    """Run stages sequentially using the adaptive queue."""
    print(f"[Codex MCP] === Iteration {iteration} / {MAX_ITERATIONS} ===", flush=True)
    _ensure_queue_initialized()
    while _WORKFLOW_STATE.queue:
        stage = _WORKFLOW_STATE.queue.pop(0)
        stage_prompt = task_list + _format_pending_fix_plan_notes()
        try:
            success = await _run_stage(stage, codex_mcp_server, stage_prompt)
        except Exception as exc:  # pragma: no cover
            print(f"[Codex MCP] Stage {stage} failed → {exc}", flush=True)
            return False
        _persist_workflow_state()
        if not success:
            return False
        if stage == "IntegrationAgent":
            return await _run_post_iteration_checks(iteration)
    return False


async def main() -> None:
    _ensure_expected_virtualenv()
    _auto_bootstrap_if_needed()
    _ensure_version_metadata_file()
    _refresh_knowledge_snapshot(persist=True)
    _register_discovered_commands()
    _ensure_framework_requirements()
    _system_check()
    await _start_dashboard_runtime()
    print("[Codex MCP] Launching MCP server…", flush=True)
    try:
        async with AgentMCPServerStdio(
            name="Codex CLI",
            params={
                "command": "npx",
                "args": [
                    "-y",
                    "codex",
                    "mcp-server",
                ],
                "env": _build_codex_env(),
            },
            client_session_timeout_seconds=360000,
            message_handler=_log_codex_messages,
            elicitation_handler=_handle_elicitation_request,
        ) as codex_mcp_server:
            print("[Codex MCP] MCP server ready; starting agents…", flush=True)
            heartbeat_stop = asyncio.Event()
            heartbeat_task = asyncio.create_task(_codex_heartbeat(heartbeat_stop))

            task_list = _load_task_list()
            global _BASE_TASK_LIST
            _BASE_TASK_LIST = task_list
            try:
                iteration_success = False
                for iteration in range(1, MAX_ITERATIONS + 1):
                    iteration_success = await _execute_workflow_iteration(codex_mcp_server, task_list, iteration)
                    if iteration_success:
                        break
                    if iteration < MAX_ITERATIONS:
                        print(
                            "[Codex MCP] Adaptive loopback triggered – re-running workflow to address outstanding findings.",
                            flush=True,
                        )
                if not iteration_success:
                    print(
                        "[Codex MCP] Exhausted adaptive iterations without passing all gates. "
                        "Please review the latest outputs and rerun after addressing blockers.",
                        flush=True,
                    )
                _append_run_index(RUN_ID)
                _write_dashboard_html(RUN_ID)
                _assert_project_layout_intact()
            finally:
                heartbeat_stop.set()
                await heartbeat_task
                _persist_workflow_state()
                print("[Codex MCP] Run finished.", flush=True)
    finally:
        await _stop_dashboard_runtime()


if __name__ == "__main__":
    asyncio.run(main())
