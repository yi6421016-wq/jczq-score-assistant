import json
import sys
import tempfile
import unittest
from pathlib import Path

SIM_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SIM_DIR))

from odds_capture import capture_snapshot


class OddsCaptureTests(unittest.TestCase):
    def test_capture_fetches_and_appends_one_real_snapshot(self):
        matches = [{
            "no": "周六001", "fid": "1", "league": "英超", "home": "A", "away": "B",
            "kickoff": "2026-11-01 20:00", "odds": [2.0, 3.4, 3.8],
            "hc": {"h": -1, "odds": [1.8, 3.5, 4.2]},
        }]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "odds.jsonl"
            count = capture_snapshot(
                "2026-11-01", fetcher=lambda day: matches, path=path,
                captured_at="2026-11-01 10:00:00")

            rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]

        self.assertEqual(count, 1)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["source"], "500.com")
        self.assertEqual(rows[0]["matches"][0]["no"], "周六001")


if __name__ == "__main__":
    unittest.main()
