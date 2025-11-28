from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
from typing import Any, Dict, List, Optional

try:  # pragma: no cover - optional dependency for tests
    from aiohttp import web, ClientConnectionResetError
except ImportError:  # pragma: no cover
    web = None
    ClientConnectionResetError = ConnectionResetError

try:
    if __package__:
        from .approvals import ApprovalManager  # type: ignore[import-not-found]
    else:
        raise ImportError
except (ImportError, ValueError):  # pragma: no cover - script/test fallback
    from approvals import ApprovalManager


class DashboardRuntime:
    """Hosts the live dashboard + approval API."""

    def __init__(
        self,
        approvals: ApprovalManager,
        host: str = "127.0.0.1",
        port: int = 8765,
        *,
        template_path: Optional[Path | str] = None,
        log_dir: Optional[Path] = None,
        run_id: str = "",
        log_index_path: Optional[Path] = None,
    ):
        if web is None:
            raise RuntimeError("aiohttp is required for the live dashboard. Install it in the agent-system venv.")
        self._approvals = approvals
        self._host = host
        self._port = port
        self._template_path = Path(template_path) if template_path else Path(__file__).with_name(
            "agent-dashboard-template.html"
        )
        if not self._template_path.exists():
            raise FileNotFoundError(f"Dashboard template not found at {self._template_path}")
        self._template_cache: Optional[str] = None
        self._log_dir = log_dir or Path(os.getcwd()) / ".agent" / "logs"
        self._log_index = log_index_path or (self._log_dir / "index.json")
        self._run_id = run_id
        self._app = web.Application()
        self._runner: web.AppRunner | None = None
        self._site: web.TCPSite | None = None
        self._listeners: List[asyncio.Queue[dict[str, Any]]] = []
        self._approvals.set_update_handler(self.publish_event)
        self._setup_routes()

    def _setup_routes(self) -> None:
        self._app.router.add_get("/", self._handle_index)
        self._app.router.add_get("/events", self._handle_events)
        self._app.router.add_get("/api/approvals", self._handle_list_approvals)
        self._app.router.add_post("/api/approvals/{approval_id}", self._handle_approval_action)
        self._app.router.add_get("/api/logs", self._handle_list_logs)
        self._app.router.add_get("/api/logs/{run_id}", self._handle_log_detail)

    async def start(self) -> None:
        if self._runner:
            return
        self._runner = web.AppRunner(self._app, access_log=None)
        await self._runner.setup()
        self._site = web.TCPSite(self._runner, host=self._host, port=self._port)
        await self._site.start()
        print(f"[Dashboard] Live stream available at http://{self._host}:{self._port}", flush=True)

    async def stop(self) -> None:
        if self._site:
            await self._site.stop()
            self._site = None
        if self._runner:
            await self._runner.cleanup()
            self._runner = None

    async def _handle_index(self, _request: web.Request) -> web.Response:
        if self._template_cache is None:
            self._template_cache = self._template_path.read_text(encoding="utf-8")
        html = self._template_cache.replace("{{RUN_ID}}", self._run_id)
        return web.Response(text=html, content_type="text/html")

    async def _handle_events(self, request: web.Request) -> web.StreamResponse:
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        self._listeners.append(queue)
        response = web.StreamResponse(
            status=200,
            reason="OK",
            headers={
                "Content-Type": "text/event-stream",
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "Access-Control-Allow-Origin": "*",
            },
        )
        await response.prepare(request)
        try:
            # Send snapshot
            await response.write(
                f"data: {json.dumps({'type': 'approvals_snapshot', 'payload': self._approvals.list_pending()})}\n\n".encode(
                    "utf-8"
                )
            )
            while True:
                event = await queue.get()
                payload = json.dumps(event)
                await response.write(f"data: {payload}\n\n".encode("utf-8"))
        except asyncio.CancelledError:  # pragma: no cover
            pass
        except (ClientConnectionResetError, ConnectionResetError, RuntimeError):  # pragma: no cover
            pass
        finally:
            if queue in self._listeners:
                self._listeners.remove(queue)
        return response

    async def _handle_list_approvals(self, _request: web.Request) -> web.Response:
        return web.json_response({"pending": self._approvals.list_pending()})

    async def _handle_approval_action(self, request: web.Request) -> web.Response:
        approval_id = request.match_info["approval_id"]
        try:
            payload = await request.json()
        except json.JSONDecodeError:
            payload = {}
        decision = (payload.get("decision") or "").lower()
        note = payload.get("note")
        actor = payload.get("actor") or "dashboard"
        if decision not in {"accept", "decline", "cancel"}:
            return web.json_response({"error": "decision must be accept, decline, or cancel"}, status=400)
        success = await self._approvals.resolve(approval_id, decision, actor=actor, note=note)
        if not success:
            return web.json_response({"error": "approval not found"}, status=404)
        return web.json_response({"status": "ok"})

    def publish_event(self, event: Dict[str, Any]) -> None:
        if not self._listeners:
            return
        for queue in list(self._listeners):
            try:
                queue.put_nowait(event)
            except asyncio.QueueFull:  # pragma: no cover
                pass

    async def _handle_list_logs(self, _request: web.Request) -> web.Response:
        runs = self._load_run_index()
        return web.json_response(
            {
                "runs": runs,
                "active_run_id": self._run_id,
            }
        )

    async def _handle_log_detail(self, request: web.Request) -> web.Response:
        run_id = request.match_info["run_id"]
        log_path = self._log_dir / f"{run_id}.jsonl"
        if not log_path.exists():
            return web.json_response({"error": "run not found"}, status=404)
        try:
            text = log_path.read_text(encoding="utf-8")
        except OSError:
            return web.json_response({"error": "unable to read log"}, status=500)
        return web.Response(text=text, content_type="text/plain")

    def _load_run_index(self) -> list[dict[str, Any]]:
        if not self._log_index.exists():
            return []
        try:
            data = json.loads(self._log_index.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            return []
        if isinstance(data, list):
            return data
        return []
