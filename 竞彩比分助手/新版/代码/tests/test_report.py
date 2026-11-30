import sys
import unittest
from pathlib import Path

CODE_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CODE_DIR))

from jczq_pro.report import _metrics_table


class ReportTests(unittest.TestCase):
    def test_backtest_table_includes_calibrated_ensemble(self):
        summary = {"models": {"cal": {
            "coverage": 1.0, "n": 100, "logloss": 0.93, "brier": 0.28, "acc": 0.58,
        }}}

        html = _metrics_table(summary, compact=True)

        self.assertIn("校准集成", html)


if __name__ == "__main__":
    unittest.main()
