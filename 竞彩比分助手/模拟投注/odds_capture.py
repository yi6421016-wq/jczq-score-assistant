"""抓取并追加保存赛前赔率快照。"""
import argparse
import datetime as dt
import sys
import time
from pathlib import Path

SIM_DIR = Path(__file__).resolve().parent
PRO_CODE = SIM_DIR.parent / "新版" / "代码"
sys.path.insert(0, str(PRO_CODE))

from jczq_pro.data.source_500 import fetch_day, fetch_ouzhi
from odds_history import append_snapshot

DEFAULT_PATH = SIM_DIR / "赔率快照.jsonl"
OUZHI_LIMIT = 20


def capture_snapshot(day, fetcher=fetch_day, path=DEFAULT_PATH, captured_at=None,
                     ouzhi_fetcher=None, ouzhi_limit=OUZHI_LIMIT):
    import jczq_app as J
    if J.is_no_sale(day):
        return 0
    matches = fetcher(day)
    if ouzhi_fetcher:
        used = failures = 0
        for m in matches:
            if used >= ouzhi_limit or failures >= 2:
                break
            if not m.get("single"):
                continue
            m["ouzhi"] = ouzhi_fetcher(str(m.get("fid") or ""))
            used += 1
            failures = failures + 1 if m["ouzhi"] is None else 0
            time.sleep(0.15)
    return append_snapshot(path, captured_at or dt.datetime.now(), matches, source="500.com")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="采集竞彩赛前赔率快照")
    parser.add_argument("day", nargs="?", default=dt.date.today().isoformat())
    args = parser.parse_args()
    count = capture_snapshot(args.day, ouzhi_fetcher=fetch_ouzhi)
    print(f"{args.day} 新增 {count} 场赛前赔率快照")
