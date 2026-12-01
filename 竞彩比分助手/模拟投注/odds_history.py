"""只追加的赛前赔率快照，用于后续收盘价与 CLV 验证。"""
import datetime as dt
import json
from pathlib import Path


def _dt(value):
    try:
        return dt.datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None


def append_snapshot(path, captured_at, matches, source):
    path = Path(path)
    captured = _dt(captured_at)
    if captured is None:
        raise ValueError("captured_at 不是有效时间")
    rows = []
    for m in matches:
        kickoff = _dt(m.get("kickoff"))
        odds = m.get("odds")
        if kickoff is None or kickoff <= captured:
            continue
        if not (isinstance(odds, list) and len(odds) == 3
                and all(isinstance(x, (int, float)) and x > 1.0 for x in odds)):
            continue
        hc = m.get("hc") or None
        rows.append({
            "no": m.get("no", ""),
            "fid": m.get("fid", ""),
            "league": m.get("league", ""),
            "home": m.get("home", ""),
            "away": m.get("away", ""),
            "kickoff": kickoff.strftime("%Y-%m-%d %H:%M"),
            "hours_to_kickoff": round((kickoff - captured).total_seconds() / 3600, 4),
            "spf_odds": odds,
            "handicap": {
                "line": hc.get("h"),
                "odds": hc.get("odds"),
            } if isinstance(hc, dict) else None,
            "ouzhi": m.get("ouzhi") or None,
            "score_odds": m.get("bf_odds") or {},
            "total_goals_odds": m.get("jq_odds") or {},
            "half_full_odds": m.get("bq_odds") or [],
        })
    if not rows:
        return 0
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "captured_at": captured.strftime("%Y-%m-%d %H:%M:%S"),
        "source": source,
        "matches": rows,
    }
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(payload, ensure_ascii=False) + "\n")
    return len(rows)
