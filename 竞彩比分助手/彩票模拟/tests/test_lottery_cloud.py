# -*- coding: utf-8 -*-
"""彩票模拟云端：奖级结算、目标期推算、每期只生成一批。"""
import shutil
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))

import lottery_sim as E
import 彩票云端 as cloud

FIX = Path(__file__).resolve().parent / "fixtures"


def draw(period, date, main, sub, first=6_000_000, second=200_000):
    return {"period": period, "date": date, "main": list(main), "sub": list(sub),
            "sales": 1000, "first_winners": 1, "first_prize": first,
            "second_winners": 1, "second_prize": second, "pool": 1000}


def batch(period, created, tickets):
    return {"id": "t-%s" % period, "fingerprint": "f", "created_at": created,
            "source": "测试", "strategy": "balanced", "seed": "1",
            "target_period": period, "target_date": "2026-11-29",
            "status": "pending", "late": False,
            "tickets": [{"main": list(m), "sub": list(s)} for m, s in tickets]}


class TempRuntime(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        patcher = patch.object(E, "RUNTIME_DIR", Path(self.tmp.name))
        patcher.start()
        self.addCleanup(patcher.stop)

    def seed_history(self, game):
        E.set_game(game)
        shutil.copyfile(FIX / ("%s_history.csv" % game), E.HISTORY_CSV)
        return E.load_history()


class SsqSettlementTests(TempRuntime):
    def test_prize_tiers_and_floating_amounts(self):
        E.set_game("ssq")
        d = draw(26137, "2026-11-29", [1, 2, 3, 4, 5, 6], [7])
        b = batch(26137, "2026-11-28 12:00:00", [
            ([1, 2, 3, 4, 5, 6], [7]),
            ([1, 2, 3, 4, 5, 6], [8]),
            ([1, 2, 3, 4, 5, 20], [7]),
            ([1, 2, 3, 4, 30, 31], [7]),
            ([1, 2, 30, 31, 32, 33], [7]),
        ])
        ledger = {"version": 1, "batches": [b]}

        E.settle_ledger(ledger, [d])

        got = [p["rank"] for p in b["settled"]["prizes"]]
        self.assertEqual(got, [1, 2, 3, 4, 6])
        self.assertAlmostEqual(b["settled"]["total"], 6_000_000 + 200_000 + 3000 + 200 + 5)
        self.assertEqual(b["settled"]["wins"], 5)
        self.assertEqual(b["settled"]["best_rank"], 1)
        self.assertFalse(b["late"])

    def test_after_draw_clock_is_late(self):
        E.set_game("ssq")
        d = draw(26137, "2026-11-29", [1, 2, 3, 4, 5, 6], [7])
        b = batch(26137, "2026-11-29 21:16:00", [([1, 2, 3, 4, 5, 6], [7])])
        ledger = {"version": 1, "batches": [b]}

        E.settle_ledger(ledger, [d])

        self.assertTrue(b["late"])


class DltSettlementTests(TempRuntime):
    def test_prize_tiers(self):
        E.set_game("dlt")
        d = draw(26137, "2026-11-30", [1, 2, 3, 4, 5], [1, 2])
        b = batch(26137, "2026-11-29 12:00:00", [
            ([1, 2, 3, 4, 5], [3, 4]),   # 5+0 三等奖 10000
            ([1, 2, 3, 4, 30], [1, 9]),  # 4+1 五等奖 300
            ([1, 2, 30, 31, 32], [1, 2]),  # 2+2 八等奖 15
            ([30, 31, 32, 33, 34], [1, 2]),  # 0+2 九等奖 5
            ([6, 7, 8, 9, 10], [11, 12]),  # 未中
        ])
        ledger = {"version": 1, "batches": [b]}

        E.settle_ledger(ledger, [d])

        got = [p["rank"] for p in b["settled"]["prizes"]]
        self.assertEqual(got, [3, 5, 8, 9, 0])
        self.assertAlmostEqual(b["settled"]["total"], 10_000 + 300 + 15 + 5)
        self.assertEqual(b["settled"]["wins"], 4)


class NextDrawTests(TempRuntime):
    def test_ssq_skips_today_after_close(self):
        draws = self.seed_history("ssq")
        tp, td = E._next_draw(draws[-1], datetime(2026, 12, 1, 12, 0))
        self.assertEqual((tp, td), (26138, "2026-12-01"))
        tp, td = E._next_draw(draws[-1], datetime(2026, 12, 1, 20, 30))
        self.assertEqual((tp, td), (26139, "2026-12-03"))

    def test_dlt_next_is_wednesday(self):
        draws = self.seed_history("dlt")
        tp, td = E._next_draw(draws[-1], datetime(2026, 12, 1, 12, 0))
        self.assertEqual((tp, td), (26138, "2026-12-02"))


class RegisterBatchClockTests(TempRuntime):
    def test_target_follows_injected_clock(self):
        """登记批次的目标期由调用方时钟决定，不受真实挂钟影响。"""
        draws = self.seed_history("ssq")
        tickets = [{"main": [1, 2, 3, 4, 5, 6], "sub": [7]}]
        before = E.register_batch(tickets, draws=draws,
                                 now=datetime(2026, 12, 1, 12, 0))["batch"]
        after = E.register_batch(tickets, draws=draws,
                                 now=datetime(2026, 12, 1, 20, 30))["batch"]
        self.assertEqual((before["target_period"], before["target_date"]),
                         (26138, "2026-12-01"))
        self.assertEqual((after["target_period"], after["target_date"]),
                         (26139, "2026-12-03"))


class EnsureBatchTests(TempRuntime):
    def test_generates_five_once_then_skips(self):
        draws = self.seed_history("ssq")
        now = datetime(2026, 12, 1, 12, 0)

        first = cloud.ensure_batch("ssq", draws, now)
        second = cloud.ensure_batch("ssq", draws, now)

        self.assertTrue(first["created"])
        self.assertFalse(second["created"])
        self.assertEqual(second["batch"]["id"], first["batch"]["id"])
        ledger = E.load_ledger()
        self.assertEqual(len(ledger["batches"]), 1)
        tickets = ledger["batches"][0]["tickets"]
        self.assertEqual(len(tickets), 5)
        self.assertEqual(ledger["batches"][0]["target_period"], 26138)
        for t in tickets:
            self.assertEqual(len(t["main"]), 6)
            self.assertEqual(len(t["sub"]), 1)
            self.assertTrue(all(1 <= x <= 33 for x in t["main"]))
            self.assertTrue(1 <= t["sub"][0] <= 16)
        self.assertFalse(ledger["batches"][0]["late"])


class SummaryTests(TempRuntime):
    def test_summary_counts_only_settled_non_late(self):
        E.set_game("ssq")
        settled = batch(26136, "2026-11-25 12:00:00", [([1, 2, 3, 4, 5, 6], [7])])
        settled["status"] = "settled"
        settled["settled"] = {"cost": 2, "total": 10.0, "wins": 1, "best_rank": 6}
        pending = batch(26138, "2026-11-30 12:00:00", [([1, 2, 3, 4, 5, 6], [7])])
        late = batch(26135, "2026-11-24 21:30:00", [([1, 2, 3, 4, 5, 6], [7])])
        late["status"] = "settled"
        late["late"] = True
        late["settled"] = {"cost": 2, "total": 500.0, "wins": 1, "best_rank": 5}
        E.save_ledger({"version": 1, "batches": [settled, pending, late]})

        s = cloud.summary("ssq")["stats"]

        self.assertEqual(s["settled"], 1)
        self.assertEqual(s["pending"], 1)
        self.assertEqual(s["cost"], 2)
        self.assertEqual(s["prize"], 10.0)
        self.assertEqual(s["profit"], 8.0)
        self.assertEqual(s["tickets"], 1)
        self.assertEqual(s["wins"], 1)
        self.assertEqual(s["best_name"], "六等奖")
        self.assertEqual(s["pending_cost"], 2)


if __name__ == "__main__":
    unittest.main()
