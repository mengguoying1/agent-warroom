import json
import os
import shutil
import tempfile
import threading
import unittest
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

from agent_warroom.memory_server import MemoryStore
from agent_warroom.server import WarRoomEngine, make_handler
from agent_warroom.warroom_store import WarRoomStore


class TestServerAndBus(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="awr_srv_"))
        self._orig_home = os.environ.get("AGENT_WARROOM_HOME")
        os.environ["AGENT_WARROOM_HOME"] = str(self.tmp)

        store = WarRoomStore(db_path=self.tmp / "warroom" / "warroom.db")
        mem = MemoryStore(memory_dir=self.tmp / "memory")
        self.engine = WarRoomEngine(store=store, mem=mem, start_watcher=False)
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(self.engine))
        self.base = f"http://127.0.0.1:{self.srv.server_address[1]}"
        self.thread = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self) -> None:
        self.srv.shutdown()
        self.srv.server_close()
        if self._orig_home is None:
            os.environ.pop("AGENT_WARROOM_HOME", None)
        else:
            os.environ["AGENT_WARROOM_HOME"] = self._orig_home
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _post(self, path: str, payload: dict) -> dict:
        req = urllib.request.Request(
            f"{self.base}{path}",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=5) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def _get(self, path: str) -> dict:
        with urllib.request.urlopen(f"{self.base}{path}", timeout=5) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def test_agent_bus_and_dag_handoff_wakeup(self) -> None:
        # 1. Peer-to-peer Agent Bus
        dm = self._post("/api/agent/send", {
            "from_agent": "codex",
            "to_agent": "desktop-a",
            "subject": "Contract Ready",
            "body": "Schema v2 is locked.",
        })
        self.assertTrue(dm["ok"])
        inbox = self._get("/api/agent/inbox?agent=desktop-a&unread_only=1")
        self.assertEqual(len(inbox["messages"]), 1)
        self.assertEqual(inbox["messages"][0]["subject"], "Contract Ready")

        # 2. 2-step DAG with handoff auto-wakeup + upstream context forwarding
        dag = self._post("/api/dag/run", {
            "goal": "Draft then polish",
            "cwd": str(self.tmp),
            "nodes": [
                {"id": "step1", "agent": "desktop-a", "prompt": "Draft outline"},
                {"id": "step2", "agent": "desktop-b", "prompt": "Polish outline", "depends_on": ["step1"]},
            ],
        })
        self.assertTrue(dag["ok"])
        dag_id = dag["dag_id"]
        tid1 = dag["dag"]["nodes"][0]["task_id"]
        self.assertTrue(tid1)
        self.assertEqual(dag["dag"]["nodes"][1]["status"], "pending")

        # Complete step1 via handoff API -> step2 should wake up automatically!
        ho = self._post("/api/handoff/submit", {
            "task_id": tid1,
            "agent": "desktop-a",
            "result": "Outline v1: 3 concise chapters.",
        })
        self.assertTrue(ho["ok"])

        dags = self._get("/api/dag/list")["dag_runs"]
        cur = [d for d in dags if d["run_id"] == dag_id][0]
        self.assertEqual(cur["nodes"][0]["status"], "completed")
        self.assertEqual(cur["nodes"][1]["status"], "pending_handoff")
        tid2 = cur["nodes"][1]["task_id"]
        task2_md = (self.tmp / "orchestrator" / "tasks" / f"{tid2}.md").read_text(encoding="utf-8")
        self.assertIn("Outline v1: 3 concise chapters.", task2_md)


if __name__ == "__main__":
    unittest.main()
