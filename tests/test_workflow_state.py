import hashlib
import json


def test_save_and_load_workflow_state_round_trip(monkeypatch, tmp_path, workflow_state_module):
    state_path = tmp_path / "state.json"
    monkeypatch.setattr(workflow_state_module, "STATE_PATH", state_path)

    planned_change = workflow_state_module.PlannedChange(
        identifier="pc-1",
        summary="Add inline editing",
        files=["frontend/src/app.component.ts"],
        docs=["agent-information/docs/product_spec.md"],
        validations=["npm test"],
        notes="Accessibility must be considered",
    )
    original_state = workflow_state_module.WorkflowState(
        planned_change_version=3,
        planned_changes=[planned_change],
        pending_fix_plan={"stage": "TestingAgent", "status": "awaiting_plan"},
        queue=["TestingAgent", "UIUXEnhancementAgent"],
        knowledge_snapshot={"agent/docs/guide.md": "abc123"},
        metadata={"maintenance": {"status": "ok"}},
    )

    workflow_state_module.save_workflow_state(original_state)
    loaded_state = workflow_state_module.load_workflow_state()

    assert loaded_state.planned_change_version == 3
    assert loaded_state.planned_changes[0].summary == "Add inline editing"
    assert loaded_state.pending_fix_plan["stage"] == "TestingAgent"
    assert loaded_state.queue == ["TestingAgent", "UIUXEnhancementAgent"]
    assert loaded_state.knowledge_snapshot == {"agent/docs/guide.md": "abc123"}
    assert loaded_state.metadata["maintenance"]["status"] == "ok"


def test_write_knowledge_catalog_orders_entries(monkeypatch, tmp_path, workflow_state_module):
    catalog_path = tmp_path / "knowledge_catalog.json"
    monkeypatch.setattr(workflow_state_module, "KNOWLEDGE_CATALOG_PATH", catalog_path)

    snapshot = {
        "b/path.md": "bbb",
        "a/path.md": "aaa",
    }

    workflow_state_module.write_knowledge_catalog(snapshot)

    data = json.loads(catalog_path.read_text(encoding="utf-8"))
    assert data["entry_count"] == 2
    assert data["entries"][0]["path"] == "a/path.md"  # sorted order
    assert data["entries"][1]["hash"] == "bbb"
    assert data["generated_at"].endswith("Z")


def test_hash_files_relative_to_repo_root(monkeypatch, tmp_path, workflow_state_module):
    repo_root = tmp_path / "repo"
    repo_root.mkdir()
    target = repo_root / "docs" / "file.txt"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("hello", encoding="utf-8")

    monkeypatch.setattr(workflow_state_module, "REPO_ROOT", repo_root)

    snapshot = workflow_state_module.hash_files([target, repo_root / "missing.txt"])

    expected_hash = hashlib.sha256(b"hello").hexdigest()
    assert snapshot == {"docs/file.txt": expected_hash}


def test_capture_knowledge_snapshot_scans_agent_directories(monkeypatch, tmp_path, workflow_state_module):
    repo_root = tmp_path / "repo"
    (repo_root / ".agent" / "docs").mkdir(parents=True, exist_ok=True)
    (repo_root / ".agent" / "knowledge").mkdir(parents=True, exist_ok=True)
    (repo_root / ".agent" / "docs" / "guide.md").write_text("Guide", encoding="utf-8")
    (repo_root / ".agent" / "knowledge" / "faq.md").write_text("FAQ", encoding="utf-8")

    monkeypatch.setattr(workflow_state_module, "REPO_ROOT", repo_root)

    snapshot = workflow_state_module.capture_knowledge_snapshot()

    assert ".agent/docs/guide.md" in snapshot
    assert ".agent/knowledge/faq.md" in snapshot
