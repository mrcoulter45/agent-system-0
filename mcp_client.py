from __future__ import annotations

import logging
import os
from datetime import timedelta
from typing import Any, Awaitable, Callable, Optional

try:
    from agents.logger import logger
except ImportError:  # pragma: no cover
    if not os.getenv("AGENT_SYSTEM_TEST_MODE"):
        raise
    logger = logging.getLogger("agent-system.mcp_client")

try:
    from agents.mcp import MCPServerStdio
    from agents.mcp.server import ClientSession
except ImportError:  # pragma: no cover
    if not os.getenv("AGENT_SYSTEM_TEST_MODE"):
        raise

    class _DummyExitStack:
        async def enter_async_context(self, ctx):
            return ctx

    class MCPServerStdio:  # type: ignore[no-redef]
        def __init__(self, *args, **kwargs):
            self.exit_stack = _DummyExitStack()
            self.client_session_timeout_seconds = kwargs.get("client_session_timeout_seconds")
            self.message_handler = kwargs.get("message_handler")

        async def cleanup(self):
            return None

    class ClientSession:  # type: ignore[no-redef]
        def __init__(self, *args, **kwargs):
            pass

        async def initialize(self):
            return {}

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


class AgentMCPServerStdio(MCPServerStdio):
    """Custom MCPServer that wires an elicitation callback into ClientSession."""

    def __init__(self, *args, elicitation_handler: Callable[[ElicitRequestParams], Awaitable[ElicitResult]] | None = None, **kwargs):
        self._elicitation_handler = elicitation_handler
        super().__init__(*args, **kwargs)

    async def connect(self):
        """Override to inject an elicitation callback."""
        try:
            transport = await self.exit_stack.enter_async_context(self.create_streams())
            read, write, *_ = transport
            session = await self.exit_stack.enter_async_context(
                ClientSession(
                    read,
                    write,
                    timedelta(seconds=self.client_session_timeout_seconds)
                    if self.client_session_timeout_seconds
                    else None,
                    message_handler=self.message_handler,
                    elicitation_callback=self._handle_elicitation,
                )
            )
            server_result = await session.initialize()
            self.server_initialize_result = server_result
            self.session = session
        except Exception as exc:  # pragma: no cover
            logger.error(f"Error initializing MCP server: {exc}")
            await self.cleanup()
            raise

    async def _handle_elicitation(
        self,
        _context,
        params: ElicitRequestParams,
    ) -> ElicitResult:
        if self._elicitation_handler:
            return await self._elicitation_handler(params)
        return ElicitResult(action="cancel", content={"reason": "No approval handler configured."})
