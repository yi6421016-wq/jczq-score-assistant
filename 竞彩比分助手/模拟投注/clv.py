"""收盘价价值（CLV）与盘口漂移评估。

只做已记录票据的事后核对：用赛前最后一份快照作为收盘价代理，
比较实际出票赔率与收盘价，并保留早盘到临场的漂移。
"""
import argparse
import datetime as dt
import html
import json
import statistics
from pathlib import Path

SIM_DIR = Path(__file__).resolve().parent
DEFAULT_SNAPSHOTS = SIM_DIR / "赔率快照.jsonl"
DEFAULT_LEDGER = SIM_DIR / "台账.json"
DEFAULT_OUT = SIM_DIR / "CLV"
MIN_SAMPLE = 100

PLAY_INDEX = {
    "胜平负": {"主胜": 0, "平局": 1, "客胜": 2},
    "让球": {"让胜": 0, "让平": 1, "让负": 2},
}


def _dt(value):
    if isinstance(value, dt.datetime):
        return value
    try:
        return dt.datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None


def _parse_payloads(payloads):
    rows = []
    for payload in payloads:
        captured = _dt(payload.get("captured_at"))
        if captured is None:
            continue
        for m in payload.get("matches") or []:
            kickoff = _dt(m.get("kickoff"))
            if kickoff is None:
                continue
            rows.append({
                "captured": captured,
                "kickoff": kickoff,
                "no": str(m.get("no") or ""),
                "fid": str(m.get("fid") or ""),
                "home": m.get("home") or "",
                "away": m.get("away") or "",
                "spf_odds": m.get("spf_odds"),
                "handicap": m.get("handicap"),
            })
    return rows


def load_snapshots(path=DEFAULT_SNAPSHOTS):
    rows = []
    p = Path(path)
    if not p.exists():
        return rows
    payloads = []
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            payloads.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return _parse_payloads(payloads)


def _odds_at(row, play, index):
    if play == "胜平负":
        odds = row.get("spf_odds")
    else:
        hc = row.get("handicap") or {}
        odds = hc.get("odds")
    if not (isinstance(odds, list) and len(odds) == 3):
        return None
    try:
        value = float(odds[index])
    except (TypeError, ValueError):
        return None
    return value if value > 1.0 else None


def _line(row):
    hc = row.get("handicap") or {}
    value = hc.get("line")
    return value if isinstance(value, (int, float)) else None


def _belongs(row, leg, bet_day=None):
    if bet_day is not None:
        if abs((row["kickoff"].date() - bet_day.date()).days) > 1:
            return False
    no = str(leg.get("no") or "")
    if no and row.get("no") == no:
        return True
    fid = str(leg.get("fid") or "")
    if fid and row.get("fid") == fid:
        return True
    match = str(leg.get("match") or "")
    if match and "-" in match:
        home, away = match.split("-", 1)
        return row.get("home") == home and row.get("away") == away
    return False


def _leg_result(bet, leg, snapshots):
    bet_day = _dt(bet.get("day"))
    play = leg.get("play") or bet.get("play") or ""
    if play not in PLAY_INDEX:
        return None, {"bet_id": bet.get("id", ""), "no": leg.get("no", ""),
                      "play": play, "reason": "暂不支持该玩法"}
    pick = leg.get("pick") or bet.get("pick") or ""
    index = PLAY_INDEX[play].get(pick)
    if index is None:
        return None, {"bet_id": bet.get("id", ""), "no": leg.get("no", ""),
                      "play": play, "reason": "无法识别投注项"}
    rows = []
    for row in snapshots:
        if not _belongs(row, leg, bet_day):
            continue
        kickoff = row["kickoff"]
        if row["captured"] >= kickoff:
            continue
        if play == "让球":
            line = leg.get("line")
            if isinstance(line, (int, float)) and _line(row) != line:
                continue
        odds = _odds_at(row, play, index)
        if odds is not None:
            rows.append((row, odds))
    if not rows:
        return None, {"bet_id": bet.get("id", ""), "no": leg.get("no", ""),
                      "play": play, "pick": pick, "reason": "缺少赛前收盘快照"}
    rows.sort(key=lambda x: x[0]["captured"])
    open_row, open_odds = rows[0]
    close_row, close_odds = rows[-1]
    bet_odds = leg.get("odds", bet.get("odds"))
    try:
        bet_odds = float(bet_odds)
    except (TypeError, ValueError):
        return None, {"bet_id": bet.get("id", ""), "no": leg.get("no", ""),
                      "play": play, "pick": pick, "reason": "缺少出票赔率"}
    if bet_odds <= 1.0 or close_odds <= 1.0:
        return None, {"bet_id": bet.get("id", ""), "no": leg.get("no", ""),
                      "play": play, "pick": pick, "reason": "赔率异常"}
    return {
        "bet_id": bet.get("id", ""),
        "day": bet.get("day", ""),
        "no": leg.get("no", ""),
        "match": leg.get("match", ""),
        "play": play,
        "pick": pick,
        "line": leg.get("line"),
        "bet_odds": round(bet_odds, 4),
        "open_odds": round(open_odds, 4),
        "close_odds": round(close_odds, 4),
        "clv": round(bet_odds / close_odds - 1.0, 9),
        "drift": round(close_odds - open_odds, 4),
        "beat_close": bet_odds > close_odds,
        "opened_at": open_row["captured"].strftime("%Y-%m-%d %H:%M"),
        "closed_at": close_row["captured"].strftime("%Y-%m-%d %H:%M"),
        "snapshots": len(rows),
    }, None


def compute_clv(bets, snapshots):
    if isinstance(snapshots, (str, Path)):
        snapshots = load_snapshots(snapshots)
    elif snapshots and isinstance(snapshots[0], dict) and "matches" in snapshots[0]:
        snapshots = _parse_payloads(snapshots)
    rows, skipped = [], []
    for bet in bets or []:
        for leg in bet.get("legs") or []:
            row, skip = _leg_result(bet, leg, snapshots)
            if row:
                rows.append(row)
            elif skip:
                skipped.append(skip)
    values = [r["clv"] for r in rows]
    by_play = {}
    for name in PLAY_INDEX:
        sub = [r["clv"] for r in rows if r["play"] == name]
        if sub:
            by_play[name] = {"n": len(sub), "mean_clv": round(statistics.mean(sub), 6),
                             "positive_share": round(sum(x > 0 for x in sub) / len(sub), 4)}
    summary = {
        "n": len(rows),
        "sample_enough": len(rows) >= MIN_SAMPLE,
        "min_sample": MIN_SAMPLE,
        "mean_clv": round(statistics.mean(values), 6) if values else None,
        "median_clv": round(statistics.median(values), 6) if values else None,
        "positive_share": round(sum(x > 0 for x in values) / len(values), 4) if values else None,
        "mean_drift": round(statistics.mean([r["drift"] for r in rows]), 4) if rows else None,
        "by_play": by_play,
    }
    return {
        "generated_at": dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "n": summary["n"],
        "sample_enough": summary["sample_enough"],
        "summary": summary,
        "bets": rows,
        "skipped": skipped,
        "note": "CLV 用赛前最后一份快照代理收盘价；样本不足时只作观察，不据此出票。",
    }


def write_report(result, out_dir=DEFAULT_OUT):
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    json_path = out / "CLV摘要.json"
    html_path = out / "CLV报告.html"
    json_path.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    s = result["summary"]
    warn = ("样本不足：当前 %d 条，至少 %d 条才具备统计意义。"
            % (s["n"], s["min_sample"])) if not s["sample_enough"] else "样本量已达标。"
    body = []
    for r in result["bets"]:
        cls = "pos" if r["clv"] > 0 else "neg"
        body.append(
            "<tr><td>%s</td><td>%s</td><td>%s</td><td>%s</td><td>%s</td>"
            "<td>%.2f</td><td>%.2f</td><td>%.2f</td><td class=\"%s\">%+.2f%%</td>"
            "<td>%s</td></tr>" % (
                html.escape(str(r["day"])), html.escape(str(r["no"])),
                html.escape(str(r["match"])), html.escape(str(r["play"])),
                html.escape(str(r["pick"])), r["bet_odds"], r["open_odds"],
                r["close_odds"], cls, r["clv"] * 100,
                "是" if r["beat_close"] else "否"))
    if not body:
        body.append('<tr><td colspan="10">暂无可计算记录</td></tr>')
    mean = "—" if s["mean_clv"] is None else "%+.2f%%" % (s["mean_clv"] * 100)
    pos = "—" if s["positive_share"] is None else "%.1f%%" % (s["positive_share"] * 100)
    page = """<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<title>CLV 与盘口漂移</title>
<style>
body{font-family:-apple-system,"PingFang SC",sans-serif;background:#f6f8fb;color:#1f2937;margin:0;padding:24px}
.card{background:#fff;border:1px solid #e5e7eb;border-radius:12px;padding:20px;max-width:1200px;margin:auto}
h1{font-size:22px;margin:0 0 6px}.sub{color:#6b7280;font-size:13px;margin-bottom:14px}
.k{display:inline-block;background:#eef4ff;border-radius:8px;padding:8px 12px;margin:0 8px 8px 0;font-size:13px}
.k b{font-size:17px;color:#1d4ed8;margin-left:4px}
.warn{background:#fff7e6;border:1px solid #f5d9a8;color:#9a5b00;border-radius:8px;padding:10px 12px;margin:10px 0}
table{width:100%%;border-collapse:collapse;font-size:13px}th,td{padding:7px 9px;border-bottom:1px solid #eef1f5;text-align:left}
th{background:#f3f6fa;color:#475569}.pos{color:#047857;font-weight:600}.neg{color:#b91c1c;font-weight:600}
</style><div class="card"><h1>CLV 与盘口漂移</h1>
<div class="sub">生成 %s · 收盘价用赛前最后一份快照代理</div>
<span class="k">样本<b>%d</b></span><span class="k">平均 CLV<b>%s</b></span><span class="k">正 CLV 占比<b>%s</b></span>
<div class="warn">%s</div>
<table><thead><tr><th>日期</th><th>场次</th><th>对阵</th><th>玩法</th><th>投注项</th>
<th>出票</th><th>早盘</th><th>收盘</th><th>CLV</th><th>跑赢收盘</th></tr></thead>
<tbody>%s</tbody></table></div></html>""" % (
        html.escape(result.get("generated_at", "")), s["n"], mean, pos,
        html.escape(warn), "".join(body))
    html_path.write_text(page, encoding="utf-8")
    return {"json": str(json_path), "html": str(html_path)}


def _load_ledger(path=DEFAULT_LEDGER):
    p = Path(path)
    if not p.exists():
        return []
    data = json.loads(p.read_text(encoding="utf-8"))
    return data if isinstance(data, list) else data.get("bets", [])


def main(argv=None):
    parser = argparse.ArgumentParser(description="CLV 与盘口漂移评估")
    parser.add_argument("--day")
    parser.add_argument("--snapshots", default=str(DEFAULT_SNAPSHOTS))
    parser.add_argument("--ledger", default=str(DEFAULT_LEDGER))
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    args = parser.parse_args(argv)
    bets = _load_ledger(args.ledger)
    if args.day:
        bets = [b for b in bets if b.get("day") == args.day]
    result = compute_clv(bets, load_snapshots(args.snapshots))
    paths = write_report(result, args.out)
    s = result["summary"]
    print("CLV 样本 %d 条，平均 %s，正 CLV %s" % (
        s["n"], "—" if s["mean_clv"] is None else "%+.2f%%" % (s["mean_clv"] * 100),
        "—" if s["positive_share"] is None else "%.1f%%" % (s["positive_share"] * 100)))
    if not s["sample_enough"]:
        print("样本不足（至少 %d 条），暂不作为出票依据" % s["min_sample"])
    print(paths["html"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
