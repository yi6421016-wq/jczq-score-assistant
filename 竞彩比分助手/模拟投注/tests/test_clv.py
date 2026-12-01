import json
import sys
import tempfile
import unittest
from pathlib import Path

SIM_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SIM_DIR))

import clv


def snap(ts, odds, no="周一001", kickoff="2026-12-01 20:00", hc_odds=None):
    return {
        "captured_at": ts,
        "source": "500.com",
        "matches": [{
            "no": no,
            "fid": "9001",
            "home": "A",
            "away": "B",
            "kickoff": kickoff,
            "spf_odds": odds,
            "handicap": {"line": -0.5, "odds": hc_odds} if hc_odds else None,
        }],
    }


class ClvTests(unittest.TestCase):
    def test_bet_above_closing_line_has_positive_clv(self):
        snaps = [
            snap("2026-12-01 09:00:00", [2.00, 3.40, 3.60]),
            snap("2026-12-01 15:00:00", [1.90, 3.50, 3.80]),
            snap("2026-12-01 19:00:00", [1.80, 3.60, 4.00]),
        ]
        bet = {"id": "M1", "day": "2026-12-01", "play": "胜平负", "odds": 2.10,
               "legs": [{"no": "周一001", "match": "A-B", "play": "胜平负",
                         "pick": "主胜", "odds": 2.10}]}

        result = clv.compute_clv([bet], snaps)

        self.assertEqual(result["n"], 1)
        row = result["bets"][0]
        self.assertAlmostEqual(row["open_odds"], 2.00)
        self.assertAlmostEqual(row["close_odds"], 1.80)
        self.assertAlmostEqual(row["clv"], 2.10 / 1.80 - 1)
        self.assertTrue(row["beat_close"])
        self.assertAlmostEqual(row["drift"], -0.20)

    def test_bet_below_closing_line_has_negative_clv(self):
        snaps = [snap("2026-12-01 19:00:00", [1.80, 3.60, 4.00])]
        bet = {"id": "M2", "day": "2026-12-01", "play": "胜平负", "odds": 1.70,
               "legs": [{"no": "周一001", "match": "A-B", "play": "胜平负",
                         "pick": "主胜", "odds": 1.70}]}

        result = clv.compute_clv([bet], snaps)

        self.assertLess(result["bets"][0]["clv"], 0)
        self.assertFalse(result["bets"][0]["beat_close"])

    def test_handicap_uses_handicap_odds(self):
        snaps = [
            snap("2026-12-01 10:00:00", [2.00, 3.40, 3.60], hc_odds=[1.95, 3.30, 3.70]),
            snap("2026-12-01 19:00:00", [1.80, 3.60, 4.00], hc_odds=[1.85, 3.40, 3.90]),
        ]
        bet = {"id": "M3", "day": "2026-12-01", "play": "让球", "odds": 1.95,
               "legs": [{"no": "周一001", "match": "A-B", "play": "让球",
                         "pick": "让胜", "line": -0.5, "odds": 1.95}]}

        result = clv.compute_clv([bet], snaps)

        self.assertAlmostEqual(result["bets"][0]["close_odds"], 1.85)
        self.assertAlmostEqual(result["bets"][0]["clv"], 1.95 / 1.85 - 1)

    def test_missing_pre_kickoff_snapshot_is_skipped(self):
        snaps = [snap("2026-12-01 21:00:00", [1.80, 3.60, 4.00])]
        bet = {"id": "M4", "day": "2026-12-01", "play": "胜平负", "odds": 2.00,
               "legs": [{"no": "周一001", "match": "A-B", "play": "胜平负",
                         "pick": "主胜", "odds": 2.00}]}

        result = clv.compute_clv([bet], snaps)

        self.assertEqual(result["n"], 0)
        self.assertEqual(result["skipped"][0]["reason"], "缺少赛前收盘快照")

    def test_unsupported_play_is_skipped(self):
        snaps = [snap("2026-12-01 19:00:00", [1.80, 3.60, 4.00])]
        bet = {"id": "M5", "day": "2026-12-01", "play": "总进球", "odds": 3.00,
               "legs": [{"no": "周一001", "match": "A-B", "play": "总进球",
                         "pick": "3球", "odds": 3.00}]}

        result = clv.compute_clv([bet], snaps)

        self.assertEqual(result["n"], 0)
        self.assertIn("暂不支持", result["skipped"][0]["reason"])

    def test_same_match_number_on_another_week_is_not_matched(self):
        snaps = [snap("2026-11-29 19:00:00", [1.80, 3.60, 4.00], no="周日019",
                      kickoff="2026-11-29 20:00")]
        bet = {"id": "M8", "day": "2026-11-08", "play": "胜平负", "odds": 2.00,
               "legs": [{"no": "周日019", "match": "A-B", "play": "胜平负",
                         "pick": "主胜", "odds": 2.00}]}

        result = clv.compute_clv([bet], snaps)

        self.assertEqual(result["n"], 0)
        self.assertIn("缺少赛前收盘快照", result["skipped"][0]["reason"])

    def test_summary_marks_small_sample_as_insufficient(self):
        snaps = [snap("2026-12-01 19:00:00", [1.80, 3.60, 4.00])]
        bet = {"id": "M6", "day": "2026-12-01", "play": "胜平负", "odds": 2.00,
               "legs": [{"no": "周一001", "match": "A-B", "play": "胜平负",
                         "pick": "主胜", "odds": 2.00}]}

        result = clv.compute_clv([bet], snaps)

        self.assertFalse(result["sample_enough"])
        self.assertEqual(result["summary"]["n"], 1)
        self.assertGreater(result["summary"]["positive_share"], 0.99)


class ClvReportTests(unittest.TestCase):
    def test_report_writes_json_and_html_with_sample_warning(self):
        snaps = [snap("2026-12-01 19:00:00", [1.80, 3.60, 4.00])]
        bet = {"id": "M7", "day": "2026-12-01", "play": "胜平负", "odds": 2.00,
               "legs": [{"no": "周一001", "match": "A-B", "play": "胜平负",
                         "pick": "主胜", "odds": 2.00}]}
        result = clv.compute_clv([bet], snaps)

        with tempfile.TemporaryDirectory() as tmp:
            paths = clv.write_report(result, Path(tmp))

            data = json.loads(Path(paths["json"]).read_text(encoding="utf-8"))
            html = Path(paths["html"]).read_text(encoding="utf-8")

        self.assertEqual(data["summary"]["n"], 1)
        self.assertIn("样本不足", html)
        self.assertIn("主胜", html)


if __name__ == "__main__":
    unittest.main()
