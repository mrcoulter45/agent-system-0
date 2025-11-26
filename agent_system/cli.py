from __future__ import annotations

import argparse
import asyncio
import os
from typing import Any

import httpx


DEFAULT_HOST = os.getenv("AGENT_SYSTEM_DASHBOARD_HOST", "127.0.0.1")
DEFAULT_PORT = int(os.getenv("AGENT_SYSTEM_DASHBOARD_PORT", "8765"))


async def _list_approvals(client: httpx.AsyncClient) -> None:
    response = await client.get("/api/approvals")
    response.raise_for_status()
    data = response.json()
    pending = data.get("pending") or []
    if not pending:
        print("No pending approvals.")
        return
    for item in pending:
        print(f"[{item.get('approval_id')}] {item.get('scenario')} → {item.get('message')}")


async def _submit_decision(client: httpx.AsyncClient, approval_id: str, decision: str, note: str | None) -> None:
    response = await client.post(
        f"/api/approvals/{approval_id}",
        json={"decision": decision, "note": note, "actor": "cli"},
    )
    response.raise_for_status()
    print(f"{decision.title()}ed approval {approval_id}.")


async def _run(args: argparse.Namespace) -> None:
    if args.command != "approvals":
        raise SystemExit("Supported commands: approvals")

    base_url = f"http://{args.host}:{args.port}"
    async with httpx.AsyncClient(base_url=base_url, timeout=10) as client:
        if args.list:
            await _list_approvals(client)
            return
        if args.accept:
            await _submit_decision(client, args.accept, "accept", args.note)
            return
        if args.decline:
            await _submit_decision(client, args.decline, "decline", args.note)
            return
        if args.cancel:
            await _submit_decision(client, args.cancel, "cancel", args.note)
            return


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="agent_system.cli", description="Agent system utilities")
    subparsers = parser.add_subparsers(dest="command", required=True)

    approvals = subparsers.add_parser("approvals", help="List or update approval requests")
    approvals.add_argument("--host", default=DEFAULT_HOST, help="Dashboard host (default: %(default)s)")
    approvals.add_argument("--port", default=DEFAULT_PORT, type=int, help="Dashboard port (default: %(default)s)")
    group = approvals.add_mutually_exclusive_group(required=True)
    group.add_argument("--list", action="store_true", help="List pending approvals")
    group.add_argument("--accept", metavar="ID", help="Approve and allow the patch with the given ID")
    group.add_argument("--decline", metavar="ID", help="Decline the patch with the given ID")
    group.add_argument("--cancel", metavar="ID", help="Cancel the patch with the given ID")
    approvals.add_argument("--note", help="Optional note recorded with the decision")

    return parser


def main(argv: list[str] | None = None) -> None:
    parser = _build_parser()
    args = parser.parse_args(argv)
    asyncio.run(_run(args))


if __name__ == "__main__":
    main()
