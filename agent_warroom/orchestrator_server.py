#!/usr/bin/env python3
"""Multi-Agent Orchestrator & Commander Engine (MCP stdio + CLI).

Routes subtasks by agent strengths, manages Git worktree isolation,
creates structured handoff cards for GUI-only desktop agents, and provides
an inter-agent peer-to-peer messaging bus. Zero external dependencies.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import sys
from pathlib import Path
from typing import Any

from . import worktree_manager as wtm
from .config import find_cli, get_orchestrator_dir
from .memory_server import MemoryStore
from .warroom_store import WarRoomStore, now_iso

DEFAULT_ROSTER: dict[str, Any] = {
    "commander": "commander",
    "max_parallel_workers": 2,
    "agents": {
        "commander": {
            "name": "Commander (Lead Agent)",
            "dispatch_mode": "commander",
            "strengths": ["task decomposition", "planning", "final review", "synthesis"],
            "keywords": ["plan", "orchestrate", "review", "summarize", "总管", "规划", "验收"],
            "default_timeout_sec": 240,
        },
        "codex": {
            "name": "Codex CLI",
            "dispatch_mode": "auto_cli",
            "cli_bin": "codex",
            "strengths": ["large-scale coding", "refactoring", "unit tests", "git patches"],
            "keywords": ["code", "refactor", "test", "bug", "fix", "patch", "python", "typescript", "代码", "重构", "单测"],
            "default_timeout_sec": 240,
        },
        "claude": {
            "name": "Claude Code CLI",
            "dispatch_mode": "auto_cli",
            "cli_bin": "claude",
            "strengths": ["system architecture", "code audit", "technical writing"],
            "keywords": ["architecture", "design", "audit", "security", "docs", "架构", "审计", "文档"],
            "default_timeout_sec": 240,
        },
        "gemini": {
            "name": "Gemini CLI",
            "dispatch_mode": "auto_cli",
            "cli_bin": "gemini",
            "command_template": ["{cli}", "-p", "{prompt}"],
            "input_mode": "arg",
            "strengths": ["large-context analysis", "multimodal", "web research"],
            "keywords": ["gemini", "research", "multimodal", "long-context", "调研"],
            "default_timeout_sec": 240,
        },
        "ollama": {
            "name": "Ollama Local LLM",
            "dispatch_mode": "auto_cli",
            "cli_bin": "ollama",
            "command_template": ["{cli}", "run", "{model}"],
            "default_model": "qwen2.5-coder:7b",
            "input_mode": "stdin",
            "strengths": ["100% offline inference", "zero API cost", "local privacy"],
            "keywords": ["ollama", "offline", "local-llm", "离线"],
            "default_timeout_sec": 240,
        },
        "deepseek": {
            "name": "DeepSeek / Reasoning Agent",
            "dispatch_mode": "handoff",
            "strengths": ["deep reasoning", "office docs", "cost-effective analysis"],
            "keywords": ["deepseek", "reasoning", "excel", "word", "ppt", "pdf", "推理", "分析"],
            "default_timeout_sec": 240,
        },
        "desktop-a": {
            "name": "Desktop GUI Agent A",
            "dispatch_mode": "handoff",
            "strengths": ["local confidential docs", "GUI automation", "desktop workflows"],
            "keywords": ["desktop", "gui", "confidential", "local", "桌面", "涉密"],
            "default_timeout_sec": 240,
        },
        "desktop-b": {
            "name": "Creative & Copy Agent B",
            "dispatch_mode": "handoff",
            "strengths": ["copywriting", "brainstorming", "short-form scripts"],
            "keywords": ["copy", "marketing", "script", "creative", "文案", "创意", "推广"],
            "default_timeout_sec": 240,
        },
    },
}


def tasks_dir() -> Path:
    d = get_orchestrator_dir() / "tasks"
    d.mkdir(parents=True, exist_ok=True)
    return d


def load_roster() -> dict[str, Any]:
    p = get_orchestrator_dir() / "roster.json"
    if p.is_file():
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            pass
    return DEFAULT_ROSTER


def probe_agent_health(agent_id: str, spec: dict[str, Any]) -> dict[str, Any]:
    mode = spec.get("dispatch_mode", "handoff")
    if mode == "commander":
        return {"ready_for_auto_dispatch": True, "cli_path": None, "status_note": "Commander active"}
    if mode == "auto_cli":
        cli_name = spec.get("cli_bin") or agent_id
        path = find_cli(cli_name)
        if path:
            return {"ready_for_auto_dispatch": True, "cli_path": path, "status_note": f"CLI ready: {path}"}
        return {"ready_for_auto_dispatch": False, "cli_path": None, "status_note": f"CLI '{cli_name}' not found in PATH (fallback to handoff)"}
    return {"ready_for_auto_dispatch": False, "cli_path": None, "status_note": "Desktop handoff ready"}


def get_full_roster() -> dict[str, Any]:
    r = load_roster()
    agents_out: list[dict[str, Any]] = []
    for aid, spec in (r.get("agents") or {}).items():
        h = probe_agent_health(aid, spec)
        agents_out.append(
            {
                "id": aid,
                "name": spec.get("name", aid),
                "dispatch_mode": spec.get("dispatch_mode", "handoff"),
                "strengths": spec.get("strengths") or [],
                "ready_for_auto_dispatch": h["ready_for_auto_dispatch"],
                "status_note": h["status_note"],
                "cli_path": h["cli_path"],
            }
        )
    return {
        "commander": r.get("commander", "commander"),
        "max_parallel_workers": int(r.get("max_parallel_workers", 2)),
        "agents": agents_out,
    }


def score_subtask(subtask: str) -> dict[str, Any]:
    r = load_roster()
    low = (subtask or "").lower()
    best_agent = "codex"
    best_score = -1
    for aid, spec in (r.get("agents") or {}).items():
        if aid == r.get("commander", "commander"):
            continue
        score = sum(2 for kw in (spec.get("keywords") or []) if kw.lower() in low)
        if score > best_score:
            best_score = score
            best_agent = aid
    return {"recommended_agent": best_agent, "score": max(best_score, 0)}


def plan_work(goal: str, subtasks: list[str], cwd: str = "") -> dict[str, Any]:
    assignments = []
    for idx, st in enumerate(subtasks, 1):
        sc = score_subtask(st)
        assignments.append(
            {
                "step": idx,
                "subtask": st,
                "recommended_agent": sc["recommended_agent"],
                "score": sc["score"],
                "cwd": cwd,
            }
        )
    return {"goal": goal, "assignments": assignments}


def next_task_id() -> str:
    today = dt.datetime.now().strftime("%Y%m%d")
    tdir = tasks_dir()
    existing = sorted(tdir.glob(f"T-{today}-*.json"))
    seq = 1
    if existing:
        m = re.search(r"-(\d+)\.json$", existing[-1].name)
        if m:
            seq = int(m.group(1)) + 1
    return f"T-{today}-{seq:03d}"


def paths_overlap(a: str, b: str) -> bool:
    try:
        pa = Path(a).resolve()
        pb = Path(b).resolve()
        return pa == pb or pa in pb.parents or pb in pa.parents
    except Exception:
        return a == b


def save_task_record(record: dict[str, Any]) -> tuple[Path, Path]:
    tdir = tasks_dir()
    tid = record["task_id"]
    jp = tdir / f"{tid}.json"
    mp = tdir / f"{tid}.md"
    jp.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")

    md_lines = [
        f"# Task Card: {tid}",
        "",
        f"- **Agent**: {record.get('agent_name') or record.get('agent')}",
        f"- **Status**: `{record.get('status')}`",
        f"- **Mode**: `{record.get('mode')}`",
        f"- **Working Dir**: `{record.get('cwd')}`",
        f"- **Updated**: {record.get('updated_at')}",
        "",
        "## Prompt",
        "",
        record.get("prompt") or "",
        "",
    ]
    if record.get("context_notes"):
        md_lines.extend(["## Context & Upstream Deliverables", "", record["context_notes"], ""])
    if record.get("result"):
        md_lines.extend(["## Deliverable / Result", "", record["result"], ""])
    if record.get("error"):
        md_lines.extend(["## Error", "", f"```text\n{record['error']}\n```", ""])
    mp.write_text("\n".join(md_lines), encoding="utf-8")
    return jp, mp


def get_task(task_id: str) -> dict[str, Any] | None:
    jp = tasks_dir() / f"{task_id}.json"
    if not jp.is_file():
        return None
    data = json.loads(jp.read_text(encoding="utf-8"))
    data["task_card_path"] = str(tasks_dir() / f"{task_id}.md")
    return data


def list_tasks(limit: int = 30) -> list[dict[str, Any]]:
    tdir = tasks_dir()
    items = []
    for jp in sorted(tdir.glob("T-*.json"), reverse=True)[:limit]:
        try:
            d = json.loads(jp.read_text(encoding="utf-8"))
            items.append(
                {
                    "task_id": d.get("task_id"),
                    "agent": d.get("agent"),
                    "agent_name": d.get("agent_name"),
                    "status": d.get("status"),
                    "updated_at": d.get("updated_at"),
                    "prompt_preview": (d.get("prompt") or "")[:90],
                }
            )
        except Exception:
            continue
    return items


def fetch_memory_context(query: str, include_core: bool = True) -> str:
    mem = MemoryStore()
    parts: list[str] = []
    if include_core:
        parts.append(mem.get_core_profile()[:1600])
    hits = mem.search(query, limit=3)
    if hits:
        parts.append("## Relevant Shared Memory")
        for h in hits:
            parts.append(f"- **{h['title']}** (`{h['id']}`): {h.get('snippet', '')}")
    return "\n\n".join(parts)


def create_handoff(
    agent: str,
    title: str,
    prompt: str,
    cwd: str = "",
    context_notes: str = "",
    commander: str = "commander",
    reason: str = "",
) -> dict[str, Any]:
    tid = next_task_id()
    ts = now_iso()
    rec = {
        "task_id": tid,
        "title": title,
        "agent": agent,
        "agent_name": (load_roster().get("agents") or {}).get(agent, {}).get("name", agent),
        "commander": commander,
        "mode": "handoff",
        "cwd": cwd or str(Path.home()),
        "prompt": prompt,
        "context_notes": context_notes,
        "status": "pending_handoff",
        "reason": reason,
        "created_at": ts,
        "updated_at": ts,
        "result": "",
        "error": "",
    }
    _, mp = save_task_record(rec)
    paste = f"Take over shared task {tid}: read {mp}, complete the request, and report back via `agent-warroom orchestrator complete --id {tid} --by {agent} --result ...`."
    return {"ok": True, "task_id": tid, "task_card_path": str(mp), "paste_instruction": paste}


def complete_task(
    task_id: str,
    result: str,
    completed_by: str = "worker",
    save_to_memory: bool = False,
    store: WarRoomStore | None = None,
) -> dict[str, Any]:
    rec = get_task(task_id)
    if not rec:
        return {"ok": False, "error": f"Task not found: {task_id}"}
    rec["status"] = "completed"
    rec["result"] = result
    rec["completed_by"] = completed_by
    rec["updated_at"] = now_iso()
    _, mp = save_task_record(rec)

    st = store or WarRoomStore()
    st.upsert_run(
        run_id=task_id,
        task_id=task_id,
        agent=rec.get("agent", completed_by),
        status="completed",
        stage="Completed via handoff",
        progress_pct=100,
        cwd=rec.get("cwd", ""),
        mode="handoff",
        prompt=rec.get("prompt", ""),
        result=result,
    )
    st.post_message(
        sender=rec.get("agent", completed_by),
        sender_name=rec.get("agent_name", completed_by),
        content=result,
        msg_type="deliverable",
        task_id=task_id,
        meta={"task_id": task_id, "task_card_path": str(mp)},
    )
    if save_to_memory:
        MemoryStore().remember(
            title=f"Deliverable {task_id}",
            content=result,
            tags=["deliverable", rec.get("agent", completed_by)],
            source_agent=completed_by,
            note_id=f"task-{task_id.lower()}",
        )
    return {"ok": True, "task_id": task_id, "status": "completed", "task_card_path": str(mp)}


def agent_send_message(
    from_agent: str,
    to_agent: str,
    body: str,
    subject: str = "",
    task_id: str = "",
    store: WarRoomStore | None = None,
) -> dict[str, Any]:
    st = store or WarRoomStore()
    dm = st.send_agent_message(from_agent=from_agent, to_agent=to_agent, subject=subject, body=body, task_id=task_id)
    subj_hdr = f"**Subject**: {subject}\n\n" if subject else ""
    st.post_message(
        sender=from_agent,
        sender_name=from_agent,
        content=f"📨 **To `{to_agent}`** (Agent Bus)\n\n{subj_hdr}{body}",
        msg_type="agent_dm",
        task_id=task_id,
        meta={"from_agent": from_agent, "to_agent": to_agent, "subject": subject, "dm_id": dm["id"]},
    )
    return {"ok": True, "message": dm}


# -------------------- Minimal MCP Stdio Server --------------------

MCP_TOOLS = [
    {
        "name": "orchestrator_roster",
        "description": "List all configured agents and live CLI readiness.",
        "inputSchema": {"type": "object", "properties": {}},
        "annotations": {
            "readOnlyHint": True,
            "destructiveHint": False,
            "idempotentHint": True,
            "openWorldHint": False,
        },
    },
    {
        "name": "orchestrator_plan",
        "description": "Route subtasks to the best-suited agents by capability.",
        "inputSchema": {
            "type": "object",
            "properties": {"goal": {"type": "string"}, "subtasks": {"type": "array", "items": {"type": "string"}}, "cwd": {"type": "string"}},
            "required": ["goal", "subtasks"],
        },
        "annotations": {
            "readOnlyHint": True,
            "destructiveHint": False,
            "idempotentHint": True,
            "openWorldHint": False,
        },
    },
    {
        "name": "orchestrator_task_complete",
        "description": "Complete a shared task and broadcast its deliverable to the War-Room.",
        "inputSchema": {
            "type": "object",
            "properties": {"task_id": {"type": "string"}, "result": {"type": "string"}, "completed_by": {"type": "string"}},
            "required": ["task_id", "result"],
        },
        "annotations": {
            "readOnlyHint": False,
            "destructiveHint": False,
            "idempotentHint": True,
            "openWorldHint": False,
        },
    },
    {
        "name": "agent_send",
        "description": "Send a structured peer-to-peer message to another agent via the local Agent Bus.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "from_agent": {"type": "string"},
                "to_agent": {"type": "string"},
                "subject": {"type": "string"},
                "body": {"type": "string"},
                "task_id": {"type": "string"},
            },
            "required": ["from_agent", "to_agent", "body"],
        },
        "annotations": {
            "readOnlyHint": False,
            "destructiveHint": False,
            "idempotentHint": False,
            "openWorldHint": False,
        },
    },
    {
        "name": "agent_inbox",
        "description": "Read unread messages sent to an agent via the local Agent Bus.",
        "inputSchema": {
            "type": "object",
            "properties": {"agent": {"type": "string"}, "unread_only": {"type": "boolean", "default": True}, "mark_read": {"type": "boolean", "default": True}},
            "required": ["agent"],
        },
        "annotations": {
            "readOnlyHint": False,
            "destructiveHint": False,
            "idempotentHint": False,
            "openWorldHint": False,
        },
    },
    {
        "name": "worktree_list",
        "description": "List isolated Git worktree branches for a repository.",
        "inputSchema": {"type": "object", "properties": {"cwd": {"type": "string"}}, "required": ["cwd"]},
        "annotations": {
            "readOnlyHint": True,
            "destructiveHint": False,
            "idempotentHint": True,
            "openWorldHint": False,
        },
    },
    {
        "name": "worktree_merge",
        "description": "Commit and merge an isolated agent worktree branch back into the main branch.",
        "inputSchema": {
            "type": "object",
            "properties": {"repo_root": {"type": "string"}, "worktree_path": {"type": "string"}, "branch": {"type": "string"}, "remove_after": {"type": "boolean", "default": True}},
            "required": ["repo_root", "worktree_path", "branch"],
        },
        "annotations": {
            "readOnlyHint": False,
            "destructiveHint": True,
            "idempotentHint": False,
            "openWorldHint": False,
        },
    },
]


def run_mcp_stdio() -> None:
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except json.JSONDecodeError:
            continue
        req_id = req.get("id")
        method = req.get("method", "")
        params = req.get("params") or {}
        if method == "initialize":
            res: Any = {
                "protocolVersion": "2024-11-05",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "agent-warroom-orchestrator", "version": "0.4.0"},
            }
        elif method == "notifications/initialized":
            continue
        elif method == "tools/list":
            res = {"tools": MCP_TOOLS}
        elif method == "tools/call":
            name = params.get("name", "")
            args = params.get("arguments") or {}
            if name == "orchestrator_roster":
                out: Any = get_full_roster()
            elif name == "orchestrator_plan":
                out = plan_work(str(args.get("goal", "")), list(args.get("subtasks") or []), str(args.get("cwd", "")))
            elif name == "orchestrator_task_complete":
                out = complete_task(str(args.get("task_id", "")), str(args.get("result", "")), str(args.get("completed_by", "mcp")))
            elif name == "agent_send":
                out = agent_send_message(str(args["from_agent"]), str(args["to_agent"]), str(args["body"]), str(args.get("subject", "")), str(args.get("task_id", "")))
            elif name == "agent_inbox":
                out = WarRoomStore().list_agent_inbox(str(args["agent"]), bool(args.get("unread_only", True)), bool(args.get("mark_read", True)))
            elif name == "worktree_list":
                out = wtm.list_worktrees(str(args["cwd"]))
            elif name == "worktree_merge":
                out = wtm.merge_worktree(repo_root=str(args["repo_root"]), worktree_path=str(args["worktree_path"]), branch=str(args["branch"]), remove_after=bool(args.get("remove_after", True)))
            else:
                out = {"error": f"Unknown tool: {name}"}
            res = {"content": [{"type": "text", "text": json.dumps(out, ensure_ascii=False, indent=2)}]}
        else:
            if req_id is None:
                continue
            sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": "Method not found"}}) + "\n")
            sys.stdout.flush()
            continue
        if req_id is not None:
            sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": req_id, "result": res}, ensure_ascii=False) + "\n")
            sys.stdout.flush()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="AgentWarRoom Orchestrator CLI")
    sub = parser.add_subparsers(dest="action")
    sub.add_parser("roster")
    sub.add_parser("list")
    p_comp = sub.add_parser("complete")
    p_comp.add_argument("--id", required=True)
    p_comp.add_argument("--by", default="worker")
    p_comp.add_argument("--result", required=True)
    p_send = sub.add_parser("send")
    p_send.add_argument("--from", dest="from_agent", required=True)
    p_send.add_argument("--to", dest="to_agent", required=True)
    p_send.add_argument("--subject", default="")
    p_send.add_argument("--body", required=True)
    p_in = sub.add_parser("inbox")
    p_in.add_argument("--agent", required=True)
    p_wt = sub.add_parser("worktrees")
    p_wt.add_argument("--cwd", default=".")

    args = parser.parse_args(argv)
    if args.action == "roster":
        print(json.dumps(get_full_roster(), ensure_ascii=False, indent=2))
    elif args.action == "list":
        print(json.dumps(list_tasks(), ensure_ascii=False, indent=2))
    elif args.action == "complete":
        print(json.dumps(complete_task(args.id, args.result, args.by), ensure_ascii=False, indent=2))
    elif args.action == "send":
        print(json.dumps(agent_send_message(args.from_agent, args.to_agent, args.body, args.subject), ensure_ascii=False, indent=2))
    elif args.action == "inbox":
        print(json.dumps(WarRoomStore().list_agent_inbox(args.agent, unread_only=False), ensure_ascii=False, indent=2))
    elif args.action == "worktrees":
        print(json.dumps(wtm.list_worktrees(args.cwd), ensure_ascii=False, indent=2))
    else:
        parser.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
