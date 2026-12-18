#!/usr/bin/env python3
"""DAG Dependency Pipeline Engine (zero external dependencies).

Provides Kahn's topological sort, cycle detection, ready-node scheduling,
transitive failure blocking, and automatic upstream-to-downstream context forwarding.
"""

from __future__ import annotations

from collections import deque
from typing import Any


def validate_dag(nodes: list[dict[str, Any]]) -> tuple[bool, str, list[str]]:
    """Validate DAG nodes and return ``(ok, error_message, topological_order)``."""
    if not nodes:
        return False, "DAG requires at least 1 node", []

    ids: list[str] = []
    seen: set[str] = set()
    for i, n in enumerate(nodes):
        nid = str(n.get("node_id") or n.get("id") or f"n{i + 1}").strip()
        if not nid:
            return False, f"Node #{i + 1} is missing node_id", []
        if nid in seen:
            return False, f"Duplicate node ID: {nid}", []
        seen.add(nid)
        ids.append(nid)

    in_deg: dict[str, int] = {nid: 0 for nid in ids}
    adj: dict[str, list[str]] = {nid: [] for nid in ids}

    for i, n in enumerate(nodes):
        nid = ids[i]
        deps = n.get("depends_on") or []
        if not isinstance(deps, list):
            return False, f"Node {nid}: depends_on must be a list", []
        for dep in deps:
            d = str(dep).strip()
            if d == nid:
                return False, f"Node {nid} cannot depend on itself", []
            if d not in seen:
                return False, f"Node {nid} depends on unknown upstream node: {d}", []
            adj[d].append(nid)
            in_deg[nid] += 1

    q = deque(nid for nid in ids if in_deg[nid] == 0)
    topo: list[str] = []
    while q:
        u = q.popleft()
        topo.append(u)
        for v in adj[u]:
            in_deg[v] -= 1
            if in_deg[v] == 0:
                q.append(v)

    if len(topo) != len(ids):
        return False, "Cycle detected in DAG dependencies", []
    return True, "", topo


def normalize_dag_nodes(
    raw_nodes: list[dict[str, Any]],
    default_cwd: str = "",
    default_mode: str = "readonly",
) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for i, n in enumerate(raw_nodes):
        nid = str(n.get("node_id") or n.get("id") or f"n{i + 1}").strip()
        deps = [str(d).strip() for d in (n.get("depends_on") or []) if str(d).strip()]
        out.append(
            {
                "node_id": nid,
                "title": str(n.get("title") or n.get("prompt", "")[:40]).strip(),
                "agent": str(n.get("agent", "codex")).strip(),
                "prompt": str(n.get("prompt", "")).strip(),
                "cwd": str(n.get("cwd") or default_cwd),
                "mode": str(n.get("mode") or default_mode),
                "use_worktree": bool(n.get("use_worktree", False)),
                "depends_on": deps,
                "status": "pending",
                "task_id": "",
                "worktree_path": "",
                "branch": "",
                "result": "",
                "error": "",
            }
        )
    return out


def step_dag_state(nodes: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]], str]:
    """Recompute DAG node states in place.

    Returns ``(ready_nodes, newly_blocked_nodes, overall_run_status)``.
    """
    by_id = {n["node_id"]: n for n in nodes}
    ready: list[dict[str, Any]] = []
    newly_blocked: list[dict[str, Any]] = []

    changed = True
    while changed:
        changed = False
        for n in nodes:
            if n["status"] != "pending":
                continue
            bad_deps = [d for d in n["depends_on"] if by_id[d]["status"] in ("failed", "blocked", "stopped")]
            if bad_deps:
                n["status"] = "blocked"
                n["error"] = f"Blocked by upstream failure: {', '.join(bad_deps)}"
                newly_blocked.append(n)
                changed = True

    for n in nodes:
        if n["status"] != "pending":
            continue
        if all(by_id[d]["status"] == "completed" for d in n["depends_on"]):
            ready.append(n)

    statuses = {n["status"] for n in nodes}
    if statuses <= {"completed"}:
        overall = "completed"
    elif any(s in statuses for s in ("running", "pending_handoff", "pending")) and not (statuses <= {"blocked", "failed", "stopped"}):
        overall = "running" if (ready or "running" in statuses or "pending_handoff" in statuses) else "partial"
    elif "completed" in statuses:
        overall = "partial"
    else:
        overall = "failed"

    return ready, newly_blocked, overall


def build_upstream_context(node: dict[str, Any], nodes: list[dict[str, Any]]) -> str:
    deps = node.get("depends_on") or []
    if not deps:
        return ""
    by_id = {n["node_id"]: n for n in nodes}
    blocks = ["## Upstream DAG Deliverables (Auto-Forwarded Context)"]
    for d in deps:
        up = by_id.get(d)
        if not up:
            continue
        br = f" (branch `{up['branch']}`, worktree `{up['worktree_path']}`)" if up.get("branch") else ""
        res_preview = (up.get("result") or "(no text output)").strip()[:2200]
        blocks.append(f"### [{up['node_id']}] {up['title']} — completed by `{up['agent']}`{br}\n{res_preview}")
    return "\n\n".join(blocks)
