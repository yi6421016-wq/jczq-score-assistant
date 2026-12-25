import argparse
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

SIM_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SIM_DIR))

import simbank


class TicketSelectionTests(unittest.TestCase):
    def test_negative_ev_ticket_is_not_selected(self):
        pool = [{
            "no": "周六001",
            "home": "A",
            "away": "B",
            "kickoff": "2026-11-01 20:00",
            "odds": [1.5, 2.0, 2.5],
            "probs": [0.4, 0.3, 0.3],
            "single": True,
        }]
        spec = {"n": 1, "lo": 1.0, "hi": 100.0, "parts": [("胜平负", 0.0)]}

        self.assertIsNone(simbank.best_ticket(spec, pool, set()))

    def test_positive_ev_ticket_can_be_selected(self):
        pool = [{
            "no": "周六001",
            "home": "A",
            "away": "B",
            "kickoff": "2026-11-01 20:00",
            "odds": [1.5, 4.0, 6.0],
            "probs": [0.7, 0.2, 0.1],
            "single": True,
        }]
        spec = {"n": 1, "lo": 1.0, "hi": 100.0, "parts": [("胜平负", 0.0)]}

        picked = simbank.best_ticket(spec, pool, set())

        self.assertIsNotNone(picked)
        self.assertGreater(picked["ev"], 0.0)
    def test_no_eligible_market_writes_explicit_no_bet_plan(self):
        args = argparse.Namespace(day="2026-11-01", force=False, backfill=False, no_refresh=True)
        pool = [{
            "no": "周六001", "home": "A", "away": "B",
            "kickoff": "2099-11-01 20:00", "odds": [1.5, 4.0, 6.0],
            "probs": [0.7, 0.2, 0.1], "single": False,
        }]
        with tempfile.TemporaryDirectory() as tmp, \
                patch.object(simbank, "SIM", Path(tmp)), \
                patch.object(simbank, "load_ledger", return_value=[]), \
                patch.object(simbank, "build_pool", return_value=(pool, "测试")), \
                patch.object(simbank, "cmd_report"):
            rc = simbank.cmd_plan(args)
            plan = json.loads((Path(tmp) / "方案_2026-11-01.json").read_text(encoding="utf-8"))

        self.assertEqual(rc, 0)
        self.assertEqual(plan["status"], "no_bet")
        self.assertEqual(plan["bets"], [])

    def test_audit_command_voids_bet_and_updates_plan(self):
        bet = {
            "id": "M20261101-N1", "day": "2026-11-01", "play": "胜平负",
            "status": "待结算", "legs": [{"no": "周六001", "play": "胜平负"}],
        }
        with tempfile.TemporaryDirectory() as tmp, \
                patch.object(simbank, "SIM", Path(tmp)), \
                patch.object(simbank, "load_ledger", return_value=[bet]), \
                patch.object(simbank.SE, "load_eligibility", return_value=[{"no": "周六001", "single": False}]), \
                patch.object(simbank, "save_ledger") as save, \
                patch.object(simbank, "cmd_report"):
            rc = simbank.cmd_audit(argparse.Namespace(day="2026-11-01", quiet=True))
            plan = json.loads((Path(tmp) / "方案_2026-11-01.json").read_text(encoding="utf-8"))

        self.assertEqual(rc, 0)
        self.assertEqual(bet["status"], "作废")
        save.assert_called_once()
        self.assertEqual(plan["status"], "no_bet")
        self.assertEqual(plan["voided"][0]["id"], "M20261101-N1")

    def test_void_ticket_is_shown_as_void_not_pending(self):
        bet = {
            "id": "M20261101-N1", "day": "2026-11-01", "created": "2026-11-01 10:00:00",
            "bucket": "正常", "play": "胜平负", "type": "单关", "odds": 2.0, "p": 0.7,
            "stake": 30.0, "ev": 0.4, "status": "作废", "payout": 0.0, "settled": "",
            "void_reason": "非单关场次，不可单关出票：周六001 胜平负",
            "legs": [{"no": "周六001", "match": "A-B", "play": "胜平负", "pick": "主胜",
                      "p": 0.7, "odds": 2.0, "score": "", "hit": None}],
        }
        with tempfile.TemporaryDirectory() as tmp, \
                patch.object(simbank, "LEDGER", Path(tmp) / "台账.json"), \
                patch.object(simbank, "HTML", Path(tmp) / "战绩.html"), \
                patch.object(simbank, "CSV_OUT", Path(tmp) / "明细.csv"), \
                patch.object(simbank, "STATUS", Path(tmp) / "状态.json"), \
                patch.object(simbank, "SIM", Path(tmp)), \
                patch.object(simbank, "load_ledger", return_value=[bet]):
            simbank.cmd_report(argparse.Namespace(quiet=True))
            html = (Path(tmp) / "战绩.html").read_text(encoding="utf-8")
            csv_bytes = (Path(tmp) / "明细.csv").read_bytes()

        self.assertIn("作废", html)
        self.assertIn("非单关场次", html)
        self.assertNotIn('<span class="bd pend">待结算</span>', html)
        self.assertNotIn(b"\r\n", csv_bytes)
    def test_daily_summary_shows_pending_and_voided_amounts(self):
        base = {
            "id": "M20261101-N1", "day": "2026-11-01", "created": "2026-11-01 10:00:00",
            "bucket": "正常", "play": "胜平负", "type": "单关", "odds": 2.0, "p": 0.7,
            "stake": 20.0, "ev": 0.4, "status": "待结算", "payout": 0.0, "settled": "",
            "legs": [{"no": "周六001", "match": "A-B", "play": "胜平负", "pick": "主胜",
                      "p": 0.7, "odds": 2.0, "score": "", "hit": None}],
        }
        pending = dict(base)
        voided = dict(base, id="M20261101-N2", status="作废", stake=30.0,
                      void_reason="非单关场次，不可单关出票：周六001 胜平负")
        with tempfile.TemporaryDirectory() as tmp, \
                patch.object(simbank, "LEDGER", Path(tmp) / "台账.json"), \
                patch.object(simbank, "HTML", Path(tmp) / "战绩.html"), \
                patch.object(simbank, "CSV_OUT", Path(tmp) / "明细.csv"), \
                patch.object(simbank, "STATUS", Path(tmp) / "状态.json"), \
                patch.object(simbank, "SIM", Path(tmp)), \
                patch.object(simbank, "load_ledger", return_value=[pending, voided]):
            simbank.cmd_report(argparse.Namespace(quiet=True))
            html = (Path(tmp) / "战绩.html").read_text(encoding="utf-8")

        self.assertIn("20（待） / 作废 30", html)


if __name__ == "__main__":
    unittest.main()
