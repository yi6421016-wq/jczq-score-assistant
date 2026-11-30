import sys
import unittest
from pathlib import Path

CODE_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CODE_DIR))

from jczq_pro.backtest import prediction_value
from jczq_pro.calibration import MarketCalibrator
from jczq_pro.data.source_500 import parse_bf, parse_bqc, parse_jqs, parse_matches
from jczq_pro.data.store import _from_cn
from jczq_pro.models.base import ModelOutput


def wdl_row(no, single):
    marker = '<span class="ico-dg">单关</span>' if single else ''
    return f'''
<tr class="bet-tb-tr" data-matchnum="{no}">
<td><a class="team-l" title="主队">主队</a><a class="team-r" title="客队">客队</a></td>
<td class="td-rang">
<p class="itm-rangA1" title="不让球">{marker}0</p>
<p class="itm-rangA2" title="主队让1球">-1</p>
</td>
<td class="td-betbtn">
<div class="betbtn-row itm-rangB1"><p data-type="nspf" data-value="3" data-sp="2.0"></p><p data-type="nspf" data-value="1" data-sp="3.4"></p><p data-type="nspf" data-value="0" data-sp="3.8"></p></div>
<div class="betbtn-row itm-rangB2"><p data-type="spf" data-value="3" data-sp="1.8"></p><p data-type="spf" data-value="1" data-sp="3.5"></p><p data-type="spf" data-value="0" data-sp="4.2"></p></div>
</td></tr>'''


class SingleEligibilityTests(unittest.TestCase):
    def test_wdl_and_handicap_single_flags_are_parsed_separately(self):
        page = wdl_row("周六001", True) + wdl_row("周六002", False)

        rows = {m["no"]: m for m in parse_matches(page)}

        self.assertTrue(rows["周六001"]["single"])
        self.assertFalse(rows["周六001"]["hc"]["single"])
        self.assertFalse(rows["周六002"]["single"])

    def test_score_total_goals_and_half_full_pages_keep_single_flag(self):
        marker = '<span class="ico-dg" title="开售单关">单关</span>'
        bf_tags = "".join(
            f'<p data-type="bf" data-value="{i}:0" data-sp="{2.0 + i}"></p>'
            for i in range(20)
        )
        jq_tags = "".join(
            f'<p data-type="jqs" data-value="{i}" data-sp="{2.0 + i}"></p>'
            for i in range(8)
        )
        hf_values = ["3-3", "3-1", "3-0", "1-3", "1-1", "1-0", "0-3", "0-1", "0-0"]
        bq_tags = "".join(
            f'<p data-type="bqc" data-value="{value}" data-sp="{2.0 + i}"></p>'
            for i, value in enumerate(hf_values)
        )
        pages = {
            "bf": f'<tr class="bet-tb-tr" data-matchnum="周六001">{marker}{bf_tags}</tr>',
            "jq": f'<tr class="bet-tb-tr" data-matchnum="周六001">{marker}{jq_tags}</tr>',
            "bq": f'<tr class="bet-tb-tr" data-matchnum="周六001">{marker}{bq_tags}</tr>',
        }

        self.assertTrue(parse_bf(pages["bf"])["周六001"]["single"])
        self.assertTrue(parse_jqs(pages["jq"])["周六001"]["single"])
        self.assertTrue(parse_bqc(pages["bq"])["周六001"]["single"])

    def test_prediction_value_passes_single_flags_to_strategy(self):
        m = {
            "no": "周六001", "home": "A", "away": "B", "league": "英超",
            "odds": [2.0, 3.4, 3.8], "single": True,
            "hc": {"h": -1, "odds": [1.8, 3.5, 4.2], "single": False},
        }
        outs = {"ens": ModelOutput(
            name="ens", available=True, probs=(0.5, 0.3, 0.2),
            matrix={(1, 0): 0.5, (0, 0): 0.3, (0, 1): 0.2},
        )}

        value = prediction_value(m, outs, MarketCalibrator())

        self.assertTrue(value["single"])
        self.assertFalse(value["hc_single"])

    def test_unified_match_preserves_all_single_flags(self):
        raw = {
            "no": "周六001", "home": "A", "away": "B", "odds": [2.0, 3.4, 3.8],
            "single": True, "hc": {"h": -1, "odds": [1.8, 3.5, 4.2], "single": False},
            "bf_odds": {"1:0": 8.0}, "bf_single": True,
            "jq_odds": {str(i): 3.0 + i for i in range(8)}, "jq_single": True,
            "bq_odds": [4.0, 8.0, 12.0, 6.0, 5.0, 6.0, 15.0, 8.0, 3.0], "bq_single": False,
        }

        m = _from_cn("2026-11-01", raw, "sealed")

        self.assertTrue(m["single"])
        self.assertFalse(m["hc"]["single"])
        self.assertTrue(m["bf_single"])
        self.assertTrue(m["jq_single"])
        self.assertFalse(m["bq_single"])


if __name__ == "__main__":
    unittest.main()
