import sys
import unittest
from pathlib import Path

SIM_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SIM_DIR))

import simbank


def spec(tid):
    return next(t for t in simbank.TICKETS if t["id"] == tid)


def wdl_match(no, probs, odds, single=True):
    return {"no": no, "home": no, "away": "客", "kickoff": "2026-12-01 20:00",
            "odds": odds, "probs": probs, "single": single}


def score_match(no, p, odds, single=True):
    return {"no": no, "home": no, "away": "客", "kickoff": "2026-12-01 20:00",
            "odds": [2.0, 3.0, 3.0], "probs": [0.4, 0.3, 0.3],
            "bf_odds": {"1:0": odds}, "same_score": "1-0", "same_score_p": p,
            "bf_single": single}


def hf_match(no, p, odds, single=True):
    return {"no": no, "home": no, "away": "客", "kickoff": "2026-12-01 20:00",
            "odds": [2.0, 3.0, 3.0], "probs": [0.4, 0.3, 0.3],
            "bq_odds": [2.0, odds, 2.0, 2.0, 2.0, 2.0, 2.0, 2.0, 2.0],
            "hf": [0.0625, p, 0.0625, 0.0625, 0.0625, 0.0625, 0.0625, 0.0625, 0.5 - p + 0.0625],
            "hf_pick": "3-1", "bq_single": single}


def jq_match(no, p, odds, single=True):
    return {"no": no, "home": no, "away": "客", "kickoff": "2026-12-01 20:00",
            "odds": [2.0, 3.0, 3.0], "probs": [0.4, 0.3, 0.3],
            "jq_odds": {"0": 2.0, "1": 2.0, "2": odds},
            "jq_model": [0.125, 0.125, p, 0.125, 0.125, 0.125, 0.125, 0.25 - p],
            "jq_single": single}


class HighHitSelectionTests(unittest.TestCase):
    def test_n1_prefers_higher_probability_over_higher_ev(self):
        a = wdl_match("周一001", [0.62, 0.20, 0.18], [1.50, 4.00, 6.00])
        b = wdl_match("周一002", [0.56, 0.24, 0.20], [1.90, 3.50, 5.00])

        picked = simbank.best_ticket(spec("N1"), [a, b], set())

        self.assertIsNotNone(picked)
        self.assertEqual(picked["legs"][0]["no"], "周一001")
        self.assertAlmostEqual(picked["p"], 0.62, places=4)

    def test_n1_rejects_ev_below_floor(self):
        m = wdl_match("周一001", [0.60, 0.22, 0.18], [1.45, 4.50, 7.00])

        self.assertIsNone(simbank.best_ticket(spec("N1"), [m], set()))

    def test_n1_accepts_ev_above_floor(self):
        m = wdl_match("周一001", [0.62, 0.20, 0.18], [1.50, 4.00, 6.00])

        self.assertIsNotNone(simbank.best_ticket(spec("N1"), [m], set()))

    def test_h2_rejects_ev_below_floor(self):
        m = hf_match("周一001", 0.50, 1.50)

        self.assertIsNone(simbank.best_ticket(spec("H2"), [m], set()))

    def test_h2_accepts_ev_above_floor(self):
        m = hf_match("周一001", 0.50, 1.80)

        self.assertIsNotNone(simbank.best_ticket(spec("H2"), [m], set()))

    def test_score_single_rejects_ev_below_floor(self):
        m = score_match("周一001", 0.10, 6.0)

        self.assertIsNone(simbank.best_ticket(spec("H1"), [m], set()))

    def test_score_single_accepts_ev_above_floor(self):
        m = score_match("周一001", 0.10, 7.0)

        picked = simbank.best_ticket(spec("H1"), [m], set())

        self.assertIsNotNone(picked)
        self.assertEqual(len(picked["legs"]), 1)

    def test_jq_rejects_ev_below_floor(self):
        m = jq_match("周一001", 0.25, 3.0)

        self.assertIsNone(simbank.best_ticket(spec("N2"), [m], set()))

    def test_jq_accepts_ev_above_floor(self):
        m = jq_match("周一001", 0.25, 3.5)

        self.assertIsNotNone(simbank.best_ticket(spec("N2"), [m], set()))


if __name__ == "__main__":
    unittest.main()
