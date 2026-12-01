import shutil
import sys
import tempfile
import unittest
from pathlib import Path

SIM_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SIM_DIR))

import jczq_app

LOTTERY_SRC = SIM_DIR.parent / "彩票模拟"


def make_root(tmp):
    """复制一份彩票模块，写入两玩法各一期待开奖 5 注的台账。"""
    root = Path(tmp) / "彩票模拟"
    root.mkdir(parents=True)
    shutil.copy(LOTTERY_SRC / "lottery_sim.py", root)
    shutil.copy(LOTTERY_SRC / "彩票云端.py", root)
    shutil.copytree(LOTTERY_SRC / "games", root / "games")
    for gid, period, day in (("ssq", 26138, "2026-12-01"), ("dlt", 26138, "2026-12-02")):
        rt = root / "runtime" / gid
        (rt / "data").mkdir(parents=True)
        tickets = ([{"main": [1, 2, 3, 4, 5, 6], "sub": [7]}] * 5
                   if gid == "ssq" else
                   [{"main": [1, 2, 3, 4, 5], "sub": [6, 7]}] * 5)
        (rt / "data" / "ledger.json").write_text(
            '{"batches": [{"id": "%d-test", "target_period": %d, "target_date": "%s", '
            '"status": "pending", "strategy": "balanced", "created_at": "2026-12-01 15:48:55", '
            '"tickets": %s}]}' % (period, period, day, repr(tickets).replace("'", '"')),
            encoding="utf-8")
    return root


class LotteryTabTests(unittest.TestCase):
    def test_reads_both_games_from_a_module_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_root(tmp)
            data = jczq_app.lottery_summary(root)
        self.assertEqual(sorted(data), ["dlt", "ssq"])
        for gid, name in (("ssq", "双色球"), ("dlt", "大乐透")):
            self.assertEqual(data[gid]["name"], name)
            self.assertEqual(len(data[gid]["pending"]), 1)
            self.assertEqual(len(data[gid]["pending"][0]["tickets"]), 5)
            self.assertEqual(data[gid]["pending"][0]["period"], 26138)
            self.assertEqual(data[gid]["stats"]["settled"], 0)
            self.assertEqual(data[gid]["stats"]["pending_cost"], 10)

    def test_missing_module_returns_empty(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(jczq_app.lottery_summary(Path(tmp)), {})

    def test_root_lookup_prefers_the_app_data_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_root(tmp)
            self.assertEqual(jczq_app.lottery_root(root), root)
            self.assertIsNone(jczq_app.lottery_root(Path(tmp) / "不存在"))


if __name__ == "__main__":
    unittest.main()
