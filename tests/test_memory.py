import shutil
import tempfile
import unittest
from pathlib import Path

from agent_warroom.memory_server import MemoryStore


class TestMemoryStore(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="awr_mem_"))
        self.store = MemoryStore(memory_dir=self.tmp)

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_remember_search_english_and_cjk(self) -> None:
        rec = self.store.remember(
            title="Worktree Isolation Architecture",
            content="Parallel agents edit isolated git worktree branches. 支持中文全文检索测试。",
            tags=["architecture", "git"],
            source_agent="codex",
        )
        self.assertTrue(Path(rec["file_path"]).is_file())

        en_hits = self.store.search("isolated worktree")
        self.assertEqual(len(en_hits), 1)
        self.assertEqual(en_hits[0]["id"], rec["id"])

        zh_hits = self.store.search("中文全文检索")
        self.assertEqual(len(zh_hits), 1)

        self.assertTrue(self.store.delete_note(rec["id"]))
        self.assertEqual(self.store.list_notes(), [])


if __name__ == "__main__":
    unittest.main()
