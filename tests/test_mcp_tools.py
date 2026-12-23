"""Protocol-level tests covering all 13 MCP tools and their required annotations."""

import io
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from agent_warroom import memory_server, orchestrator_server, worktree_manager as wtm


REQUIRED_HINTS = ("readOnlyHint", "destructiveHint", "idempotentHint", "openWorldHint")


def _run_mcp_session(runner, requests: list[dict]) -> list[dict]:
    stdin_buf = io.StringIO("\n".join(json.dumps(r) for r in requests) + "\n")
    stdout_buf = io.StringIO()
    with mock.patch("sys.stdin", stdin_buf), mock.patch("sys.stdout", stdout_buf):
        runner()
    return [json.loads(line) for line in stdout_buf.getvalue().splitlines() if line.strip()]


class TestMcpToolsAndAnnotations(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="awr_mcp_"))
        self._orig_home = os.environ.get("AGENT_WARROOM_HOME")
        os.environ["AGENT_WARROOM_HOME"] = str(self.tmp)

    def tearDown(self) -> None:
        if self._orig_home is None:
            os.environ.pop("AGENT_WARROOM_HOME", None)
        else:
            os.environ["AGENT_WARROOM_HOME"] = self._orig_home
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_all_13_mcp_tools_have_valid_boolean_annotations(self) -> None:
        all_tools = memory_server.MCP_TOOLS + orchestrator_server.MCP_TOOLS
        self.assertEqual(len(all_tools), 13)
        for tool in all_tools:
            ann = tool.get("annotations")
            self.assertIsInstance(ann, dict, f"{tool['name']} missing annotations")
            for hint in REQUIRED_HINTS:
                self.assertIn(hint, ann, f"{tool['name']} missing {hint}")
                self.assertIsInstance(ann[hint], bool, f"{tool['name']}.{hint} must be bool")

    def test_memory_mcp_tools_end_to_end(self) -> None:
        # Exercises: memory_get_core, memory_remember, memory_list, memory_search, memory_get, memory_delete
        reqs = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "memory_get_core", "arguments": {}}},
            {
                "jsonrpc": "2.0",
                "id": 4,
                "method": "tools/call",
                "params": {
                    "name": "memory_remember",
                    "arguments": {
                        "note_id": "mcp-test-note",
                        "title": "MCP Protocol Note",
                        "content": "Verified all 6 shared-memory MCP tools.",
                        "tags": ["mcp", "test"],
                        "source_agent": "unittest",
                    },
                },
            },
            {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "memory_list", "arguments": {}}},
            {"jsonrpc": "2.0", "id": 6, "method": "tools/call", "params": {"name": "memory_search", "arguments": {"query": "Protocol"}}},
            {"jsonrpc": "2.0", "id": 7, "method": "tools/call", "params": {"name": "memory_get", "arguments": {"note_id": "mcp-test-note"}}},
            {"jsonrpc": "2.0", "id": 8, "method": "tools/call", "params": {"name": "memory_delete", "arguments": {"note_id": "mcp-test-note"}}},
        ]
        resps = {r["id"]: r["result"] for r in _run_mcp_session(memory_server.run_mcp_stdio, reqs)}

        self.assertEqual(len(resps[2]["tools"]), 6)
        self.assertIn("Shared Core Profile", resps[3]["content"][0]["text"])
        self.assertEqual(json.loads(resps[4]["content"][0]["text"])["id"], "mcp-test-note")
        self.assertEqual(len(json.loads(resps[5]["content"][0]["text"])), 1)
        self.assertEqual(len(json.loads(resps[6]["content"][0]["text"])), 1)
        self.assertEqual(json.loads(resps[7]["content"][0]["text"])["title"], "MCP Protocol Note")
        self.assertTrue(json.loads(resps[8]["content"][0]["text"])["deleted"])

    def test_orchestrator_mcp_tools_end_to_end(self) -> None:
        # Exercises: orchestrator_roster, orchestrator_plan, orchestrator_task_complete,
        #            agent_send, agent_inbox, worktree_list, worktree_merge
        ho = orchestrator_server.create_handoff(agent="desktop-a", title="MCP Handoff", prompt="Test handoff")
        tid = ho["task_id"]

        # Create a small temp git repo + worktree to test worktree_list and worktree_merge via MCP
        repo = self.tmp / "demo_repo"
        repo.mkdir()
        subprocess.run(["git", "init"], cwd=str(repo), check=True, capture_output=True)
        subprocess.run(["git", "config", "user.email", "ci@example.com"], cwd=str(repo), check=True, capture_output=True)
        subprocess.run(["git", "config", "user.name", "CI"], cwd=str(repo), check=True, capture_output=True)
        (repo / "README.md").write_text("# Demo\n", encoding="utf-8")
        subprocess.run(["git", "add", "."], cwd=str(repo), check=True, capture_output=True)
        subprocess.run(["git", "commit", "-m", "init"], cwd=str(repo), check=True, capture_output=True)
        wt = wtm.create_worktree(repo, "T-MCP-1", "codex")
        self.assertTrue(wt["ok"])
        (Path(wt["worktree_path"]) / "hello.txt").write_text("from mcp test\n", encoding="utf-8")

        reqs = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "orchestrator_roster", "arguments": {}}},
            {
                "jsonrpc": "2.0",
                "id": 4,
                "method": "tools/call",
                "params": {"name": "orchestrator_plan", "arguments": {"goal": "Build feature", "subtasks": ["write python test"]}},
            },
            {
                "jsonrpc": "2.0",
                "id": 5,
                "method": "tools/call",
                "params": {"name": "orchestrator_task_complete", "arguments": {"task_id": tid, "result": "Done via MCP", "completed_by": "desktop-a"}},
            },
            {
                "jsonrpc": "2.0",
                "id": 6,
                "method": "tools/call",
                "params": {"name": "agent_send", "arguments": {"from_agent": "codex", "to_agent": "claude", "subject": "Ping", "body": "Ready for audit"}},
            },
            {
                "jsonrpc": "2.0",
                "id": 7,
                "method": "tools/call",
                "params": {"name": "agent_inbox", "arguments": {"agent": "claude", "unread_only": True, "mark_read": True}},
            },
            {
                "jsonrpc": "2.0",
                "id": 8,
                "method": "tools/call",
                "params": {"name": "worktree_list", "arguments": {"cwd": str(repo)}},
            },
            {
                "jsonrpc": "2.0",
                "id": 9,
                "method": "tools/call",
                "params": {
                    "name": "worktree_merge",
                    "arguments": {
                        "repo_root": wt["repo_root"],
                        "worktree_path": wt["worktree_path"],
                        "branch": wt["branch"],
                        "remove_after": True,
                    },
                },
            },
        ]
        resps = {r["id"]: r["result"] for r in _run_mcp_session(orchestrator_server.run_mcp_stdio, reqs)}

        self.assertEqual(len(resps[2]["tools"]), 7)
        self.assertIn("agents", json.loads(resps[3]["content"][0]["text"]))
        self.assertEqual(len(json.loads(resps[4]["content"][0]["text"])["assignments"]), 1)
        self.assertTrue(json.loads(resps[5]["content"][0]["text"])["ok"])
        self.assertTrue(json.loads(resps[6]["content"][0]["text"])["ok"])
        self.assertEqual(len(json.loads(resps[7]["content"][0]["text"])), 1)
        self.assertEqual(len(json.loads(resps[8]["content"][0]["text"])["agent_worktrees"]), 1)
        self.assertTrue(json.loads(resps[9]["content"][0]["text"])["ok"])
        self.assertTrue((repo / "hello.txt").is_file())


if __name__ == "__main__":
    unittest.main()
