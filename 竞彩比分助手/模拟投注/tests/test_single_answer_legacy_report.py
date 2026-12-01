"""旧版日报与累计校准页：只体现一个最优模型、每玩法一个答案。"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import jczq_app as app

DAY = "2099-01-05"


def match(no, odds, score):
    m = {"no": no, "num": no[-3:], "league": "德甲", "home": "主队%s" % no[-1],
         "away": "客队%s" % no[-1], "kickoff": "%s 20:00" % DAY,
         "odds": odds, "score": "", "single": True, "fid": no}
    m = app.predict_match(m)
    m["score"] = score
    app.sync_result_fields(m)
    return m


def fixture():
    ms = [match("周日001", [1.55, 3.90, 5.20], "2:1"),
          match("周日002", [3.10, 3.25, 2.20], "0:2"),
          match("周日003", [2.20, 3.30, 3.10], "1:1")]
    for m in ms:
        m["hf_result"] = "3-3" if m["no"].endswith("1") else "0-3"
    return {"date": DAY, "sealed_at": "2099-01-05 10:00:00", "matches": ms}


class LegacyDayTests(unittest.TestCase):
    def setUp(self):
        self.html = app.render_day(fixture())

    def test_no_multi_model_block(self):
        for word in ("多模型对照", "DC / 泊松", "共识按 DC 30%", "总进球 25% 的加权"):
            self.assertNotIn(word, self.html)

    def test_no_score_candidate_list(self):
        for word in ("概率前三", "前三覆盖", "TOP3", "TOP5", "比分前五"):
            self.assertNotIn(word, self.html)

    def test_shows_four_single_answers(self):
        self.assertIn("每玩法一个答案", self.html)
        self.assertIn("总进球", self.html)

    def test_answer_is_matrix_top_cell(self):
        # 主表比分列用全场最高格（与今日推荐、日报同一口径），不再用“同向比分”
        self.assertNotIn("同向比分", self.html)


class LegacyIndexTests(unittest.TestCase):
    def setUp(self):
        self.html = app.render_index([fixture()])

    def test_no_multi_model_table(self):
        self.assertNotIn("多模型累计校准", self.html)

    def test_no_topn_columns(self):
        for word in ("TOP3 命中", "TOP5 命中", "半全场前三"):
            self.assertNotIn(word, self.html)

    def test_has_four_play_table(self):
        self.assertIn("四玩法累计校准", self.html)
        self.assertIn("半全场", self.html)


if __name__ == "__main__":
    unittest.main()
