from __future__ import annotations

import json
import logging
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

LOGGER_NAME = "agent_system"


def get_logger() -> logging.Logger:
    logger = logging.getLogger(LOGGER_NAME)
    if not logger.handlers:
        logger.setLevel(logging.INFO)
    return logger


def enable_verbose_stdout_logging() -> None:
    logger = get_logger()
    if any(isinstance(handler, logging.StreamHandler) and handler.stream is sys.stdout for handler in logger.handlers):
        return
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(logging.Formatter("[%(asctime)s] %(levelname)s %(message)s"))
    logger.setLevel(logging.DEBUG)
    logger.addHandler(handler)


class AgentStatusLogger:
    def __init__(self, destination: Path):
        self._path = destination
        destination.parent.mkdir(parents=True, exist_ok=True)

    def log(
        self,
        *,
        agent: str,
        stage: str,
        status: str,
        detail: str | None = None,
        findings: list[dict[str, Any]] | None = None,
        extra: dict[str, Any] | None = None,
    ) -> None:
        entry = {
            "timestamp": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
            "agent": agent,
            "stage": stage,
            "status": status,
            "detail": detail,
            "findings": findings or [],
            "extra": extra or {},
        }
        with self._path.open("a", encoding="utf-8") as fp:
            fp.write(json.dumps(entry) + "\n")
