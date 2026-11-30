import json
import sys
import tempfile
import unittest
from pathlib import Path

SIM_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SIM_DIR))

from odds_history import append_snapshot


class OddsHistoryTests(unittest.TestCase):
    def test_snapshots_are_appended_without_overwriting_history(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "odds.jsonl"
            match = {
                "no": "周六001", "fid": "1", "league": "英超", "home": "A", "away": "B",
                "kickoff": "2026-11-01 20:00", "odds": [2.0, 3.4, 3.8],
                "hc": {"h": -1, "odds": [1.8, 3.5, 4.2]},
                "bf_odds": {"1:0": 8.0}, "jq_odds": {"2": 3.4},
                "bq_odds": [4.0, 8.0, 12.0, 6.0, 5.0, 6.0, 15.0, 8.0, 3.0],
            }
            append_snapshot(path, "2026-11-01 10:00:00", [match], source="test")
            append_snapshot(path, "2026-11-01 15:00:00", [match], source="test")

            rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]

            self.assertEqual(len(rows), 2)
            self.assertEqual(rows[0]["captured_at"], "2026-11-01 10:00:00")
            self.assertEqual(rows[1]["captured_at"], "2026-11-01 15:00:00")
            self.assertEqual(rows[0]["matches"][0]["spf_odds"], [2.0, 3.4, 3.8])

    def test_started_match_is_not_recorded_as_pre_match_snapshot(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "odds.jsonl"
            match = {"no": "周六001", "kickoff": "2026-11-01 09:00:00"}

            append_snapshot(path, "2026-11-01 10:00:00", [match], source="test")

            self.assertFalse(path.exists())


if __name__ == "__main__":
    unittest.main()
