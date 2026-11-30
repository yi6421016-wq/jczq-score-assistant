import json
import sys
import tempfile
import unittest
from pathlib import Path

SIM_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SIM_DIR))

import jczq_app as J
import simbank
from single_eligibility import (
    apply_eligibility, audit_bets, eligibility_path, load_eligibility, save_eligibility,
)

def row(no, marker=""):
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


def market_match(**flags):
    m = {
        "no": "周六001", "home": "A", "away": "B",
        "kickoff": "2026-11-01 20:00", "league": "英超",
        "odds": [1.5, 4.0, 6.0], "probs": [0.7, 0.2, 0.1],
        "bf_odds": {"1:0": 6.0}, "same_score": "1-0", "same_score_p": 0.3,
        "jq_odds": {"1": 3.0}, "jq_model": [0.1, 0.4, 0.2, 0.1, 0.1, 0.05, 0.03, 0.02],
        "bq_odds": [4.0, 8.0, 12.0, 6.0, 5.0, 6.0, 15.0, 8.0, 3.0],
        "hf": [0.05, 0.35, 0.05, 0.05, 0.1, 0.1, 0.05, 0.1, 0.15],
        "hf_pick": "3-1",
    }
    m.update(flags)
    return m


class SingleEligibilityParsingTests(unittest.TestCase):
    def test_wdl_and_handicap_flags_are_independent(self):
        marker = '<span class="ico-dg" title="开售单关">单关</span>'

        rows = {m["no"]: m for m in J.parse_matches(row("周六001", marker) + row("周六002"))}

        self.assertTrue(rows["周六001"]["single"])
        self.assertFalse(rows["周六001"]["hc"]["single"])
        self.assertFalse(rows["周六002"]["single"])

    def test_other_market_parsers_keep_single_flag(self):
        marker = '<span class="ico-dg">单关</span>'
        bf = "".join(f'<p data-type="bf" data-value="{i}:0" data-sp="{2 + i}"></p>' for i in range(20))
        jq = "".join(f'<p data-type="jqs" data-value="{i}" data-sp="{2 + i}"></p>' for i in range(8))
        hf_values = ["3-3", "3-1", "3-0", "1-3", "1-1", "1-0", "0-3", "0-1", "0-0"]
        bq = "".join(f'<p data-type="bqc" data-value="{value}" data-sp="{2 + i}"></p>'
                     for i, value in enumerate(hf_values))
        pages = {
            "bf": f'<tr class="bet-tb-tr" data-matchnum="周六001">{marker}{bf}</tr>',
            "jq": f'<tr class="bet-tb-tr" data-matchnum="周六001">{marker}{jq}</tr>',
            "bq": f'<tr class="bet-tb-tr" data-matchnum="周六001">{marker}{bq}</tr>',
        }

        self.assertTrue(J.parse_bf(pages["bf"])["周六001"]["single"])
        self.assertTrue(J.parse_jqs(pages["jq"])["周六001"]["single"])
        self.assertTrue(J.parse_bqc(pages["bq"])["周六001"]["single"])


class SingleEligibilitySelectionTests(unittest.TestCase):
    def test_each_market_rejects_false_or_unknown_single_flag(self):
        fields = {"胜平负": "single", "比分": "bf_single", "总进球": "jq_single", "半全场": "bq_single"}
        for play, field in fields.items():
            for flag in (None, False):
                m = market_match(**{field: flag})
                self.assertEqual(simbank.options_for(play, m), [], (play, flag))

    def test_each_market_accepts_explicit_single_flag(self):
        fields = {"胜平负": "single", "比分": "bf_single", "总进球": "jq_single", "半全场": "bq_single"}
        for play, field in fields.items():
            m = market_match(**{field: True})
            self.assertTrue(simbank.options_for(play, m), play)

    def test_score_parlay_requires_single_flag_on_every_leg(self):
        spec = {"n": 2, "lo": 1.0, "hi": 1000.0, "parts": [("比分", 0.0), ("比分", 0.0)]}
        a = market_match(bf_single=True)
        b = market_match(no="周六002", bf_single=False)

        self.assertIsNone(simbank.best_ticket(spec, [a, b], set()))


class SingleEligibilityStoreTests(unittest.TestCase):
    def test_side_store_round_trip_and_apply(self):
        rows = [{"no": "周六001", "single": True, "hc_single": False,
                 "bf_single": True, "jq_single": None, "bq_single": True}]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            save_eligibility("2026-11-01", rows, root=root, captured_at="2026-11-01 10:00:00")
            loaded = load_eligibility("2026-11-01", root=root)
            pool = [{"no": "周六001", "hc": {"h": -1, "odds": [1.8, 3.5, 4.2]}}]
            apply_eligibility(pool, loaded)

            self.assertEqual(eligibility_path("2026-11-01", root=root).name, "2026-11-01.json")
            self.assertTrue(pool[0]["single"])
            self.assertFalse(pool[0]["hc"]["single"])
            self.assertTrue(pool[0]["bf_single"])
            self.assertIsNone(pool[0]["jq_single"])
            self.assertTrue(pool[0]["bq_single"])

    def test_pending_bet_is_voided_only_with_explicit_false(self):
        bets = [{
            "id": "M20261101-N1", "day": "2026-11-01", "play": "胜平负",
            "status": "待结算", "legs": [{"no": "周六001", "play": "胜平负"}],
        }, {
            "id": "M20261101-N2", "day": "2026-11-01", "play": "胜平负",
            "status": "待结算", "legs": [{"no": "周六002", "play": "胜平负"}],
        }]
        rows = [{"no": "周六001", "single": False}, {"no": "周六002", "single": None}]

        changed = audit_bets(bets, rows)

        self.assertEqual(changed, ["M20261101-N1"])
        self.assertEqual(bets[0]["status"], "作废")
        self.assertIn("单关", bets[0]["void_reason"])
        self.assertEqual(bets[1]["status"], "待结算")


if __name__ == "__main__":
    unittest.main()
