"""四玩法实际命中率：只按每玩法那一个答案判对错。"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

CODE_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CODE_DIR))

from jczq_pro import recommend

DAY_HIT = "2026-11-30"
DAY_PEND = "2026-12-01"
DAY_NOLEGACY = "2026-11-29"

REC_HIT = {"rows": [
    {"no": "周三001", "x2": "主胜", "score": "1-0",
     "goals": {"best": 2, "p": 0.31}, "hf": {"raw": "3-1", "pick": "胜平"}},
    {"no": "周三002", "x2": "客胜", "score": "2-1",
     "goals": {"best": 3, "p": 0.24}, "hf": {"raw": "0-3", "pick": "负负"}},
]}
REC_PEND = {"rows": [
    {"no": "周六009", "x2": "平局", "score": "1-1",
     "goals": {"best": 2, "p": 0.30}, "hf": {"raw": "1-1", "pick": "平平"}},
]}
REC_NOLEGACY = {"rows": [
    {"no": "周一001", "x2": "主胜", "score": "2-0",
     "goals": {"best": 2, "p": 0.28}, "hf": {"raw": "3-3", "pick": "胜胜"}},
]}

LEGACY_HIT = {"matches": [
    {"no": "周三001", "score": "1:0", "wdl_result": "主胜",
     "jq_result": 1, "hf_result": "3-1"},
    {"no": "周三002", "score": "2:1", "wdl_result": "客胜",
     "jq_result": 3, "hf_result": "3-0"},
]}
LEGACY_PEND = {"matches": [
    {"no": "周六009", "score": "", "wdl_result": "", "jq_result": None, "hf_result": ""},
]}


class HitRateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.pro = self.tmp / "pro"
        self.legacy = self.tmp / "数据"
        self.pro.mkdir()
        self.legacy.mkdir()
        for day, rec in ((DAY_HIT, REC_HIT), (DAY_PEND, REC_PEND),
                         (DAY_NOLEGACY, REC_NOLEGACY)):
            (self.pro / f"推荐_{day}.json").write_text(
                json.dumps(rec, ensure_ascii=False), encoding="utf-8")
        for day, lg in ((DAY_HIT, LEGACY_HIT), (DAY_PEND, LEGACY_PEND)):
            (self.legacy / f"{day}.json").write_text(
                json.dumps(lg, ensure_ascii=False), encoding="utf-8")
        self._old = (recommend.PRO_DATA, recommend.DATA_DIR)
        recommend.PRO_DATA = self.pro
        recommend.DATA_DIR = self.legacy

    def tearDown(self):
        recommend.PRO_DATA, recommend.DATA_DIR = self._old

    def test_only_the_single_answer_counts(self):
        out = recommend.hit_rates()
        self.assertEqual(
            {p["play"]: (p["hit"], p["n"]) for p in out["plays"]},
            {"胜平负": (2, 2), "比分": (2, 2), "总进球": (1, 2), "半全场": (1, 2)})
        self.assertEqual([p["play"] for p in out["plays"]],
                         ["胜平负", "比分", "总进球", "半全场"])

    def test_unsettled_and_missing_rows_are_skipped(self):
        out = recommend.hit_rates()
        self.assertEqual(out["n_settled"], 2)
        self.assertEqual(out["days"], [DAY_HIT])

    def test_rate_is_none_without_samples(self):
        (self.pro / f"推荐_{DAY_HIT}.json").unlink()
        (self.pro / f"推荐_{DAY_PEND}.json").unlink()
        out = recommend.hit_rates()
        self.assertTrue(all(p["rate"] is None for p in out["plays"]))
        self.assertEqual(out["n_settled"], 0)


if __name__ == "__main__":
    unittest.main()
