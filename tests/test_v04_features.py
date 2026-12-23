"""Tests for v0.4.0 features: declarative CLI adapters, screenshot uploads, plan approval, and audit report export."""

import base64
import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

from agent_warroom.memory_server import MemoryStore
from agent_warroom.server import WarRoomEngine, build_adapter_command, make_handler
from agent_warroom.warroom_store import WarRoomStore


class TestV04Features(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="awr_v04_"))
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

    def test_declarative_cli_adapter_builder(self) -> None:
        spec_arg = {
            "command_template": ["{cli}", "-p", "{prompt}", "--model", "{model}"],
            "default_model": "gemini-2.5-pro",
            "input_mode": "arg",
        }
        cmd, stdin_data = build_adapter_command("gemini", spec_arg, "/usr/bin/gemini", "/repo", "readonly", "hello")
        self.assertEqual(cmd, ["/usr/bin/gemini", "-p", "hello", "--model", "gemini-2.5-pro"])
        self.assertIsNone(stdin_data)

        spec_stdin = {
            "command_template": ["{cli}", "run", "{model}"],
            "default_model": "qwen2.5-coder:7b",
            "input_mode": "stdin",
        }
        cmd2, stdin_data2 = build_adapter_command("ollama", spec_stdin, "ollama", "/repo", "readonly", "explain code")
        self.assertEqual(cmd2, ["ollama", "run", "qwen2.5-coder:7b"])
        self.assertEqual(stdin_data2, "explain code")

    def test_screenshot_upload_and_serving(self) -> None:
        # 1x1 transparent PNG bytes
        png_bytes = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAjCB0C8AAAAASUVORK5CYII=")
        data_url = "data:image/png;base64," + base64.b64encode(png_bytes).decode("ascii")
        up = self._post("/api/upload", {"filename": "shot.png", "mime_type": "image/png", "data_base64": data_url})
        self.assertTrue(up["ok"])
        self.assertTrue(up["url"].startswith("/uploads/"))
        self.assertTrue(Path(up["path"]).is_file())

        with urllib.request.urlopen(f"{self.base}{up['url']}", timeout=5) as resp:
            self.assertEqual(resp.status, 200)
            self.assertEqual(resp.read(), png_bytes)

    def test_audit_report_export_and_plan_approval(self) -> None:
        plan_res = self._post("/api/plan/execute", {
            "goal": "Audit and summarize",
            "items": [
                {"id": "step1", "agent": "desktop-a", "prompt": "Check logs", "depends_on": []},
                {"id": "step2", "agent": "desktop-b", "prompt": "Write report", "depends_on": ["step1"]},
            ],
        })
        self.assertTrue(plan_res["ok"])
        self.assertIn("dag_id", plan_res)

        with urllib.request.urlopen(f"{self.base}/api/export/report", timeout=5) as resp:
            self.assertEqual(resp.status, 200)
            md = resp.read().decode("utf-8")
        self.assertIn("# AgentWarRoom Collaboration Audit Report", md)
        self.assertIn("Audit and summarize", md)
        self.assertIn("step1", md)

    def test_server_json_manifest_valid(self) -> None:
        manifest = Path(__file__).resolve().parent.parent / "server.json"
        data = json.loads(manifest.read_text(encoding="utf-8"))
        self.assertEqual(data["name"], "io.github.mengguoying1/agent-warroom")
        self.assertEqual(data["version"], "0.4.2")
        self.assertEqual(data["packages"][0]["registryType"], "pypi")

    def test_desktop_app_manifest_and_icons(self) -> None:
        with urllib.request.urlopen(f"{self.base}/manifest.json", timeout=5) as resp:
            self.assertEqual(resp.status, 200)
            m = json.loads(resp.read().decode("utf-8"))
        self.assertEqual(m["display"], "standalone")
        for ep in ("/favicon.ico", "/warroom-icon.png"):
            with urllib.request.urlopen(f"{self.base}{ep}", timeout=5) as resp:
                self.assertEqual(resp.status, 200)
                self.assertGreater(len(resp.read()), 100)


if __name__ == "__main__":
    unittest.main()
