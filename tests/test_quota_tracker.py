"""Tests for native local subscription & API quota detection."""

import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path

from agent_warroom import quota_tracker as qt
from agent_warroom.warroom_store import WarRoomStore


class TestQuotaTracker(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="awr_qt_"))
        self._orig_home = os.environ.get("AGENT_WARROOM_HOME")
        os.environ["AGENT_WARROOM_HOME"] = str(self.tmp / "hub")

    def tearDown(self) -> None:
        if self._orig_home is None:
            os.environ.pop("AGENT_WARROOM_HOME", None)
        else:
            os.environ["AGENT_WARROOM_HOME"] = self._orig_home
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_native_codex_and_antigravity_quota_detection(self) -> None:
        fake_home = self.tmp / "fake_home"
        # Mock Codex session JSONL with native rate_limits
        codex_sess = fake_home / ".codex" / "sessions" / "2026" / "12"
        codex_sess.mkdir(parents=True)
        (codex_sess / "rollout-1.jsonl").write_text(
            json.dumps({
                "type": "event_msg",
                "payload": {
                    "rate_limits": {
                        "plan_type": "plus",
                        "primary": {"used_percent": 25.0, "window_minutes": 43200, "resets_at": 1800000000},
                    }
                },
            }) + "\n",
            encoding="utf-8",
        )

        # Mock Antigravity v2 token archive
        ag_dir = fake_home / ".gemini" / "antigravity"
        ag_dir.mkdir(parents=True)
        (ag_dir / "token_usage_archive_v2.json").write_text(
            json.dumps({
                "planStatus": {
                    "tierName": "Pro Tier",
                    "effectivePromptCredits": {"available": 420, "monthly": 50000},
                },
                "costEstimateCurrentMonth": {"pricedCostUSD": 12.5, "pricedTokens": 1500000, "unpricedTokens": 0},
            }),
            encoding="utf-8",
        )

        store = WarRoomStore(db_path=self.tmp / "hub" / "warroom" / "warroom.db")
        res = qt.get_all_quotas(store=store, agent_ids=["commander", "codex", "claude", "ollama"], home_dir=fake_home)
        agents = res["agents"]

        self.assertEqual(agents["codex"]["pct_remaining"], 75.0)
        self.assertIn("75% left", agents["codex"]["primary_text"])
        self.assertEqual(agents["codex"]["billing_type"], "ChatGPT Plus")

        self.assertIn("Pro Tier", agents["commander"]["primary_text"])
        self.assertIn("420 credits", agents["commander"]["primary_text"])

        self.assertEqual(agents["ollama"]["pct_remaining"], 100.0)


if __name__ == "__main__":
    unittest.main()
