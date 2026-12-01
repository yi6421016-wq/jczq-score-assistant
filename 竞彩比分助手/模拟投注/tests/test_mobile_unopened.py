"""手机版台账裁剪：未开票不计入待结算与命中率，单列未开计数。"""
import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
MOBILE = ROOT.parent / "手机版" / "build_mobile.py"
spec = importlib.util.spec_from_file_location("build_mobile", MOBILE)
bm = importlib.util.module_from_spec(spec)
sys.modules["build_mobile"] = bm
spec.loader.exec_module(bm)


def _bet(status, day, stake, payout):
    return {"id": "M%s-H9" % day.replace("-", ""), "day": day, "created": "%s 11:20" % day,
            "bucket": "高赔", "play": "比分", "type": "单关",
            "odds": 2.8, "p": 0.3, "stake": stake, "ev": 0.0,
            "status": status, "payout": payout, "backfill": False,
            "legs": [{"no": "周五004", "match": "芬洛vs瓦尔韦克", "play": "比分",
                      "pick": "1-2", "p": 0.3, "odds": 2.8, "score": "", "hit": None}]}


class MobileUnopenedTests(unittest.TestCase):
    def test_unopened_excluded_from_pending_and_settled(self):
        won = _bet("中", "2026-11-26", 30.0, 57.0)
        unopened = _bet("未开", "2026-11-27", 20.0, 20.0)
        with tempfile.TemporaryDirectory() as tmp, \
                patch.object(bm, "LEDGER", Path(tmp) / "台账.json"):
            (Path(tmp) / "台账.json").write_text(
                json.dumps([won, unopened], ensure_ascii=False), encoding="utf-8")
            _, stats = bm.load_ledger()

        self.assertEqual(stats["pending_n"], 0)
        self.assertEqual(stats["settled_n"], 1)
        self.assertEqual(stats["hit_rate"], 1.0)
        self.assertEqual(stats["unopened_n"], 1)
        self.assertEqual(stats["unopened_stake"], 20.0)
        self.assertEqual([d["day"] for d in stats["daily"]], ["2026-11-26"])


if __name__ == "__main__":
    unittest.main()
