"""按比赛日保存各玩法单关资格，并供模拟出票与历史审计共用。"""
import json
import os
from datetime import datetime
from pathlib import Path

BASE = Path(os.environ.get("SIMBANK_HOME") or (Path.home() / "竞彩比分助手"))
SIM = Path(os.environ.get("SIMBANK_DIR") or (BASE / "模拟投注"))
ELIGIBILITY_DIR = SIM / "单关资格"
PLAY_FIELDS = {
    "胜平负": "single",
    "让球": "hc_single",
    "比分": "bf_single",
    "总进球": "jq_single",
    "半全场": "bq_single",
}


def _flag(value):
    return value if isinstance(value, bool) else None


def eligibility_path(day, root=None):
    return (Path(root) if root else ELIGIBILITY_DIR) / f"{day}.json"


def eligibility_rows(matches):
    rows = []
    for m in matches:
        hc = m.get("hc") if isinstance(m.get("hc"), dict) else {}
        rows.append({
            "no": m.get("no", ""),
            "single": _flag(m.get("single")),
            "hc_single": _flag(m.get("hc_single", hc.get("single"))),
            "bf_single": _flag(m.get("bf_single")),
            "jq_single": _flag(m.get("jq_single")),
            "bq_single": _flag(m.get("bq_single")),
        })
    return rows


def save_eligibility(day, matches, root=None, captured_at=None):
    path = eligibility_path(day, root=root)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "date": day,
        "captured_at": captured_at or datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "source": "500.com",
        "matches": eligibility_rows(matches),
    }
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, path)
    return path


def load_eligibility(day, root=None):
    path = eligibility_path(day, root=root)
    if not path.exists():
        return []
    try:
        rows = json.loads(path.read_text(encoding="utf-8")).get("matches", [])
    except (OSError, ValueError, AttributeError):
        return []
    return rows if isinstance(rows, list) else []


def apply_eligibility(pool, rows):
    index = {r.get("no"): r for r in rows if r.get("no")}
    for m in pool:
        rec = index.get(m.get("no"))
        if not rec:
            continue
        for field in ("single", "bf_single", "jq_single", "bq_single"):
            m[field] = _flag(rec.get(field))
        hc = m.get("hc")
        if isinstance(hc, dict):
            hc["single"] = _flag(rec.get("hc_single"))
    return pool


def single_allowed(m, play):
    field = PLAY_FIELDS.get(play)
    if not field:
        return False
    if play == "让球":
        hc = m.get("hc")
        value = hc.get("single") if isinstance(hc, dict) else m.get("hc_single")
    else:
        value = m.get(field)
    return value is True


def audit_bets(bets, rows):
    index = {r.get("no"): r for r in rows if r.get("no")}
    changed = []
    for b in bets:
        if b.get("status") != "待结算":
            continue
        bad = []
        for leg in b.get("legs", []):
            rec = index.get(leg.get("no"))
            if not rec:
                continue
            play = leg.get("play", "")
            field = PLAY_FIELDS.get(play)
            if field and rec.get(field) is False:
                bad.append(f"{leg.get('no', '')} {play}")
        if bad:
            b["status"] = "作废"
            b["payout"] = 0.0
            b["voided"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            b["void_reason"] = "非单关场次，不可单关出票：" + "、".join(bad)
            changed.append(b.get("id", ""))
    return changed
