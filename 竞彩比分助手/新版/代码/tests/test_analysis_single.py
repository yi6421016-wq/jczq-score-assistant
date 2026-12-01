"""当日全解析：每场每玩法只给一个答案，不再摆多模型对照与 Top-N 候选。"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

CODE_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CODE_DIR))

from jczq_pro import analysis

DAY = "2026-12-01"

SNAP = {
    "result": {
        "cutoff": "2026-12-01 11:00",
        "market_score_share": 0.30,
        "matches": [{
            "no": "周三001", "league": "英超", "home": "曼城", "away": "切尔西",
            "kickoff": "2026-12-01 20:00",
            "odds": [1.55, 4.10, 5.60],
            "market": [0.60, 0.24, 0.16],
            "models": {
                "ens": {"available": True, "probs": [0.62, 0.23, 0.15], "pick": "主胜",
                        "meta": {"weights": {"dc": 0.4, "elo": 0.25, "xg": 0.15, "ml": 0.2}}},
                "dc": {"available": True, "probs": [0.60, 0.25, 0.15], "pick": "主胜"},
                "elo": {"available": True, "probs": [0.58, 0.26, 0.16], "pick": "主胜"},
                "xg": {"available": False, "note": "样本不足"},
                "ml": {"available": True, "probs": [0.59, 0.25, 0.16], "pick": "主胜"},
            },
            "score_top": {
                "ens": [["1-0", 0.14], ["2-1", 0.10], ["1-1", 0.09],
                        ["2-0", 0.08], ["0-0", 0.07]],
                "mkt_score": [["2-1", 0.11], ["1-0", 0.10], ["3-1", 0.08]],
            },
            "ens_matrix": {"1-0": 0.14, "0-0": 0.09, "1-1": 0.12,
                           "2-0": 0.10, "2-1": 0.08, "1-2": 0.05},
        }],
    }
}

LEGACY = {
    "matches": [{
        "no": "周三001", "fid": "1001",
        "odds": [1.55, 4.10, 5.60],
        "bf_odds": {"1:0": 7.2, "2-1": 9.5, "1:1": 8.0},
        "jq_odds": {"1": 4.6, "2": 3.5, "3": 3.6},
        "bq_odds": [4.2, 3.1, 6.0, 12.0, 8.5, 5.4, 21.0, 15.0, 9.0],
        "hf": [0.32, 0.10, 0.11, 0.05, 0.14, 0.09, 0.03, 0.06, 0.08],
    }]
}


class AnalysisSingleTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        (self.tmp / "数据").mkdir()
        (self.tmp / "pro").mkdir()
        (self.tmp / "pro" / f"预测_{DAY}.json").write_text(
            json.dumps(SNAP, ensure_ascii=False), encoding="utf-8")
        (self.tmp / "数据" / f"{DAY}.json").write_text(
            json.dumps(LEGACY, ensure_ascii=False), encoding="utf-8")
        self._old = (analysis.PRO_DATA, analysis.DATA_DIR)
        analysis.PRO_DATA = self.tmp / "pro"
        analysis.DATA_DIR = self.tmp / "数据"
        self.data = analysis.collect(DAY)
        self.m = self.data["matches"][0]
        self.block = analysis._match_html(self.m, 1)

    def tearDown(self):
        analysis.PRO_DATA, analysis.DATA_DIR = self._old

    def test_goals_answer_is_single_tier(self):
        self.assertEqual(self.m["goals"]["best"], 2)
        self.assertNotIn("lo", self.m["goals"])
        self.assertNotIn("hi", self.m["goals"])
        self.assertNotIn("cov", self.m["goals"])

    def test_match_block_has_no_secondary_score(self):
        self.assertIn("1-0", self.block)
        self.assertNotIn("2-1", self.block)

    def test_match_block_has_no_model_roster(self):
        for name in ("Dixon-Coles", "Elo", "机器学习", "四模型", "集成权重"):
            self.assertNotIn(name, self.block)

    def test_match_block_has_no_band_or_runner_up_wording(self):
        for word in ("推荐区间", "区间覆盖", "次选", "二三位", "±1", "1–3 球"):
            self.assertNotIn(word, self.block)

    def test_hf_answer_is_single(self):
        self.assertIn("胜胜", self.block)
        self.assertNotIn("平平", self.block)

    def test_overview_shows_only_the_answer(self):
        row = analysis._overview(self.data)
        self.assertIn("1-0", row)
        self.assertNotIn("2-1", row)
        self.assertNotIn("1–3 球", row)

    def test_page_does_not_advertise_four_models(self):
        page = analysis.render(self.data)
        self.assertNotIn("四模型 + 市场比分盘", page)


if __name__ == "__main__":
    unittest.main()
