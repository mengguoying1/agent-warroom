import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from agent_warroom import worktree_manager as wtm


class TestWorktreeManager(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="awr_wt_"))
        subprocess.run(["git", "init"], cwd=str(self.tmp), check=True, capture_output=True)
        subprocess.run(["git", "config", "user.email", "ci@example.com"], cwd=str(self.tmp), check=True, capture_output=True)
        subprocess.run(["git", "config", "user.name", "CI"], cwd=str(self.tmp), check=True, capture_output=True)
        (self.tmp / "README.md").write_text("# Test\n", encoding="utf-8")
        subprocess.run(["git", "add", "."], cwd=str(self.tmp), check=True, capture_output=True)
        subprocess.run(["git", "commit", "-m", "initial"], cwd=str(self.tmp), check=True, capture_output=True)

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_parallel_worktrees_and_merge(self) -> None:
        wt1 = wtm.create_worktree(self.tmp, "T-001", "codex")
        wt2 = wtm.create_worktree(self.tmp, "T-002", "claude")
        self.assertTrue(wt1["ok"])
        self.assertTrue(wt2["ok"])
        self.assertNotEqual(wt1["branch"], wt2["branch"])

        (Path(wt1["worktree_path"]) / "a.txt").write_text("alpha\n", encoding="utf-8")
        (Path(wt2["worktree_path"]) / "b.txt").write_text("beta\n", encoding="utf-8")

        insp = wtm.inspect_worktree(wt1["worktree_path"])
        self.assertTrue(insp["ok"])
        self.assertEqual(insp["changed_count"], 1)

        listed = wtm.list_worktrees(self.tmp)
        self.assertTrue(listed["ok"])
        self.assertEqual(len(listed["agent_worktrees"]), 2)

        m1 = wtm.merge_worktree(repo_root=wt1["repo_root"], worktree_path=wt1["worktree_path"], branch=wt1["branch"], remove_after=True)
        m2 = wtm.merge_worktree(repo_root=wt2["repo_root"], worktree_path=wt2["worktree_path"], branch=wt2["branch"], remove_after=True)
        self.assertTrue(m1["ok"] and m1["cleaned"])
        self.assertTrue(m2["ok"] and m2["cleaned"])
        self.assertTrue((self.tmp / "a.txt").is_file())
        self.assertTrue((self.tmp / "b.txt").is_file())

    def test_merge_conflict_aborts_cleanly(self) -> None:
        wt1 = wtm.create_worktree(self.tmp, "T-C1", "codex")
        wt2 = wtm.create_worktree(self.tmp, "T-C2", "claude")
        (Path(wt1["worktree_path"]) / "README.md").write_text("Line from codex\n", encoding="utf-8")
        (Path(wt2["worktree_path"]) / "README.md").write_text("Line from claude\n", encoding="utf-8")

        m1 = wtm.merge_worktree(repo_root=wt1["repo_root"], worktree_path=wt1["worktree_path"], branch=wt1["branch"], remove_after=True)
        self.assertTrue(m1["ok"])

        m2 = wtm.merge_worktree(repo_root=wt2["repo_root"], worktree_path=wt2["worktree_path"], branch=wt2["branch"], remove_after=False)
        self.assertFalse(m2["ok"])
        self.assertTrue(m2.get("conflict"))


if __name__ == "__main__":
    unittest.main()
