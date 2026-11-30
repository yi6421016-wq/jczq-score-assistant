"""抓取并追加保存赛前赔率快照。"""
import argparse
import datetime as dt
import sys
from pathlib import Path

SIM_DIR = Path(__file__).resolve().parent
PRO_CODE = SIM_DIR.parent / "新版" / "代码"
sys.path.insert(0, str(PRO_CODE))

from jczq_pro.data.source_500 import fetch_day
from odds_history import append_snapshot

DEFAULT_PATH = SIM_DIR / "赔率快照.jsonl"


def capture_snapshot(day, fetcher=fetch_day, path=DEFAULT_PATH, captured_at=None):
    matches = fetcher(day)
    return append_snapshot(path, captured_at or dt.datetime.now(), matches, source="500.com")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="采集竞彩赛前赔率快照")
    parser.add_argument("day", nargs="?", default=dt.date.today().isoformat())
    args = parser.parse_args()
    count = capture_snapshot(args.day)
    print(f"{args.day} 新增 {count} 场赛前赔率快照")
