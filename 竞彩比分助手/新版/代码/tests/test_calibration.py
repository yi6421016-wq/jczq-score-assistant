import sys
import unittest
from pathlib import Path

CODE_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CODE_DIR))

from jczq_pro.backtest import calibrate_record, prediction_value
from jczq_pro.calibration import MarketCalibrator, handicap_probs
from jczq_pro.mathx import shin
from jczq_pro.models.base import ModelOutput


class MarketCalibrationTests(unittest.TestCase):
    def test_calibrator_trusts_market_when_raw_model_is_worse(self):
        cal = MarketCalibrator()
        for _ in range(100):
            cal.add("spf", [0.8, 0.1, 0.1], [0.5, 0.3, 0.2], 1)

        self.assertEqual(cal.alpha("spf"), 0.0)

    def test_calibrator_uses_raw_model_when_it_is_better(self):
        cal = MarketCalibrator()
        for _ in range(100):
            cal.add("spf", [0.8, 0.1, 0.1], [0.34, 0.33, 0.33], 0)

        self.assertGreaterEqual(cal.alpha("spf"), 0.4)

    def test_handicap_probabilities_apply_line_to_home_goals(self):
        matrix = {(1, 0): 0.2, (0, 1): 0.3, (1, 1): 0.5}

        self.assertEqual(handicap_probs(matrix, -1), [0.0, 0.2, 0.8])

    def test_record_without_history_falls_back_to_market(self):
        cal = MarketCalibrator()
        rec = {
            "result": 0, "probs": {"ens": [0.8, 0.1, 0.1], "market": [0.5, 0.3, 0.2]},
        }

        calibrate_record(rec, cal)

        self.assertEqual(rec["probs"]["cal"], [0.5, 0.3, 0.2])

    def test_prediction_value_uses_calibrated_probabilities_and_actual_odds(self):
        cal = MarketCalibrator()
        for _ in range(100):
            cal.add("spf", [0.8, 0.1, 0.1], [0.5, 0.3, 0.2], 1)
        m = {"odds": [2.0, 3.4, 3.8], "hc": {"h": -1, "odds": [1.8, 3.5, 4.2]}}
        out = ModelOutput(
            name="ens", available=True, probs=(0.8, 0.1, 0.1),
            matrix={(1, 0): 0.2, (0, 1): 0.3, (1, 1): 0.5},
        )

        value = prediction_value(m, {"ens": out}, cal)

        self.assertEqual(value["spf_probs"], list(shin(m["odds"])[0]))
        self.assertEqual(value["spf_odds"], [2.0, 3.4, 3.8])
        self.assertEqual(value["hc"], {"h": -1, "odds": [1.8, 3.5, 4.2]})


if __name__ == "__main__":
    unittest.main()
