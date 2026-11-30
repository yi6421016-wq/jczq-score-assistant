import datetime as dt
import json
import math
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

CODE_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CODE_DIR))

from jczq_pro.backtest import replay, summarize
from jczq_pro.data.source_500 import save_day
from jczq_pro.history import HistoryState
from jczq_pro.models.base import ModelOutput
from jczq_pro.models.elo import EloModel
from jczq_pro.models.ml import LeagueEncoder, feature_row


def match(no, home, away, ts, score, odds=(2.0, 3.4, 3.8)):
    return {
        "date": ts.date().isoformat(),
        "ts": ts,
        "no": no,
        "league": "英超",
        "home": home,
        "away": away,
        "home_key": home,
        "away_key": away,
        "odds": list(odds),
        "score": score,
        "source": "sealed",
    }


class HistoryRegressionTests(unittest.TestCase):
    def test_league_xg_average_uses_one_denominator_per_match(self):
        state = HistoryState()
        ts = dt.datetime(2026, 11, 1, 20, 0)
        state.update(match("1", "A", "B", ts, "1:0") | {"xg": (2.0, 1.0)})
        state.update(match("2", "C", "D", ts + dt.timedelta(days=1), "0:1") | {"xg": (4.0, 2.0)})

        self.assertEqual(state.league_xg("英超"), (3.0, 1.5))

    def test_rest_feature_uses_days_since_latest_match(self):
        state = HistoryState()
        state.update(match("1", "A", "C", dt.datetime(2026, 11, 1, 20, 0), "1:0"))
        current = match("2", "A", "B", dt.datetime(2026, 11, 4, 20, 0), "")
        enc = LeagueEncoder(["英超"])

        row = feature_row(current, state, enc)

        self.assertAlmostEqual(row[11], 0.1)
        self.assertTrue(math.isnan(row[12]))


class BacktestRegressionTests(unittest.TestCase):
    def test_same_kickoff_batch_does_not_use_earlier_result(self):
        ts = dt.datetime(2026, 11, 1, 20, 0)
        first = match("1", "A", "B", ts, "3:0")
        second = match("2", "C", "A", ts, "0:0")

        _, _, _, records, _ = replay([first, second])
        expected = EloModel().predict(second, HistoryState()).probs

        self.assertEqual(len(records), 2)
        self.assertEqual(records[1]["probs"]["elo"], list(expected))

    def test_summary_reports_sealed_and_backfill_separately(self):
        base = {
            "date": "2026-11-01",
            "league": "英超",
            "home": "A",
            "away": "B",
            "score": "1:0",
            "score_norm": "1-0",
            "result": 0,
            "probs": {"market": [0.5, 0.3, 0.2], "ens": [0.5, 0.3, 0.2]},
            "picks": {"ens": "主胜"},
            "score_top": {"ens": ["1-0"]},
            "score_share": None,
            "notes": {"ens": ""},
        }
        records = [base | {"source": "sealed"}, base | {"source": "backfill"}]

        summary = summarize(records)

        self.assertIn("sources", summary)
        self.assertEqual(summary["sources"]["sealed"]["n_matches"], 1)
        self.assertEqual(summary["sources"]["backfill"]["n_matches"], 1)


class SnapshotRegressionTests(unittest.TestCase):
    def test_existing_pre_match_snapshot_cannot_be_overwritten(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / "2026-11-01.json"
            path.write_text('{"sentinel": true}', encoding="utf-8")
            with mock.patch("jczq_pro.data.source_500.PRO_DATA", root):
                with self.assertRaises(FileExistsError):
                    save_day("2026-11-01", [{"no": "周六001"}])

            self.assertEqual(json.loads(path.read_text(encoding="utf-8")), {"sentinel": True})


if __name__ == "__main__":
    unittest.main()
