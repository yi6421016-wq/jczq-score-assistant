"""日报：每场只给一个模型、四玩法各一个答案，回测口径只留最优模型。"""
import sys
import unittest
from pathlib import Path

CODE_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CODE_DIR))

from jczq_pro import report

MATCH = {
    "no": "周三001", "league": "英超", "home": "曼城", "away": "切尔西",
    "kickoff": "2026-12-01 20:00",
    "odds": [1.55, 4.10, 5.60],
    "market": [0.60, 0.24, 0.16],
    "models": {
        "ens": {"available": True, "probs": [0.62, 0.23, 0.15], "pick": "主胜"},
        "dc": {"available": True, "probs": [0.60, 0.25, 0.15], "pick": "主胜"},
        "elo": {"available": True, "probs": [0.58, 0.26, 0.16], "pick": "主胜"},
        "xg": {"available": False, "note": "射门样本不足"},
        "ml": {"available": True, "probs": [0.59, 0.25, 0.16], "pick": "主胜"},
    },
    "score_top": {"ens": [["1-0", 0.14], ["2-1", 0.10], ["1-1", 0.09]]},
    "score_share": 0.30,
    "ens_matrix": {"1-0": 0.14, "0-0": 0.09, "1-1": 0.12, "2-0": 0.10,
                   "2-1": 0.08, "1-2": 0.05},
    "notes": {"xg": "射门样本不足（主 0 / 客 8 场）"},
}

RESULT = {
    "date": "2026-12-01", "generated_at": "2026-12-01 12:00:00",
    "cutoff": "2026-12-01 11:00", "train_rows": 4341,
    "prior": {"dc": 0.5, "elo": 0.2, "xg": 0.1, "ml": 0.2},
    "matches": [MATCH],
}

SUMMARY = {
    "n_matches": 745, "from": "2026-10-01", "to": "2026-11-30",
    "models": {
        "ens": {"n": 745, "coverage": 1.0, "logloss": 0.9596, "brier": 0.60,
                "acc": 0.5705, "score_top1": 0.106},
        "dc": {"n": 745, "coverage": 1.0, "logloss": 0.9582, "brier": 0.60,
               "acc": 0.5584, "score_top1": 0.1141},
        "market": {"n": 745, "coverage": 1.0, "logloss": 0.9582, "brier": 0.60,
                   "acc": 0.5584},
    },
}

HITS = {"plays": [{"play": "胜平负", "hit": 94, "n": 139, "rate": 94 / 139},
                  {"play": "比分", "hit": 13, "n": 139, "rate": 13 / 139},
                  {"play": "总进球", "hit": 31, "n": 139, "rate": 31 / 139},
                  {"play": "半全场", "hit": 59, "n": 139, "rate": 59 / 139}],
        "days": ["2026-11-30"], "n_settled": 139}


class ReportSingleTests(unittest.TestCase):
    def test_match_block_gives_one_answer_per_play(self):
        html = report._match_block(MATCH)
        self.assertIn("1-0", html)
        self.assertNotIn("2-1", html)
        self.assertIn("主胜", html)
        self.assertIn("2 球", html)

    def test_match_block_drops_model_roster(self):
        html = report._match_block(MATCH)
        for name in ("Dixon-Coles", "Elo 评分", "机器学习", "四模型集成", "Top 5", "Top5"):
            self.assertNotIn(name, html)

    def test_daily_page_is_single_model(self):
        page = report.render_daily(RESULT, SUMMARY, HITS)
        self.assertNotIn("四模型", page)
        self.assertIn("最优模型", page)
        self.assertIn("67.6%", page)

    def test_daily_backtest_row_only_best_model(self):
        html = report._summary_metrics(SUMMARY)
        self.assertIn("最优模型", html)
        self.assertIn("市场去水", html)
        self.assertNotIn("Dixon-Coles", html)
        self.assertNotIn("Top3", html)

    def test_report_file_names_drop_model_count(self):
        self.assertIn("比分日报_", report.daily_name("2026-12-01"), "")
        self.assertNotIn("四模型", report.daily_name("2026-12-01"))
        self.assertNotIn("四模型", report.backtest_name("2026-12-01"))

    def test_backtest_metrics_table_single_score_answer(self):
        html = report._metrics_table(SUMMARY)
        for word in ("Top1", "Top3", "Top5"):
            self.assertNotIn(word, html)
        self.assertIn("比分答案命中", html)
        self.assertIn("10.60%", html)


if __name__ == "__main__":
    unittest.main()
