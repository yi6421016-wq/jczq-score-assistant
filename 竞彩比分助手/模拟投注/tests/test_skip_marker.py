import argparse
import json
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

SIM_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SIM_DIR))

import simbank

TODAY = datetime.now().strftime("%Y-%m-%d")


def wdl(no, probs, odds, single=True):
    return {"no": no, "home": no, "away": "客", "kickoff": "2099-12-01 20:00",
            "odds": odds, "probs": probs, "single": single}


class SkipReasonTests(unittest.TestCase):
    def test_probability_shortfall_is_reported_with_numbers(self):
        m = wdl("周一001", [0.50, 0.30, 0.20], [1.90, 3.50, 5.00])
        diag = {}

        self.assertIsNone(simbank.best_ticket(
            next(t for t in simbank.TICKETS if t["id"] == "N1"), [m], set(), diag=diag))
        reason = simbank.skip_reason(
            next(t for t in simbank.TICKETS if t["id"] == "N1"), diag)

        self.assertIn("50.0%", reason)
        self.assertIn("55%", reason)

    def test_ev_floor_shortfall_is_reported_with_numbers(self):
        m = wdl("周一001", [0.60, 0.22, 0.18], [1.42, 4.50, 7.00])
        spec = next(t for t in simbank.TICKETS if t["id"] == "N1")
        diag = {}

        self.assertIsNone(simbank.best_ticket(spec, [m], set(), diag=diag))
        reason = simbank.skip_reason(spec, diag)

        self.assertIn("期望", reason)
        self.assertIn("-10%", reason)

    def test_no_usable_market_is_reported(self):
        spec = next(t for t in simbank.TICKETS if t["id"] == "H2")
        diag = {}

        self.assertIsNone(simbank.best_ticket(spec, [wdl("周一001", [0.5, 0.3, 0.2],
                                                         [1.9, 3.5, 5.0])], set(), diag=diag))
        reason = simbank.skip_reason(spec, diag)

        self.assertIn("没有", reason)


class PlanSkipRecordingTests(unittest.TestCase):
    def test_partial_skip_is_written_to_plan(self):
        good = wdl("周一001", [0.60, 0.22, 0.18], [1.55, 4.50, 7.00])
        args = argparse.Namespace(day=TODAY, force=False, backfill=False, no_refresh=True)
        with tempfile.TemporaryDirectory() as tmp, \
                patch.object(simbank, "SIM", Path(tmp)), \
                patch.object(simbank, "load_ledger", return_value=[]), \
                patch.object(simbank, "save_ledger") as save, \
                patch.object(simbank, "build_pool", return_value=([good], "测试")), \
                patch.object(simbank, "cmd_report"):
            rc = simbank.cmd_plan(args)
            plan = json.loads((Path(tmp) / ("方案_%s.json" % TODAY)).read_text(encoding="utf-8"))

        self.assertEqual(rc, 0)
        self.assertEqual(len(plan["bets"]), 1)
        ids = [s["id"] for s in plan["skipped"]]
        self.assertEqual(ids, ["H1", "H2", "N2"])
        for s in plan["skipped"]:
            self.assertTrue(s["reason"])
        save.assert_called_once()

    def test_all_skipped_plan_marks_normal_filter(self):
        weak = wdl("周一001", [0.50, 0.30, 0.20], [1.90, 3.50, 5.00])
        args = argparse.Namespace(day=TODAY, force=False, backfill=False, no_refresh=True)
        with tempfile.TemporaryDirectory() as tmp, \
                patch.object(simbank, "SIM", Path(tmp)), \
                patch.object(simbank, "load_ledger", return_value=[]), \
                patch.object(simbank, "build_pool", return_value=([weak], "测试")), \
                patch.object(simbank, "cmd_report"):
            rc = simbank.cmd_plan(args)
            plan = json.loads((Path(tmp) / ("方案_%s.json" % TODAY)).read_text(encoding="utf-8"))

        self.assertEqual(rc, 0)
        self.assertEqual(plan["status"], "no_bet")
        self.assertEqual(plan["bets"], [])
        self.assertEqual(len(plan["skipped"]), 4)
        self.assertIn("正常过滤", plan["reason"])

    def test_existing_bets_refresh_skipped_reasons(self):
        bet = {
            "id": "M%s-N1" % TODAY.replace("-", ""), "day": TODAY, "play": "胜平负",
            "status": "待结算", "legs": [{"no": "周一001", "play": "胜平负"}],
        }
        weak = wdl("周一001", [0.50, 0.30, 0.20], [1.90, 3.50, 5.00])
        args = argparse.Namespace(day=TODAY, force=False, backfill=False, no_refresh=True)
        with tempfile.TemporaryDirectory() as tmp, \
                patch.object(simbank, "SIM", Path(tmp)), \
                patch.object(simbank, "load_ledger", return_value=[bet]), \
                patch.object(simbank, "build_pool", return_value=([weak], "测试")), \
                patch.object(simbank, "cmd_report"):
            (Path(tmp) / ("方案_%s.json" % TODAY)).write_text(
                json.dumps({"day": TODAY, "status": "bet", "bets": [bet]},
                           ensure_ascii=False), encoding="utf-8")
            rc = simbank.cmd_plan(args)
            plan = json.loads((Path(tmp) / ("方案_%s.json" % TODAY)).read_text(encoding="utf-8"))

        self.assertEqual(rc, 0)
        self.assertEqual([s["id"] for s in plan["skipped"]], ["H1", "H2", "N2"])
        self.assertTrue(all(s["reason"] for s in plan["skipped"]))

    def test_audit_keeps_skipped_reasons(self):
        bet = {
            "id": "M20261201-N1", "day": TODAY, "play": "胜平负",
            "status": "待结算", "legs": [{"no": "周一001", "play": "胜平负"}],
        }
        skipped = [{"id": "H2", "play": "半全场", "reason": "最高把握 22.6%，低于门槛 45%"}]
        with tempfile.TemporaryDirectory() as tmp, \
                patch.object(simbank, "SIM", Path(tmp)), \
                patch.object(simbank, "load_ledger", return_value=[bet]), \
                patch.object(simbank.SE, "load_eligibility",
                             return_value=[{"no": "周一001", "single": False}]), \
                patch.object(simbank, "save_ledger"), \
                patch.object(simbank, "cmd_report"):
            (Path(tmp) / ("方案_%s.json" % TODAY)).write_text(
                json.dumps({"day": TODAY, "status": "bet", "bets": [bet],
                            "source": "测试", "skipped": skipped}, ensure_ascii=False),
                encoding="utf-8")
            rc = simbank.cmd_audit(argparse.Namespace(day=TODAY, quiet=True))
            plan = json.loads((Path(tmp) / ("方案_%s.json" % TODAY)).read_text(encoding="utf-8"))

        self.assertEqual(rc, 0)
        self.assertEqual(plan["skipped"], skipped)


class ReportMarkerTests(unittest.TestCase):
    def test_report_shows_no_bet_marker_with_reasons(self):
        skipped = [{"id": "N2", "play": "总进球",
                    "reason": "最高把握 23.4%，低于门槛 24%"}]
        with tempfile.TemporaryDirectory() as tmp, \
                patch.object(simbank, "LEDGER", Path(tmp) / "台账.json"), \
                patch.object(simbank, "HTML", Path(tmp) / "战绩.html"), \
                patch.object(simbank, "CSV_OUT", Path(tmp) / "明细.csv"), \
                patch.object(simbank, "STATUS", Path(tmp) / "状态.json"), \
                patch.object(simbank, "SIM", Path(tmp)):
            (Path(tmp) / ("方案_%s.json" % TODAY)).write_text(
                json.dumps({"day": TODAY, "status": "no_bet", "bets": [],
                            "reason": "今日各票型均未过门槛（正常过滤，非系统故障）",
                            "skipped": skipped}, ensure_ascii=False), encoding="utf-8")
            with patch.object(simbank, "load_ledger", return_value=[]):
                simbank.cmd_report(argparse.Namespace(quiet=True))
            html = (Path(tmp) / "战绩.html").read_text(encoding="utf-8")

        self.assertIn("今日无合格票", html)
        self.assertIn("正常过滤", html)
        self.assertIn("23.4%", html)
        self.assertNotIn("今天还没有出票", html)

    def test_report_lists_skips_next_to_bets(self):
        bet = {
            "id": "M%s-H1" % TODAY.replace("-", ""), "day": TODAY,
            "created": TODAY + " 10:00:00", "bucket": "高赔", "play": "比分",
            "type": "单关", "odds": 6.0, "p": 0.114, "stake": 20.0, "ev": -0.318,
            "status": "待结算", "payout": 0.0, "settled": "",
            "legs": [{"no": "周一001", "match": "A-B", "play": "比分", "pick": "2-0",
                      "p": 0.114, "odds": 6.0, "score": "", "hit": None}],
        }
        skipped = [{"id": "N1", "play": "胜平负",
                    "reason": "没有开售单关的可用场次"}]
        with tempfile.TemporaryDirectory() as tmp, \
                patch.object(simbank, "LEDGER", Path(tmp) / "台账.json"), \
                patch.object(simbank, "HTML", Path(tmp) / "战绩.html"), \
                patch.object(simbank, "CSV_OUT", Path(tmp) / "明细.csv"), \
                patch.object(simbank, "STATUS", Path(tmp) / "状态.json"), \
                patch.object(simbank, "SIM", Path(tmp)):
            (Path(tmp) / ("方案_%s.json" % TODAY)).write_text(
                json.dumps({"day": TODAY, "status": "bet", "bets": [bet],
                            "skipped": skipped}, ensure_ascii=False), encoding="utf-8")
            with patch.object(simbank, "load_ledger", return_value=[bet]):
                simbank.cmd_report(argparse.Namespace(quiet=True))
            html = (Path(tmp) / "战绩.html").read_text(encoding="utf-8")

        self.assertIn("今日跳过", html)
        self.assertIn("N1", html)
        self.assertIn("没有开售单关的可用场次", html)


if __name__ == "__main__":
    unittest.main()
