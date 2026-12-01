"""手机版数据裁剪：每玩法只保留唯一答案，不再带候选比分列表与 Top-N 覆盖。"""
import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MOBILE = ROOT.parent / "手机版" / "build_mobile.py"
spec = importlib.util.spec_from_file_location("build_mobile", MOBILE)
bm = importlib.util.module_from_spec(spec)
sys.modules["build_mobile"] = bm
spec.loader.exec_module(bm)

sys.path.insert(0, str(ROOT))
import jczq_app as app

DAY = "2099-01-06"


def sealed(odds, score="", hf_result="3-1"):
    m = {"no": "周六001", "num": "001", "league": "英超", "home": "主队", "away": "客队",
         "kickoff": "%s 22:00" % DAY, "odds": odds, "score": score, "single": True,
         "fid": "周六001",
         "bf_odds": {"2:0": 7.5, "1:1": 6.5},
         "jq_odds": {str(i): 4.0 + i for i in range(8)},
         "bq_odds": [5.0, 4.5, 9.0, 12.0, 6.0, 8.0, 30.0, 15.0, 40.0]}
    m = app.predict_match(m)
    m["score"] = score
    app.sync_result_fields(m)
    m["hf_result"] = hf_result
    return m


class TrimMatchTests(unittest.TestCase):
    def setUp(self):
        self.m = sealed([1.60, 3.85, 5.00])
        self.tm = bm.trim_match(self.m)

    def test_score_answer_is_matrix_top(self):
        self.assertEqual(self.tm["score_pick"], self.m["pick_score"])
        self.assertAlmostEqual(self.tm["score_pick_p"], self.m["pick_score_p"])
        self.assertEqual(self.tm["score_pick_odds"],
                         self.m["bf_odds"].get(self.m["pick_score"].replace("-", ":")))

    def test_no_candidate_fields(self):
        for k in ("same_score", "same_score_p", "same_score_odds", "top"):
            self.assertNotIn(k, self.tm)

    def test_each_play_has_answer_and_odds(self):
        self.assertTrue(self.tm["pick"] in ("主胜", "平局", "客胜"))
        self.assertIsNotNone(self.tm["pick_odds"])
        self.assertTrue(self.tm["score_pick"])
        self.assertIsNotNone(self.tm["jq_pick"])
        self.assertIsNotNone(self.tm["jq_pick_odds"])
        self.assertTrue(self.tm["hf_pick"] in bm.HF_CODES)
        self.assertIsNotNone(self.tm["hf_pick_odds"])


class ComputePlaysTests(unittest.TestCase):
    def test_settled_hit_uses_single_answer(self):
        m = sealed([1.60, 3.85, 5.00], score="2:0", hf_result="3-0")
        tm = bm.trim_match(m)
        d = {"day": DAY, "sealed": "", "matches": [tm]}
        plays, _ = bm.compute_plays([d])
        by = {p["play"]: p for p in plays}
        self.assertEqual(by["比分"]["hit"], 1 if tm["score_pick"] == "2-0" else 0)
        self.assertEqual(by["胜平负"]["n"], 1)
        self.assertEqual(by["总进球"]["n"], 1)
        self.assertEqual(by["半全场"]["n"], 1)


class LoadBacktestTests(unittest.TestCase):
    def test_single_answer_metric_only(self):
        raw = {"at": "%s 08:00:00" % DAY, "n": 100, "score_answer_rate": 0.11,
               "top1_rate": 0.10, "top3_rate": 0.30,
               "rho": {"rho": -0.12}, "dist": {"现行集成": 3.1}}
        tmp = Path(tempfile.mkdtemp(prefix="手机版测试_"))
        (tmp / "比分口径回测.json").write_text(json.dumps(raw), encoding="utf-8")
        old = bm.DATA_DIR
        bm.DATA_DIR = tmp
        try:
            bt = bm.load_backtest()
        finally:
            bm.DATA_DIR = old
        self.assertAlmostEqual(bt["score_answer_rate"], 0.11)
        self.assertAlmostEqual(bt["rho"], -0.12)
        self.assertEqual(bt["n"], 100)
        for k in ("top1_rate", "top3_rate", "top5_rate", "top10_rate"):
            self.assertNotIn(k, bt)


if __name__ == "__main__":
    unittest.main()
