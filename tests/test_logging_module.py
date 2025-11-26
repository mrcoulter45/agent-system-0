import importlib.util
import json
import sys
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("agent_system_logging", PROJECT_DIR / "agent_logging.py")
agent_logging = importlib.util.module_from_spec(SPEC)
sys.modules.setdefault("agent_system_logging", agent_logging)
assert SPEC.loader is not None
SPEC.loader.exec_module(agent_logging)


def test_enable_verbose_stdout_logging_attaches_handler():
    logger = agent_logging.get_logger()
    original_handlers = list(logger.handlers)
    for handler in original_handlers:
        logger.removeHandler(handler)

    agent_logging.enable_verbose_stdout_logging()

    try:
        assert any(getattr(handler, "stream", None) is sys.stdout for handler in logger.handlers)
    finally:
        for handler in list(logger.handlers):
            logger.removeHandler(handler)
        for handler in original_handlers:
            logger.addHandler(handler)


def test_agent_status_logger_writes_json(tmp_path):
    path = tmp_path / "status.jsonl"
    status_logger = agent_logging.AgentStatusLogger(path)

    status_logger.log(
        agent="Tester",
        stage="tests",
        status="passed",
        detail="All good",
        findings=[{"id": 1}],
        extra={"iteration": 1},
    )

    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["agent"] == "Tester"
    assert data["status"] == "passed"
    assert data["findings"] == [{"id": 1}]
