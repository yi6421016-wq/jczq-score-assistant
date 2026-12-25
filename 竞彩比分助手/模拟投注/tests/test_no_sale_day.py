"""空档日识别：500.com 当天确实没有开售场次时，不能和抓取故障混成一类硬失败。"""
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

SIM_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SIM_DIR))

import jczq_app as J
import simbank

ROW_TMPL = (
    '<tr class="bet-tb-tr" data-matchnum="{no}" data-matchdate="2026-12-26"'
    ' data-matchtime="20:00">'
    '<span class="team-l" title="主队甲"></span>'
    '<span class="team-r" title="客队乙"></span>'
    '<i class="zuqiu-9/" >英超</i>'
    '<span class="itm-rangA1" title="不让球"></span>'
    '<div class="betbtn-row">'
    '<p data-type="spf" data-value="3" data-sp="2.10"></p>'
    '<p data-type="spf" data-value="1" data-sp="3.40"></p>'
    '<p data-type="spf" data-value="0" data-sp="3.60"></p>'
    '</div></tr>')


def page_with(nums):
    return "<html><body>%s</body></html>" % "".join(ROW_TMPL.format(no=n) for n in nums)


def page_saying_empty():
    return "<html><body><div class=\"tips\">暂无赛事信息</div></body></html>"


class NoSaleClassificationTests(unittest.TestCase):
    def _fetch(self, page, day="2026-12-25"):
        calls = {"n": 0}

        def fake_get(url, *a, **kw):
            calls["n"] += 1
            return page

        with patch.object(J, "http_get", fake_get), \
                patch.object(J.time, "sleep", lambda s: None), \
                patch.object(J, "fetch_bqc", lambda d: {}), \
                patch.object(J, "fetch_bf", lambda d: {}), \
                patch.object(J, "fetch_jqs", lambda d: {}):
            try:
                return J.fetch_day(day, quiet=True), calls["n"]
            except Exception as e:
                return e, calls["n"]

    def test_other_weekdays_on_sale_counts_as_no_sale(self):
        err, _ = self._fetch(page_with(["周六001", "周日002"]), day="2026-12-25")
        self.assertIsInstance(err, J.NoSaleDay)
        self.assertIn("周五", str(err))

    def test_explicit_empty_listing_counts_as_no_sale(self):
        err, _ = self._fetch(page_saying_empty(), day="2026-12-23")
        self.assertIsInstance(err, J.NoSaleDay)

    def test_blank_page_during_list_switch_stays_a_fetch_error(self):
        err, calls = self._fetch("<html><body>%s</body></html>" % ("x" * 3000),
                                 day="2026-12-25")
        self.assertNotIsInstance(err, J.NoSaleDay)
        self.assertIsInstance(err, RuntimeError)
        self.assertGreater(calls, 1)

    def test_no_sale_is_not_retried(self):
        _, calls = self._fetch(page_with(["周六001"]), day="2026-12-25")
        self.assertEqual(calls, 1)

    def test_target_weekday_present_still_returns_matches(self):
        rows, calls = self._fetch(page_with(["周五001", "周六002"]), day="2026-12-25")
        self.assertNotIsInstance(rows, Exception)
        self.assertEqual([r["no"] for r in rows], ["周五001"])
        self.assertEqual(calls, 1)


class NoSaleMarkerTests(unittest.TestCase):
    def test_mark_and_read_back(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp)
            with patch.object(J, "DATA_DIR", data):
                self.assertFalse(J.is_no_sale("2026-12-25"))
                J.mark_no_sale("2026-12-25", listed=13)
                self.assertTrue(J.is_no_sale("2026-12-25"))
                rec = J.no_sale_of("2026-12-25")
                self.assertEqual(rec["listed"], 13)
                self.assertFalse(J.is_no_sale("2026-12-24"))

    def test_no_sale_day_without_any_history_still_survives(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp) / "数据"
            with patch.object(J, "DATA_DIR", data), \
                    patch.object(J, "prepare_model", lambda: None), \
                    patch.object(J, "ensure_day",
                                 side_effect=J.NoSaleDay("页面已列出 13 场，但还没有周五的比赛")), \
                    patch.object(J, "refresh_results", lambda n: []), \
                    patch.object(J, "settle_parlays", lambda: False), \
                    patch.object(J, "write_reports",
                                 side_effect=RuntimeError("还没有任何记录")):
                self.assertIsNone(J.daily("2026-12-25"))
                self.assertTrue(J.is_no_sale("2026-12-25"))

    def test_daily_survives_a_no_sale_day(self):
        reports = []
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp) / "数据"
            with patch.object(J, "DATA_DIR", data), \
                    patch.object(J, "prepare_model", lambda: None), \
                    patch.object(J, "ensure_day",
                                 side_effect=J.NoSaleDay("页面已列出 13 场，但还没有周五的比赛")), \
                    patch.object(J, "refresh_results", lambda n: []), \
                    patch.object(J, "settle_parlays", lambda: False), \
                    patch.object(J, "write_reports",
                                 lambda d: reports.append(d) or Path("r.html")):
                J.daily("2026-12-25")
                self.assertEqual(reports, ["2026-12-25"])
                self.assertTrue(J.is_no_sale("2026-12-25"))


class SimbankNoSaleTests(unittest.TestCase):
    def _pool(self, no_sale, sealed=None):
        def boom(day, quiet=True):
            raise RuntimeError("网络失败")

        fake = types.SimpleNamespace(
            prepare_model=lambda: None,
            is_no_sale=lambda d: no_sale,
            load_day=lambda d: sealed,
            fetch_day=boom,
        )
        with patch.dict(sys.modules, {"jczq_app": fake}):
            return simbank.build_pool("2026-12-25", refresh=True)

    def test_no_sale_day_gives_empty_pool_instead_of_error(self):
        pool, source = self._pool(no_sale=True, sealed=None)
        self.assertEqual(pool, [])
        self.assertIn("今天无比赛", source)

    def test_missing_data_without_no_sale_marker_still_errors(self):
        with self.assertRaises(RuntimeError):
            self._pool(no_sale=False, sealed=None)



class CliNoSaleTests(unittest.TestCase):
    def test_cli_exit_is_zero_when_no_sale_escapes_a_mode(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp) / "数据"
            with patch.object(J, "DATA_DIR", data), \
                    patch.object(J, "LOG_FILE", Path(tmp) / "运行日志.txt"), \
                    patch.object(J, "prepare_model", lambda: None), \
                    patch.object(J, "ensure_day",
                                 side_effect=J.NoSaleDay("周五没有开售场次",
                                                         day="2026-12-25", listed=13)):
                rc = J.main(["jczq_app", "--fetch", "2026-12-25"])
            self.assertEqual(rc, 0)
            self.assertTrue(J.is_no_sale("2026-12-25"))

    def test_fetch_still_reports_a_real_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(J, "DATA_DIR", Path(tmp) / "数据"), \
                    patch.object(J, "LOG_FILE", Path(tmp) / "运行日志.txt"), \
                    patch.object(J, "prepare_model", lambda: None), \
                    patch.object(J, "ensure_day", side_effect=RuntimeError("连接被重置")):
                rc = J.main(["jczq_app", "--fetch", "2026-12-25"])
        self.assertEqual(rc, 1)


class ProBridgeNoSaleTests(unittest.TestCase):
    """最优模型版有独立抓取，空档日也得跟着闭嘴，否则整条流水线红给运维看。"""

    def _run(self, no_sale, day="2026-12-25"):
        import subprocess as sp

        seen = []

        def fake_run(cmd, *a, **kw):
            seen.append(cmd)
            return sp.CompletedProcess(cmd, 0, stdout="ok", stderr="")

        with tempfile.TemporaryDirectory() as tmp, \
                patch.object(J, "DATA_DIR", Path(tmp) / "数据"), \
                patch.object(J, "LOG_FILE", Path(tmp) / "运行日志.txt"), \
                patch.object(J, "pro_config",
                             lambda: (Path(tmp), Path(tmp))), \
                patch.object(J.subprocess, "run", fake_run):
            if no_sale:
                J.mark_no_sale(day, listed=13)
            out = J.pro_run("daily", "--date", day)
        return seen, out

    def test_no_sale_day_skips_the_pro_stage(self):
        seen, out = self._run(no_sale=True)
        self.assertEqual(seen, [])
        self.assertEqual(out, "")

    def test_real_match_day_still_runs_the_pro_stage(self):
        seen, out = self._run(no_sale=False)
        self.assertEqual(len(seen), 1)
        self.assertIn("ok", out)


class NoBetReasonTests(unittest.TestCase):
    def test_no_sale_day_is_reported_as_no_matches(self):
        reason = simbank.no_bet_reason("2026-12-25", "今天无比赛（500.com 该日没有开售场次）")
        self.assertEqual(reason, "今天无比赛：2026-12-25 没有开售场次，不出票")

    def test_qualification_shortfall_keeps_its_own_wording(self):
        reason = simbank.no_bet_reason("2026-12-26", "实时抓取 11:20")
        self.assertIn("没有具备单关资格", reason)


if __name__ == "__main__":
    unittest.main()
