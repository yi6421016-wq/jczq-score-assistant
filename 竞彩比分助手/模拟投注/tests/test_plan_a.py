import json
import sys
import tempfile
import unittest
from pathlib import Path

SIM_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SIM_DIR))

from plan_a import build_plan, run_shadow


class PlanATests(unittest.TestCase):
    def test_no_positive_edge_produces_explicit_empty_plan(self):
        prediction = {"date": "2026-11-01", "matches": [{
            "no": "周六001", "home": "A", "away": "B", "league": "英超",
            "kickoff": "2026-11-01 20:00",
            "value": {"spf_probs": [0.4, 0.3, 0.3], "spf_odds": [1.5, 2.0, 2.5], "hc": None},
        }]}

        plan = build_plan(prediction, bankroll=1000.0)

        self.assertEqual(plan["status"], "no_bet")
        self.assertEqual(plan["bets"], [])
        self.assertEqual(plan["total_stake"], 0.0)

    def test_positive_edge_produces_capped_single_bet(self):
        prediction = {"date": "2026-11-01", "matches": [{
            "no": "周六001", "home": "A", "away": "B", "league": "英超",
            "kickoff": "2026-11-01 20:00",
            "value": {"spf_probs": [0.7, 0.2, 0.1], "spf_odds": [2.0, 4.0, 8.0],
                      "single": True, "hc": None},
        }]}

        plan = build_plan(prediction, bankroll=1000.0, min_edge=0.05,
                          daily_limit=50.0, max_ticket=10.0)

        self.assertEqual(plan["status"], "bet")
        self.assertEqual(len(plan["bets"]), 1)
        self.assertGreater(plan["bets"][0]["edge"], 0.05)
        self.assertLessEqual(plan["bets"][0]["stake"], 10.0)

    def test_shadow_plan_is_written_without_touching_simbank_ledger(self):
        prediction = {"date": "2026-11-01", "matches": []}
        with tempfile.TemporaryDirectory() as tmp:
            path = run_shadow("2026-11-01", output_dir=Path(tmp),
                              predictor=lambda day: prediction)

            plan = json.loads(path.read_text(encoding="utf-8"))

        self.assertEqual(plan["mode"], "shadow")
        self.assertEqual(plan["status"], "no_bet")
        self.assertEqual(path.name, "2026-11-01.json")


if __name__ == "__main__":
    unittest.main()
