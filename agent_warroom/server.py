#!/usr/bin/env python3
"""Local Multi-Agent War-Room HTTP + SSE Server (v0.4.0).

Pure Python stdlib (ThreadingHTTPServer + SSE + SQLite WAL).
Strictly bound to 127.0.0.1 by default (~20 MB RAM, zero cloud uploads).

v0.4.0 capabilities:
- AI Master Planner (strategic overview, step breakdown, dependencies -> auto-DAG)
- Declarative CLI Adapter Engine (Codex, Claude, Gemini, Aider, OpenCode, Ollama, custom)
- Multimodal Screenshot Paste / Upload (POST /api/upload, GET /uploads/<file>)
- One-Click Collaboration Audit / Replay Export (GET /api/export/report)
"""

from __future__ import annotations

import argparse
import base64
import datetime as dt
import json
import mimetypes
import os
import queue
import re
import secrets
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from . import dag_engine as dage
from . import orchestrator_server as orch
from . import quota_tracker as qt
from . import worktree_manager as wtm
from .config import STATIC_DIR, ensure_hub_layout, get_warroom_dir
from .memory_server import MemoryStore
from .warroom_store import WarRoomStore, now_iso

HOST = "127.0.0.1"
DEFAULT_PORT = 18790
INDEX_HTML = STATIC_DIR / "index.html"


def uploads_dir() -> Path:
    d = get_warroom_dir() / "uploads"
    d.mkdir(parents=True, exist_ok=True)
    return d


def build_adapter_command(
    agent: str,
    spec: dict[str, Any],
    cli_path: str,
    exec_cwd: str,
    mode: str,
    full_prompt: str,
    attachments: list[dict[str, Any]] | None = None,
) -> tuple[list[str], str | None]:
    """Build ``(cmd_list, stdin_text_or_None)`` for built-in or declarative CLI adapters."""
    template = spec.get("command_template")
    if isinstance(template, list) and template:
        model = str(spec.get("default_model", "") or "")
        mapping = {
            "{cli}": cli_path,
            "{cwd}": exec_cwd,
            "{mode}": mode,
            "{model}": model,
            "{prompt}": full_prompt,
        }
        cmd = []
        for token in template:
            t = str(token)
            for k, v in mapping.items():
                t = t.replace(k, v)
            cmd.append(t)
        input_mode = str(spec.get("input_mode", "stdin")).lower()
        return cmd, (full_prompt if input_mode == "stdin" else None)

    if agent == "codex":
        sandbox_flag = "read-only" if mode == "readonly" else "workspace-write"
        img_flags: list[str] = []
        for a in (attachments or [])[:4]:
            if a.get("path") and Path(a["path"]).is_file():
                img_flags.extend(["-i", str(a["path"])])
        cmd = [cli_path, "exec", "-C", exec_cwd, "-s", sandbox_flag, "--skip-git-repo-check", "--ephemeral", *img_flags, "-"]
        return cmd, full_prompt

    if agent == "claude":
        perm = "plan" if mode == "readonly" else "acceptEdits"
        cmd = [cli_path, "-p", "--no-session-persistence", "--permission-mode", perm, full_prompt]
        return cmd, None

    return [cli_path], full_prompt


class EventBroker:
    """Thread-safe fan-out SSE pub/sub broker."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._subs: set[queue.Queue[str]] = set()

    def subscribe(self) -> queue.Queue[str]:
        q: queue.Queue[str] = queue.Queue(maxsize=200)
        with self._lock:
            self._subs.add(q)
        return q

    def unsubscribe(self, q: queue.Queue[str]) -> None:
        with self._lock:
            self._subs.discard(q)

    def publish(self, event_name: str, data: Any) -> None:
        payload = f"event: {event_name}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"
        with self._lock:
            dead: list[queue.Queue[str]] = []
            for q in self._subs:
                try:
                    q.put_nowait(payload)
                except queue.Full:
                    dead.append(q)
            for d in dead:
                self._subs.discard(d)


class WarRoomEngine:
    def __init__(self, store: WarRoomStore | None = None, mem: MemoryStore | None = None, start_watcher: bool = True) -> None:
        ensure_hub_layout()
        self.store = store or WarRoomStore()
        self.mem = mem or MemoryStore()
        self.broker = EventBroker()
        roster_cfg = orch.load_roster()
        self.max_parallel = int(roster_cfg.get("max_parallel_workers", 2))
        self.worker_sem = threading.Semaphore(self.max_parallel)

        self._lock = threading.Lock()
        self._dag_lock = threading.Lock()
        self._active_procs: dict[str, subprocess.Popen[str]] = {}
        self._stop_flags: set[str] = set()
        self._dag_task_map: dict[str, tuple[str, str]] = {}

        for dr in self.store.list_dag_runs(limit=15):
            if dr.get("status") == "running":
                for n in dr.get("nodes") or []:
                    if n.get("task_id") and n.get("status") in ("running", "pending_handoff"):
                        self._dag_task_map[n["task_id"]] = (dr["run_id"], n["node_id"])

        # Clean up orphaned 'running' rows left behind by previous server restarts
        for old_run in self.store.list_runs(limit=30):
            if old_run.get("status") == "running":
                self.store.upsert_run(
                    run_id=old_run["run_id"],
                    task_id=old_run["task_id"],
                    agent=old_run["agent"],
                    status="stopped",
                    stage="Cleared after server restart",
                    progress_pct=old_run.get("progress_pct", 0),
                    cwd=old_run.get("cwd", ""),
                    mode=old_run.get("mode", "readonly"),
                    prompt=old_run.get("prompt", ""),
                    error="Interrupted by server restart",
                )

        existing = self.store.list_messages(limit=1)
        self._last_msg_id = existing[-1]["id"] if existing else 0
        self._last_runs_sig = ""
        if start_watcher:
            threading.Thread(target=self._watch_db_loop, daemon=True).start()

    def _watch_db_loop(self) -> None:
        while True:
            time.sleep(0.8)
            try:
                for m in self.store.list_messages(after_id=self._last_msg_id, limit=50):
                    self._last_msg_id = max(self._last_msg_id, int(m["id"]))
                    self.broker.publish("message", m)
                runs = self.store.list_runs(limit=25)
                sig = "|".join(f"{r['run_id']}:{r['status']}:{r['progress_pct']}:{r['updated_at']}" for r in runs)
                if sig != self._last_runs_sig:
                    self._last_runs_sig = sig
                    self.broker.publish("runs_snapshot", {"runs": runs, "active_count": self.active_count()})
                with self._dag_lock:
                    tracked = list(self._dag_task_map.items())
                for tid, (did, nid) in tracked:
                    trec = orch.get_task(tid)
                    if trec and trec.get("status") in ("completed", "failed"):
                        self._on_dag_node_finished(did, nid, str(trec["status"]), str(trec.get("result", "")), str(trec.get("error", "")))
            except Exception:
                pass

    def active_count(self) -> int:
        with self._lock:
            return len(self._active_procs)

    def _display_name(self, agent_id: str) -> str:
        if agent_id == "user":
            return "You"
        roster = orch.load_roster().get("agents") or {}
        if agent_id in roster:
            return roster[agent_id].get("name", agent_id)
        return agent_id

    def post_and_emit(
        self,
        sender: str,
        content: str,
        msg_type: str = "chat",
        task_id: str = "",
        meta: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        msg = self.store.post_message(
            sender=sender,
            sender_name=self._display_name(sender),
            content=content,
            msg_type=msg_type,
            task_id=task_id,
            meta=meta or {},
        )
        with self._lock:
            self._last_msg_id = max(self._last_msg_id, int(msg["id"]))
        self.broker.publish("message", msg)
        return msg

    def emit_run(self, run: dict[str, Any]) -> None:
        if run:
            self.broker.publish("run_update", {"run": run, "active_count": self.active_count()})

    def get_full_state(self) -> dict[str, Any]:
        roster = orch.get_full_roster()
        agent_ids = [a["id"] for a in roster["agents"]]
        return {
            "roster": roster,
            "quotas": qt.get_all_quotas(store=self.store, force_api=False, agent_ids=agent_ids),
            "messages": self.store.list_messages(limit=120),
            "runs": self.store.list_runs(limit=30),
            "tasks": orch.list_tasks(limit=30),
            "dag_runs": self.store.list_dag_runs(limit=15),
            "active_workers": self.active_count(),
            "max_parallel_workers": self.max_parallel,
            "default_cwd": str(Path.cwd()),
        }

    def export_audit_report(self) -> str:
        """Generate a clean Markdown collaboration audit & replay report."""
        ts = now_iso()
        dags = self.store.list_dag_runs(limit=10)
        runs = self.store.list_runs(limit=20)
        usage = self.store.summarize_usage_by_agent()
        msgs = self.store.list_messages(limit=30)

        lines = [
            "# AgentWarRoom Collaboration Audit Report",
            "",
            f"- **Generated**: `{ts}`",
            f"- **Recent Runs**: {len(runs)} | **DAG Pipelines**: {len(dags)}",
            "",
            "## 1. Token & Cost Summary",
            "",
        ]
        if usage:
            for ag, u in usage.items():
                lines.append(
                    f"- **{self._display_name(ag)}** (`{ag}`): {u['calls']} calls · "
                    f"{u['total_tokens']:,} tokens (in {u['input_tokens']:,} / out {u['output_tokens']:,}) · `${u['cost_usd']:.4f}`"
                )
        else:
            lines.append("- No token usage recorded yet.")

        lines.extend(["", "## 2. DAG Dependency Pipelines", ""])
        if dags:
            for d in dags:
                lines.append(f"### `{d['run_id']}` — {d['goal']} (`{d['status']}`)")
                for n in d.get("nodes") or []:
                    deps = ", ".join(n.get("depends_on") or []) or "none"
                    lines.append(f"- **`{n['node_id']}`** ({n['agent']}) · `{n['status']}` · deps: `{deps}`")
        else:
            lines.append("- No DAG pipelines recorded.")

        lines.extend(["", "## 3. Recent Worker Runs", ""])
        if runs:
            for r in runs[:15]:
                lines.append(f"- **`{r['task_id']}`** · `{r['agent']}` · `{r['status']}` ({r['progress_pct']}%) — {r['stage']}")
        else:
            lines.append("- No worker runs recorded.")

        lines.extend(["", "## 4. War-Room Timeline (Latest Messages)", ""])
        for m in msgs[-20:]:
            preview = str(m.get("content") or "").strip().replace("\n", " ")[:180]
            lines.append(f"- `[{str(m.get('created_at', ''))[11:19]}]` **{m.get('sender_name') or m.get('sender')}** (`{m.get('msg_type')}`): {preview}")

        return "\n".join(lines) + "\n"

    def stop_run(self, run_id: str) -> dict[str, Any]:
        with self._lock:
            self._stop_flags.add(run_id)
            proc = self._active_procs.get(run_id)
        if proc:
            try:
                proc.terminate()
            except Exception:
                pass
            return {"ok": True, "run_id": run_id, "status": "stopped"}
        return {"ok": False, "error": "Run is not currently active"}

    def parse_mentions(self, text: str) -> tuple[list[str], str]:
        roster_ids = set((orch.load_roster().get("agents") or {}).keys())
        raw = re.findall(r"@([A-Za-z0-9_-]+)", text)
        found: list[str] = []
        for m in raw:
            low = m.lower()
            if low in roster_ids and low not in found:
                found.append(low)
        cleaned = re.sub(r"@([A-Za-z0-9_-]+)\s*", "", text).strip()
        return found, (cleaned or text.strip())

    def _ai_generate_master_plan(self, goal: str, ready_auto: set[str]) -> dict[str, Any] | None:
        """Optional LLM-powered strategic planner when ANTHROPIC_BASE_URL + key are configured."""
        base_url = os.environ.get("ANTHROPIC_BASE_URL", "").strip().rstrip("/")
        api_key = os.environ.get("ANTHROPIC_AUTH_TOKEN", "").strip() or os.environ.get("ANTHROPIC_API_KEY", "").strip()
        model_name = os.environ.get("ANTHROPIC_MODEL", "").strip()
        if not (base_url and api_key and model_name):
            return None

        roster = orch.load_roster().get("agents") or {}
        agent_desc = "\n".join(
            f"- {aid} ({'auto' if (aid in ready_auto or aid == 'commander') else 'handoff'}): {', '.join(spec.get('strengths') or [])}"
            for aid, spec in roster.items()
        )
        sys_prompt = (
            "You are the Lead Commander of AgentWarRoom. Produce a concise strategic plan as a single JSON object:\n"
            '{"overview": "2-sentence strategy", "steps": [{"id": "step1", "agent": "<id>", "title": "short title", '
            '"reason": "why this agent", "prompt": "actionable prompt", "depends_on": []}], '
            '"acceptance_criteria": ["criterion 1"]}\n'
            f"Available agents:\n{agent_desc}\n"
            "Rules:\n"
            "1. Assign `commander` (yourself) a substantive task when planning 2+ steps (e.g., architecture/synthesis/review in parallel or final aggregation).\n"
            "2. Keep `depends_on` empty `[]` for independent subtasks so multiple agents (including `commander`) run in parallel simultaneously.\n"
            "Output JSON only."
        )
        payload = json.dumps({
            "model": model_name,
            "max_tokens": 4096,
            "system": sys_prompt,
            "messages": [{"role": "user", "content": goal}],
        }, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(
            f"{base_url}/v1/messages",
            data=payload,
            headers={
                "Content-Type": "application/json",
                "x-api-key": api_key,
                "Authorization": f"Bearer {api_key}",
                "anthropic-version": "2023-06-01",
            },
            method="POST",
        )
        try:
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            with opener.open(req, timeout=30) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="replace"))
            raw = "\n".join(b.get("text", "") for b in (data.get("content") or []) if b.get("type") == "text").strip()
            m = re.search(r"\{[\s\S]*\}", raw)
            if not m:
                return None
            parsed = json.loads(m.group(0))
            valid = set(roster.keys()) | {"commander"}
            steps = []
            for idx, s in enumerate((parsed.get("steps") or [])[:5], 1):
                ag = str(s.get("agent", "")).strip().lower()
                if ag not in valid:
                    ag = next(iter(ready_auto), next(iter(valid), "codex"))
                pr = str(s.get("prompt", "")).strip()
                if not pr:
                    continue
                steps.append({
                    "id": str(s.get("id") or f"step{idx}").strip(),
                    "agent": ag,
                    "title": str(s.get("title") or pr[:24]).strip(),
                    "reason": str(s.get("reason") or "Capability match").strip(),
                    "prompt": pr,
                    "depends_on": [str(d).strip() for d in (s.get("depends_on") or []) if str(d).strip()],
                })
            if not steps:
                return None
            return {
                "overview": str(parsed.get("overview") or "").strip(),
                "steps": steps,
                "acceptance_criteria": [str(x).strip() for x in (parsed.get("acceptance_criteria") or []) if str(x).strip()],
            }
        except Exception:
            return None

    def execute_plan_items(self, items: list[dict[str, Any]], goal: str = "Approved Commander Plan") -> dict[str, Any]:
        if not items:
            return {"ok": False, "error": "No plan items"}
        if any(it.get("depends_on") for it in items):
            first = items[0]
            return self.start_dag_run(
                goal=goal,
                nodes=items,
                cwd=str(first.get("cwd") or ""),
                mode=str(first.get("mode") or "readonly"),
                use_worktree=bool(first.get("use_worktree", True)),
            )
        run_ids = [
            self._dispatch_async(
                agent=it["agent"],
                prompt=it["prompt"],
                cwd=it.get("cwd") or str(Path.cwd()),
                mode=it.get("mode") or "readonly",
                use_worktree=bool(it.get("use_worktree", True)),
                attachments=it.get("attachments") or [],
            )
            for it in items
        ]
        return {"ok": True, "run_ids": run_ids}

    def handle_user_chat(
        self,
        text: str,
        cwd: str = "",
        mode: str = "readonly",
        auto_execute: bool = True,
        use_worktree: bool = True,
        attachments: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        text = (text or "").strip()
        atts = [a for a in (attachments or []) if isinstance(a, dict) and a.get("path")]
        if not text and not atts:
            return {"ok": False, "error": "Message and attachments cannot both be empty"}
        if not text and atts:
            text = "Please inspect the attached screenshot."
        work_dir = cwd if (cwd and Path(cwd).is_dir()) else str(Path.cwd())
        if mode not in ("readonly", "workspace-write"):
            mode = "readonly"

        user_msg = self.post_and_emit("user", text, msg_type="chat", meta={"cwd": work_dir, "mode": mode, "attachments": atts})

        # Inline arrow DAG syntax: "@codex analyze -> @desktop-b write summary"
        if "->" in text or "→" in text:
            segs = [s.strip() for s in re.split(r"\s*(?:->|→)\s*", text) if s.strip()]
            if len(segs) >= 2:
                nodes = []
                for idx, seg in enumerate(segs, 1):
                    mentions, clean = self.parse_mentions(seg)
                    ag = mentions[0] if mentions else orch.score_subtask(clean)["recommended_agent"]
                    nodes.append(
                        {
                            "id": f"step{idx}",
                            "agent": ag,
                            "prompt": clean,
                            "depends_on": [f"step{idx - 1}"] if idx > 1 else [],
                        }
                    )
                dag_res = self.start_dag_run(goal=text, nodes=nodes, cwd=work_dir, mode=mode, use_worktree=use_worktree)
                return {"ok": dag_res.get("ok", False), "user_message": user_msg, "dag": dag_res}

        mentions, cleaned = self.parse_mentions(text)
        if mentions:
            dispatched = []
            for ag in mentions:
                self._dispatch_async(ag, cleaned, work_dir, mode, use_worktree=use_worktree, attachments=atts)
                dispatched.append(ag)
            return {"ok": True, "user_message": user_msg, "dispatched": dispatched}

        # Auto-plan via Commander (AI Master Planner if configured, else load-balanced router)
        ready_auto = {a["id"] for a in orch.get_full_roster()["agents"] if a["ready_for_auto_dispatch"] and a["id"] != "commander"}
        ai_plan = self._ai_generate_master_plan(text, ready_auto)
        if ai_plan:
            steps = ai_plan["steps"]
            has_deps = any(s.get("depends_on") for s in steps)
            lines = ["### 👑 Commander Master Plan", ""]
            if ai_plan.get("overview"):
                lines.append(f"**Strategy**: {ai_plan['overview']}\n")
            plan_items = []
            for idx, s in enumerate(steps, 1):
                dep_str = f" (depends on `{','.join(s['depends_on'])}`)" if s.get("depends_on") else ""
                lines.append(f"{idx}. **`{s['id']}` · {s['title']}** → `{s['agent']}`{dep_str} — *{s['reason']}*\n   > {s['prompt']}")
                plan_items.append({
                    "id": s["id"],
                    "agent": s["agent"],
                    "prompt": s["prompt"],
                    "depends_on": s.get("depends_on") or [],
                    "cwd": work_dir,
                    "mode": mode,
                    "use_worktree": use_worktree,
                    "attachments": atts,
                })
            if ai_plan.get("acceptance_criteria"):
                lines.append("\n**Acceptance Criteria**:")
                lines.extend(f"- {c}" for c in ai_plan["acceptance_criteria"])
            self.post_and_emit(
                "commander",
                "\n".join(lines),
                msg_type="plan",
                meta={"plan_items": plan_items, "auto_execute": auto_execute, "is_dag": has_deps},
            )
            if auto_execute:
                self.execute_plan_items(plan_items, goal=text)
            return {"ok": True, "user_message": user_msg, "dispatched": [s["agent"] for s in steps]}

        sc = orch.score_subtask(text)
        target = sc["recommended_agent"]
        with self._lock:
            busy_ids = set(self._active_procs.keys())
        busy_agents = {r["agent"] for rid in busy_ids if (r := self.store.get_run(rid))}
        if target in busy_agents and target in ("codex", "claude"):
            alt = "claude" if target == "codex" else "codex"
            if alt in ready_auto and alt not in busy_agents:
                target = alt

        plan_items = [{
            "id": "step1",
            "agent": target,
            "prompt": text,
            "depends_on": [],
            "cwd": work_dir,
            "mode": mode,
            "use_worktree": use_worktree,
            "attachments": atts,
        }]
        self.post_and_emit(
            "commander",
            f"**Commander routed task to `{target}`** (`mode={mode}`, `worktree={use_worktree}`):\n> {text}",
            msg_type="plan",
            meta={"plan_items": plan_items, "auto_execute": auto_execute},
        )
        if auto_execute:
            self._dispatch_async(target, text, work_dir, mode, use_worktree=use_worktree, attachments=atts)
        return {"ok": True, "user_message": user_msg, "dispatched": [target]}

    # -------------------- DAG Pipeline Engine --------------------

    def start_dag_run(
        self,
        goal: str,
        nodes: list[dict[str, Any]],
        cwd: str = "",
        mode: str = "readonly",
        use_worktree: bool = True,
    ) -> dict[str, Any]:
        work_dir = cwd if (cwd and Path(cwd).is_dir()) else str(Path.cwd())
        norm_nodes = dage.normalize_dag_nodes(nodes, default_cwd=work_dir, default_mode=mode)
        for n in norm_nodes:
            if not n.get("use_worktree"):
                n["use_worktree"] = bool(use_worktree)
        ok, err, _ = dage.validate_dag(norm_nodes)
        if not ok:
            return {"ok": False, "error": err}

        dag_id = f"DAG-{dt.datetime.now().strftime('%Y%m%d-%H%M%S')}"
        ready_nodes, _, _ = dage.step_dag_state(norm_nodes)
        dag_rec = self.store.save_dag_run(run_id=dag_id, goal=goal or "DAG Pipeline", cwd=work_dir, status="running", nodes=norm_nodes)
        self.broker.publish("dag_update", dag_rec)

        lines = [f"### 🔗 Started DAG Pipeline `{dag_id}`", f"**Goal**: {dag_rec['goal']}", ""]
        for n in norm_nodes:
            deps = ", ".join(f"`{d}`" for d in (n.get("depends_on") or [])) or "none (entry node)"
            lines.append(f"- **`{n['node_id']}`** → **{self._display_name(n['agent'])}** (deps: {deps})\n  > {n['prompt'][:120]}")
        self.post_and_emit("commander", "\n".join(lines), msg_type="dag", task_id=dag_id, meta={"dag_id": dag_id})

        self._launch_dag_ready_nodes(dag_id, [n["node_id"] for n in ready_nodes])
        return {"ok": True, "dag_id": dag_id, "dag": self.store.get_dag_run(dag_id)}

    def _launch_dag_ready_nodes(self, dag_id: str, ready_ids: list[str]) -> None:
        if not ready_ids:
            return
        to_dispatch: list[tuple[dict[str, Any], str, str]] = []
        with self._dag_lock:
            dag = self.store.get_dag_run(dag_id)
            if not dag:
                return
            nodes = dag["nodes"]
            by_id = {n["node_id"]: n for n in nodes}
            for nid in ready_ids:
                n = by_id.get(nid)
                if not n or n.get("status") != "pending":
                    continue
                up_ctx = dage.build_upstream_context(n, nodes)
                n["status"] = "running"
                to_dispatch.append((dict(n), up_ctx, dag["cwd"]))
            dag = self.store.save_dag_run(run_id=dag_id, goal=dag["goal"], cwd=dag["cwd"], status=dag["status"], nodes=nodes)
            self.broker.publish("dag_update", dag)

        for n, up_ctx, dcwd in to_dispatch:
            tid = self._dispatch_async(
                agent=n["agent"],
                prompt=n["prompt"],
                cwd=n.get("cwd") or dcwd,
                mode=n.get("mode") or "readonly",
                use_worktree=bool(n.get("use_worktree", True)),
                dag_ctx=(dag_id, n["node_id"]),
                extra_context=up_ctx,
            )
            with self._dag_lock:
                self._dag_task_map[tid] = (dag_id, n["node_id"])
                dag2 = self.store.get_dag_run(dag_id)
                if dag2:
                    for item in dag2["nodes"]:
                        if item["node_id"] == n["node_id"]:
                            item["task_id"] = tid
                            run_rec = self.store.get_run(tid)
                            if run_rec and run_rec.get("status") == "pending_handoff":
                                item["status"] = "pending_handoff"
                    dag2 = self.store.save_dag_run(run_id=dag_id, goal=dag2["goal"], cwd=dag2["cwd"], status=dag2["status"], nodes=dag2["nodes"])
                    self.broker.publish("dag_update", dag2)

    def _on_dag_node_finished(self, dag_id: str, node_id: str, status: str, result: str, error: str) -> None:
        newly_ready: list[str] = []
        finished_dag: dict[str, Any] | None = None
        with self._dag_lock:
            dag = self.store.get_dag_run(dag_id)
            if not dag:
                return
            nodes = dag["nodes"]
            changed = False
            for n in nodes:
                if n["node_id"] == node_id and n.get("status") not in ("completed", "failed", "blocked"):
                    n["status"] = "completed" if status == "completed" else "failed"
                    n["result"] = (result or "")[:4000]
                    n["error"] = (error or "")[:1000]
                    if n.get("task_id"):
                        self._dag_task_map.pop(n["task_id"], None)
                    changed = True
                    break
            if not changed:
                return
            ready_nodes, _, overall = dage.step_dag_state(nodes)
            newly_ready = [rn["node_id"] for rn in ready_nodes]
            dag = self.store.save_dag_run(run_id=dag_id, goal=dag["goal"], cwd=dag["cwd"], status=overall, nodes=nodes)
            self.broker.publish("dag_update", dag)
            if overall in ("completed", "failed", "partial"):
                finished_dag = dag

        if newly_ready:
            self._launch_dag_ready_nodes(dag_id, newly_ready)
        elif finished_dag:
            icon = "✅" if finished_dag["status"] == "completed" else "⚠️"
            lines = [f"### {icon} DAG Pipeline `{dag_id}` finished (`{finished_dag['status']}`)", ""]
            for n in finished_dag["nodes"]:
                nst = {"completed": "✅", "failed": "❌", "blocked": "⛔"}.get(n["status"], "⚪")
                preview = (n.get("result") or n.get("error") or n["status"]).strip().splitlines()[0][:110]
                lines.append(f"- {nst} **`{n['node_id']}`** ({n['agent']}): {preview}")
            self.post_and_emit("commander", "\n".join(lines), msg_type="report", task_id=dag_id)

    # -------------------- Worker Dispatch (CLI or Handoff) --------------------

    def _dispatch_async(
        self,
        agent: str,
        prompt: str,
        cwd: str,
        mode: str = "readonly",
        use_worktree: bool = False,
        dag_ctx: tuple[str, str] | None = None,
        extra_context: str = "",
        attachments: list[dict[str, Any]] | None = None,
    ) -> str:
        # Commander self-assigned parallel worker (runs concurrently with CLI workers)
        if agent == "commander":
            tid = orch.next_task_id()
            run = self.store.upsert_run(
                run_id=tid,
                task_id=tid,
                agent="commander",
                status="running",
                stage="Commander executing self-assigned task in parallel...",
                progress_pct=15,
                prompt=prompt,
                cwd=cwd,
                mode=mode,
                logs=[{"time": dt.datetime.now().strftime("%H:%M:%S"), "stage": "Commander", "detail": f"Parallel task in {cwd}"}],
            )
            self.emit_run(run)
            threading.Thread(
                target=self._run_commander_worker_thread,
                args=(tid, prompt, cwd, mode, dag_ctx, extra_context, attachments or []),
                daemon=True,
            ).start()
            return tid

        roster = orch.load_roster()
        spec = (roster.get("agents") or {}).get(agent, {"name": agent, "dispatch_mode": "handoff"})
        health = orch.probe_agent_health(agent, spec)
        att_list = attachments or []
        att_note = ""
        if att_list:
            att_note = "## Attached Screenshots (Local Paths)\n" + "\n".join(
                f"- {a.get('name') or 'screenshot'}: `{a.get('path')}`" for a in att_list if a.get("path")
            )

        if not health["ready_for_auto_dispatch"] or spec.get("dispatch_mode") != "auto_cli":
            mem_ctx = orch.fetch_memory_context(prompt[:40], include_core=False)
            combined_ctx = "\n\n".join(x for x in (mem_ctx, att_note, extra_context) if x.strip())
            ho = orch.create_handoff(agent=agent, title=prompt[:60], prompt=prompt, cwd=cwd, context_notes=combined_ctx, reason=health["status_note"])
            tid = ho["task_id"]
            run = self.store.upsert_run(
                run_id=tid,
                task_id=tid,
                agent=agent,
                status="pending_handoff",
                stage="Awaiting desktop handoff",
                progress_pct=15,
                prompt=prompt,
                cwd=cwd,
                mode="handoff",
                logs=[{"time": dt.datetime.now().strftime("%H:%M:%S"), "stage": "Task card created", "detail": ho["task_card_path"]}],
            )
            self.emit_run(run)
            self.post_and_emit(
                sender=agent,
                content=f"Assigned handoff task **`{tid}`**.\n\n**Prompt**: {prompt}\n\n**Handoff Instruction**: `{ho['paste_instruction']}`",
                msg_type="handoff",
                task_id=tid,
                meta={"task_id": tid, "agent": agent, "paste_instruction": ho["paste_instruction"], "task_card_path": ho["task_card_path"]},
            )
            return tid

        tid = orch.next_task_id()
        run = self.store.upsert_run(
            run_id=tid,
            task_id=tid,
            agent=agent,
            status="running",
            stage="Queued for worker slot...",
            progress_pct=5,
            prompt=prompt,
            cwd=cwd,
            mode=mode,
            logs=[{"time": dt.datetime.now().strftime("%H:%M:%S"), "stage": "Queued", "detail": f"mode={mode}, cwd={cwd}"}],
        )
        self.emit_run(run)
        threading.Thread(
            target=self._run_cli_worker_thread,
            args=(tid, agent, spec, health["cli_path"], prompt, cwd, mode, use_worktree, dag_ctx, extra_context, att_list),
            daemon=True,
        ).start()
        return tid

    def _run_commander_worker_thread(
        self,
        tid: str,
        prompt: str,
        cwd: str,
        mode: str,
        dag_ctx: tuple[str, str] | None,
        extra_context: str,
        attachments: list[dict[str, Any]] | None = None,
    ) -> None:
        """Execute a task assigned to Commander itself in parallel with CLI workers."""
        t0 = time.monotonic()
        created = now_iso()
        result_text = ""
        err_text = ""
        rc = -1
        try:
            shared_ctx = orch.fetch_memory_context(prompt[:40], include_core=True)
            dag_block = f"\n\n## Upstream Context\n{extra_context}" if extra_context else ""
            full_prompt = (
                f"{shared_ctx}{dag_block}\n\n"
                f"## Commander Self-Assigned Task ({tid})\n"
                f"Working directory: {cwd}\n"
                f"Task: {prompt}\n"
            )
            base_url = os.environ.get("ANTHROPIC_BASE_URL", "").strip().rstrip("/")
            api_key = os.environ.get("ANTHROPIC_AUTH_TOKEN", "").strip() or os.environ.get("ANTHROPIC_API_KEY", "").strip()
            model_name = os.environ.get("ANTHROPIC_MODEL", "").strip()
            if base_url and api_key and model_name:
                user_content: Any = full_prompt
                if attachments:
                    parts: list[dict[str, Any]] = []
                    for att in attachments[:4]:
                        ap = Path(att.get("path", ""))
                        if ap.is_file():
                            b64 = base64.b64encode(ap.read_bytes()).decode("ascii")
                            parts.append({
                                "type": "image",
                                "source": {
                                    "type": "base64",
                                    "media_type": att.get("mime_type") or "image/png",
                                    "data": b64,
                                },
                            })
                    parts.append({"type": "text", "text": full_prompt})
                    user_content = parts
                payload = json.dumps({
                    "model": model_name,
                    "max_tokens": 4096,
                    "system": "You are the Lead Commander of AgentWarRoom executing your own parallel subtask. Provide a clear, concise deliverable.",
                    "messages": [{"role": "user", "content": user_content}],
                }, ensure_ascii=False).encode("utf-8")
                req = urllib.request.Request(
                    f"{base_url}/v1/messages",
                    data=payload,
                    headers={
                        "Content-Type": "application/json",
                        "x-api-key": api_key,
                        "Authorization": f"Bearer {api_key}",
                        "anthropic-version": "2023-06-01",
                    },
                    method="POST",
                )
                opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
                with opener.open(req, timeout=60) as resp:
                    data = json.loads(resp.read().decode("utf-8", errors="replace"))
                result_text = "\n".join(b.get("text", "") for b in (data.get("content") or []) if b.get("type") == "text").strip()
                rc = 0 if result_text else 1
            else:
                result_text = f"Commander task `{tid}` logged (configure `ANTHROPIC_BASE_URL` + `ANTHROPIC_API_KEY` + `ANTHROPIC_MODEL` for automated LLM execution):\n\n> {prompt}"
                rc = 0
        except Exception as exc:
            rc = 1
            err_text = str(exc)

        dur = round(time.monotonic() - t0, 2)
        status = "completed" if rc == 0 else "failed"
        orch.save_task({
            "task_id": tid,
            "agent": "commander",
            "title": prompt[:60],
            "prompt": prompt,
            "cwd": cwd,
            "mode": mode,
            "status": status,
            "created_at": created,
            "completed_at": now_iso(),
            "duration_sec": dur,
            "result": result_text,
            "error": err_text,
        })
        self.emit_run(
            self.store.upsert_run(
                run_id=tid,
                task_id=tid,
                agent="commander",
                status=status,
                stage=f"Completed in {dur}s" if status == "completed" else "Failed",
                progress_pct=100 if status == "completed" else 0,
                prompt=prompt,
                cwd=cwd,
                mode=mode,
                result=result_text,
                error=err_text,
            )
        )
        if status == "completed":
            self.post_and_emit("commander", result_text, msg_type="result", task_id=tid, meta={"task_id": tid, "agent": "commander", "duration_sec": dur})
        else:
            self.post_and_emit("commander", f"Commander task `{tid}` failed:\n```\n{err_text[:600]}\n```", msg_type="error", task_id=tid)
        if dag_ctx:
            self._on_dag_node_finished(dag_ctx[0], dag_ctx[1], status, result_text, err_text)

    def _run_cli_worker_thread(
        self,
        tid: str,
        agent: str,
        spec: dict[str, Any],
        cli_path: str,
        prompt: str,
        cwd: str,
        mode: str,
        use_worktree: bool,
        dag_ctx: tuple[str, str] | None,
        extra_context: str,
        attachments: list[dict[str, Any]] | None = None,
    ) -> None:
        t0 = time.monotonic()
        created = now_iso()
        result_text = ""
        err_text = ""
        rc = -1
        wt_info: dict[str, Any] | None = None
        exec_cwd = cwd

        self.worker_sem.acquire()
        try:
            if mode == "workspace-write" and use_worktree and wtm.find_repo_root(cwd) is not None:
                wt_res = wtm.create_worktree(cwd, tid, agent)
                if wt_res.get("ok"):
                    wt_info = wt_res
                    exec_cwd = wt_res["worktree_path"]
                    self.emit_run(self.store.append_run_log(tid, "Isolated Git Worktree", f"{wt_res['branch']} -> {exec_cwd}", 12) or {})

            shared_ctx = orch.fetch_memory_context(prompt[:40], include_core=True)
            recent_msgs = self.store.list_messages(limit=10)
            chat_ctx = ""
            if recent_msgs:
                hist = ["## Recent War-Room Group Chat Context"]
                for rm in recent_msgs[-8:]:
                    if rm.get("msg_type") == "plan":
                        continue
                    hist.append(f"- [{rm.get('sender_name') or rm.get('sender')}]: {str(rm.get('content') or '')[:320]}")
                if len(hist) > 1:
                    chat_ctx = "\n".join(hist) + "\n\n"
            unread_dms = self.store.list_agent_inbox(agent, unread_only=True, limit=10, mark_read=True)
            dm_block = ""
            if unread_dms:
                dm_block = "## Unread Peer Messages (Agent Bus)\n" + "\n".join(
                    f"- From `{d['from_agent']}` [{d.get('subject') or 'message'}]: {d['body']}" for d in unread_dms
                ) + "\n\n"
            att_block = ""
            if attachments:
                att_block = "## Attached Screenshots\n" + "\n".join(f"- `{a.get('path')}`" for a in attachments if a.get("path")) + "\n\n"

            full_prompt = f"{shared_ctx}\n\n{chat_ctx}{dm_block}{att_block}{extra_context}\n\n## Task {tid} ({mode})\n{prompt}\n"
            timeout = int(spec.get("default_timeout_sec", 240))
            env = os.environ.copy()
            env["PYTHONUTF8"] = "1"

            cmd, stdin_data = build_adapter_command(agent, spec, cli_path, exec_cwd, mode, full_prompt, attachments)
            self.emit_run(self.store.append_run_log(tid, f"Running {agent}", f"cmd={Path(cmd[0]).name}", 25) or {})
            proc = subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE if stdin_data is not None else subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                cwd=exec_cwd,
                text=True,
                encoding="utf-8",
                errors="replace",
                env=env,
            )
            with self._lock:
                self._active_procs[tid] = proc
            out, err = proc.communicate(input=stdin_data, timeout=timeout)
            rc = proc.returncode
            result_text = (out or "").strip()
            if rc != 0:
                err_text = (err or out or "").strip()[-1000:]
        except Exception as exc:
            rc = 1
            err_text = str(exc)
        finally:
            with self._lock:
                self._active_procs.pop(tid, None)
            self.worker_sem.release()

        duration = round(time.monotonic() - t0, 2)
        status = "completed" if rc == 0 and result_text else "failed"
        wt_summary = None
        if wt_info:
            insp = wtm.inspect_worktree(wt_info["worktree_path"])
            wt_summary = {
                "repo_root": wt_info["repo_root"],
                "worktree_path": wt_info["worktree_path"],
                "branch": wt_info["branch"],
                "changed_count": insp.get("changed_count", 0) if insp.get("ok") else 0,
            }

        rec = {
            "task_id": tid,
            "agent": agent,
            "agent_name": spec.get("name", agent),
            "mode": mode,
            "cwd": exec_cwd,
            "prompt": prompt,
            "status": status,
            "duration_sec": duration,
            "created_at": created,
            "updated_at": now_iso(),
            "result": result_text,
            "error": err_text,
            "worktree": wt_summary,
        }
        _, mp = orch.save_task_record(rec)
        final_run = self.store.upsert_run(
            run_id=tid,
            task_id=tid,
            agent=agent,
            status=status,
            stage=f"Done ({duration}s)" if status == "completed" else f"Failed (rc={rc})",
            progress_pct=100 if status == "completed" else 0,
            cwd=exec_cwd,
            mode=mode,
            prompt=prompt,
            result=result_text,
            error=err_text,
        )
        self.emit_run(final_run)
        if status == "completed":
            self.post_and_emit(agent, result_text, msg_type="deliverable", task_id=tid, meta={"task_id": tid, "duration_sec": duration, "task_card_path": str(mp), "worktree": wt_summary})
        else:
            self.post_and_emit(agent, f"❌ Task `{tid}` failed ({duration}s):\n```text\n{err_text or 'no output'}\n```", msg_type="error", task_id=tid)

        if dag_ctx:
            self._on_dag_node_finished(dag_ctx[0], dag_ctx[1], status, result_text, err_text)


def make_handler(engine: WarRoomEngine) -> type[BaseHTTPRequestHandler]:
    class WarRoomHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt: str, *args: Any) -> None:
            pass

        def _send_json(self, payload: Any, status: int = 200) -> None:
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(raw)

        def _read_json(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length", "0") or 0)
            if length <= 0:
                return {}
            return json.loads(self.rfile.read(length).decode("utf-8", errors="replace"))

        def do_GET(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            qs = urllib.parse.parse_qs(parsed.query)

            if path in ("/", "/index.html"):
                body = INDEX_HTML.read_bytes() if INDEX_HTML.is_file() else b"<h1>AgentWarRoom</h1>"
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return

            if path in ("/favicon.ico", "/warroom-icon.png"):
                fpath = STATIC_DIR / ("warroom.ico" if path == "/favicon.ico" else "warroom-icon.png")
                if not fpath.is_file():
                    self.send_error(HTTPStatus.NOT_FOUND)
                    return
                data = fpath.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "image/x-icon" if path.endswith(".ico") else "image/png")
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "public, max-age=86400")
                self.end_headers()
                self.wfile.write(data)
                return

            if path == "/manifest.json":
                self._send_json({
                    "name": "AgentWarRoom — Local Multi-Agent Command Center",
                    "short_name": "AgentWarRoom",
                    "start_url": "/",
                    "display": "standalone",
                    "background_color": "#0a0f1d",
                    "theme_color": "#0a0f1d",
                    "icons": [{"src": "/warroom-icon.png", "sizes": "256x256", "type": "image/png"}],
                })
                return

            if path.startswith("/uploads/"):
                fname = Path(urllib.parse.unquote(path[len("/uploads/") :])).name
                fpath = uploads_dir() / fname
                if not fname or not fpath.is_file():
                    self.send_error(HTTPStatus.NOT_FOUND)
                    return
                mime = mimetypes.guess_type(str(fpath))[0] or "application/octet-stream"
                data = fpath.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", mime)
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "public, max-age=86400")
                self.end_headers()
                self.wfile.write(data)
                return

            if path == "/api/state":
                self._send_json(engine.get_full_state())
                return

            if path == "/api/export/report":
                md = engine.export_audit_report().encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/markdown; charset=utf-8")
                self.send_header("Content-Disposition", 'attachment; filename="warroom-audit-report.md"')
                self.send_header("Content-Length", str(len(md)))
                self.end_headers()
                self.wfile.write(md)
                return

            if path == "/api/dag/list":
                self._send_json({"dag_runs": engine.store.list_dag_runs(limit=20)})
                return

            if path == "/api/worktrees":
                wd = (qs.get("cwd") or [str(Path.cwd())])[0]
                self._send_json(wtm.list_worktrees(wd))
                return

            if path == "/api/agent/inbox":
                ag = (qs.get("agent") or ["commander"])[0]
                unread = (qs.get("unread_only") or ["0"])[0] in ("1", "true", "yes")
                self._send_json({"agent": ag, "messages": engine.store.list_agent_inbox(ag, unread_only=unread, mark_read=False)})
                return

            if path == "/api/memory":
                q = (qs.get("q") or [""])[0].strip()
                items = engine.mem.search(q, limit=12) if q else engine.mem.list_notes()
                self._send_json({"items": items})
                return

            if path == "/api/events":
                self.close_connection = True
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                self.send_header("Cache-Control", "no-cache")
                self.send_header("Connection", "keep-alive")
                self.end_headers()
                q = engine.broker.subscribe()
                try:
                    self.wfile.write(f"event: connected\ndata: {json.dumps({'time': now_iso()})}\n\n".encode("utf-8"))
                    self.wfile.flush()
                    while True:
                        try:
                            chunk = q.get(timeout=15.0)
                            self.wfile.write(chunk.encode("utf-8"))
                            self.wfile.flush()
                        except queue.Empty:
                            self.wfile.write(b": keepalive\n\n")
                            self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
                    pass
                finally:
                    engine.broker.unsubscribe(q)
                return

            self.send_error(HTTPStatus.NOT_FOUND)

        def do_POST(self) -> None:
            path = urllib.parse.urlparse(self.path).path
            try:
                body = self._read_json()
            except Exception as exc:
                self._send_json({"ok": False, "error": f"Invalid JSON: {exc}"}, 400)
                return

            if path == "/api/upload":
                data_url = str(body.get("data_base64", "") or "").strip()
                orig_name = str(body.get("filename", "screenshot.png") or "screenshot.png")
                mime = str(body.get("mime_type", "image/png") or "image/png")
                if "," in data_url and data_url.startswith("data:"):
                    hdr, data_url = data_url.split(",", 1)
                    if ";" in hdr:
                        mime = hdr.split(";")[0].replace("data:", "") or mime
                try:
                    raw_bytes = base64.b64decode(data_url)
                except Exception as exc:
                    self._send_json({"ok": False, "error": f"Invalid base64 image: {exc}"}, 400)
                    return
                if len(raw_bytes) > 15 * 1024 * 1024:
                    self._send_json({"ok": False, "error": "Image exceeds 15 MB limit"}, 400)
                    return
                ext = mimetypes.guess_extension(mime) or Path(orig_name).suffix or ".png"
                if ext == ".jpe":
                    ext = ".jpg"
                fname = f"img_{dt.datetime.now().strftime('%Y%m%d_%H%M%S')}_{secrets.token_hex(3)}{ext}"
                fpath = uploads_dir() / fname
                fpath.write_bytes(raw_bytes)
                self._send_json({"ok": True, "name": orig_name, "url": f"/uploads/{fname}", "path": str(fpath), "mime_type": mime})
                return

            if path == "/api/chat":
                res = engine.handle_user_chat(
                    text=str(body.get("text", "")),
                    cwd=str(body.get("cwd", "")),
                    mode=str(body.get("mode", "readonly")),
                    auto_execute=bool(body.get("auto_execute", True)),
                    use_worktree=bool(body.get("use_worktree", True)),
                    attachments=list(body.get("attachments") or []),
                )
                self._send_json(res, 200 if res.get("ok") else 400)
                return

            if path == "/api/plan/execute":
                res = engine.execute_plan_items(list(body.get("items") or []), goal=str(body.get("goal") or "Approved Commander Plan"))
                self._send_json(res, 200 if res.get("ok") else 400)
                return

            if path == "/api/dag/run":
                res = engine.start_dag_run(
                    goal=str(body.get("goal", "")),
                    nodes=list(body.get("nodes") or []),
                    cwd=str(body.get("cwd", "")),
                    mode=str(body.get("mode", "readonly")),
                    use_worktree=bool(body.get("use_worktree", True)),
                )
                self._send_json(res, 200 if res.get("ok") else 400)
                return

            if path == "/api/stop":
                self._send_json(engine.stop_run(str(body.get("run_id", ""))))
                return

            if path == "/api/handoff/submit":
                tid = str(body.get("task_id", "")).strip()
                ag = str(body.get("agent", "worker")).strip()
                result = str(body.get("result", "")).strip()
                if not tid or not result:
                    self._send_json({"ok": False, "error": "task_id and result are required"}, 400)
                    return
                res = orch.complete_task(task_id=tid, result=result, completed_by=ag, save_to_memory=True, store=engine.store)
                if res.get("ok"):
                    with engine._dag_lock:
                        dag_pair = engine._dag_task_map.get(tid)
                    if dag_pair:
                        engine._on_dag_node_finished(dag_pair[0], dag_pair[1], "completed", result, "")
                self._send_json(res, 200 if res.get("ok") else 404)
                return

            if path == "/api/agent/send":
                from_ag = str(body.get("from_agent", "commander")).strip()
                to_ag = str(body.get("to_agent", "")).strip()
                subj = str(body.get("subject", "")).strip()
                btxt = str(body.get("body", "")).strip()
                tid = str(body.get("task_id", "")).strip()
                if not to_ag or not btxt:
                    self._send_json({"ok": False, "error": "to_agent and body are required"}, 400)
                    return
                dm = engine.store.send_agent_message(from_agent=from_ag, to_agent=to_ag, subject=subj, body=btxt, task_id=tid)
                subj_hdr = f"**Subject**: {subj}\n\n" if subj else ""
                engine.post_and_emit(from_ag, f"📨 **To `{to_ag}`** (Agent Bus)\n\n{subj_hdr}{btxt}", msg_type="agent_dm", task_id=tid, meta={"from_agent": from_ag, "to_agent": to_ag, "dm_id": dm["id"]})
                self._send_json({"ok": True, "message": dm})
                return

            if path == "/api/worktrees/inspect":
                res = wtm.inspect_worktree(str(body.get("worktree_path", "")))
                self._send_json(res, 200 if res.get("ok") else 400)
                return

            if path == "/api/worktrees/merge":
                res = wtm.merge_worktree(
                    repo_root=str(body.get("repo_root", "")),
                    worktree_path=str(body.get("worktree_path", "")),
                    branch=str(body.get("branch", "")),
                    remove_after=bool(body.get("remove_after", True)),
                )
                self._send_json(res, 200 if res.get("ok") else 400)
                return

            if path == "/api/worktrees/remove":
                res = wtm.remove_worktree(
                    repo_root=str(body.get("repo_root", "")),
                    worktree_path=str(body.get("worktree_path", "")),
                    branch=str(body.get("branch", "")),
                )
                self._send_json(res, 200 if res.get("ok") else 400)
                return

            if path == "/api/memory/save":
                title = str(body.get("title", "")).strip()
                content = str(body.get("content", "")).strip()
                if not title or not content:
                    self._send_json({"ok": False, "error": "title and content are required"}, 400)
                    return
                res = engine.mem.remember(title=title, content=content, tags=list(body.get("tags") or ["warroom"]), source_agent=str(body.get("source", "warroom")))
                self._send_json({"ok": True, **res})
                return

            self.send_error(HTTPStatus.NOT_FOUND)

    return WarRoomHandler


def run_server(host: str = HOST, port: int = DEFAULT_PORT) -> int:
    engine = WarRoomEngine()
    ThreadingHTTPServer.allow_reuse_address = True
    srv = ThreadingHTTPServer((host, port), make_handler(engine))
    print(f"AgentWarRoom running at http://{host}:{port} (local-only)", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down AgentWarRoom...", flush=True)
    finally:
        srv.server_close()
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="AgentWarRoom local HTTP/SSE server")
    parser.add_argument("--host", default=HOST)
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    args = parser.parse_args(argv)
    return run_server(args.host, args.port)


if __name__ == "__main__":
    sys.exit(main())
