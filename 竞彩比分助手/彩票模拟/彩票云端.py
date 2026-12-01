#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""彩票模拟云端入口：抓 500.com 开奖、每期生成 5 注、开奖后自动兑奖、导出页面。

用法：
    python3 彩票云端.py tick            # 抓数 + 兑奖 + 补齐下一期 5 注 + 导出
    python3 彩票云端.py tick --offline  # 不联网，只用已有历史
只做数据模拟，不代下单，不构成投注建议。
"""
import argparse
import shutil
import sys
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import lottery_sim as E

GAMES = ("ssq", "dlt")
GROUPS = 5
STRATEGY = "balanced"
REPORT_DIR = HERE.parent / "报告"


def log(msg=""):
    print(msg, flush=True)


def load_draws(gid, online=True):
    E.set_game(gid)
    if online:
        try:
            return E.fetch_history(100, force=True)
        except (Exception, SystemExit) as exc:
            if E.HISTORY_CSV.exists():
                log("  ⚠ 联网抓取失败（%s），改用本地 %s" % (exc, E.HISTORY_CSV.name))
                return E.load_history()
            raise
    return E.load_history()


def settle_and_write(draws):
    with E._ledger_lock():
        ledger = E.load_ledger()
        settled = E.settle_ledger(ledger, draws)
        E.save_ledger(ledger)
    E.write_ledger_outputs(ledger, draws)
    if settled:
        log("  ✓ 本次自动兑奖 %d 个批次" % settled)
    return ledger, settled


def ensure_batch(gid, draws, now=None):
    """目标期没有批次才生成；同一期永远只有一批 5 注。"""
    now = now or datetime.now()
    latest = draws[-1]
    period, date = E._next_draw(latest, now)
    ledger = E.load_ledger()
    for b in ledger.get("batches", []):
        if int(b.get("target_period") or 0) == int(period):
            return {"created": False, "batch": b, "period": period, "date": date}
    an = E.analyze(draws)
    tickets = E.make_tickets(an, GROUPS, STRATEGY, int(period), True)
    res = E.register_batch(tickets, strategy=STRATEGY, seed=str(period),
                           source="云端自动", draws=draws, target_period=period,
                           now=now)
    return {"created": not res.get("duplicate"), "duplicate": res.get("duplicate", False),
            "batch": res["batch"], "period": period, "date": date}


def export(gid):
    E.set_game(gid)
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    name = E.SP.display["short"]
    for src, suffix in ((E.LEDGER_HTML, "模拟战绩.html"),
                        (E.LEDGER_CSV, "模拟战绩_批次.csv"),
                        (E.LEDGER_DETAIL_CSV, "模拟战绩_明细.csv")):
        if src.exists():
            shutil.copyfile(src, REPORT_DIR / (name + suffix))


def tick_game(gid, now=None, online=True):
    E.set_game(gid)
    name = E.SP.display["short"]
    log("== %s ==" % name)
    draws = load_draws(gid, online)
    log("  数据：最新 %s 期（%s），共 %d 期" % (draws[-1]["period"], draws[-1]["date"], len(draws)))
    settle_and_write(draws)
    info = ensure_batch(gid, draws, now)
    if info["created"]:
        log("  ✓ 已登记 %s 期（%s 开奖）5 注，批次 %s" % (
            info["period"], info["date"], info["batch"]["id"]))
    else:
        log("  · %s 期（%s 开奖）已有批次 %s，不重复生成" % (
            info["period"], info["date"], info["batch"]["id"]))
    export(gid)
    return info


def summary(gid):
    """给手机版用的精简台账。"""
    E.set_game(gid)
    ledger = E.load_ledger()
    price = E.SP.ticket_price
    names = {r["rank"]: r["name"] for r in E.SP.rank_rows}
    valid = [b for b in ledger.get("batches", [])
             if b.get("status") == "settled" and not b.get("late")]
    pending = [b for b in ledger.get("batches", []) if b.get("status") == "pending"]
    tickets = sum(len(b.get("tickets", [])) for b in valid)
    cost = sum(len(b.get("tickets", [])) * price for b in valid)
    prize = sum(float((b.get("settled") or {}).get("total") or 0) for b in valid)
    wins = sum(int((b.get("settled") or {}).get("wins") or 0) for b in valid)
    best = min([int((b.get("settled") or {}).get("best_rank") or 99) for b in valid] or [0])
    history = []
    for b in sorted(valid, key=lambda x: x.get("target_period") or 0, reverse=True)[:8]:
        s = b.get("settled") or {}
        history.append({
            "period": s.get("period"), "date": s.get("date"),
            "main": s.get("main", []), "sub": s.get("sub", []),
            "cost": s.get("cost", 0), "total": s.get("total", 0),
            "wins": s.get("wins", 0), "best": s.get("best_rank", 0),
            "best_name": names.get(s.get("best_rank"), ""),
            "tickets": [{"main": p["main"], "sub": p["sub"],
                         "main_hit": p["main_hit"], "sub_hit": p["sub_hit"],
                         "rank": p["rank"], "amount": p["amount"],
                         "rank_name": names.get(p["rank"], "")}
                        for p in s.get("prizes", [])],
        })
    return {
        "name": E.SP.display["short"],
        "org": E.SP.display["org"],
        "rule": E.SP.display["rules_line"],
        "draw": "周%s %s 开奖" % ("/".join("一二三四五六日"[d] for d in E.SP.schedule["weekdays"]),
                                  E.SP.schedule["draw_clock"]),
        "stats": {
            "settled": len(valid), "pending": len(pending),
            "tickets": tickets, "wins": wins,
            "cost": round(cost, 2), "prize": round(prize, 2),
            "profit": round(prize - cost, 2),
            "pending_cost": sum(len(b.get("tickets", [])) for b in pending) * price,
            "best": best if best != 99 else 0,
            "best_name": names.get(best, "") if best != 99 else "",
            "hit_rate": (wins / tickets) if tickets else None,
            "roi": (prize / cost) if cost else None,
        },
        "pending": [{"period": b.get("target_period"), "date": b.get("target_date"),
                     "created": b.get("created_at"),
                     "tickets": b.get("tickets", [])} for b in pending][-2:],
        "history": history,
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description="彩票模拟云端入口（只做数据模拟）")
    ap.add_argument("cmd", choices=["tick", "summary"], help="tick=全流程；summary=打印台账摘要")
    ap.add_argument("--offline", action="store_true", help="不联网，只用本地历史")
    ap.add_argument("--game", choices=GAMES, help="只跑一个玩法")
    args = ap.parse_args(argv)

    games = (args.game,) if args.game else GAMES
    if args.cmd == "summary":
        for gid in games:
            import json
            log(json.dumps(summary(gid), ensure_ascii=False, indent=1))
        return 0

    failed = 0
    for gid in games:
        try:
            tick_game(gid, online=not args.offline)
        except Exception as exc:  # 一个玩法失败不影响另一个
            failed += 1
            log("  ✗ %s 处理失败：%s" % (gid, exc))
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
