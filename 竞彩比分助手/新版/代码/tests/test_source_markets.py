import sys
import unittest
from pathlib import Path

CODE_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CODE_DIR))

from jczq_pro.config import HF_VALUES
from jczq_pro.data.source_500 import parse_bqc, parse_jqs
from jczq_pro.data.store import _from_cn


class SourceMarketTests(unittest.TestCase):
    def test_parse_total_goals_odds(self):
        tags = "".join(
            f'<p data-type="jqs" data-value="{i}" data-sp="{1.5 + i}"></p>'
            for i in range(8)
        )
        page = f'<tr class="bet-tb-tr" data-matchnum="周六001">{tags}</tr>'

        self.assertEqual(parse_jqs(page)["周六001"]["odds"], {i: 1.5 + i for i in range(8)})

    def test_parse_half_full_odds_in_fixed_order(self):
        tags = "".join(
            f'<p data-type="bqc" data-value="{v}" data-sp="{2.0 + i}"></p>'
            for i, v in enumerate(HF_VALUES)
        )
        page = f'<tr class="bet-tb-tr" data-matchnum="周六001">{tags}</tr>'

        self.assertEqual(parse_bqc(page)["周六001"]["odds"], [2.0 + i for i in range(9)])

    def test_unified_match_preserves_total_goals_and_half_full_odds(self):
        raw = {
            "no": "周六001", "home": "A", "away": "B", "odds": [2.0, 3.4, 3.8],
            "jq_odds": {str(i): 3.0 + i for i in range(6)},
            "bq_odds": [4.0, 8.0, 12.0, 6.0, 5.0, 6.0, 15.0, 8.0, 3.0],
        }

        m = _from_cn("2026-11-01", raw, "sealed")

        self.assertEqual(m["jq_odds"], raw["jq_odds"])
        self.assertEqual(m["bq_odds"], raw["bq_odds"])


if __name__ == "__main__":
    unittest.main()
