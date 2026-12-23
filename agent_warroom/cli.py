#!/usr/bin/env python3
"""Unified CLI entry point for AgentWarRoom."""

from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path

from . import __version__
from . import memory_server
from . import orchestrator_server
from . import server
from .config import ensure_hub_layout, get_warroom_dir


def find_app_browser() -> str | None:
    """Locate a Chromium-based browser supporting --app standalone window mode."""
    sys_name = platform.system()
    candidates: list[str] = []
    if sys_name == "Windows":
        pf = os.environ.get("ProgramFiles", r"C:\Program Files")
        pf86 = os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")
        candidates = [
            rf"{pf86}\Microsoft\Edge\Application\msedge.exe",
            rf"{pf}\Microsoft\Edge\Application\msedge.exe",
            rf"{pf}\Google\Chrome\Application\chrome.exe",
            rf"{pf86}\Google\Chrome\Application\chrome.exe",
            rf"{pf}\BraveSoftware\Brave-Browser\Application\brave.exe",
        ]
    elif sys_name == "Darwin":
        candidates = [
            "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
            "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
            "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser",
            "/Applications/Chromium.app/Contents/MacOS/Chromium",
        ]
    else:
        for name in ("google-chrome", "chromium", "chromium-browser", "microsoft-edge", "brave-browser"):
            found = shutil.which(name)
            if found:
                return found

    for c in candidates:
        if Path(c).is_file():
            return c
    return None


def launch_standalone_window(url: str) -> bool:
    """Launch AgentWarRoom in a zero-Electron standalone desktop window (--app mode)."""
    browser = find_app_browser()
    if not browser:
        webbrowser.open(url)
        return False
    profile_dir = get_warroom_dir() / "app_profile"
    profile_dir.mkdir(parents=True, exist_ok=True)
    subprocess.Popen(
        [browser, f"--app={url}", "--window-size=1380,880", f"--user-data-dir={profile_dir}"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    return True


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
    p_start.add_argument("--open", action="store_true", help="Open in default browser")
    p_start.add_argument("--app", action="store_true", help="Open in standalone desktop app window (zero-Electron --app mode)")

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
        url = f"http://{args.host}:{args.port}"
        if args.app:
            threading.Thread(target=lambda: (time.sleep(0.8), launch_standalone_window(url)), daemon=True).start()
        elif args.open:
            threading.Thread(target=lambda: (time.sleep(0.8), webbrowser.open(url)), daemon=True).start()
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
