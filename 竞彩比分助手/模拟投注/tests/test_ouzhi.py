import json
import sys
import tempfile
import unittest
from pathlib import Path

SIM_DIR = Path(__file__).resolve().parents[1]
CODE = SIM_DIR.parent / "新版" / "代码"
sys.path.insert(0, str(SIM_DIR))
sys.path.insert(0, str(CODE))

from jczq_pro.data.source_500 import parse_ouzhi
from odds_capture import capture_snapshot

HTML = """
<tr><td id="avwinc2">2.64</td><td id="avdrawc2">3.50</td><td id="avlostc2">2.32</td></tr>
<tr><td id="avwinj2">2.45</td><td id="avdrawj2">3.59</td><td id="avlostj2">2.46</td></tr>
<tr><td id="avwinlc2">34.61%</td><td id="avdrawlc2">26.11%</td><td id="avlostlc2">39.28%</td></tr>
<tr><td id="avwinlj2">37.36%</td><td id="avdrawlj2">25.50%</td><td id="avlostlj2">37.14%</td></tr>
<tr><td id="avpaylc2">93.11%</td></tr><tr><td id="avpaylj2">94.02%</td></tr>
<tr><td id="avklwc2">0.93</td><td id="avkldc2">0.90</td><td id="avkllc2">0.95</td></tr>
<tr><td id="avklwj2">0.92</td><td id="avkldj2">0.91</td><td id="avkllj2">0.96</td></tr>
"""


class ParseOuzhiTests(unittest.TestCase):
    def test_parses_initial_and_current_average(self):
        data = parse_ouzhi(HTML)
        self.assertEqual(data["open"]["odds"], [2.64, 3.50, 2.32])
        self.assertEqual(data["now"]["odds"], [2.45, 3.59, 2.46])
        self.assertEqual(data["open"]["probs"], [34.61, 26.11, 39.28])
        self.assertEqual(data["now"]["probs"], [37.36, 25.50, 37.14])
        self.assertEqual(data["open"]["kelly"], [0.93, 0.90, 0.95])
        self.assertEqual(data["now"]["return"], 94.02)

    def test_missing_values_return_none(self):
        self.assertIsNone(parse_ouzhi("<html>无赔率</html>"))


class OuzhiCaptureTests(unittest.TestCase):
    def test_capture_attaches_ouzhi_only_for_single_matches(self):
        matches = [
            {"no": "周二001", "fid": "111", "league": "亚冠", "home": "A", "away": "B",
             "kickoff": "2026-12-01 20:00", "odds": [2.0, 3.4, 3.8], "single": True},
            {"no": "周二002", "fid": "222", "league": "英超", "home": "C", "away": "D",
             "kickoff": "2026-12-01 21:00", "odds": [1.9, 3.5, 4.0], "single": False},
        ]
        asked = []

        def fake_ouzhi(fid):
            asked.append(fid)
            return {"open": {"odds": [2.1, 3.3, 3.6]}, "now": {"odds": [2.0, 3.4, 3.8]}}

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "odds.jsonl"
            count = capture_snapshot(
                "2026-12-01", fetcher=lambda day: matches, path=path,
                captured_at="2026-12-01 10:00:00", ouzhi_fetcher=fake_ouzhi)
            rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]

        self.assertEqual(count, 2)
        self.assertEqual(asked, ["111"])
        first, second = rows[0]["matches"]
        self.assertEqual(first["ouzhi"]["now"]["odds"], [2.0, 3.4, 3.8])
        self.assertIsNone(second["ouzhi"])

    def test_capture_stops_ouzhi_after_two_failures(self):
        matches = [
            {"no": f"周二{i:03d}", "fid": str(300 + i), "league": "亚冠",
             "home": "A", "away": "B", "kickoff": "2026-12-01 20:00",
             "odds": [2.0, 3.4, 3.8], "single": True}
            for i in range(1, 6)
        ]
        asked = []

        def failing(fid):
            asked.append(fid)
            return None

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "odds.jsonl"
            capture_snapshot("2026-12-01", fetcher=lambda day: matches, path=path,
                             captured_at="2026-12-01 10:00:00", ouzhi_fetcher=failing)

        self.assertEqual(len(asked), 2)


if __name__ == "__main__":
    unittest.main()
