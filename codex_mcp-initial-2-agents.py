import asyncio
import os
import time
from pathlib import Path
from typing import Any, Literal

import httpx
from dotenv import load_dotenv
from openai import AsyncOpenAI
from pydantic import BaseModel, ConfigDict, RootModel


def _configure_openai_client() -> None:
    """Configure the OpenAI client so agents uses our proxy + TLS options."""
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


from agents import Agent, Runner, set_default_openai_client  # noqa: E402
from agents.mcp import MCPServerStdio  # noqa: E402
from mcp.client.session import RequestResponder  # noqa: E402

_last_codex_event = time.monotonic()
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


def _extract_text_blob(msg: dict[str, Any]) -> str:
    if isinstance(msg.get("message"), str):
        return msg["message"]
    if isinstance(msg.get("summary"), str):
        return msg["summary"]
    content = msg.get("content")
    if isinstance(content, list):
        chunks: list[str] = []
        for part in content:
            if isinstance(part, dict):
                if isinstance(part.get("text"), str):
                    chunks.append(part["text"])
                elif isinstance(part.get("input_text"), str):
                    chunks.append(part["input_text"])
        if chunks:
            return " ".join(chunks)
    text = msg.get("text")
    if isinstance(text, str):
        return text
    return ""


def _describe_codex_event(event_type: str, msg: dict[str, Any]) -> str | None:
    if event_type in _IGNORED_EVENT_TYPES:
        return None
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
    _mark_codex_event()
    try:
        if isinstance(message, RequestResponder):
            root = message.request.root
            name = type(root).__name__
            print(f"[Codex MCP] -> request: {name}", flush=True)
        elif isinstance(message, Exception):
            print(f"[Codex MCP] ! exception: {message}", flush=True)
        else:
            root = message.root
            method = getattr(root, "method", type(root).__name__)
            if method == "codex/event":
                payload = getattr(root, "params", None)
                msg = payload.msg if payload else {}
                msg_type = msg.get("type", "unknown")
                described = _describe_codex_event(msg_type, msg)
                if described:
                    print(f"[Codex MCP] {described}", flush=True)
                else:
                    print(f"[Codex MCP] event: {msg_type}", flush=True)
            else:
                print(f"[Codex MCP] <- notification: {method}", flush=True)
    except Exception as exc:  # pragma: no cover
        print(f"[Codex MCP] logging error: {exc}", flush=True)

_configure_openai_client()
_patch_codex_notifications()
_mark_codex_event()


async def main() -> None:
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
        developer_agent = Agent(
            name="Game Developer",
            instructions=(
                "You are an expert in building simple games using basic html + css + javascript with no dependencies. "
                "Save your work in a file called index.html in the current directory. "
                "Always call codex with \"approval-policy\": \"never\" and \"sandbox\": \"workspace-write\"."
            ),
            mcp_servers=[codex_mcp_server],
        )

        designer_agent = Agent(
            name="Game Designer",
            instructions=(
                "You are an indie game connoisseur. Come up with an idea for a single page html + css + javascript game that a developer could build in about 50 lines of code. "
                "Format your request as a 3 sentence design brief for a game developer and call the Game Developer coder with your idea."
            ),
            model="gpt-5",
            handoffs=[developer_agent],
        )

        try:
            await Runner.run(designer_agent, "Implement a fun new game!")
        finally:
            heartbeat_stop.set()
            await heartbeat_task
            print("[Codex MCP] Run finished.", flush=True)


if __name__ == "__main__":
    asyncio.run(main())
