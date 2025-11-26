import asyncio
import json
from pathlib import Path

import pytest


def test_parse_needed_commands_from_script(codex_mcp_module):
    script = 'NEEDED_CMDS=( "jq" curl npm )'
    commands = codex_mcp_module._parse_needed_commands_from_script(script)
    assert commands == {"jq", "curl", "npm"}


def test_discover_required_commands_detects_playwright(monkeypatch, codex_mcp_module, tmp_path):
    tests_dir = tmp_path / "tests"
    tests_dir.mkdir()
    (tests_dir / "test.sh").write_text(
        'NEEDED_CMDS=( jq )\n# comment\nnpx playwright test\n', encoding="utf-8"
    )
    (tests_dir / "package.json").write_text(
        json.dumps({"devDependencies": {"@playwright/test": "1.0.0"}}), encoding="utf-8"
    )
    monkeypatch.setattr(codex_mcp_module, "REPO_ROOT", tmp_path)

    commands = codex_mcp_module._discover_required_commands()

    assert {"jq", "npm", "npx"}.issubset(commands)


def test_register_discovered_commands_updates_requirements(monkeypatch, codex_mcp_module, tmp_path):
    requirements_file = tmp_path / "system_requirements.json"
    monkeypatch.setattr(codex_mcp_module, "SYSTEM_REQUIREMENTS_FILE", requirements_file)
    monkeypatch.setattr(
        codex_mcp_module,
        "_discover_required_commands",
        lambda: {"jq", "npm"},
    )

    codex_mcp_module._register_discovered_commands()

    data = json.loads(requirements_file.read_text(encoding="utf-8"))
    assert sorted(data["required_commands"]) == ["jq", "npm"]


def test_build_fix_plan_and_review_models(codex_mcp_module):
    fix_payload = {
        "summary": "address failures",
        "risk": "medium",
        "steps": [
            {
                "id": "step-1",
                "summary": "update tests",
                "details": "adjust assertions",
                "targets": ["tests/test_app.py"],
                "validations": ["pytest"],
                "risk": "low",
            }
        ],
    }
    plan = codex_mcp_module._build_fix_plan(fix_payload)
    assert plan.summary == "address failures"
    assert plan.steps[0].targets == ["tests/test_app.py"]

    review_payload = {"status": "approved", "comments": "Looks good", "required_changes": []}
    review = codex_mcp_module._build_review_report(review_payload)
    assert review.status == "approved"


def test_record_fix_plan_artifacts_and_note(monkeypatch, codex_mcp_module, tmp_path):
    plan = codex_mcp_module.FixPlan(
        summary="address issue",
        risk="low",
        steps=[
            codex_mcp_module.FixPlanStep(
                identifier="step-1",
                summary="touch file",
                details="details",
                targets=["file.txt"],
                validations=["pytest"],
                risk="low",
            )
        ],
    )
    review = codex_mcp_module.FixPlanReviewReport(status="approved", comments="ok", required_changes=[])
    monkeypatch.setattr(codex_mcp_module, "_FIX_PLAN_DIR", tmp_path)

    artifact = codex_mcp_module._record_fix_plan_artifacts(1, plan, review, None, "failure excerpt")
    assert artifact.exists()
    payload = json.loads(artifact.read_text(encoding="utf-8"))
    assert payload["plan"]["steps"][0]["id"] == "step-1"

    note = codex_mcp_module._format_fix_plan_note(plan, review, None, "failure excerpt")
    assert "Pending Fix Plan" in note
    assert "failure excerpt" in note


def test_summarize_failure_output_truncates(codex_mcp_module):
    text = "a" * 2000
    summary = codex_mcp_module._summarize_failure_output(text, limit=100)
    assert summary.endswith("...")
    assert len(summary) == 100


def test_assert_project_layout_intact_detects_missing(monkeypatch, codex_mcp_module, tmp_path):
    monkeypatch.setattr(codex_mcp_module, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(codex_mcp_module, "_PROTECTED_ENTRIES", [Path("missing.txt")])
    with pytest.raises(RuntimeError):
        codex_mcp_module._assert_project_layout_intact()


def test_handle_regression_runs_full_pipeline(monkeypatch, codex_mcp_module, tmp_path):
    plan = codex_mcp_module.FixPlan(
        summary="Fix failing tests",
        risk="high",
        steps=[
            codex_mcp_module.FixPlanStep(
                identifier="s1",
                summary="adjust test",
                details="details",
                targets=["tests/test_app.py"],
                validations=["pytest"],
                risk="high",
            )
        ],
    )
    review = codex_mcp_module.FixPlanReviewReport(status="needs_safety", comments="risk", required_changes=[])
    safety = codex_mcp_module.SafetyApprovalDecision(status="approved", notes="ok")

    async def fake_planner(summary: str):
        assert "failure" in summary
        return plan

    async def fake_review(_, __):
        return review

    async def fake_safety(*_):
        return safety

    monkeypatch.setattr(codex_mcp_module, "_run_fix_planner_agent", fake_planner)
    monkeypatch.setattr(codex_mcp_module, "_run_fix_plan_review_agent", fake_review)
    monkeypatch.setattr(codex_mcp_module, "_run_safety_approval_agent", fake_safety)
    monkeypatch.setattr(codex_mcp_module, "_FIX_PLAN_DIR", tmp_path)
    codex_mcp_module._PENDING_FIX_PLAN_NOTES.clear()

    asyncio.run(
        codex_mcp_module._handle_regression(iteration=2, failure_output="failure stacktrace")
    )

    assert codex_mcp_module._PENDING_FIX_PLAN_NOTES
    assert any(tmp_path.iterdir())


def test_process_status_markers(monkeypatch, codex_mcp_module):
    captured = []

    def fake_log(agent, stage, status, detail=None, findings=None, extra=None):
        captured.append(
            {
                "agent": agent,
                "stage": stage,
                "status": status,
                "detail": detail,
                "findings": findings,
                "extra": extra,
            }
        )

    monkeypatch.setattr(codex_mcp_module, "_log_agent_status", fake_log)
    text = (
        'Some summary <<AGENT_STATUS{"agent":"Tester","stage":"testing","status":"success",'
        '"files":["/tests/report.md"],"findings":[{"type":"note","detail":"all pass"}]}>> done'
    )

    codex_mcp_module._process_status_markers(text, "fallback", "stage")

    assert captured
    entry = captured[0]
    assert entry["agent"] == "Tester"
    assert entry["stage"] == "testing"
    assert entry["status"] == "success"
    assert entry["findings"] == [{"type": "note", "detail": "all pass"}]


def test_extract_text_blob_handles_nested_items(codex_mcp_module):
    msg = {
        "item": {
            "content": [
                {"type": "output_text", "text": "Checkpoint"},
                {
                    "type": "output_text",
                    "text": '<<AGENT_STATUS{"agent":"Designer","stage":"design","status":"success"}>>',
                },
            ]
        }
    }

    text = codex_mcp_module._extract_text_blob(msg)

    assert "Checkpoint" in text
    assert "<<AGENT_STATUS" in text
