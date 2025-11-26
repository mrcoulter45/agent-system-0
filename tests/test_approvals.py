import asyncio
import json


def test_approval_register_and_resolve(tmp_path, approvals_module):
    agent_root = tmp_path
    manager = approvals_module.ApprovalManager(agent_root)

    payload = {
        "codex_event_id": "evt-1",
        "codex_mcp_tool_call_id": "tool-1",
        "codex_elicitation": "patch-approval",
        "codex_changes": {"frontend/app.ts": {"before": "a", "after": "b"}},
        "codex_reason": "Verify patch",
    }
    async def _exercise():
        approval, future = manager.register(
            payload,
            scenario="patch-approval",
            message="Allow change?",
            changes=payload["codex_changes"],
        )
        pending_file = agent_root / "approvals" / "pending.json"
        assert pending_file.exists()
        data = json.loads(pending_file.read_text())
        assert data[0]["approval_id"] == approval.approval_id
        await manager.resolve(approval.approval_id, "accept", actor="test")
        return await future

    decision = asyncio.run(_exercise())
    assert decision == "accept"
