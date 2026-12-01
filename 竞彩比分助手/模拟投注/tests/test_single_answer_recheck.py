"""临场复核页：只对照四玩法的唯一答案，不再出现净胜球前二/前三覆盖。"""
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import jczq_app as app

DAY = "2099-01-07"


def new_match(odds):
    return {"no": "周六001", "num": "001", "league": "英超", "home": "主队", "away": "客队",
            "kickoff": "%s 22:00" % DAY, "odds": odds, "score": "", "single": True,
            "fid": "周六001"}


class PickSnapshotTests(unittest.TestCase):
    def test_score_field_is_the_single_matrix_answer(self):
        m = app.predict_match(new_match([1.60, 3.85, 5.00]))
        self.assertEqual(app._pick_snapshot(m)["score"], m["pick_score"])

    def test_no_candidate_fields(self):
        s = app._pick_snapshot(app.predict_match(new_match([1.60, 3.85, 5.00])))
        for k in ("margin", "margin_p", "cover"):
            self.assertNotIn(k, s)


class RenderRecheckTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="复核测试_"))
        self.old_report = app.REPORT_DIR
        app.REPORT_DIR = self.tmp
        old = app._pick_snapshot(app.predict_match(new_match([1.60, 3.85, 5.00])))
        new = app._pick_snapshot(app.predict_match(new_match([2.10, 3.40, 3.20])))
        self.rec = {
            "date": DAY, "at": "%s 17:30:00" % DAY, "pending": 1, "started": 0, "missing": 0,
            "matches": [{
                "no": "周六001", "league": "英超", "home": "主队", "away": "客队",
                "kickoff": "%s 22:00" % DAY, "sealed": old, "live": new,
                "changed": {k: old[k] != new[k] for k in ("pick", "score", "jq", "hf")},
                "delta": [round(new["probs"][i] - old["probs"][i], 4) for i in range(3)],
                "max_move": {"idx": 0, "d": 0.0},
                "odds": {"old": [1.60, 3.85, 5.00], "new": [2.10, 3.40, 3.20]},
            }],
        }
        self.html = app.render_recheck(self.rec).read_text(encoding="utf-8")

    def tearDown(self):
        app.REPORT_DIR = self.old_report
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_no_extra_option_columns(self):
        for word in ("净胜球前二", "前三覆盖", "TOP3", "改选 %</b>"):
            self.assertNotIn(word, self.html)

    def test_four_plays_still_compared(self):
        for word in ("胜平负", "比分", "总进球", "半全场"):
            self.assertIn(word, self.html)

    def test_banner_has_no_margin_count(self):
        load = app.load_recheck
        app.load_recheck = lambda d: self.rec
        try:
            banner = app.recheck_banner(DAY)
        finally:
            app.load_recheck = load
        self.assertIn("查看复核页", banner)
        self.assertNotIn("净胜球", banner)


if __name__ == "__main__":
    unittest.main()
