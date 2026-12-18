"""Cross-platform path and binary discovery for AgentWarRoom.

Zero hardcoded user paths:
- Data hub defaults to ``~/.agent-warroom`` (override via ``AGENT_WARROOM_HOME``).
- CLI binaries (``codex``, ``claude``, ``git``, etc.) are discovered via ``shutil.which``.
"""

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

PACKAGE_DIR = Path(__file__).resolve().parent
STATIC_DIR = PACKAGE_DIR / "static"


def get_hub_dir() -> Path:
    env = os.environ.get("AGENT_WARROOM_HOME", "").strip()
    if env:
        return Path(env).expanduser().resolve()
    return (Path.home() / ".agent-warroom").resolve()


def get_memory_dir(hub_dir: Path | None = None) -> Path:
    return (hub_dir or get_hub_dir()) / "memory"


def get_orchestrator_dir(hub_dir: Path | None = None) -> Path:
    return (hub_dir or get_hub_dir()) / "orchestrator"


def get_warroom_dir(hub_dir: Path | None = None) -> Path:
    return (hub_dir or get_hub_dir()) / "warroom"


def get_skills_dir(hub_dir: Path | None = None) -> Path:
    return (hub_dir or get_hub_dir()) / "skills"


def get_python_executable() -> str:
    return sys.executable


def find_cli(name: str, extra_candidates: list[str] | None = None) -> str | None:
    found = shutil.which(name)
    if found:
        return found
    for cand in extra_candidates or []:
        p = Path(cand).expanduser()
        if p.is_file():
            return str(p)
    return None


def ensure_hub_layout(hub_dir: Path | None = None) -> Path:
    root = hub_dir or get_hub_dir()
    for sub in (
        root / "memory" / "notes",
        root / "orchestrator" / "tasks",
        root / "warroom",
        root / "skills",
    ):
        sub.mkdir(parents=True, exist_ok=True)
    return root
