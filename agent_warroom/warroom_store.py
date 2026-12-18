#!/usr/bin/env python3
"""SQLite WAL backing store for AgentWarRoom.

Persists unified chat history, live worker runs, token/cost usage ledger,
inter-agent peer messaging bus, and DAG pipeline runs.
"""

from __future__ import annotations

import datetime as dt
import json
import sqlite3
from pathlib import Path
from typing import Any

from .config import get_warroom_dir


def now_iso() -> str:
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


class WarRoomStore:
    def __init__(self, db_path: Path | None = None) -> None:
        self.db_path = db_path or (get_warroom_dir() / "warroom.db")
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=15.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        return conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    sender TEXT NOT NULL,
                    sender_name TEXT NOT NULL,
                    msg_type TEXT NOT NULL DEFAULT 'chat',
                    content TEXT NOT NULL,
                    task_id TEXT DEFAULT '',
                    meta_json TEXT DEFAULT '{}',
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_messages_created ON messages(created_at);

                CREATE TABLE IF NOT EXISTS agent_runs (
                    run_id TEXT PRIMARY KEY,
                    task_id TEXT NOT NULL,
                    agent TEXT NOT NULL,
                    status TEXT NOT NULL,
                    stage TEXT NOT NULL DEFAULT '',
                    progress_pct INTEGER NOT NULL DEFAULT 0,
                    cwd TEXT DEFAULT '',
                    mode TEXT DEFAULT 'readonly',
                    prompt TEXT DEFAULT '',
                    logs_json TEXT DEFAULT '[]',
                    result TEXT DEFAULT '',
                    error TEXT DEFAULT '',
                    started_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_runs_agent ON agent_runs(agent, updated_at);

                CREATE TABLE IF NOT EXISTS token_usage (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    task_id TEXT DEFAULT '',
                    agent TEXT NOT NULL,
                    model TEXT DEFAULT '',
                    input_tokens INTEGER NOT NULL DEFAULT 0,
                    cached_tokens INTEGER NOT NULL DEFAULT 0,
                    output_tokens INTEGER NOT NULL DEFAULT 0,
                    total_tokens INTEGER NOT NULL DEFAULT 0,
                    cost_usd REAL NOT NULL DEFAULT 0.0,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_usage_agent ON token_usage(agent, created_at);

                CREATE TABLE IF NOT EXISTS agent_messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    from_agent TEXT NOT NULL,
                    to_agent TEXT NOT NULL,
                    subject TEXT DEFAULT '',
                    body TEXT NOT NULL,
                    task_id TEXT DEFAULT '',
                    run_id TEXT DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'unread',
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_agent_msg_to ON agent_messages(to_agent, status, id);

                CREATE TABLE IF NOT EXISTS dag_runs (
                    run_id TEXT PRIMARY KEY,
                    goal TEXT NOT NULL,
                    cwd TEXT DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'running',
                    nodes_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_dag_updated ON dag_runs(updated_at);
                """
            )

    def post_message(
        self,
        sender: str,
        sender_name: str,
        content: str,
        msg_type: str = "chat",
        task_id: str = "",
        meta: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        ts = now_iso()
        meta_str = json.dumps(meta or {}, ensure_ascii=False)
        with self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO messages (sender, sender_name, msg_type, content, task_id, meta_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (sender, sender_name, msg_type, content, task_id, meta_str, ts),
            )
            mid = cur.lastrowid
        return {
            "id": mid,
            "sender": sender,
            "sender_name": sender_name,
            "msg_type": msg_type,
            "content": content,
            "task_id": task_id,
            "meta": meta or {},
            "created_at": ts,
        }

    def list_messages(self, limit: int = 120, after_id: int = 0) -> list[dict[str, Any]]:
        with self._connect() as conn:
            if after_id > 0:
                rows = conn.execute(
                    "SELECT * FROM messages WHERE id > ? ORDER BY id ASC LIMIT ?",
                    (after_id, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM (SELECT * FROM messages ORDER BY id DESC LIMIT ?) ORDER BY id ASC",
                    (limit,),
                ).fetchall()
        return [
            {
                "id": r["id"],
                "sender": r["sender"],
                "sender_name": r["sender_name"],
                "msg_type": r["msg_type"],
                "content": r["content"],
                "task_id": r["task_id"],
                "meta": json.loads(r["meta_json"] or "{}"),
                "created_at": r["created_at"],
            }
            for r in rows
        ]

    def upsert_run(
        self,
        run_id: str,
        task_id: str,
        agent: str,
        status: str,
        stage: str = "",
        progress_pct: int = 0,
        cwd: str = "",
        mode: str = "readonly",
        prompt: str = "",
        logs: list[dict[str, Any]] | None = None,
        result: str = "",
        error: str = "",
    ) -> dict[str, Any]:
        ts = now_iso()
        with self._connect() as conn:
            existing = conn.execute("SELECT started_at, logs_json FROM agent_runs WHERE run_id = ?", (run_id,)).fetchone()
            started = existing["started_at"] if existing else ts
            logs_str = (
                json.dumps(logs, ensure_ascii=False)
                if logs is not None
                else (existing["logs_json"] if existing else "[]")
            )
            conn.execute(
                """
                INSERT INTO agent_runs (run_id, task_id, agent, status, stage, progress_pct, cwd, mode, prompt, logs_json, result, error, started_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(run_id) DO UPDATE SET
                    agent=excluded.agent,
                    status=excluded.status,
                    stage=excluded.stage,
                    progress_pct=excluded.progress_pct,
                    logs_json=excluded.logs_json,
                    result=excluded.result,
                    error=excluded.error,
                    updated_at=excluded.updated_at
                """,
                (run_id, task_id, agent, status, stage, progress_pct, cwd, mode, prompt, logs_str, result, error, started, ts),
            )
        return self.get_run(run_id) or {}

    def append_run_log(self, run_id: str, stage: str, detail: str, progress_pct: int | None = None) -> dict[str, Any] | None:
        ts = dt.datetime.now().strftime("%H:%M:%S")
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM agent_runs WHERE run_id = ?", (run_id,)).fetchone()
            if not row:
                return None
            logs = json.loads(row["logs_json"] or "[]")
            logs.append({"time": ts, "stage": stage, "detail": detail[:300]})
            if len(logs) > 40:
                logs = logs[-40:]
            pct = progress_pct if progress_pct is not None else row["progress_pct"]
            conn.execute(
                "UPDATE agent_runs SET stage = ?, progress_pct = ?, logs_json = ?, updated_at = ? WHERE run_id = ?",
                (stage, pct, json.dumps(logs, ensure_ascii=False), now_iso(), run_id),
            )
        return self.get_run(run_id)

    def get_run(self, run_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            r = conn.execute("SELECT * FROM agent_runs WHERE run_id = ?", (run_id,)).fetchone()
        if not r:
            return None
        return {
            "run_id": r["run_id"],
            "task_id": r["task_id"],
            "agent": r["agent"],
            "status": r["status"],
            "stage": r["stage"],
            "progress_pct": r["progress_pct"],
            "cwd": r["cwd"],
            "mode": r["mode"],
            "prompt": r["prompt"],
            "logs": json.loads(r["logs_json"] or "[]"),
            "result": r["result"],
            "error": r["error"],
            "started_at": r["started_at"],
            "updated_at": r["updated_at"],
        }

    def list_runs(self, limit: int = 30) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM agent_runs ORDER BY updated_at DESC LIMIT ?", (limit,)).fetchall()
        return [
            {
                "run_id": r["run_id"],
                "task_id": r["task_id"],
                "agent": r["agent"],
                "status": r["status"],
                "stage": r["stage"],
                "progress_pct": r["progress_pct"],
                "cwd": r["cwd"],
                "mode": r["mode"],
                "prompt": r["prompt"],
                "logs": json.loads(r["logs_json"] or "[]"),
                "result": r["result"],
                "error": r["error"],
                "started_at": r["started_at"],
                "updated_at": r["updated_at"],
            }
            for r in rows
        ]

    def record_token_usage(
        self,
        task_id: str,
        agent: str,
        model: str = "",
        input_tokens: int = 0,
        cached_tokens: int = 0,
        output_tokens: int = 0,
        cost_usd: float = 0.0,
    ) -> dict[str, Any]:
        ts = now_iso()
        total = int(input_tokens) + int(output_tokens)
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO token_usage (task_id, agent, model, input_tokens, cached_tokens, output_tokens, total_tokens, cost_usd, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (task_id, agent, model, int(input_tokens), int(cached_tokens), int(output_tokens), total, float(cost_usd), ts),
            )
        return {
            "task_id": task_id,
            "agent": agent,
            "model": model,
            "input_tokens": int(input_tokens),
            "cached_tokens": int(cached_tokens),
            "output_tokens": int(output_tokens),
            "total_tokens": total,
            "cost_usd": float(cost_usd),
            "created_at": ts,
        }

    def summarize_usage_by_agent(self) -> dict[str, dict[str, Any]]:
        today = dt.datetime.now().strftime("%Y-%m-%d")
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT agent,
                       COUNT(*) AS calls,
                       COALESCE(SUM(input_tokens), 0) AS input_tokens,
                       COALESCE(SUM(cached_tokens), 0) AS cached_tokens,
                       COALESCE(SUM(output_tokens), 0) AS output_tokens,
                       COALESCE(SUM(total_tokens), 0) AS total_tokens,
                       COALESCE(SUM(cost_usd), 0.0) AS cost_usd,
                       COALESCE(SUM(CASE WHEN created_at LIKE ? THEN total_tokens ELSE 0 END), 0) AS today_tokens,
                       COALESCE(SUM(CASE WHEN created_at LIKE ? THEN cost_usd ELSE 0.0 END), 0.0) AS today_cost_usd
                FROM token_usage
                GROUP BY agent
                """,
                (f"{today}%", f"{today}%"),
            ).fetchall()
        return {r["agent"]: dict(r) for r in rows}

    def send_agent_message(
        self,
        from_agent: str,
        to_agent: str,
        body: str,
        subject: str = "",
        task_id: str = "",
        run_id: str = "",
    ) -> dict[str, Any]:
        ts = now_iso()
        with self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO agent_messages (from_agent, to_agent, subject, body, task_id, run_id, status, created_at)
                VALUES (?, ?, ?, ?, ?, ?, 'unread', ?)
                """,
                (from_agent, to_agent, subject.strip(), body.strip(), task_id, run_id, ts),
            )
            mid = cur.lastrowid
        return {
            "id": mid,
            "from_agent": from_agent,
            "to_agent": to_agent,
            "subject": subject.strip(),
            "body": body.strip(),
            "task_id": task_id,
            "run_id": run_id,
            "status": "unread",
            "created_at": ts,
        }

    def list_agent_inbox(self, agent: str, unread_only: bool = True, mark_read: bool = False, limit: int = 20) -> list[dict[str, Any]]:
        with self._connect() as conn:
            if unread_only:
                rows = conn.execute(
                    "SELECT * FROM agent_messages WHERE (to_agent = ? OR to_agent = 'all') AND status = 'unread' ORDER BY id ASC LIMIT ?",
                    (agent, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM agent_messages WHERE to_agent = ? OR to_agent = 'all' OR from_agent = ? ORDER BY id DESC LIMIT ?",
                    (agent, agent, limit),
                ).fetchall()
            items = [dict(r) for r in rows]
            if mark_read and items:
                ids = [r["id"] for r in items if r["to_agent"] == agent]
                if ids:
                    placeholders = ",".join("?" for _ in ids)
                    conn.execute(f"UPDATE agent_messages SET status = 'read' WHERE id IN ({placeholders})", ids)
        return items

    def save_dag_run(self, run_id: str, goal: str, cwd: str, status: str, nodes: list[dict[str, Any]]) -> dict[str, Any]:
        ts = now_iso()
        nodes_str = json.dumps(nodes, ensure_ascii=False)
        with self._connect() as conn:
            existing = conn.execute("SELECT created_at FROM dag_runs WHERE run_id = ?", (run_id,)).fetchone()
            created = existing["created_at"] if existing else ts
            conn.execute(
                """
                INSERT INTO dag_runs (run_id, goal, cwd, status, nodes_json, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(run_id) DO UPDATE SET
                    status=excluded.status,
                    nodes_json=excluded.nodes_json,
                    updated_at=excluded.updated_at
                """,
                (run_id, goal, cwd, status, nodes_str, created, ts),
            )
        return self.get_dag_run(run_id) or {}

    def get_dag_run(self, run_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            r = conn.execute("SELECT * FROM dag_runs WHERE run_id = ?", (run_id,)).fetchone()
        if not r:
            return None
        return {
            "run_id": r["run_id"],
            "goal": r["goal"],
            "cwd": r["cwd"],
            "status": r["status"],
            "nodes": json.loads(r["nodes_json"] or "[]"),
            "created_at": r["created_at"],
            "updated_at": r["updated_at"],
        }

    def list_dag_runs(self, limit: int = 15) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM dag_runs ORDER BY updated_at DESC LIMIT ?", (limit,)).fetchall()
        return [
            {
                "run_id": r["run_id"],
                "goal": r["goal"],
                "cwd": r["cwd"],
                "status": r["status"],
                "nodes": json.loads(r["nodes_json"] or "[]"),
                "created_at": r["created_at"],
                "updated_at": r["updated_at"],
            }
            for r in rows
        ]
