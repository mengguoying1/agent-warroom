#!/usr/bin/env python3
"""Local Cross-Agent Shared Memory Server (MCP stdio + CLI).

Stores human-readable Markdown notes with YAML frontmatter under
``~/.agent-warroom/memory/notes/*.md`` and indexes them in SQLite FTS5
with CJK-friendly search fallback. Zero external dependencies.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sqlite3
import sys
from pathlib import Path
from typing import Any

from .config import get_memory_dir

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")


def now_iso() -> str:
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


def slugify(text: str) -> str:
    s = re.sub(r"[^A-Za-z0-9\u4e00-\u9fff]+", "-", (text or "").strip().lower()).strip("-")
    return s[:48] or "note"


def parse_frontmatter(raw: str) -> tuple[dict[str, Any], str]:
    if not raw.startswith("---"):
        return {}, raw
    parts = raw.split("---", 2)
    if len(parts) < 3:
        return {}, raw
    meta: dict[str, Any] = {}
    for line in parts[1].splitlines():
        if ":" not in line:
            continue
        k, v = line.split(":", 1)
        k = k.strip()
        v = v.strip()
        if v.startswith("[") and v.endswith("]"):
            meta[k] = [x.strip().strip("'\"") for x in v[1:-1].split(",") if x.strip()]
        else:
            meta[k] = v.strip("'\"")
    return meta, parts[2].lstrip("\r\n")


class MemoryStore:
    def __init__(self, memory_dir: Path | None = None) -> None:
        self.memory_dir = memory_dir or get_memory_dir()
        self.notes_dir = self.memory_dir / "notes"
        self.core_profile = self.memory_dir / "CORE_PROFILE.md"
        self.db_path = self.memory_dir / "memory.db"
        self.notes_dir.mkdir(parents=True, exist_ok=True)
        self._init_db()
        self.reindex_all()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=10.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        return conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS notes (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    tags TEXT DEFAULT '',
                    source_agent TEXT DEFAULT '',
                    updated_at TEXT NOT NULL,
                    body TEXT NOT NULL,
                    file_path TEXT NOT NULL
                );
                CREATE VIRTUAL TABLE IF NOT EXISTS notes_fts USING fts5(
                    id UNINDEXED, title, tags, body, tokenize='unicode61'
                );
                """
            )

    def get_core_profile(self) -> str:
        if self.core_profile.is_file():
            return self.core_profile.read_text(encoding="utf-8", errors="replace")
        return "# Shared Core Profile\n\nNo CORE_PROFILE.md configured yet."

    def reindex_all(self) -> int:
        count = 0
        with self._connect() as conn:
            conn.execute("DELETE FROM notes")
            conn.execute("DELETE FROM notes_fts")
            for md in sorted(self.notes_dir.glob("*.md")):
                raw = md.read_text(encoding="utf-8", errors="replace")
                meta, body = parse_frontmatter(raw)
                nid = str(meta.get("id") or md.stem)
                title = str(meta.get("title") or nid)
                tags_list = meta.get("tags") or []
                if isinstance(tags_list, str):
                    tags_list = [t.strip() for t in tags_list.split(",") if t.strip()]
                tags_str = ",".join(tags_list)
                source = str(meta.get("source_agent") or "unknown")
                updated = str(meta.get("updated_at") or now_iso())
                conn.execute(
                    "INSERT OR REPLACE INTO notes (id, title, tags, source_agent, updated_at, body, file_path) VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (nid, title, tags_str, source, updated, body, str(md)),
                )
                conn.execute(
                    "INSERT INTO notes_fts (id, title, tags, body) VALUES (?, ?, ?, ?)",
                    (nid, title, tags_str, body),
                )
                count += 1
        return count

    def remember(
        self,
        title: str,
        content: str,
        tags: list[str] | None = None,
        source_agent: str = "unknown",
        note_id: str | None = None,
    ) -> dict[str, Any]:
        nid = slugify(note_id or title)
        clean_tags = [t.strip() for t in (tags or []) if t.strip()]
        ts = now_iso()
        md_path = self.notes_dir / f"{nid}.md"
        fm = (
            f"---\n"
            f"id: {nid}\n"
            f"title: {title.strip()}\n"
            f"tags: [{', '.join(clean_tags)}]\n"
            f"source_agent: {source_agent}\n"
            f"updated_at: {ts}\n"
            f"---\n\n"
            f"{content.strip()}\n"
        )
        md_path.write_text(fm, encoding="utf-8")
        tags_str = ",".join(clean_tags)
        with self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO notes (id, title, tags, source_agent, updated_at, body, file_path) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (nid, title.strip(), tags_str, source_agent, ts, content.strip(), str(md_path)),
            )
            conn.execute("DELETE FROM notes_fts WHERE id = ?", (nid,))
            conn.execute(
                "INSERT INTO notes_fts (id, title, tags, body) VALUES (?, ?, ?, ?)",
                (nid, title.strip(), tags_str, content.strip()),
            )
        return {"id": nid, "title": title.strip(), "tags": clean_tags, "file_path": str(md_path), "updated_at": ts}

    def list_notes(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute("SELECT id, title, tags, source_agent, updated_at FROM notes ORDER BY updated_at DESC").fetchall()
        return [
            {
                "id": r["id"],
                "title": r["title"],
                "tags": [t for t in (r["tags"] or "").split(",") if t],
                "source_agent": r["source_agent"],
                "updated_at": r["updated_at"],
            }
            for r in rows
        ]

    def get_note(self, note_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            r = conn.execute("SELECT * FROM notes WHERE id = ?", (note_id,)).fetchone()
        if not r:
            return None
        return {
            "id": r["id"],
            "title": r["title"],
            "tags": [t for t in (r["tags"] or "").split(",") if t],
            "source_agent": r["source_agent"],
            "updated_at": r["updated_at"],
            "body": r["body"],
            "file_path": r["file_path"],
        }

    def delete_note(self, note_id: str) -> bool:
        note = self.get_note(note_id)
        if not note:
            return False
        p = Path(note["file_path"])
        if p.is_file():
            p.unlink()
        with self._connect() as conn:
            conn.execute("DELETE FROM notes WHERE id = ?", (note_id,))
            conn.execute("DELETE FROM notes_fts WHERE id = ?", (note_id,))
        return True

    def search(self, query: str, limit: int = 8) -> list[dict[str, Any]]:
        q = (query or "").strip()
        if not q:
            return self.list_notes()[:limit]
        results: list[dict[str, Any]] = []
        seen: set[str] = set()
        tokens = [t for t in re.split(r"[\s,;/]+", q) if t]
        with self._connect() as conn:
            # 1. FTS5 search
            fts_q = " OR ".join(f'"{t.replace(chr(34), "")}"' for t in tokens)
            try:
                rows = conn.execute(
                    """
                    SELECT n.id, n.title, n.tags, n.source_agent, n.updated_at, n.body
                    FROM notes_fts f
                    JOIN notes n ON n.id = f.id
                    WHERE notes_fts MATCH ?
                    ORDER BY rank LIMIT ?
                    """,
                    (fts_q, limit),
                ).fetchall()
                for r in rows:
                    seen.add(r["id"])
                    results.append(self._row_to_hit(r, q))
            except sqlite3.OperationalError:
                pass
            # 2. Substring fallback (crucial for CJK phrases)
            if len(results) < limit:
                like_pat = f"%{q}%"
                rows = conn.execute(
                    """
                    SELECT id, title, tags, source_agent, updated_at, body
                    FROM notes
                    WHERE title LIKE ? OR tags LIKE ? OR body LIKE ?
                    ORDER BY updated_at DESC LIMIT ?
                    """,
                    (like_pat, like_pat, like_pat, limit),
                ).fetchall()
                for r in rows:
                    if r["id"] not in seen:
                        seen.add(r["id"])
                        results.append(self._row_to_hit(r, q))
        return results[:limit]

    @staticmethod
    def _row_to_hit(r: sqlite3.Row, query: str) -> dict[str, Any]:
        body = r["body"] or ""
        idx = body.lower().find(query.lower())
        start = max(0, idx - 60) if idx >= 0 else 0
        snippet = body[start : start + 220].replace("\n", " ").strip()
        return {
            "id": r["id"],
            "title": r["title"],
            "tags": [t for t in (r["tags"] or "").split(",") if t],
            "source_agent": r["source_agent"],
            "updated_at": r["updated_at"],
            "snippet": snippet,
        }


# -------------------- Minimal MCP Stdio Server --------------------

MCP_TOOLS = [
    {
        "name": "memory_get_core",
        "description": "Read the shared cross-agent CORE_PROFILE.md.",
        "inputSchema": {"type": "object", "properties": {}},
        "annotations": {
            "readOnlyHint": True,
            "destructiveHint": False,
            "idempotentHint": True,
            "openWorldHint": False,
        },
    },
    {
        "name": "memory_search",
        "description": "Search shared cross-agent Markdown notes via SQLite FTS5 + CJK substring matching.",
        "inputSchema": {
            "type": "object",
            "properties": {"query": {"type": "string"}, "limit": {"type": "integer", "default": 8}},
            "required": ["query"],
        },
        "annotations": {
            "readOnlyHint": True,
            "destructiveHint": False,
            "idempotentHint": True,
            "openWorldHint": False,
        },
    },
    {
        "name": "memory_get",
        "description": "Read full content of a shared memory note by ID.",
        "inputSchema": {"type": "object", "properties": {"note_id": {"type": "string"}}, "required": ["note_id"]},
        "annotations": {
            "readOnlyHint": True,
            "destructiveHint": False,
            "idempotentHint": True,
            "openWorldHint": False,
        },
    },
    {
        "name": "memory_remember",
        "description": "Save or update a durable shared memory note accessible by all local agents.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "title": {"type": "string"},
                "content": {"type": "string"},
                "tags": {"type": "array", "items": {"type": "string"}},
                "source_agent": {"type": "string"},
                "note_id": {"type": "string"},
            },
            "required": ["title", "content"],
        },
        "annotations": {
            "readOnlyHint": False,
            "destructiveHint": False,
            "idempotentHint": True,
            "openWorldHint": False,
        },
    },
    {
        "name": "memory_list",
        "description": "List all shared memory notes.",
        "inputSchema": {"type": "object", "properties": {}},
        "annotations": {
            "readOnlyHint": True,
            "destructiveHint": False,
            "idempotentHint": True,
            "openWorldHint": False,
        },
    },
    {
        "name": "memory_delete",
        "description": "Delete a shared memory note by ID.",
        "inputSchema": {"type": "object", "properties": {"note_id": {"type": "string"}}, "required": ["note_id"]},
        "annotations": {
            "readOnlyHint": False,
            "destructiveHint": True,
            "idempotentHint": True,
            "openWorldHint": False,
        },
    },
]


def run_mcp_stdio(store: MemoryStore | None = None) -> None:
    st = store or MemoryStore()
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
                "serverInfo": {"name": "agent-warroom-memory", "version": "0.3.2"},
            }
        elif method == "notifications/initialized":
            continue
        elif method == "tools/list":
            res = {"tools": MCP_TOOLS}
        elif method == "tools/call":
            name = params.get("name", "")
            args = params.get("arguments") or {}
            if name == "memory_get_core":
                out: Any = st.get_core_profile()
            elif name == "memory_search":
                out = st.search(str(args.get("query", "")), int(args.get("limit", 8)))
            elif name == "memory_get":
                out = st.get_note(str(args.get("note_id", ""))) or {"error": "Not found"}
            elif name == "memory_remember":
                out = st.remember(
                    title=str(args.get("title", "")),
                    content=str(args.get("content", "")),
                    tags=list(args.get("tags") or []),
                    source_agent=str(args.get("source_agent", "mcp")),
                    note_id=args.get("note_id"),
                )
            elif name == "memory_list":
                out = st.list_notes()
            elif name == "memory_delete":
                out = {"deleted": st.delete_note(str(args.get("note_id", "")))}
            else:
                out = {"error": f"Unknown tool: {name}"}
            txt = out if isinstance(out, str) else json.dumps(out, ensure_ascii=False, indent=2)
            res = {"content": [{"type": "text", "text": txt}]}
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
    parser = argparse.ArgumentParser(description="AgentWarRoom Shared Memory (MCP stdio & CLI)")
    sub = parser.add_subparsers(dest="cmd")
    sub.add_parser("mcp", help="Run as MCP stdio server")
    p_cli = sub.add_parser("cli", help="CLI operations")
    csub = p_cli.add_subparsers(dest="action")
    csub.add_parser("list")
    p_s = csub.add_parser("search")
    p_s.add_argument("query")
    p_g = csub.add_parser("get")
    p_g.add_argument("note_id")
    p_r = csub.add_parser("remember")
    p_r.add_argument("--title", required=True)
    p_r.add_argument("--content", required=True)
    p_r.add_argument("--tags", default="")
    p_r.add_argument("--source", default="cli")

    args = parser.parse_args(argv)
    st = MemoryStore()
    if args.cmd in (None, "mcp"):
        run_mcp_stdio(st)
        return 0
    if args.cmd == "cli":
        if args.action == "list":
            print(json.dumps(st.list_notes(), ensure_ascii=False, indent=2))
        elif args.action == "search":
            print(json.dumps(st.search(args.query), ensure_ascii=False, indent=2))
        elif args.action == "get":
            print(json.dumps(st.get_note(args.note_id), ensure_ascii=False, indent=2))
        elif args.action == "remember":
            tags = [t.strip() for t in args.tags.split(",") if t.strip()]
            print(json.dumps(st.remember(args.title, args.content, tags=tags, source_agent=args.source), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
