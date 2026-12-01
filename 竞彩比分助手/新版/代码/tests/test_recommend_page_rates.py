"""今日推荐页面：只给四个答案 + 历史实际命中率，不再出现区间与备选口径。"""
import sys
import unittest
from pathlib import Path

CODE_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CODE_DIR))

from jczq_pro import recommend

DATA = {
    "generated_at": "2026-12-01 12:00:00",
    "rule": {"rank": "按胜平负首选概率从高到低取前 5 场", "x2": "x", "score": "x",
             "goals": "x", "hf": "x"},
    "top": None,
    "rows": [],
}
HITS = {"plays": [{"play": "胜平负", "hit": 94, "n": 139, "rate": 94 / 139},
                  {"play": "比分", "hit": 13, "n": 139, "rate": 13 / 139},
                  {"play": "总进球", "hit": 31, "n": 139, "rate": 31 / 139},
                  {"play": "半全场", "hit": 59, "n": 139, "rate": 59 / 139}],
        "days": ["2026-11-30"], "n_settled": 139}


class RecommendPageTests(unittest.TestCase):
    def setUp(self):
        self.page = recommend.render("2026-12-01", DATA, None, HITS)

    def test_shows_actual_hit_rates(self):
        self.assertIn("实际命中率", self.page)
        self.assertIn("139", self.page)
        self.assertIn("67.6%", self.page)
        self.assertIn("9.4%", self.page)

    def test_no_band_or_share_wording(self):
        for word in ("±1", "区间", "备选", "15%"):
            self.assertNotIn(word, self.page)

    def test_missing_history_is_stated(self):
        page = recommend.render("2026-12-01", DATA, None,
                                {"plays": [], "days": [], "n_settled": 0})
        self.assertIn("暂无已结算推荐", page)


if __name__ == "__main__":
    unittest.main()
