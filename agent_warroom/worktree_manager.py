#!/usr/bin/env python3
"""Git Worktree Isolation Manager for parallel multi-agent editing.

Each workspace-write task gets its own isolated working directory under
``<repo>/.agent-worktrees/<task_id>-<agent>`` on branch ``agent/<task_id>-<agent>``,
preventing write conflicts when multiple AI agents edit the same repository concurrently.
"""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

WORKTREE_DIR_NAME = ".agent-worktrees"


def _git(args: list[str], cwd: Path | str, timeout: int = 30) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )


def find_repo_root(cwd: str | Path) -> Path | None:
    p = Path(cwd)
    if not p.exists():
        return None
    target = p if p.is_dir() else p.parent
    try:
        r = _git(["rev-parse", "--show-toplevel"], cwd=target, timeout=10)
    except Exception:
        return None
    if r.returncode != 0:
        return None
    out = r.stdout.strip()
    return Path(out) if out else None


def _ensure_git_exclude(repo_root: Path) -> None:
    try:
        r = _git(["rev-parse", "--git-common-dir"], cwd=repo_root, timeout=10)
        if r.returncode != 0:
            return
        common = Path(r.stdout.strip())
        if not common.is_absolute():
            common = (repo_root / common).resolve()
        exclude_file = common / "info" / "exclude"
        exclude_file.parent.mkdir(parents=True, exist_ok=True)
        existing = exclude_file.read_text(encoding="utf-8", errors="replace") if exclude_file.is_file() else ""
        rule = f"{WORKTREE_DIR_NAME}/"
        if rule not in existing.splitlines():
            with exclude_file.open("a", encoding="utf-8") as f:
                if existing and not existing.endswith("\n"):
                    f.write("\n")
                f.write(f"{rule}\n")
    except Exception:
        pass


def sanitize_slug(text: str) -> str:
    slug = re.sub(r"[^A-Za-z0-9._-]+", "-", (text or "").strip()).strip("-")
    return slug[:64] or "task"


def create_worktree(
    cwd: str | Path,
    task_id: str,
    agent: str,
    base_ref: str | None = None,
) -> dict[str, Any]:
    repo_root = find_repo_root(cwd)
    if not repo_root:
        return {"ok": False, "is_git_repo": False, "error": f"Directory is not a Git repository: {cwd}"}

    _ensure_git_exclude(repo_root)
    slug = sanitize_slug(f"{task_id}-{agent}")
    wt_root = repo_root / WORKTREE_DIR_NAME
    wt_root.mkdir(parents=True, exist_ok=True)
    wt_path = wt_root / slug
    branch = f"agent/{slug}"

    ref = base_ref
    if not ref:
        r_head = _git(["rev-parse", "--verify", "HEAD"], cwd=repo_root)
        if r_head.returncode != 0:
            return {"ok": False, "is_git_repo": True, "error": "Repository has no commits yet (HEAD missing)"}
        ref = "HEAD"

    if wt_path.exists():
        return {
            "ok": True,
            "is_git_repo": True,
            "repo_root": str(repo_root),
            "worktree_path": str(wt_path),
            "branch": branch,
            "reused": True,
        }

    r_br = _git(["show-ref", "--verify", f"refs/heads/{branch}"], cwd=repo_root)
    cmd = ["worktree", "add", str(wt_path), branch] if r_br.returncode == 0 else ["worktree", "add", "-b", branch, str(wt_path), ref]
    r = _git(cmd, cwd=repo_root)
    if r.returncode != 0:
        return {"ok": False, "is_git_repo": True, "error": (r.stderr or r.stdout).strip()[:400]}

    return {
        "ok": True,
        "is_git_repo": True,
        "repo_root": str(repo_root),
        "worktree_path": str(wt_path),
        "branch": branch,
        "reused": False,
    }


def inspect_worktree(wt_path: str | Path) -> dict[str, Any]:
    p = Path(wt_path)
    if not p.is_dir():
        return {"ok": False, "error": f"Worktree not found: {wt_path}"}

    r_br = _git(["rev-parse", "--abbrev-ref", "HEAD"], cwd=p)
    branch = r_br.stdout.strip() if r_br.returncode == 0 else ""

    r_st = _git(["status", "--porcelain"], cwd=p)
    changed = [line.strip() for line in r_st.stdout.splitlines() if line.strip()] if r_st.returncode == 0 else []

    r_diff = _git(["diff", "--stat"], cwd=p)
    diff_stat = r_diff.stdout.strip() if r_diff.returncode == 0 else ""

    r_full = _git(["diff"], cwd=p)
    diff_preview = (r_full.stdout or "")[:8000] if r_full.returncode == 0 else ""

    r_log = _git(["log", "-n", "5", "--oneline"], cwd=p)
    recent_commits = [l.strip() for l in r_log.stdout.splitlines() if l.strip()] if r_log.returncode == 0 else []

    return {
        "ok": True,
        "worktree_path": str(p),
        "branch": branch,
        "changed_files": changed,
        "status_lines": changed,
        "changed_count": len(changed),
        "diff_stat": diff_stat,
        "stat": diff_stat,
        "diff_preview": diff_preview,
        "recent_commits": recent_commits,
    }


def list_worktrees(cwd: str | Path) -> dict[str, Any]:
    repo_root = find_repo_root(cwd)
    if not repo_root:
        return {"ok": False, "is_git_repo": False, "worktrees": [], "error": f"Not a Git repository: {cwd}"}

    r = _git(["worktree", "list", "--porcelain"], cwd=repo_root)
    if r.returncode != 0:
        return {"ok": False, "is_git_repo": True, "worktrees": [], "error": r.stderr.strip()}

    items: list[dict[str, Any]] = []
    cur: dict[str, Any] = {}
    for line in r.stdout.splitlines():
        if not line.strip():
            if cur:
                items.append(cur)
                cur = {}
            continue
        if line.startswith("worktree "):
            cur["path"] = line[9:].strip()
        elif line.startswith("HEAD "):
            cur["head"] = line[5:].strip()[:10]
        elif line.startswith("branch "):
            cur["branch"] = line[7:].strip().replace("refs/heads/", "")
    if cur:
        items.append(cur)

    agent_wts = [it for it in items if WORKTREE_DIR_NAME in it.get("path", "") or it.get("branch", "").startswith("agent/")]
    for wt in agent_wts:
        wt["is_agent_worktree"] = True
        info = inspect_worktree(wt["path"])
        wt["changed_count"] = info.get("changed_count", 0)
        wt["changed_files"] = info.get("changed_files", [])[:10]

    return {
        "ok": True,
        "is_git_repo": True,
        "repo_root": str(repo_root),
        "all_count": len(items),
        "worktrees": items,
        "agent_worktrees": agent_wts,
    }


def merge_worktree(
    repo_root: str | Path,
    wt_path: str | Path = "",
    branch: str = "",
    commit_message: str | None = None,
    cleanup: bool = False,
    *,
    worktree_path: str | Path = "",
    remove_after: bool | None = None,
) -> dict[str, Any]:
    root = find_repo_root(repo_root)
    wt = Path(worktree_path or wt_path)
    do_cleanup = cleanup if remove_after is None else bool(remove_after)
    if not root:
        return {"ok": False, "error": f"Invalid repository: {repo_root}"}

    r_cur = _git(["rev-parse", "--abbrev-ref", "HEAD"], cwd=root)
    target_branch = r_cur.stdout.strip() if r_cur.returncode == 0 else "main"

    if wt.is_dir():
        r_st = _git(["status", "--porcelain"], cwd=wt)
        if r_st.returncode == 0 and r_st.stdout.strip():
            _git(["add", "-A"], cwd=wt)
            msg = commit_message or f"chore(agent): deliver changes from {branch}"
            r_ci = _git(["commit", "-m", msg], cwd=wt)
            if r_ci.returncode != 0:
                return {"ok": False, "error": f"Auto-commit failed: {(r_ci.stderr or r_ci.stdout).strip()[:300]}"}

    r_merge = _git(["merge", "--no-ff", branch, "-m", f"merge: integrate {branch}"], cwd=root)
    if r_merge.returncode != 0:
        _git(["merge", "--abort"], cwd=root)
        return {
            "ok": False,
            "conflict": True,
            "error": f"Merge conflict on {branch} (automatically aborted to keep main clean): {(r_merge.stderr or r_merge.stdout).strip()[:400]}",
        }

    cleaned = False
    if do_cleanup:
        rm_res = remove_worktree(root, wt, delete_branch=True)
        cleaned = bool(rm_res.get("ok"))

    return {
        "ok": True,
        "merged_branch": branch,
        "target_branch": target_branch,
        "repo_root": str(root),
        "cleaned": cleaned,
    }


def remove_worktree(
    repo_root: str | Path,
    wt_path: str | Path = "",
    delete_branch: bool = False,
    *,
    worktree_path: str | Path = "",
    branch: str = "",
) -> dict[str, Any]:
    root = find_repo_root(repo_root)
    if not root:
        return {"ok": False, "error": f"Invalid repository: {repo_root}"}
    wt = Path(worktree_path or wt_path)
    br = branch
    if not br and wt.is_dir():
        r_br = _git(["rev-parse", "--abbrev-ref", "HEAD"], cwd=wt)
        if r_br.returncode == 0:
            br = r_br.stdout.strip()
    r = _git(["worktree", "remove", "--force", str(wt)], cwd=root)
    if r.returncode != 0 and wt.exists():
        shutil.rmtree(wt, ignore_errors=True)
        _git(["worktree", "prune"], cwd=root)
    if (delete_branch or bool(branch)) and br and br.startswith("agent/"):
        _git(["branch", "-D", br], cwd=root)
    return {"ok": True, "removed": str(wt), "deleted_branch": br if (delete_branch or bool(branch)) else ""}
