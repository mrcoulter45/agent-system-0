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


def test_build_codex_env_reuses_openai_key(monkeypatch, codex_mcp_module):
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://proxy.example")
    env = codex_mcp_module._build_codex_env()
    assert env["OPENAI_API_KEY"] == "test-key"
    assert env["CODEX_API_KEY"] == "test-key"
    assert env["CODEX_BASE_URL"] == "https://proxy.example"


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


def test_enqueue_fix_plan_configures_queue(monkeypatch, codex_mcp_module):
    state = codex_mcp_module.WorkflowState()
    state.queue = ["CodeGenerationAgent", "TestingAgent"]
    monkeypatch.setattr(codex_mcp_module, "_WORKFLOW_STATE", state)
    monkeypatch.setattr(
        codex_mcp_module,
        "_SPEC_STAGE_SEQUENCE",
        ["SpecificationAgent", "CodeGenerationAgent", "TestingAgent"],
    )

    codex_mcp_module._enqueue_fix_plan("SpecificationAgent", [{"summary": "missing spec"}], "detail")

    assert state.pending_fix_plan["stage"] == "SpecificationAgent"
    assert state.pending_fix_plan["downstream"] == ["CodeGenerationAgent", "TestingAgent"]
    assert state.queue[:2] == ["FixPlannerAgent", "FixPlanReviewAgent"]


def test_handle_fix_plan_review_success_requeues(monkeypatch, codex_mcp_module):
    state = codex_mcp_module.WorkflowState()
    state.queue = []
    state.pending_fix_plan = {
        "stage": "TestingAgent",
        "downstream": ["UIUXEnhancementAgent", "IntegrationAgent"],
    }
    monkeypatch.setattr(codex_mcp_module, "_WORKFLOW_STATE", state)

    codex_mcp_module._handle_stage_status(
        "FixPlanReviewAgent",
        {"status": "success", "findings": [], "extra": {"risk": "medium"}},
    )

    assert state.queue[:3] == ["SafetyApprovalAgent", "CodeGenerationAgent", "TestingAgent"]
    assert state.pending_fix_plan["status"] == "reviewed"


def test_handle_fix_plan_review_failure_requeues_pipeline(monkeypatch, codex_mcp_module):
    state = codex_mcp_module.WorkflowState()
    state.queue = ["CodeGenerationAgent"]
    state.pending_fix_plan = {"stage": "TestingAgent", "downstream": ["UIUXEnhancementAgent"]}
    monkeypatch.setattr(codex_mcp_module, "_WORKFLOW_STATE", state)

    codex_mcp_module._handle_stage_status(
        "FixPlanReviewAgent",
        {"status": "fail", "findings": [{"summary": "bad schema"}]},
    )

    assert state.queue[:2] == ["FixPlannerAgent", "FixPlanReviewAgent"]
    assert state.pending_fix_plan["status"] == "changes_requested"


def test_pending_plan_clears_after_stage_success(monkeypatch, codex_mcp_module):
    state = codex_mcp_module.WorkflowState()
    state.queue = []
    state.pending_fix_plan = {"stage": "TestingAgent", "downstream": []}
    monkeypatch.setattr(codex_mcp_module, "_WORKFLOW_STATE", state)

    codex_mcp_module._handle_stage_status(
        "TestingAgent",
        {"status": "success", "findings": []},
    )

    assert state.pending_fix_plan is None


def test_build_maintenance_inputs_payload(monkeypatch, codex_mcp_module, tmp_path):
    state = codex_mcp_module.WorkflowState()
    state.metadata["maintenance"] = {"status": "success"}
    monkeypatch.setattr(codex_mcp_module, "_WORKFLOW_STATE", state)
    monkeypatch.setattr(codex_mcp_module, "_LATEST_KNOWLEDGE_SNAPSHOT", {"agent/docs/file.md": "abc"})
    monkeypatch.setattr(
        codex_mcp_module,
        "_KNOWLEDGE_DIFF",
        {"added": ["agent/docs/file.md"], "removed": [], "changed": []},
    )
    state_path = tmp_path / ".agent" / "state.json"
    state_path.parent.mkdir(parents=True, exist_ok=True)
    state_path.write_text("{}", encoding="utf-8")
    catalog_path = tmp_path / ".agent" / "knowledge_catalog.json"
    catalog_path.write_text("{}", encoding="utf-8")
    version_file = tmp_path / ".agent" / "version.json"
    version_file.write_text(json.dumps({"framework_version": "1.0.0"}), encoding="utf-8")
    manifest_file = tmp_path / ".agent" / "release.json"
    manifest_file.write_text(json.dumps({"latest_version": "1.1.0"}), encoding="utf-8")
    monkeypatch.setattr(codex_mcp_module, "STATE_PATH", state_path)
    monkeypatch.setattr(codex_mcp_module, "KNOWLEDGE_CATALOG_PATH", catalog_path)
    monkeypatch.setattr(codex_mcp_module, "AGENT_VERSION_FILE", version_file)
    monkeypatch.setattr(codex_mcp_module, "RELEASE_MANIFEST_FILE", manifest_file)
    monkeypatch.setattr(codex_mcp_module, "_run_git_command", lambda *_: "abc123")

    payload = codex_mcp_module._build_maintenance_inputs_payload()

    assert payload["knowledge_hashes"]["entry_count"] == 1
    assert payload["knowledge_hashes"]["diff"]["added"] == ["agent/docs/file.md"]
    assert payload["version"]["update_available"]["latest"] == "1.1.0"


def test_ensure_version_metadata_file_creates_when_missing(monkeypatch, codex_mcp_module, tmp_path):
    version_file = tmp_path / ".agent" / "version.json"
    monkeypatch.setattr(codex_mcp_module, "AGENT_VERSION_FILE", version_file)
    monkeypatch.setattr(codex_mcp_module, "_run_git_command", lambda *_: "deadbeef")
    monkeypatch.setattr(codex_mcp_module, "_detect_framework_version", lambda: "9.9.9")

    codex_mcp_module._ensure_version_metadata_file()

    assert version_file.exists()
    payload = json.loads(version_file.read_text(encoding="utf-8"))
    assert payload["framework_version"] == "9.9.9"
    assert payload["git_commit"] == "deadbeef"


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


def test_extract_text_blob_handles_list_payload(codex_mcp_module):
    msg = [
        {"type": "output_text", "text": "Hello"},
        {"type": "output_text", "text": "World"},
    ]

    text = codex_mcp_module._extract_text_blob(msg)

    assert text == "Hello World"


def test_handle_elicitation_request_waits_for_decision(monkeypatch, codex_mcp_module, tmp_path):
    manager = codex_mcp_module.ApprovalManager(tmp_path)
    monkeypatch.setattr(codex_mcp_module, "_APPROVAL_MANAGER", manager)
    monkeypatch.setattr(codex_mcp_module, "AUTO_PATCH_APPROVAL_ENABLED", False)

    params_payload = {
        "codex_elicitation": "patch-approval",
        "codex_changes": {"demo": {"before": "a", "after": "b"}},
        "codex_event_id": "evt-123",
        "codex_mcp_tool_call_id": "tool-999",
        "message": "Apply patch?",
    }

    class DummyParams:
        message = params_payload["message"]

        def model_dump(self):
            return params_payload

    async def _exercise():
        task = asyncio.create_task(codex_mcp_module._handle_elicitation_request(DummyParams()))
        await asyncio.sleep(0)
        pending = manager.list_pending()
        assert pending
        approval_id = pending[0]["approval_id"]
        await manager.resolve(approval_id, "accept", actor="pytest")
        return await task

    result = asyncio.run(_exercise())
    assert result.action == "accept"


def test_handle_exec_elicitation_returns_review_decision(monkeypatch, codex_mcp_module, tmp_path):
    manager = codex_mcp_module.ApprovalManager(tmp_path)
    monkeypatch.setattr(codex_mcp_module, "_APPROVAL_MANAGER", manager)

    params_payload = {
        "codex_elicitation": "exec-approval",
        "codex_command": ["bash", "-lc", "echo hi"],
        "codex_cwd": "/tmp",
        "codex_parsed_cmd": [{"cmd": "echo hi"}],
        "codex_risk": {"description": "writes files", "risk_level": "low"},
        "message": "Allow exec?",
    }

    class DummyParams:
        message = params_payload["message"]

        def model_dump(self):
            return params_payload

    async def _exercise():
        task = asyncio.create_task(codex_mcp_module._handle_elicitation_request(DummyParams()))
        await asyncio.sleep(0)
        pending = manager.list_pending()
        assert pending[0]["scenario"] == "exec-approval"
        approval_id = pending[0]["approval_id"]
        await manager.resolve(approval_id, "accept", actor="pytest")
        return await task

    result = asyncio.run(_exercise())
    assert result.action == "accept"
    assert result.content["decision"] == "accept"
    assert result.content["review_decision"] == "approved"


def test_maybe_auto_accept_exec_allows_safe_commands(monkeypatch, codex_mcp_module, tmp_path):
    monkeypatch.setattr(codex_mcp_module, "REPO_ROOT", tmp_path)
    payload = {
        "codex_command": ["ls", "-la"],
        "codex_cwd": str(tmp_path),
        "codex_risk": {"risk_level": "low"},
    }
    result = codex_mcp_module._maybe_auto_accept_exec(payload, {})
    assert result is not None
    assert result.action == "accept"
    assert result.content["decision"] == "accept"


def test_maybe_auto_accept_exec_requires_manual_for_dangerous(monkeypatch, codex_mcp_module, tmp_path):
    monkeypatch.setattr(codex_mcp_module, "REPO_ROOT", tmp_path)
    payload = {
        "codex_command": ["rm", "-rf", "/tmp/whatever"],
        "codex_cwd": str(tmp_path),
        "codex_risk": {"risk_level": "low"},
    }
    result = codex_mcp_module._maybe_auto_accept_exec(payload, {})
    assert result is None


def test_maybe_auto_accept_patch_allows_repo_files(monkeypatch, codex_mcp_module, tmp_path):
    monkeypatch.setattr(codex_mcp_module, "REPO_ROOT", tmp_path)
    changes = {str(tmp_path / "README.md"): {"type": "add"}}
    result = codex_mcp_module._maybe_auto_accept_patch({}, changes)
    assert result is not None
    assert result.content["decision"] == "accept"


def test_maybe_auto_accept_patch_requires_manual_for_delete(monkeypatch, codex_mcp_module, tmp_path):
    monkeypatch.setattr(codex_mcp_module, "REPO_ROOT", tmp_path)
    changes = {str(tmp_path / "README.md"): {"type": "delete"}}
    result = codex_mcp_module._maybe_auto_accept_patch({}, changes)
    assert result is None
