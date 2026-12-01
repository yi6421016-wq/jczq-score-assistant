"""比分排行页：只保留每场一个比分答案，不列次选与 Top3/Top5 候选。"""
import sys
import unittest
from pathlib import Path

CODE_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CODE_DIR))

from jczq_pro import rank


def make_result():
    return {
        "date": "2026-12-01", "generated_at": "2026-12-01 12:00:00",
        "market_score_share": 0.30, "market_score_cover": 1,
        "matches": [{
            "no": "周三001", "league": "英超", "home": "曼城", "away": "切尔西",
            "kickoff": "2026-12-01 20:00",
            "models": {"ens": {"available": True, "pick": "主胜"}},
            "score_top": {
                "ens": [["1-0", 0.14], ["2-1", 0.10], ["1-1", 0.09],
                        ["2-0", 0.08], ["0-0", 0.07]],
                "mkt_score": [["1-1", 0.13], ["1-0", 0.11]],
            },
        }],
    }


class RankRowsTests(unittest.TestCase):
    def test_rows_keep_only_the_one_answer(self):
        rows = rank.build_rows(make_result())
        self.assertEqual(len(rows), 1)
        r = rows[0]
        self.assertEqual(r["score"], "1-0")
        self.assertEqual(r["mkt"], "1-1")
        self.assertTrue(r["same"])
        for gone in ("top1", "top2", "p2", "t3", "t5"):
            self.assertNotIn(gone, r)

    def test_rows_skip_unavailable_matches(self):
        res = make_result()
        res["matches"][0]["models"]["ens"]["available"] = False
        self.assertEqual(rank.build_rows(res), [])


class RankPageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = rank.render("2026-12-01", make_result())

    def test_no_candidate_lists(self):
        for word in ("次选", "Top3", "Top5", "data-t3", "data-t5", "data-p2"):
            self.assertNotIn(word, self.html)

    def test_single_answer_wording(self):
        self.assertIn("比分答案", self.html)
        self.assertIn("答案概率", self.html)
        self.assertNotIn("首选概率", self.html)

    def test_note_explains_single_answer(self):
        self.assertIn("只有一个答案", self.html)
        self.assertIn("不构成投注建议", self.html)

    def test_load_error_names_best_model(self):
        with self.assertRaises(RuntimeError) as ctx:
            rank._load("2099-01-01")
        self.assertIn("最优模型", str(ctx.exception))
        self.assertNotIn("四模型", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
