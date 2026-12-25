"""A 方案影子计划：只生成建议，不写模拟投注台账。"""
import argparse
import datetime as dt
import json
import sys
from pathlib import Path

SIM_DIR = Path(__file__).resolve().parent
PRO_CODE = SIM_DIR.parent / "新版" / "代码"
sys.path.insert(0, str(PRO_CODE))

from jczq_pro.backtest import predict_day
from single_eligibility import apply_eligibility, load_eligibility
from value_strategy import select_value_bets


def build_plan(prediction, bankroll=1000.0, min_edge=0.05,
               daily_limit=50.0, max_ticket=10.0, eligibility=None):
    pool = []
    for m in prediction.get("matches", []):
        value = m.get("value")
        if not value:
            continue
        pool.append({
            "no": m.get("no", ""), "home": m.get("home", ""),
            "away": m.get("away", ""), "league": m.get("league", ""),
            "kickoff": m.get("kickoff", ""),
            "spf_probs": value.get("spf_probs"), "spf_odds": value.get("spf_odds"),
            "single": value.get("single"),
            "hc": value.get("hc"), "hc_probs": value.get("hc_probs"),
            "hc_single": value.get("hc_single"),
        })
    if eligibility:
        apply_eligibility(pool, eligibility)
    bets = select_value_bets(pool, bankroll=bankroll, min_edge=min_edge,
                             daily_limit=daily_limit, max_ticket=max_ticket)
    return {
        "date": prediction.get("date"),
        "generated_at": prediction.get("generated_at") or dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "mode": "shadow",
        "bankroll": bankroll,
        "min_edge": min_edge,
        "daily_limit": daily_limit,
        "max_ticket": max_ticket,
        "status": "bet" if bets else "no_bet",
        "bets": bets,
        "total_stake": round(sum(b["stake"] for b in bets), 2),
        "note": "仅影子计划；未写入台账、未涉及真实资金。",
    }


def no_sale_plan(day, bankroll=1000.0, min_edge=0.05,
                 daily_limit=50.0, max_ticket=10.0):
    return {
        "date": day,
        "generated_at": dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "mode": "shadow",
        "bankroll": bankroll,
        "min_edge": min_edge,
        "daily_limit": daily_limit,
        "max_ticket": max_ticket,
        "status": "no_bet",
        "bets": [],
        "total_stake": 0.0,
        "reason": "今天无比赛：%s 没有开售场次，影子计划不出建议" % day,
        "note": "仅影子计划；未写入台账、未涉及真实资金。",
    }


def run_shadow(day, output_dir=None, predictor=predict_day, **kwargs):
    import jczq_app as J
    if J.is_no_sale(day):
        plan = no_sale_plan(day, **{k: v for k, v in kwargs.items() if k != "eligibility"})
    else:
        prediction = predictor(day)
        eligibility = kwargs.pop("eligibility", None)
        if eligibility is None:
            eligibility = load_eligibility(day)
        plan = build_plan(prediction, eligibility=eligibility, **kwargs)
    output_dir = Path(output_dir) if output_dir else SIM_DIR / "A计划影子"
    output_dir.mkdir(parents=True, exist_ok=True)
    path = output_dir / f"{day}.json"
    path.write_text(json.dumps(plan, ensure_ascii=False, indent=1), encoding="utf-8")
    return path


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="生成 A 方案影子计划")
    parser.add_argument("day", nargs="?", default=dt.date.today().isoformat())
    args = parser.parse_args()
    path = run_shadow(args.day)
    print(path)
    print(path.read_text(encoding="utf-8"))
