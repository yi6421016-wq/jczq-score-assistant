import datetime as dt
import sys
import unittest
from pathlib import Path

CODE_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CODE_DIR))

from jczq_pro.backtest import _record
from jczq_pro.data.store import _from_cn
from jczq_pro.models.base import ModelOutput


class HandicapDataTests(unittest.TestCase):
    def test_unified_match_preserves_handicap_odds(self):
        raw = {
            "no": "周六001", "league": "英超", "home": "A", "away": "B",
            "kickoff": "2026-11-01 20:00", "odds": [2.0, 3.4, 3.8],
            "hc": {"h": -1, "odds": [1.8, 3.5, 4.2]},
        }

        m = _from_cn("2026-11-01", raw, "sealed")

        self.assertEqual(m["hc"], {"h": -1, "odds": [1.8, 3.5, 4.2]})

    def test_record_contains_handicap_probabilities_and_result(self):
        m = {
            "date": "2026-11-01", "ts": dt.datetime(2026, 11, 1, 20, 0),
            "no": "周六001", "league": "英超", "home": "A", "away": "B",
            "home_key": "A", "away_key": "B", "odds": [2.0, 3.4, 3.8],
            "score": "1:0", "source": "sealed",
            "hc": {"h": -1, "odds": [1.8, 3.5, 4.2]},
        }
        out = ModelOutput(
            name="ens", available=True, probs=(0.5, 0.3, 0.2),
            matrix={(1, 0): 0.2, (0, 1): 0.3, (1, 1): 0.5},
        )

        rec = _record(m, {"ens": out})

        self.assertEqual(rec["no"], "周六001")
        self.assertEqual(rec["odds"], [2.0, 3.4, 3.8])
        self.assertEqual(rec["hc_line"], -1)
        self.assertEqual(rec["hc_result"], 1)
        self.assertEqual(rec["hc_probs"]["ens"], [0.0, 0.2, 0.8])


if __name__ == "__main__":
    unittest.main()
