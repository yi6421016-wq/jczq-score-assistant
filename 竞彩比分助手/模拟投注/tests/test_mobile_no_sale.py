"""手机版数据口径：页面得知道"今天"是哪天、今天是不是真的没开售场次。"""
import importlib.util
import json
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
MOBILE = ROOT.parent / "手机版" / "build_mobile.py"
spec = importlib.util.spec_from_file_location("build_mobile", MOBILE)
bm = importlib.util.module_from_spec(spec)
sys.modules["build_mobile"] = bm
spec.loader.exec_module(bm)

TODAY = datetime.now().strftime("%Y-%m-%d")

SEALED = {"date": "2026-12-22", "sealed_at": "2026-12-22 11:18:12", "late": False,
          "matches": [{"no": "周二001", "league": "葡杯", "home": "布拉加", "away": "维塞乌",
                       "kickoff": "2026-12-23 04:00", "odds": [1.32, 4.1, 7.25],
                       "probs": [0.66, 0.21, 0.13], "score": "3:2", "single": True}]}


def _build(tmp, no_sale=None):
    t = Path(tmp)
    site = t / "site"
    site.mkdir()
    for n in ("icon-180.png", "icon-192.png", "icon-512.png", "icon-1024.png"):
        (site / n).write_bytes(b"x")
    data = t / "数据"
    (data / "空档").mkdir(parents=True)
    (data / "2026-12-22.json").write_text(json.dumps(SEALED, ensure_ascii=False), encoding="utf-8")
    if no_sale:
        (data / "空档" / ("%s.json" % no_sale)).write_text(json.dumps(
            {"date": no_sale, "listed": 13, "at": "%s 11:25:08" % no_sale},
            ensure_ascii=False), encoding="utf-8")
    ledger = t / "台账.json"
    ledger.write_text("[]", encoding="utf-8")
    with patch.object(bm, "DATA_DIR", data), patch.object(bm, "SITE", site), \
            patch.object(bm, "HERE", t), patch.object(bm, "LEDGER", ledger), \
            patch.object(bm, "AUTO_STATUS", t / "不存在.json"):
        bm.build(quiet=True)
    return json.loads((site / "data.json").read_text(encoding="utf-8"))


class MobileTodayTests(unittest.TestCase):
    def test_payload_carries_the_real_calendar_day(self):
        with tempfile.TemporaryDirectory() as tmp:
            payload = _build(tmp)
        self.assertEqual(payload["real_today"], TODAY)

    def test_empty_marker_for_today_is_exposed(self):
        with tempfile.TemporaryDirectory() as tmp:
            payload = _build(tmp, no_sale=TODAY)
        self.assertEqual(payload["no_sale"]["date"], TODAY)
        self.assertEqual(payload["no_sale"]["listed"], 13)

    def test_without_marker_no_sale_is_absent(self):
        with tempfile.TemporaryDirectory() as tmp:
            payload = _build(tmp)
        self.assertIsNone(payload["no_sale"])

    def test_marker_from_another_day_does_not_apply(self):
        with tempfile.TemporaryDirectory() as tmp:
            payload = _build(tmp, no_sale="2026-12-23")
        self.assertIsNone(payload["no_sale"])


if __name__ == "__main__":
    unittest.main()
