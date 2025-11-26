import asyncio
import types

import pytest


def _write_template(tmp_path):
    template = tmp_path / "dash.html"
    template.write_text("<html></html>", encoding="utf-8")
    return template


def test_dashboard_runtime_requires_aiohttp(monkeypatch, dashboard_module, approvals_module, tmp_path):
    monkeypatch.setattr(dashboard_module, "web", None)
    manager = approvals_module.ApprovalManager(tmp_path)
    template = _write_template(tmp_path)
    with pytest.raises(RuntimeError):
        dashboard_module.DashboardRuntime(
            manager,
            template_path=template,
            log_dir=tmp_path,
            run_id="test-run",
            log_index_path=tmp_path / "index.json",
        )


def test_dashboard_runtime_template_required(dashboard_module, approvals_module, tmp_path):
    if dashboard_module.web is None:  # pragma: no cover - optional dep unavailable in CI
        pytest.skip("aiohttp not available")
    manager = approvals_module.ApprovalManager(tmp_path)
    missing = tmp_path / "missing.html"
    with pytest.raises(FileNotFoundError):
        dashboard_module.DashboardRuntime(
            manager,
            template_path=missing,
            log_dir=tmp_path,
            run_id="test-run",
            log_index_path=tmp_path / "index.json",
        )


def test_agent_mcp_server_elicitation_handler_delegates(monkeypatch, mcp_client_module):
    async def handler(params):
        return mcp_client_module.ElicitResult(action="accept", content={"echo": True})

    dummy_self = types.SimpleNamespace(_elicitation_handler=handler)
    params = object()
    result = asyncio.run(mcp_client_module.AgentMCPServerStdio._handle_elicitation(dummy_self, None, params))
    assert result.action == "accept"
    assert result.content == {"echo": True}


def test_agent_mcp_server_elicitation_handler_defaults_to_cancel(mcp_client_module):
    dummy_self = types.SimpleNamespace(_elicitation_handler=None)
    result = asyncio.run(mcp_client_module.AgentMCPServerStdio._handle_elicitation(dummy_self, None, object()))
    assert result.action == "cancel"
    assert "approval handler" in (result.content or {}).get("reason", "").lower()
