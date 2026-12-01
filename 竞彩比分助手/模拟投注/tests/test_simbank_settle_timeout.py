"""超 24 小时结算宽限规则：开球超 24 小时仍无赛果的注单直接按未开处理，不再无限挂待结算。"""
import argparse
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

SIM_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SIM_DIR))

import simbank


def _leg(no, pick, odds, play="比分", p=0.3):
    return {"no": no, "match": "%s 主队vs客队" % no, "play": play, "pick": pick,
            "code": pick.replace("-", ":"), "p": p, "odds": odds,
            "score": "", "hit": None}


def _match(no, kickoff, score="", wdl=None, jq=None, hf=None):
    return {"no": no, "home": "主队", "away": "客队", "kickoff": kickoff,
            "score": score, "wdl": wdl, "jq": jq, "hf": hf}


def _bet(day, legs, stake=20.0, odds=8.96, play="比分", btype="单关"):
    return {"id": "M%s-H1" % day.replace("-", ""), "day": day, "bucket": "高赔",
            "play": play, "type": btype, "stake": stake, "odds": odds,
            "p": 0.09, "status": "待结算", "legs": legs}


def _fake_app(days):
    return types.SimpleNamespace(load_day=lambda day: days.get(day))


class SettleTimeoutTests(unittest.TestCase):
    def _run_settle(self, bets, days):
        with tempfile.TemporaryDirectory() as tmp, \
                patch.dict(sys.modules, {"jczq_app": _fake_app(days)}), \
                patch.object(simbank, "SIM", Path(tmp)), \
                patch.object(simbank, "load_ledger", return_value=bets), \
                patch.object(simbank, "save_ledger") as save, \
                patch.object(simbank, "cmd_report"):
            rc = simbank.cmd_settle(argparse.Namespace(day=None, quiet=True))
        return rc, save

    def test_overdue_parlay_with_lost_leg_settles_as_lose(self):
        """有腿已判负、另一腿超 24 小时无赛果：如实按未中结算，不退本金。"""
        bet = _bet("2026-11-27", [_leg("周五004", "1-2", 3.2),
                                  _leg("周五006", "0-1", 2.8)], btype="2串1")
        days = {"2026-11-27": {"matches": [
            _match("周五004", "2026-11-28 03:00"),
            _match("周五006", "2026-11-28 21:30", score="0:0", wdl="平局"),
        ]}}

        _, save = self._run_settle([bet], days)

        save.assert_called_once()
        self.assertEqual(bet["status"], "未中")
        self.assertEqual(bet["payout"], 0.0)
        self.assertTrue(bet.get("settled"))

    def test_overdue_ticket_without_any_result_refunds_as_unopened(self):
        """整票全部腿超 24 小时无赛果：按未开处理，退还本金。"""
        bet = _bet("2026-11-27", [_leg("周五004", "1-2", 3.2)])
        days = {"2026-11-27": {"matches": [
            _match("周五004", "2026-11-28 03:00"),
        ]}}

        _, save = self._run_settle([bet], days)

        save.assert_called_once()
        self.assertEqual(bet["status"], "未开")
        self.assertEqual(bet["payout"], 20.0)
        self.assertTrue(bet.get("settled"))

    def test_ticket_within_24h_without_result_stays_pending(self):
        """未超 24 小时且无赛果：保持待结算，不动台账。"""
        bet = _bet("2026-11-27", [_leg("周五004", "1-2", 3.2)])
        days = {"2026-11-27": {"matches": [
            _match("周五004", "2099-01-01 20:00"),
        ]}}

        _, save = self._run_settle([bet], days)

        save.assert_not_called()
        self.assertEqual(bet["status"], "待结算")

    def test_partial_results_overdue_without_lost_leg_refunds(self):
        """部分腿已开但无判负腿、其余腿超 24 小时无赛果：按未开退本金。"""
        bet = _bet("2026-11-27", [_leg("周五004", "1-2", 3.2),
                                  _leg("周五006", "1-1", 2.8)])
        days = {"2026-11-27": {"matches": [
            _match("周五004", "2026-11-28 03:00"),
            _match("周五006", "2026-11-28 21:30", score="1:1", wdl="平局"),
        ]}}

        _, save = self._run_settle([bet], days)

        save.assert_called_once()
        self.assertEqual(bet["status"], "未开")
        self.assertEqual(bet["payout"], 20.0)


class UnopenedReportTests(unittest.TestCase):
    def _bet(self, status, day, stake, payout):
        return {"id": "M%s-H9" % day.replace("-", ""), "day": day, "bucket": "高赔",
                "play": "比分", "type": "单关", "stake": stake, "odds": 2.8,
                "p": 0.3, "status": status, "payout": payout,
                "legs": [{"no": "周五004", "match": "芬洛vs瓦尔韦克", "play": "比分",
                          "pick": "1-2", "p": 0.3, "odds": 2.8, "score": "", "hit": None}]}

    def test_report_shows_unopened_bucket_and_excludes_from_stats(self):
        """未开票不计投入与命中率，页面要有未开标识与退本金说明。"""
        won = self._bet("中", "2026-11-26", 30.0, 57.0)
        unopened = self._bet("未开", "2026-11-27", 20.0, 20.0)
        with tempfile.TemporaryDirectory() as tmp, \
                patch.object(simbank, "load_ledger", return_value=[won, unopened]), \
                patch.object(simbank, "SIM", Path(tmp)), \
                patch.object(simbank, "STATUS", Path(tmp) / "自动运行状态.json"), \
                patch.object(simbank, "HTML", Path(tmp) / "战绩.html"), \
                patch.object(simbank, "CSV_OUT", Path(tmp) / "明细.csv"):
            simbank.cmd_report(argparse.Namespace(quiet=True))
            html = (Path(tmp) / "战绩.html").read_text(encoding="utf-8")

        self.assertIn("¥30", html)
        self.assertIn("100.0", html)
        self.assertIn('<span class="bd unb">未开</span>', html)
        self.assertIn("本金已退回", html)
        self.assertIn("未开 20", html)

    def test_csv_writes_unopened_status_and_zero_profit(self):
        won = self._bet("中", "2026-11-26", 30.0, 57.0)
        unopened = self._bet("未开", "2026-11-27", 20.0, 20.0)
        with tempfile.TemporaryDirectory() as tmp, \
                patch.object(simbank, "load_ledger", return_value=[won, unopened]), \
                patch.object(simbank, "SIM", Path(tmp)), \
                patch.object(simbank, "STATUS", Path(tmp) / "自动运行状态.json"), \
                patch.object(simbank, "HTML", Path(tmp) / "战绩.html"), \
                patch.object(simbank, "CSV_OUT", Path(tmp) / "明细.csv"):
            simbank.cmd_report(argparse.Namespace(quiet=True))
            text = (Path(tmp) / "明细.csv").read_text(encoding="utf-8-sig")

        self.assertIn("未开", text)


if __name__ == "__main__":
    unittest.main()
