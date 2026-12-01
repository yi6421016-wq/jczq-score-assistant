"""桌面端与数据导出：四玩法各只有一个答案，页面与 CSV 不再出现多模型/Top-N。"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import jczq_app as app

DAY = "2099-01-06"


def match(no, odds, score, hf_result="3-1"):
    m = {"no": no, "num": no[-3:], "league": "英超", "home": "主队%s" % no[-1],
         "away": "客队%s" % no[-1], "kickoff": "%s 22:00" % DAY,
         "odds": odds, "score": "", "single": True, "fid": no}
    m = app.predict_match(m)
    m["score"] = score
    app.sync_result_fields(m)
    m["hf_result"] = hf_result
    return m


def fixture():
    return {"date": DAY, "sealed_at": "2099-01-06 10:00:00",
            "matches": [match("周六001", [1.60, 3.85, 5.00], "2:1"),
                        match("周六002", [3.20, 3.30, 2.10], "0:2"),
                        match("周六003", [2.30, 3.20, 3.00], "")]}


class PlayAnswersTests(unittest.TestCase):
    def setUp(self):
        self.m = fixture()["matches"][0]
        self.ans = app.play_answers(self.m)

    def test_lists_the_four_plays(self):
        self.assertEqual(list(app.PLAYS), ["胜平负", "比分", "总进球", "半全场"])
        self.assertEqual(list(self.ans), list(app.PLAYS))

    def test_each_play_is_one_answer(self):
        for k in app.PLAYS:
            txt, p, ok = self.ans[k]
            self.assertIsInstance(txt, str)
            self.assertTrue(txt and "、" not in txt, k)
            self.assertIn(ok, (True, False, None), k)

    def test_score_answer_is_matrix_top_cell(self):
        self.assertEqual(self.ans["比分"][0], self.m["pick_score"])

    def test_goals_answer_is_single_bucket(self):
        self.assertIn(self.ans["总进球"][0], [t + " 球" for t in app.JQ_TXT])

    def test_pending_match_is_not_marked(self):
        ans = app.play_answers(fixture()["matches"][2])
        self.assertIsNone(ans["胜平负"][2])
        self.assertIsNone(ans["比分"][2])
        self.assertIsNone(ans["总进球"][2])


class CsvTests(unittest.TestCase):
    def setUp(self):
        self.hdr, self.rows = app.csv_rows(fixture())

    def test_no_candidate_columns(self):
        for word in ("同向", "TOP3", "前三", "次选", "三选", "DC", "泊松", "市场同向", "共识"):
            self.assertNotIn(word, "".join(self.hdr))

    def test_one_answer_column_per_play(self):
        for word in ("胜平负答案", "比分答案", "总进球答案", "半全场答案"):
            self.assertIn(word, self.hdr)
        self.assertEqual(len(self.rows), 3)
        for r in self.rows:
            self.assertEqual(len(r), len(self.hdr))


class DesktopSurfaceTests(unittest.TestCase):
    def test_day_tab_single_answer(self):
        heads = "".join(t for _, t, _ in app.DAY_TAB_COLS)
        for word in ("TOP", "覆盖", "同向", "净胜球"):
            self.assertNotIn(word, heads)
        for word in app.PLAYS:
            self.assertIn(word, heads)

    def test_day_row_is_one_answer_per_play(self):
        vals = app.day_row_values(fixture()["matches"][0])
        self.assertEqual(len(vals), len(app.DAY_TAB_COLS))
        self.assertNotIn("TOP", "".join(vals))

    def test_day_note_single_answer(self):
        self.assertIn("每玩法一个答案", app.DAY_TAB_NOTE)
        for word in ("TOP3", "前三", "同向", "四模型"):
            self.assertNotIn(word, app.DAY_TAB_NOTE)

    def test_history_tab_single_answer(self):
        heads = "".join(t for _, t, _ in app.HISTORY_COLS)
        for word in ("TOP3", "TOP5", "同向", "前三"):
            self.assertNotIn(word, heads)
        self.assertEqual(len(app.history_row_values(fixture())), len(app.HISTORY_COLS))

    def test_best_answer_row_from_snapshot(self):
        snap = {"no": "周六001", "home": "A", "away": "B", "kickoff": "2099-01-06 22:00",
                "models": {"ens": {"available": True, "pick": "客胜",
                                   "probs": [0.2, 0.25, 0.55]}},
                "score_top": {"ens": [["1-2", 0.11], ["1-1", 0.10]]},
                "ens_matrix": {"0-1": 0.09, "0-2": 0.12, "1-2": 0.11}}
        row = app.best_answer_row(snap, {"no": "周六001", "score": "0:2"})
        self.assertEqual(row["x2"], "客胜")
        self.assertEqual(row["score"], "1-2")
        self.assertEqual(row["goals"]["best"], 2)
        self.assertEqual(app.best_row_values(row, {"score": "0:2"})[-2], "0:2 · 总2")
        self.assertEqual(app.best_row_values(row, {"score": "0:2"})[-1], "胜✓ 比× 总✓")
        self.assertEqual(app.best_row_values(row)[-1], "未开赛")

    def test_best_model_tab_is_one_model(self):
        self.assertEqual(app.BEST_TAB_NAME, "最优模型")
        self.assertNotIn("四模型", app.BEST_TAB_NOTE)
        self.assertIn("一个最优模型", app.BEST_TAB_NOTE)
        heads = "".join(t for _, t, _ in app.BEST_TAB_COLS)
        for word in ("DC", "Elo", "xG", "ML", "Top", "同向"):
            self.assertNotIn(word, heads)
        row = app.best_row_values({
            "no": "周六001", "home": "A", "away": "B", "kickoff": "2099-01-06 22:00",
            "x2": "主胜", "x2_p": 0.60, "score": "2-1", "score_p": 0.12,
            "goals": {"best": 3, "p": 0.22}, "hf": {"pick": "胜/胜", "p": 0.28}})
        self.assertEqual(len(row), len(app.BEST_TAB_COLS))
        self.assertNotIn("Top", "".join(row))


    def test_hf_tab_is_one_answer(self):
        heads = "".join(t for _, t, _ in app.HF_TAB_COLS)
        for word in ("前三", "①", "②", "③", "TOP"):
            self.assertNotIn(word, heads)
        self.assertIn("答案", heads)
        self.assertEqual(len(app.hf_row_values(fixture()["matches"][0], None)),
                         len(app.HF_TAB_COLS))

    def test_hf_note_is_one_answer(self):
        self.assertIn("只有一个答案", app.HF_TAB_NOTE)
        for word in ("前三", "②", "③"):
            self.assertNotIn(word, app.HF_TAB_NOTE)


if __name__ == "__main__":
    unittest.main()
