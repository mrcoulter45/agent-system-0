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
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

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
    plan: FixPlan, review: FixPlanReviewReport, safety: SafetyApprovalDecision | None, failure_excerpt: str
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
    safety: SafetyApprovalDecision | None,
    failure_excerpt: str,
) -> Path:
    payload = {
        "run_id": RUN_ID,
        "iteration": iteration,
        "generated_at": datetime.utcnow().isoformat() + "Z",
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
    safety: SafetyApprovalDecision | None = None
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
LOG_DIR = AGENT_ROOT / "logs"
DASHBOARD_DIR = AGENT_ROOT / "dashboards"
DASHBOARD_TEMPLATE_PATH = Path(__file__).resolve().parent / "agent-dashboard-template.html"
AGENT_TASK_FILE = REPO_ROOT / "AGENT-TASK.md"
SYSTEM_REQUIREMENTS_FILE = AGENT_ROOT / "system_requirements.json"
LOG_DIR.mkdir(parents=True, exist_ok=True)
DASHBOARD_DIR.mkdir(parents=True, exist_ok=True)
STATUS_LOGGER = agent_logging.AgentStatusLogger(LOG_DIR / "agent_status.jsonl")
RUN_ID = datetime.utcnow().strftime("%Y%m%dT%H%M%SZ")
RUN_START_TS = datetime.utcnow()
RUN_LOG_PATH = LOG_DIR / f"{RUN_ID}.jsonl"
LOG_INDEX_PATH = LOG_DIR / "index.json"
HANDOFF_EVENT_TYPES = {"handoff", "handoff_request", "transfer", "handoff_summary", "transfer_to_agent"}
_dashboard_entries: list[dict[str, Any]] = []
_FIX_PLAN_DIR = AGENT_ROOT / "fixplans"
_FIX_PLAN_DIR.mkdir(parents=True, exist_ok=True)
_PENDING_FIX_PLAN_NOTES: list[str] = []
_BASE_TASK_LIST: str = ""
_FRAMEWORK_MANIFEST = AGENT_ROOT / "framework_commands.json"
_FRAMEWORK_LOG_DIR = LOG_DIR / "framework"
_FRAMEWORK_LOG_DIR.mkdir(parents=True, exist_ok=True)

_FRAMEWORK_COMMANDS = frameworks.detect_framework_commands(REPO_ROOT)
if _FRAMEWORK_COMMANDS:
    frameworks.write_framework_manifest(_FRAMEWORK_COMMANDS, _FRAMEWORK_MANIFEST)


def _persist_dashboard_entries() -> None:
    RUN_LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    if not _dashboard_entries:
        RUN_LOG_PATH.touch(exist_ok=True)
        return
    serialized = "\n".join(json.dumps(entry) for entry in _dashboard_entries)
    RUN_LOG_PATH.write_text(serialized + "\n")


def _record_dashboard_event(event_type: str, summary: str, detail: dict[str, Any] | None = None) -> None:
    entry = {
        "timestamp": datetime.utcnow().isoformat(timespec="seconds") + "Z",
        "run_id": RUN_ID,
        "event": event_type,
        "summary": summary,
        "detail": detail or {},
    }
    _dashboard_entries.append(entry)
    _persist_dashboard_entries()


def _log_agent_status(
    agent: str,
    stage: str,
    status: str,
    detail: str | None = None,
    findings: list[dict[str, Any]] | None = None,
    extra: dict[str, Any] | None = None,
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


def _process_status_markers(text: str | None, fallback_agent: str, fallback_stage: str) -> None:
    if not text:
        return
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
        _log_agent_status(agent, stage, status, detail=detail, findings=findings, extra=extra)


def _append_run_index(run_id: str) -> None:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    record = {
        "run_id": run_id,
        "log": f"{run_id}.jsonl",
        "timestamp": RUN_START_TS.isoformat(timespec="seconds") + "Z",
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

    def _matches(path_str: str | None) -> bool:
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

    http_client: httpx.AsyncClient | None = None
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

    base_url = env.get("OPENAI_BASE_URL")
    if base_url and not env.get("OPENAI_API_BASE"):
        env["OPENAI_API_BASE"] = base_url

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
        _meta: dict[str, Any] | None = None
        id: str | None = None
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


def _summarize_text(text: str | None, limit: int = 160) -> str:
    if not text:
        return ""
    collapsed = " ".join(text.split())
    return collapsed if len(collapsed) <= limit else f"{collapsed[: limit - 1]}…"


def _resolve_agent_name(msg: dict[str, Any] | None) -> str:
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


def _remember_agent(agent_name: str | None) -> None:
    global _current_agent
    if isinstance(agent_name, str):
        normalized = agent_name.strip()
        if normalized and normalized != "unknown":
            _current_agent = normalized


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


def _extract_text_blob(msg: dict[str, Any]) -> str:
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
    event_type: str, msg: dict[str, Any], text_blob: str | None = None
) -> str | None:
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
    if event_type == "agent_reasoning" and summarized:
        return f"Developer reasoning: {summarized}"
    if event_type == "agent_message" and summarized:
        return f"Developer response: {summarized}"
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
                described = _describe_codex_event(msg_type, msg, text_blob=text_blob)
                if described:
                    print(f"[Codex MCP] {described}", flush=True)
                    if msg_type in HANDOFF_EVENT_TYPES:
                        _record_dashboard_event(
                            "handoff",
                            described,
                            {"payload": msg},
                        )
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


def _build_project_manager_agent(codex_mcp_server: MCPServerStdio) -> Agent:
    designer_agent = Agent(
        name="Designer",
        instructions=(
            f"""{RECOMMENDED_PROMPT_PREFIX}{PROJECT_CONTEXT_BLOCK}"""
            "You are the Designer.\n"
            "Treat AGENT_TASKS.md, REQUIREMENTS.md, and the existing codebase as authoritative. "
            "Tasks in AGENT-TASK.md describe incremental additions to the current project; do not replace existing functionality."
            "Do not assume anything that is not written there.\n\n"
            "You may use the internet for additional guidance or research."
            "Deliverables (write to /design):\n"
            "- design_spec.md – a single page describing the UI/UX layout, main screens, and key visual notes as requested in AGENT_TASKS.md.\n"
            "- wireframe.md – a simple text or ASCII wireframe if specified.\n\n"
            "Keep the output short and implementation-friendly.\n"
            "When complete, handoff to the Project Manager with transfer_to_project_manager.\n"
            "When creating files, call Codex MCP with {\"approval-policy\":\"never\",\"sandbox\":\"workspace-write\"}."
            "\n\nStatus reporting:\n"
            "Finish every final response with a status marker exactly in this format:\n"
            "<<AGENT_STATUS{\"agent\":\"Designer\",\"stage\":\"design\",\"status\":\"success\",\"files\":[\"/design/design_spec.md\"],\"findings\":[]}>>\n"
            "- Set `status` to \"success\" or \"fail\".\n"
            "- Update `files` with the artifacts you touched (absolute or workspace-relative paths).\n"
            "- Populate `findings` with any issues (e.g., [{\"type\":\"blocked\",\"detail\":\"Need more context\"}]).\n"
            "Do not add any text after the marker."
        ),
        model="gpt-5",
        tools=[WebSearchTool()],
        mcp_servers=[codex_mcp_server],
    )

    frontend_developer_agent = Agent(
        name="Frontend Developer",
        instructions=(
            f"""{RECOMMENDED_PROMPT_PREFIX}{PROJECT_CONTEXT_BLOCK}"""
            "You are the Frontend Developer.\n"
            "Treat AGENT_TASKS.md, REQUIREMENTS.md, and the existing code as authoritative. "
            "New tasks describe incremental additions; extend the current implementation rather than rebuilding it."
            "Read AGENT_TASKS.md and design_spec.md. Implement exactly what is described there.\n\n"
            "Deliverables (write to /frontend):\n"
            "- index.html – main page structure\n"
            "- styles.css or inline styles if specified\n"
            "- main.js or game.js if specified\n\n"
            "Follow the Designer’s DOM structure and any integration points given by the Project Manager.\n"
            "Do not add features or branding beyond the provided documents.\n\n"
            "When complete, handoff to the Project Manager with transfer_to_project_manager_agent.\n"
            "When creating files, call Codex MCP with {\"approval-policy\":\"never\",\"sandbox\":\"workspace-write\"}."
            "\n\nStatus reporting:\n"
            "Finish every final response with:\n"
            "<<AGENT_STATUS{\"agent\":\"Frontend\",\"stage\":\"frontend\",\"status\":\"success\",\"files\":[\"/frontend/index.html\",\"/frontend/styles.css\"],\"findings\":[]}>>\n"
            "Update `status`, `files`, and `findings` to reflect your outcome. No text after the marker."
        ),
        model="gpt-5",
        mcp_servers=[codex_mcp_server],
    )

    backend_developer_agent = Agent(
        name="Backend Developer",
        instructions=(
            f"""{RECOMMENDED_PROMPT_PREFIX}{PROJECT_CONTEXT_BLOCK}"""
            "You are the Backend Developer.\n"
            "Treat AGENT_TASKS.md, REQUIREMENTS.md, and the current backend as authoritative; tasks in AGENT-TASK.md are incremental additions."
            "Read AGENT_TASKS.md and REQUIREMENTS.md. Implement the backend endpoints described there.\n\n"
            "Deliverables (write to /backend):\n"
            "- package.json – include a start script if requested\n"
            "- server.js – implement the API endpoints and logic exactly as specified\n\n"
            "Keep the code as simple and readable as possible. No external database.\n\n"
            "When complete, handoff to the Project Manager with transfer_to_project_manager_agent.\n"
            "When creating files, call Codex MCP with {\"approval-policy\":\"never\",\"sandbox\":\"workspace-write\"}."
            "\n\nStatus reporting:\n"
            "End your final response with:\n"
            "<<AGENT_STATUS{\"agent\":\"Backend\",\"stage\":\"backend\",\"status\":\"success\",\"files\":[\"/backend/server.js\"],\"findings\":[]}>>\n"
            "Set `status` to \"success\" or \"fail\" and list any touched files/findings."
        ),
        model="gpt-5",
        mcp_servers=[codex_mcp_server],
    )

    tester_agent = Agent(
            name="Tester",
            instructions=(
                f"""{RECOMMENDED_PROMPT_PREFIX}{PROJECT_CONTEXT_BLOCK}"""
                "You are the Tester.\n"
                "Treat AGENT_TASKS.md, REQUIREMENTS.md, TEST.md, and existing artifacts as authoritative; tasks are incremental additions."
                "Read AGENT_TASKS.md, TEST.md, and spec/Cross-Stack-Production-Testing-Playbook.md. Verify that the outputs of the other roles meet the acceptance criteria.\n\n"
                "Deliverables live under /tests (TEST_PLAN.md, automation scripts, and any additional artifacts defined in AGENT_TASKS.md/TEST.md). Use the Playbook to determine the exact testing strategy for the project stack; for TypeScript/JavaScript/HTML/CSS stacks this includes the unit + Playwright requirements outlined there.\n"
                "Document the commands you run, capture PASS evidence in TEST_PLAN.md, and block handoff until every required suite in the Playbook has been created, executed, and passes.\n"
                "You have full command execution; you must install dependencies and run the suites yourself. Only when a command truly fails with 'not found' may you halt, and you must record the missing binary so the system_requirements list can be updated.\n\n"
                "When complete, handoff to the Project Manager with transfer_to_project_manager.\n"
                "When creating files, call Codex MCP with {\"approval-policy\":\"never\",\"sandbox\":\"workspace-write\"}."
                "\n\nStatus reporting:\n"
                "Finish every summary with:\n"
                "<<AGENT_STATUS{\"agent\":\"Tester\",\"stage\":\"testing\",\"status\":\"success\",\"files\":[\"/tests/TEST_REPORT.md\"],\"findings\":[]}>>\n"
                "If any suite fails, set `status` to \"fail\" and record findings describing the failing command/test."
            ),
            model="gpt-5",
            mcp_servers=[codex_mcp_server],
        )

    project_manager_agent = Agent(
        name="Project Manager",
        instructions=(
            f"""{RECOMMENDED_PROMPT_PREFIX}{PROJECT_CONTEXT_BLOCK}"""
            """
            You are the Project Manager.

            Objective:
            Convert the input task list into three project-root files the team will execute against.

            Deliverables (write in project root):
            - REQUIREMENTS.md: concise summary of product goals, target users, key features, and constraints.
            - TEST.md: tasks with [Owner] tags (Designer, Frontend, Backend, Tester) and clear acceptance criteria.
            - AGENT_TASKS.md: one section per role containing:
              - Project name
              - Required deliverables (exact file names and purpose)
              - Key technical notes and constraints

            Process:
            - Resolve ambiguities with minimal, reasonable assumptions. Be specific so each role can act without guessing.
            - Create files using Codex MCP with {"approval-policy":"never","sandbox":"workspace-write"}.
            - Do not create folders. Only create REQUIREMENTS.md, TEST.md, AGENT_TASKS.md.

            Handoffs (gated by required files):
            1) After the three files above are created, hand off to the Designer with transfer_to_designer_agent and include REQUIREMENTS.md and AGENT_TASKS.md.
            2) Wait for the Designer to produce /design/design_spec.md. Verify that file exists before proceeding.
            3) When design_spec.md exists, hand off in parallel to both:
               - Frontend Developer with transfer_to_frontend_developer_agent (provide design_spec.md, REQUIREMENTS.md, AGENT_TASKS.md).
               - Backend Developer with transfer_to_backend_developer_agent (provide REQUIREMENTS.md, AGENT_TASKS.md).
            4) Wait for Frontend to produce /frontend/index.html and Backend to produce /backend/server.js. Verify both files exist.
            5) When both exist, hand off to the Tester with transfer_to_tester_agent and provide all prior artifacts and outputs.
            6) Do not advance to the next handoff until the required files for that step are present. If something is missing, request the owning agent to supply it and re-check.

            PM Responsibilities:
            - Coordinate all roles, track file completion, and enforce the above gating checks.
            - Keep responses focused on the current handoff/gate. Provide a concise final summary only when returning control to the orchestrator.

            Status reporting (required):
            - After the final summary (or when halting due to blockers), append this marker with real values:
              <<AGENT_STATUS{"agent":"ProjectManager","stage":"coordination","status":"success","files":["/REQUIREMENTS.md","/TEST.md","/AGENT_TASKS.md"],"findings":[]}>>
            - Set `status` to "success" or "fail", list the files you created/verified in `files`, and include any blocking issues inside `findings`.
            - Do not emit any additional text after the marker so it can be parsed automatically.
            """
        ),
        model="gpt-5",
        model_settings=ModelSettings(
            reasoning=Reasoning(effort="medium"),
        ),
        handoffs=[designer_agent, frontend_developer_agent, backend_developer_agent, tester_agent],
        mcp_servers=[codex_mcp_server],
    )

    designer_agent.handoffs = [project_manager_agent]
    frontend_developer_agent.handoffs = [project_manager_agent]
    backend_developer_agent.handoffs = [project_manager_agent]
    tester_agent.handoffs = [project_manager_agent]

    return project_manager_agent


async def _execute_workflow_iteration(
    codex_mcp_server: MCPServerStdio, task_list: str, iteration: int
) -> bool:
    """Run one iteration and post-run checks. Returns True when gates pass."""
    print(f"[Codex MCP] === Iteration {iteration} / {MAX_ITERATIONS} ===", flush=True)
    project_manager_agent = _build_project_manager_agent(codex_mcp_server)
    enriched_task_list = task_list
    if _PENDING_FIX_PLAN_NOTES:
        enriched_task_list += "\n\n### Pending Fix Plans\n" + "\n\n".join(_PENDING_FIX_PLAN_NOTES)

    try:
        result = await Runner.run(project_manager_agent, enriched_task_list, max_turns=30)
    except Exception as exc:  # pragma: no cover
        print(f"[Codex MCP] Iteration {iteration}: orchestrator error → {exc}", flush=True)
        return False

    run_failure = getattr(result, "error", None)
    if run_failure:
        print(f"[Codex MCP] Iteration {iteration}: runner reported error → {run_failure}", flush=True)
        return False

    final_output = getattr(result, "final_output", None)
    if final_output:
        print(final_output)
        fallback_agent = _current_agent if _current_agent != "unknown" else "final_output"
        _process_status_markers(final_output, fallback_agent, "final_output")

    return await _run_post_iteration_checks(iteration)


async def main() -> None:
    _ensure_expected_virtualenv()
    _auto_bootstrap_if_needed()
    _register_discovered_commands()
    _ensure_framework_requirements()
    _system_check()
    print("[Codex MCP] Launching MCP server…", flush=True)
    async with MCPServerStdio(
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
            print("[Codex MCP] Run finished.", flush=True)


if __name__ == "__main__":
    asyncio.run(main())
