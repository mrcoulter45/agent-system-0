import importlib.util
import os
import sys
from pathlib import Path

import pytest

PROJECT_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_DIR))


def _load_module(name: str, relative_path: str):
    """Load the agent-system module located at relative_path."""
    module_path = PROJECT_DIR / relative_path
    spec = importlib.util.spec_from_file_location(name, module_path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    assert spec.loader is not None
    spec.loader.exec_module(module)  # type: ignore[assignment]
    return module


@pytest.fixture(scope="session", autouse=True)
def _set_test_mode_env():
    os.environ.setdefault("AGENT_SYSTEM_TEST_MODE", "1")


@pytest.fixture(scope="session")
def bootstrap_module():
    return _load_module("agent_system_bootstrap_project", "bootstrap_project.py")


@pytest.fixture(scope="session")
def codex_mcp_module():
    return _load_module("agent_system_codex_mcp", "codex_mcp.py")


@pytest.fixture(scope="session")
def approvals_module():
    return _load_module("agent_system_approvals", "approvals.py")


@pytest.fixture(scope="session")
def workflow_state_module():
    return _load_module("agent_system_workflow_state", "workflow_state.py")


@pytest.fixture(scope="session")
def dashboard_module():
    return _load_module("agent_system_dashboard_server", "dashboard_server.py")


@pytest.fixture(scope="session")
def mcp_client_module():
    return _load_module("agent_system_mcp_client", "mcp_client.py")
