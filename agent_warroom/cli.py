#!/usr/bin/env python3
"""Unified CLI entry point for AgentWarRoom."""

from __future__ import annotations

import argparse
import json
import sys
import webbrowser
from pathlib import Path

from . import __version__
from . import memory_server
from . import orchestrator_server
from . import server
from .config import ensure_hub_layout, get_hub_dir


def cmd_init() -> int:
    hub = ensure_hub_layout()
    profile = hub / "memory" / "CORE_PROFILE.md"
    if not profile.is_file():
        profile.write_text(
            "# Shared Cross-Agent Core Profile\n\n"
            "- Prefer concise, direct answers.\n"
            "- Keep all private data 100% local.\n",
            encoding="utf-8",
        )
    roster_file = hub / "orchestrator" / "roster.json"
    if not roster_file.is_file():
        roster_file.write_text(json.dumps(orchestrator_server.DEFAULT_ROSTER, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Initialized AgentWarRoom hub at: {hub}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="agent-warroom", description=f"AgentWarRoom v{__version__} — Local Multi-Agent Orchestrator & War-Room")
    sub = parser.add_subparsers(dest="cmd")

    sub.add_parser("init", help="Initialize ~/.agent-warroom hub layout")

    p_start = sub.add_parser("start", help="Start the local Multi-Agent War-Room web UI")
    p_start.add_argument("--host", default="127.0.0.1")
    p_start.add_argument("--port", type=int, default=18790)
    p_start.add_argument("--open", action="store_true", help="Open browser automatically")

    sub.add_parser("mcp-memory", help="Run Shared Memory MCP server over stdio")
    sub.add_parser("mcp-orchestrator", help="Run Orchestrator MCP server over stdio")

    p_mem = sub.add_parser("memory", help="Shared memory CLI commands")
    p_mem.add_argument("rest", nargs=argparse.REMAINDER)

    p_orch = sub.add_parser("orchestrator", help="Orchestrator CLI commands")
    p_orch.add_argument("rest", nargs=argparse.REMAINDER)

    args = parser.parse_args(argv)
    if args.cmd == "init":
        return cmd_init()
    if args.cmd == "start":
        if args.open:
            webbrowser.open(f"http://{args.host}:{args.port}")
        return server.run_server(host=args.host, port=args.port)
    if args.cmd == "mcp-memory":
        memory_server.run_mcp_stdio()
        return 0
    if args.cmd == "mcp-orchestrator":
        orchestrator_server.run_mcp_stdio()
        return 0
    if args.cmd == "memory":
        return memory_server.main(["cli", *args.rest])
    if args.cmd == "orchestrator":
        return orchestrator_server.main(args.rest)

    parser.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
