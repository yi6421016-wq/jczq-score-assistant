import sys
import unittest
from pathlib import Path

CODE_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CODE_DIR))

from jczq_pro import recommend as R


def matrix():
    # 2 球最可能（0.30），1/3 球各 0.20
    return {"1-1": 0.30, "1-0": 0.20, "0-1": 0.20, "2-0": 0.15, "0-2": 0.15}


class GoalsSingleAnswer(unittest.TestCase):
    def test_only_best_tier_is_kept(self):
        g = R._goals(matrix())
        self.assertEqual({"best", "p"}, set(g.keys()))
        self.assertEqual(2, g["best"])
        self.assertAlmostEqual(0.60, g["p"], places=6)

    def test_empty_matrix_returns_none(self):
        self.assertIsNone(R._goals({}))
        self.assertIsNone(R._goals(None))


class CardShowsOneAnswer(unittest.TestCase):
    def setUp(self):
        self.row = {
            "no": "周四001", "league": "英超", "home": "阿森纳", "away": "切尔西",
            "kickoff": "2026-12-04 04:00",
            "x2": "主胜", "x2_p": 0.62, "x2_odds": 1.55,
            "score": "2-1", "score_p": 0.093, "score_odds": 8.5,
            "goals": {"best": 3, "p": 0.21}, "goals_odds": [3, 3.4],
            "hf": {"pick": "胜胜", "p": 0.34, "raw": "3-3"}, "hf_odds": 2.1,
        }

    def test_no_alternative_score_and_no_band(self):
        html = R._card(self.row, 1)
        self.assertNotIn("备选", html)
        self.assertNotIn("区间", html)
        self.assertIn("3 球", html)
        self.assertNotIn("2–4", html)

    def test_four_plays_each_once(self):
        html = R._card(self.row, 1)
        for label in ("胜平负", "比分", "总进球", "半全场"):
            self.assertEqual(1, html.count('class="lb">%s<' % label), label)


if __name__ == "__main__":
    unittest.main()
