#!/usr/bin/env python3
"""Cross-platform Skills Sync Helper (Windows Directory Junctions / POSIX Symlinks).

Links every skill folder inside ``~/.agent-warroom/skills/`` into target agent
skill directories without duplicating files.
"""

from __future__ import annotations

import os
import platform
import subprocess
from pathlib import Path

from .config import get_skills_dir


def link_directory(src: Path, dst: Path) -> bool:
    if dst.exists() or dst.is_symlink():
        return False
    dst.parent.mkdir(parents=True, exist_ok=True)
    if platform.system() == "Windows":
        r = subprocess.run(["cmd", "/c", "mklink", "/J", str(dst), str(src)], capture_output=True, text=True)
        return r.returncode == 0
    os.symlink(src, dst, target_is_directory=True)
    return True


def sync_skills(target_dirs: list[Path], skills_root: Path | None = None) -> dict[str, int]:
    root = skills_root or get_skills_dir()
    root.mkdir(parents=True, exist_ok=True)
    created = 0
    skipped = 0
    skill_dirs = [p for p in sorted(root.iterdir()) if p.is_dir() and (p / "SKILL.md").is_file()]
    for target in target_dirs:
        target.mkdir(parents=True, exist_ok=True)
        for sk in skill_dirs:
            if link_directory(sk, target / sk.name):
                created += 1
            else:
                skipped += 1
    return {"skills_found": len(skill_dirs), "links_created": created, "links_skipped": skipped}
