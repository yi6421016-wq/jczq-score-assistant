import sys
import unittest
from pathlib import Path

SIM_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SIM_DIR))

from value_strategy import kelly_stake, select_value_bets


class ValueStrategyTests(unittest.TestCase):
    def test_negative_edge_produces_no_bet(self):
        pool = [{
            "no": "周六001", "home": "A", "away": "B",
            "kickoff": "2026-11-01 20:00", "league": "英超",
            "spf_probs": [0.4, 0.3, 0.3], "spf_odds": [1.5, 2.0, 2.5],
            "hc": None,
        }]

        self.assertEqual(select_value_bets(pool, bankroll=1000.0, min_edge=0.05), [])

    def test_stake_is_capped_and_respects_daily_limit(self):
        stake = kelly_stake(edge=0.2, odds=3.0, bankroll=1000.0,
                            daily_remaining=5.0, max_ticket=10.0)

        self.assertEqual(stake, 5.0)

    def test_non_wdl_or_handicap_market_is_never_auto_selected(self):
        pool = [{
            "no": "周六001", "home": "A", "away": "B",
            "kickoff": "2026-11-01 20:00", "league": "英超",
            "spf_probs": [0.1, 0.1, 0.1], "spf_odds": [10.0, 10.0, 10.0],
            "single": True, "hc": None, "total_goals_probs": [0.9] + [0.01] * 7,
            "total_goals_odds": {"0": 1.1},
        }]

        bets = select_value_bets(pool, bankroll=1000.0, min_edge=0.01)

        self.assertEqual(bets, [])

    def test_unknown_or_false_single_flag_rejects_positive_edge(self):
        for flag in (None, False):
            pool = [{
                "no": "周六001", "home": "A", "away": "B",
                "kickoff": "2026-11-01 20:00", "league": "英超",
                "spf_probs": [0.7, 0.2, 0.1], "spf_odds": [2.0, 4.0, 8.0],
                "single": flag,
                "hc": {"h": -1, "single": flag, "odds": [1.8, 3.5, 4.2]},
                "hc_probs": [0.7, 0.2, 0.1],
            }]

            self.assertEqual(select_value_bets(pool, bankroll=1000.0, min_edge=0.05), [])

    def test_handicap_requires_its_own_single_flag(self):
        pool = [{
            "no": "周六001", "home": "A", "away": "B",
            "kickoff": "2026-11-01 20:00", "league": "英超",
            "spf_probs": [0.1, 0.1, 0.1], "spf_odds": [10.0, 10.0, 10.0],
            "single": False,
            "hc": {"h": -1, "single": True, "odds": [1.8, 3.5, 4.2]},
            "hc_probs": [0.7, 0.2, 0.1],
        }]

        bets = select_value_bets(pool, bankroll=1000.0, min_edge=0.05)

        self.assertEqual(len(bets), 1)
        self.assertEqual(bets[0]["play"], "让球")


if __name__ == "__main__":
    unittest.main()
