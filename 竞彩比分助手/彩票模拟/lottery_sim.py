#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
彩票数据模拟通用引擎（规格驱动）
================================
仅用于数据分析与概率模拟，不构成任何投注建议。

一份代码同时服务多种玩法：玩法之间的全部差异（区数、每区号码范围与个数、
奖级表、过滤阈值、配色、定时时刻、文件名）都写在 ~/Lottery/games/<id>.json 里，
引擎按 --game 读取规格后执行；数据、报告、台账按玩法存放在
~/Lottery/runtime/<game-id>/ 下互相隔离（期号在不同玩法间并不唯一，不能合表）。

子命令
------
fetch      抓取 500.com 近 N 期开奖数据（本地缓存 raw_500.html）
analyze    统计各区冷热号、遗漏、和值/跨度/奇偶/三区分布
generate   按“热度 + 遗漏”加权随机，叠加形态过滤，生成若干注号码
backtest   蒙特卡洛回测：策略选号 vs 纯机选；并算各奖级精确概率
report     输出 HTML 可视化报告 + 推荐 CSV（默认子命令）
app        生成可双击运行的号码模拟器 + 启动器
serve      启动本地战绩服务（模拟器自动登记、自动结算）
schedule   安装/移除 macOS LaunchAgent 定时更新
sync       更新开奖数据并自动结算战绩
ledger     重新生成战绩 CSV / HTML
games      列出 games/ 下可用的玩法 id

用法示例
--------
python3 lottery_sim.py --game ssq analyze
python3 lottery_sim.py --game dlt generate --groups 8 --strategy hot --seed 7
python3 lottery_sim.py --game ssq backtest --sims 200000
python3 lottery_sim.py --game dlt report --groups 5 --sims 100000
python3 lottery_sim.py --game ssq app --open

--game 可以出现在命令行任意位置；缺失时会报错并列出可用玩法。
"""

from __future__ import annotations

import argparse
import contextlib
import csv
import hashlib
import json
import math
import os
import plistlib
import random
import re
import statistics
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from collections import Counter
from datetime import date, datetime, timedelta
from functools import lru_cache
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from math import comb
from pathlib import Path
from urllib.parse import unquote, urlparse

try:  # 跨进程文件锁只在类 Unix（macOS/Linux）上可用
    import fcntl
except ImportError:  # pragma: no cover - 平台兜底，退化为进程内锁
    fcntl = None

# ---------------------------------------------------------------------------
# 一、规格与运行时路径
# ---------------------------------------------------------------------------
ROOT = Path(__file__).resolve().parent
GAMES_DIR = ROOT / "games"
APP_TEMPLATE = ROOT / "app_template.html"
RUNTIME_DIR = ROOT / "runtime"

STRATEGY_NAMES = {
    "balanced": "均衡（热号+遗漏）",
    "hot": "追热（高频加权）",
    "cold": "守冷（遗漏加权）",
    "uniform": "均匀（不加权）",
}

# 单注价格：两款规格都是 2 元/注，规格里没有独立的数值字段（只在 rules_line 文案里），
# 因此在引擎侧作为常量，并从规格文案兜底解析（见 _ticket_price）。
DEFAULT_TICKET_PRICE = 2

# 一批推荐内部的复用上限：同一个主区号最多出现 max(2, ceil(组数/3)) 次；
# 副区号（pick>=2）上限 max(2, ceil(组数/5))。规格未提供该系数，沿用基线公式。
MAIN_REUSE_DIVISOR = 3
SUB_REUSE_DIVISOR = 5

# 加权系数：热号/遗漏的 z-score 各乘多少、权重下限。规格里没有这一项，
# 沿用基线取值，并同时导出给前端模板（game_payload），保证两端算法一致。
STRATEGY_COEF = {"hot": 0.55, "cold": 0.55, "balanced": (0.30, 0.25), "floor": 0.18}

WEEKDAY_CN = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]


class SpecError(SystemExit):
    """规格文件缺字段/字段不合法时抛出，错误信息点名缺哪个字段。"""


def _need(container: dict, dotted: str, game: str):
    """取必填字段；缺失时给出指名道姓的报错，而不是 KeyError。"""
    here = container
    for part in dotted.split("."):
        if isinstance(here, dict) and part in here and here[part] is not None:
            here = here[part]
            continue
        raise SpecError(
            f"玩法规格缺少必填字段：games/{game}.json 的 {dotted}\n"
            f"请补齐后重试（字段含义可参考另一款规格的同名键）。"
        )
    return here


def _need_zone(zones: list, dotted: str, game: str, zi: int):
    """取 zones[zi] 下的必填字段。"""
    zone = zones[zi]
    here = zone
    for part in dotted.split("."):
        if isinstance(here, dict) and part in here and here[part] is not None:
            here = here[part]
            continue
        raise SpecError(
            f"玩法规格缺少必填字段：games/{game}.json 的 zones[{zi}].{dotted}"
            f"（{zones[zi].get('label', '该区')}）"
        )
    return here


class GameSpec:
    """把 games/<id>.json 校验并展开成引擎直接可用的形态。"""

    def __init__(self, data: dict, game: str):
        self.id = _need(data, "id", game)
        self.raw = data
        self.display = {k: _need(data, f"display.{k}", game) for k in
                        ("name", "short", "org", "rules_line", "app_title", "csv_prefix")}

        zones = _need(data, "zones", game)
        if not isinstance(zones, list) or len(zones) != 2:
            raise SpecError(f"玩法规格 zones 必须是 2 个区（主区 + 副区）：games/{game}.json")
        self.zones = []
        for zi, z in enumerate(zones):
            self.zones.append({
                "key": _need_zone(zones, "key", game, zi),
                "label": _need_zone(zones, "label", game, zi),
                "max": int(_need_zone(zones, "max", game, zi)),
                "pick": int(_need_zone(zones, "pick", game, zi)),
                "legacy_keys": list(z.get("legacy_keys") or []),
                "csv_cols": _need_zone(zones, "csv_cols", game, zi),
                "grid_cols": int(_need_zone(zones, "grid_cols", game, zi)),
                "filter": z.get("filter") or {},
            })
            if len(self.zones[-1]["csv_cols"]) != self.zones[-1]["pick"]:
                raise SpecError(
                    f"games/{game}.json 的 zones[{zi}].csv_cols 个数（{len(self.zones[-1]['csv_cols'])}）"
                    f"必须等于 pick（{self.zones[-1]['pick']}）")
        self.main, self.sub = self.zones[0], self.zones[1]

        src = _need(data, "source", game)
        cols = _need(src, "cols", game)

        def sneed(dotted):
            return _need(data, f"source.{dotted}", game)

        self.source = {
            "path": sneed("path"),
            "row_min_tds": int(sneed("row_min_tds")),
            "date_col": int(sneed("date_col")),
            "main": sneed("cols.main"),
            "sub": sneed("cols.sub"),
            "sub_single": bool(cols.get("sub_single")),
            "sales": int(sneed("cols.sales")),
            "first_winners": int(sneed("cols.first_winners")),
            "first_prize": int(sneed("cols.first_prize")),
            "second_winners": int(sneed("cols.second_winners")),
            "second_prize": int(sneed("cols.second_prize")),
            "pool": int(sneed("cols.pool")),
        }
        if self.source["sub_single"] != (self.sub["pick"] == 1):
            raise SpecError(f"games/{game}.json 的 source.cols.sub_single 与副区 pick 不一致")

        # 奖级表：完全由 conditions 派生组合数，不再手写 comb 魔数
        ranks = _need(data, "ranks", game)
        self.rank_rows = []
        matrix = {}
        for r in ranks:
            conds = r.get("conditions")
            if not isinstance(conds, list) or not conds:
                raise SpecError(f"games/{game}.json 的 ranks[{r.get('rank')}] 缺 conditions")
            combos = 0
            for mh, sh in conds:
                if not (0 <= mh <= self.main["pick"]) or not (0 <= sh <= self.sub["pick"]):
                    raise SpecError(f"games/{game}.json 的奖级 {r.get('rank')} 条件 [{mh},{sh}] 越界")
                if (mh, sh) in matrix:
                    raise SpecError(f"games/{game}.json 的命中点 [{mh},{sh}] 被多个奖级重复覆盖")
                combos += (comb(self.main["pick"], mh)
                           * comb(self.main["max"] - self.main["pick"], self.main["pick"] - mh)
                           * comb(self.sub["pick"], sh)
                           * comb(self.sub["max"] - self.sub["pick"], self.sub["pick"] - sh))
                matrix[(mh, sh)] = int(r["rank"])
            self.rank_rows.append({
                "rank": int(r["rank"]),
                "name": _need(r, "name", game),
                "conditions": [list(c) for c in conds],
                "prize": r.get("prize"),          # None = 浮动奖
                "combos": combos,
            })
        self.total_combos = (comb(self.main["max"], self.main["pick"])
                             * comb(self.sub["max"], self.sub["pick"]))
        self.any_combos = sum(r["combos"] for r in self.rank_rows)
        self.rank_count = max(r["rank"] for r in self.rank_rows)
        self.rank_names = {r["rank"]: r["name"] for r in self.rank_rows}
        self.rank_matrix = matrix
        self.fixed_prize = {r["rank"]: int(r["prize"]) for r in self.rank_rows if r["prize"] is not None}
        self.floating_ranks = [r["rank"] for r in self.rank_rows if r["prize"] is None]

        self.floating_fallback = {"first": int(_need(data, "floating_fallback.first", game)),
                                  "second": int(_need(data, "floating_fallback.second", game))}
        self.prize_avg_fallback = {"first": int(_need(data, "prize_avg_fallback.first", game)),
                                   "second": int(_need(data, "prize_avg_fallback.second", game))}

        st = _need(data, "stats", game)
        self.stats = {"zone_bounds": _need(data, "stats.zone_bounds", game),
                      "hot_top": int(_need(data, "stats.hot_top", game)),
                      "sub_hot_top": int(_need(data, "stats.sub_hot_top", game))}
        if len(self.stats["zone_bounds"]) != 3:
            raise SpecError(f"games/{game}.json 的 stats.zone_bounds 必须是 3 段区间")

        fl = _need(data, "filters", game)
        self.filters = {k: _need(data, f"filters.{k}", game) for k in
                        ("odd_allowed", "span_min", "span_max", "adjacent_reject_above",
                         "zone_cell_reject_at", "prev_overlap_reject_above",
                         "group_overlap_reject_at")}

        sc = _need(data, "schedule", game)
        self.schedule = {k: _need(data, f"schedule.{k}", game) for k in
                         ("weekdays", "draw_clock", "sales_close", "launch_agent",
                          "port", "server_version")}
        self.schedule["port"] = int(self.schedule["port"])
        self.draw_weekdays = set(int(w) % 7 for w in self.schedule["weekdays"])
        # launchd 的 Weekday 与 Python weekday 起点不同：派生而非重复存两份
        self.launchd_weekdays = tuple((int(w) + 1) % 7 for w in self.schedule["weekdays"])
        self.gate_hour = _gate_hour(self.schedule["draw_clock"])

        fs = _need(data, "files", game)
        self.files = {"history_csv": _need(data, "files.history_csv", game),
                      "app_html": _need(data, "files.app_html", game)}

        sty = _need(data, "style", game)
        self.style = {k: _need(data, f"style.{k}", game) for k in
                      ("css_red", "css_red_dark", "main_rgb", "hero_accent",
                       "main_ball", "sub_ball", "ball_flex")}
        if len(self.style["main_rgb"]) != 3:
            raise SpecError(f"games/{game}.json 的 style.main_rgb 必须是 [r,g,b] 三元组")

        m = re.search(r"每注\s*(\d+)\s*元", self.display["rules_line"])
        self.ticket_price = int(m.group(1)) if m else DEFAULT_TICKET_PRICE

    # --- 便捷属性 ---
    @property
    def source_url(self) -> str:
        return ("https://datachart.500.com/{p}/history/newinc/history.php?limit={n}&sort=0"
                .format(p=self.source["path"], n="{n}"))

    @property
    def referer(self) -> str:
        return f"https://datachart.500.com/{self.source['path']}/history/history.shtml"

    def cond_text(self, conditions: list) -> str:
        return " / ".join(f"{mh}+{sh}" for mh, sh in conditions)

    def sub_combos(self) -> int:
        return comb(self.sub["max"], self.sub["pick"])

    def csv_fields(self) -> list:
        return (["period", "date"] + self.main["csv_cols"] + self.sub["csv_cols"]
                + ["sales", "first_winners", "first_prize", "second_winners",
                   "second_prize", "pool"])


def _gate_hour(clock: str) -> int:
    """开奖时刻所在小时向上取整：20:45→21、21:25→22。"""
    hh, mm = (int(x) for x in str(clock).split(":")[:2])
    return hh + 1 if mm > 0 else hh


class RuntimePaths:
    """runtime/<game>/ 下的目录与文件；不存在则创建。"""

    def __init__(self, game: str):
        self.base = RUNTIME_DIR / game
        self.data_dir = self.base / "data"
        self.out_dir = self.base / "output"
        self.log_dir = self.base / "logs"

    def ensure(self) -> None:
        for d in (self.data_dir, self.out_dir, self.log_dir):
            d.mkdir(parents=True, exist_ok=True)


SP: GameSpec = None      # 当前玩法规格
RT: RuntimePaths = None  # 当前玩法运行时路径
LOCK = threading.RLock()

HISTORY_CSV = RAW_HTML = REC_CSV = REPORT_HTML = None
APP_HTML = APP_LAUNCHER = LEDGER = LEDGER_LOCK = None
LEDGER_CSV = LEDGER_DETAIL_CSV = LEDGER_HTML = SYNC_LOG = SERVER_LOG = None


def available_games() -> list:
    """games/*.json 的 stem 列表；新增玩法只要丢一个 json 进来就能用。"""
    if not GAMES_DIR.exists():
        return []
    return sorted(p.stem for p in GAMES_DIR.glob("*.json") if p.is_file())


def load_spec(game: str) -> GameSpec:
    path = GAMES_DIR / f"{game}.json"
    if not path.exists():
        options = ", ".join(available_games()) or "（games/ 下没有 *.json）"
        raise SpecError(f"找不到玩法规格：{path}\n可用玩法：{options}")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise SpecError(f"玩法规格不是合法 JSON：{path}（{exc}）") from None
    if not isinstance(data, dict):
        raise SpecError(f"玩法规格必须是 JSON 对象：{path}")
    data.setdefault("id", path.stem)
    return GameSpec(data, path.stem)


def set_game(game: str) -> GameSpec:
    """按玩法 id 装载规格并解析运行时路径；所有子命令执行前必须先调用。"""
    global SP, RT, HISTORY_CSV, RAW_HTML, REC_CSV, REPORT_HTML, APP_HTML
    global APP_LAUNCHER, LEDGER, LEDGER_LOCK, LEDGER_CSV, LEDGER_DETAIL_CSV
    global LEDGER_HTML, SYNC_LOG, SERVER_LOG
    if not game:
        raise SpecError(_missing_game_text())
    SP = load_spec(game)
    RT = RuntimePaths(SP.id)
    RT.ensure()
    HISTORY_CSV = RT.data_dir / SP.files["history_csv"]
    RAW_HTML = RT.data_dir / "raw_500.html"
    LEDGER = RT.data_dir / "ledger.json"
    LEDGER_LOCK = RT.data_dir / "ledger.lock"
    REC_CSV = RT.out_dir / "recommendations.csv"
    REPORT_HTML = RT.out_dir / "report.html"
    LEDGER_HTML = RT.out_dir / "战绩.html"
    LEDGER_CSV = RT.out_dir / "推荐战绩_批次.csv"
    LEDGER_DETAIL_CSV = RT.out_dir / "推荐战绩_明细.csv"
    APP_HTML = RT.base / SP.files["app_html"]
    APP_LAUNCHER = RT.base / "启动模拟器.command"
    SYNC_LOG = RT.log_dir / "sync.log"
    SERVER_LOG = RT.log_dir / "server.log"
    return SP


def _missing_game_text() -> str:
    options = ", ".join(available_games()) or "（games/ 下没有 *.json）"
    return (f"必须指定 --game：python3 {Path(__file__).name} --game <玩法 id> <子命令>\n"
            f"games/ 下可用玩法：{options}")


def _zone(zi: int) -> dict:
    return SP.zones[zi]


# ---------------------------------------------------------------------------
# 二、抓取与解析
# ---------------------------------------------------------------------------
UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
      "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36")


def _download(url: str) -> str:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": UA,
            "Referer": SP.referer,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "zh-CN,zh;q=0.9",
        },
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        raw = resp.read()
    return raw.decode("utf-8", errors="ignore")


def _to_int(text: str):
    text = text.replace(",", "").replace("，", "").strip()
    if not text or not re.fullmatch(r"-?\d+", text):
        return None
    return int(text)


def parse_history(page: str) -> list:
    """解析 500.com 历史表格，返回按期号升序、内部表示为 main/sub 列表的字典。"""
    s = SP.source
    rows = re.findall(r'<tr class="t_tr1">(.*?)</tr>', page, re.S)
    draws, seen = [], set()
    for row in rows:
        tds = [
            re.sub(r"<[^>]+>", "", t).replace("&nbsp;", " ").strip()
            for t in re.findall(r"<td[^>]*>(.*?)</td>", row, re.S)
        ]
        if len(tds) < s["row_min_tds"] or not re.fullmatch(r"\d{5}", tds[1]):
            continue
        try:
            period = int(tds[1])
            main = [int(x) for x in tds[s["main"][0]:s["main"][1]]]
            sub = [int(x) for x in tds[s["sub"][0]:s["sub"][1]]]
            date_text = tds[s["date_col"]]
            if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date_text):
                continue
            item = {
                "period": period,
                "date": date_text,
                "main": sorted(main),
                "sub": sorted(sub),
                "sales": _to_int(tds[s["sales"]]),
                "first_winners": _to_int(tds[s["first_winners"]]),
                "first_prize": _to_int(tds[s["first_prize"]]),
                "second_winners": _to_int(tds[s["second_winners"]]),
                "second_prize": _to_int(tds[s["second_prize"]]),
                "pool": _to_int(tds[s["pool"]]),
            }
        except (ValueError, IndexError):
            continue
        if period in seen:
            continue
        seen.add(period)
        draws.append(item)
    draws.sort(key=lambda d: d["period"])
    validate_history(draws)
    return draws


def validate_history(draws: list) -> None:
    if len(draws) < 50:
        raise SystemExit(
            f"历史数据不足（仅 {len(draws)} 期），请检查网络或 {SP.display['short']} 源页面。")
    periods = set()
    for d in draws:
        if d["period"] in periods:
            raise SystemExit(f"期号重复：{d['period']}")
        periods.add(d["period"])
        for zi, zone in enumerate(SP.zones):
            vals = d["main"] if zi == 0 else d["sub"]
            if len(set(vals)) != zone["pick"] or not all(1 <= v <= zone["max"] for v in vals):
                raise SystemExit(f"{zone['label']}不合法：{d}")


def fetch_history(n: int = 100, force: bool = False) -> list:
    RT.ensure()
    page = None
    if RAW_HTML.exists() and not force:
        cached = RAW_HTML.read_text(encoding="utf-8", errors="ignore")
        # 用“能解析通过的行数”判断缓存是否够用，避免各玩法表格行数不一致的魔数
        try:
            parsed = parse_history(cached)
        except SystemExit:
            parsed = []
        if len(parsed) >= n:
            page = cached
    if page is None:
        print(f"→ 抓取 {n} 期历史数据 …")
        try:
            page = _download(SP.source_url.format(n=n))
            RAW_HTML.write_text(page, encoding="utf-8")
        except Exception as exc:  # noqa: BLE001
            if RAW_HTML.exists():
                print(f"  抓取失败（{exc}），改用本地缓存。")
                page = RAW_HTML.read_text(encoding="utf-8", errors="ignore")
            else:
                raise SystemExit(f"抓取失败且无本地缓存：{exc}") from exc

    draws = parse_history(page)
    draws = draws[-n:]
    write_history_csv(draws)
    if draws:
        print(f"  已载入 {len(draws)} 期：{draws[0]['period']} → {draws[-1]['period']} "
              f"（{draws[0]['date']} ~ {draws[-1]['date']}）")
    return draws


def write_history_csv(draws: list) -> None:
    RT.data_dir.mkdir(parents=True, exist_ok=True)
    fields = SP.csv_fields()
    with HISTORY_CSV.open("w", newline="", encoding="utf-8-sig") as fh:
        w = csv.writer(fh)
        w.writerow(fields)
        for d in draws:
            w.writerow([d["period"], d["date"],
                        *[f"{x:02d}" for x in d["main"]],
                        *[f"{x:02d}" for x in d["sub"]],
                        d["sales"], d["first_winners"], d["first_prize"],
                        d["second_winners"], d["second_prize"], d["pool"]])


def load_history() -> list:
    if HISTORY_CSV.exists():
        draws = []
        with HISTORY_CSV.open(encoding="utf-8-sig") as fh:
            for row in csv.DictReader(fh):
                try:
                    item = {"period": int(row["period"]), "date": row["date"]}
                    for zi, zone in enumerate(SP.zones):
                        item[zone["key"]] = sorted(int(row[c]) for c in zone["csv_cols"])
                except (KeyError, TypeError, ValueError):
                    raise SystemExit(
                        f"历史数据列名与规格 {SP.id} 不匹配：{HISTORY_CSV}\n"
                        f"期望列：{'、'.join(SP.csv_fields())}") from None
                item.update({
                    "sales": _to_int(row["sales"] or ""),
                    "first_winners": _to_int(row["first_winners"] or ""),
                    "first_prize": _to_int(row["first_prize"] or ""),
                    "second_winners": _to_int(row["second_winners"] or ""),
                    "second_prize": _to_int(row["second_prize"] or ""),
                    "pool": _to_int(row["pool"] or ""),
                })
                draws.append(item)
        validate_history(draws)
        return draws
    return fetch_history(100)


def _recent_draws(limit: int = 10) -> list:
    """直接从历史 CSV 取最近若干期，不触发任何网络动作。"""
    out = []
    try:
        with HISTORY_CSV.open(encoding="utf-8-sig") as fh:
            for row in csv.DictReader(fh):
                item = {"period": row["period"], "date": row["date"]}
                for zone in SP.zones:
                    item[zone["key"]] = [int(row[c]) for c in zone["csv_cols"]]
                out.append(item)
    except Exception:  # noqa: BLE001
        return []
    return out[-limit:]


# ---------------------------------------------------------------------------
# 三、统计分析
# ---------------------------------------------------------------------------
def quantile(values: list, p: float) -> float:
    if not values:
        return 0.0
    s = sorted(values)
    k = (len(s) - 1) * p
    f, c = math.floor(k), math.ceil(k)
    if f == c:
        return float(s[int(k)])
    return s[f] + (s[c] - s[f]) * (k - f)


def _omissions(draws: list, zi: int) -> dict:
    """区号 → 距今多少期未出现（内部一律列表，不做标量分派）。"""
    key = SP.zones[zi]["key"]
    nmax = SP.zones[zi]["max"]
    result = {}
    for n in range(1, nmax + 1):
        om = len(draws)
        for i, d in enumerate(reversed(draws)):
            if n in d[key]:
                om = i
                break
        result[n] = om
    return result


def _hyper_sd(draw_n: int, pick: int, nmax: int) -> float:
    """单号出现次数的超几何分布标准差；报告里的“随机波动”由它现场算。"""
    return math.sqrt(draw_n * (pick / nmax) * (1 - pick / nmax) * (nmax - pick) / (nmax - 1))


def _zone_counts(nums: list) -> tuple:
    """按规格 zone_bounds 统计三区落点；首段只看上界、末段只看下界（与基线一致）。"""
    b = SP.stats["zone_bounds"]
    return (sum(1 for x in nums if x <= b[0][1]),
            sum(1 for x in nums if b[1][0] <= x <= b[1][1]),
            sum(1 for x in nums if x >= b[2][0]))


def analyze(draws: list) -> dict:
    n = len(draws)
    freq, om = [], []
    for zi, zone in enumerate(SP.zones):
        key = zone["key"]
        if zone["pick"] == 1:
            c = Counter(d[key][0] for d in draws)
        else:
            c = Counter(x for d in draws for x in d[key])
        freq.append({i: c[i] for i in range(1, zone["max"] + 1)})
        om.append(_omissions(draws, zi))

    main_key, sub_key = SP.main["key"], SP.sub["key"]
    sums = [sum(d[main_key]) for d in draws]
    spans = [max(d[main_key]) - min(d[main_key]) for d in draws]
    odd = Counter(sum(x % 2 for x in d[main_key]) for d in draws)
    zone_dist = Counter(_zone_counts(d[main_key]) for d in draws)
    adjacent = Counter(
        sum(1 for a, b in zip(d[main_key], d[main_key][1:]) if b - a == 1)
        for d in draws)
    repeat = Counter(
        len(set(draws[i][main_key]) & set(draws[i - 1][main_key]))
        for i in range(1, n))

    first_prizes = [d["first_prize"] for d in draws if d["first_prize"]]
    second_prizes = [d["second_prize"] for d in draws if d["second_prize"]]

    mf, mo = freq[0], om[0]
    hot_top, sub_hot_top = SP.stats["hot_top"], SP.stats["sub_hot_top"]
    hot = sorted(range(1, SP.main["max"] + 1), key=lambda x: (-mf[x], mo[x]))[:hot_top]
    cold = sorted(range(1, SP.main["max"] + 1), key=lambda x: (mf[x], -mo[x]))[:hot_top]
    sf, so = freq[1], om[1]
    sub_hot = sorted(range(1, SP.sub["max"] + 1), key=lambda x: (-sf[x], so[x]))[:sub_hot_top]

    an = {
        "n": n,
        "start": draws[0]["period"],
        "end": draws[-1]["period"],
        "start_date": draws[0]["date"],
        "end_date": draws[-1]["date"],
        "latest": draws[-1],
        "freq": freq,
        "om": om,
        "hot": hot,
        "cold": cold,
        "sub_hot": sub_hot,
        "sums": sums,
        "spans": spans,
        "odd": odd,
        "zone_dist": zone_dist,
        "adjacent": adjacent,
        "repeat": repeat,
        "sum_stats": {
            "min": min(sums), "max": max(sums), "mean": statistics.mean(sums),
            "median": statistics.median(sums),
            "p10": quantile(sums, .10), "p20": quantile(sums, .20),
            "p80": quantile(sums, .80), "p90": quantile(sums, .90),
        },
        "span_stats": {
            "min": min(spans), "max": max(spans), "mean": statistics.mean(spans),
            "p10": quantile(spans, .10), "p90": quantile(spans, .90),
        },
        "first_prize_avg": (statistics.mean(first_prizes) if first_prizes
                            else SP.prize_avg_fallback["first"]),
        "second_prize_avg": (statistics.mean(second_prizes) if second_prizes
                             else SP.prize_avg_fallback["second"]),
        "first_prize_median": (statistics.median(first_prizes) if first_prizes
                               else SP.prize_avg_fallback["first"]),
    }

    # 副区和值序列只在多球副区有意义；单球副区直接用频次表
    if SP.sub["pick"] >= 2:
        sub_sums = [sum(d[sub_key]) for d in draws]
        an["sub_sums"] = sub_sums
        an["sub_sum_stats"] = {
            "min": min(sub_sums), "max": max(sub_sums),
            "mean": statistics.mean(sub_sums),
            "p10": quantile(sub_sums, .10), "p90": quantile(sub_sums, .90),
        }
    else:
        an["sub_sums"] = None
        an["sub_sum_stats"] = None
    return an


def print_analysis(an: dict) -> None:
    ml, sl = SP.main["label"], SP.sub["label"]
    print(f"\n=== 近 {an['n']} 期概览 ===")
    print(f"期号范围   {an['start']} → {an['end']}（{an['start_date']} ~ {an['end_date']}）")
    mf = an["freq"][0]
    hot_txt = " ".join("{:02d}({})".format(x, mf[x]) for x in an["hot"])
    cold_txt = " ".join("{:02d}({})".format(x, mf[x]) for x in an["cold"])
    sf = an["freq"][1]
    slot = sl + "热号"
    s_txt = " ".join("{:02d}({})".format(x, sf[x]) for x in an["sub_hot"])
    print(f"{ml}热号   {hot_txt}")
    print(f"{ml}冷号   {cold_txt}")
    print(f"{slot}   {s_txt}")
    ss = an["sum_stats"]
    print(f"{ml}和值   {ss['min']}~{ss['max']}  均值 {ss['mean']:.1f}  "
          f"P20~P80 = {ss['p20']:.0f}~{ss['p80']:.0f}")
    print(f"{ml}跨度   均值 {an['span_stats']['mean']:.1f}")
    print(f"头奖均值   {an['first_prize_avg']:,.0f} 元/注  "
          f"（近 {an['n']} 期中位数 {an['first_prize_median']:,.0f} 元）")
    print(f"二等奖均值 {an['second_prize_avg']:,.0f} 元/注")


# ---------------------------------------------------------------------------
# 四、按“规律”加权生成号码
# ---------------------------------------------------------------------------
def build_weights(an: dict, zi: int, strategy: str) -> dict:
    zone = _zone(zi)
    freq, om, nmax = an["freq"][zi], an["om"][zi], zone["max"]
    draw_n, pick = an["n"], zone["pick"]

    if strategy == "uniform":
        return {i: 1.0 for i in range(1, nmax + 1)}

    mean = draw_n * pick / nmax
    sd = _hyper_sd(draw_n, pick, nmax)
    om_vals = list(om.values())
    om_mean = statistics.mean(om_vals)
    om_sd = statistics.pstdev(om_vals) or 1.0

    weights = {}
    for i in range(1, nmax + 1):
        zf = (freq[i] - mean) / sd
        zo = (om[i] - om_mean) / om_sd
        if strategy == "hot":
            score = 1.0 + STRATEGY_COEF["hot"] * zf
        elif strategy == "cold":
            score = 1.0 + STRATEGY_COEF["cold"] * zo
        else:  # balanced
            w_hot, w_cold = STRATEGY_COEF["balanced"]
            score = 1.0 + w_hot * zf + w_cold * zo
        weights[i] = max(STRATEGY_COEF["floor"], score)
    return weights


def weighted_sample(rng: random.Random, weights: dict, k: int) -> list:
    pool = list(weights)
    w = [weights[x] for x in pool]
    picked = []
    for _ in range(k):
        idx = rng.choices(range(len(pool)), weights=w, k=1)[0]
        picked.append(pool.pop(idx))
        w.pop(idx)
    return picked


def main_filters_ok(nums: list, an: dict, latest_main: set, use_filter: bool) -> bool:
    """主区形态过滤；阈值全部来自规格 filters。"""
    if not use_filter:
        return True
    f = SP.filters
    s = sum(nums)
    if not (an["sum_stats"]["p20"] <= s <= an["sum_stats"]["p80"]):
        return False
    odd = sum(x % 2 for x in nums)
    if odd not in f["odd_allowed"]:
        return False
    span = nums[-1] - nums[0]
    if not (f["span_min"] <= span <= f["span_max"]):
        return False
    adj = sum(1 for a, b in zip(nums, nums[1:]) if b - a == 1)
    if adj > f["adjacent_reject_above"]:
        return False
    if max(_zone_counts(nums)) >= f["zone_cell_reject_at"]:
        return False
    if len(set(nums) & latest_main) > f["prev_overlap_reject_above"]:
        return False
    return True


def sub_filter_ok(nums: list, use_filter: bool) -> bool:
    """副区过滤：规格里给了 filter 才生效（和值区间 + 是否要求互不相同）。"""
    if not use_filter:
        return True
    cfg = SP.sub["filter"]
    if not cfg:
        return True
    s = sum(nums)
    if "sum_min" in cfg and s < cfg["sum_min"]:
        return False
    if "sum_max" in cfg and s > cfg["sum_max"]:
        return False
    if cfg.get("distinct") and len(set(nums)) != len(nums):
        return False
    return True


def make_tickets(an: dict, groups: int = 5, strategy: str = "balanced",
                 seed: int = 42, use_filter: bool = True) -> list:
    rng = random.Random(seed)
    mw = build_weights(an, 0, strategy)
    sw = build_weights(an, 1, strategy)
    latest_main = set(an["latest"]["main"])
    tickets = []
    usage = Counter()
    cap = max(2, math.ceil(groups / MAIN_REUSE_DIVISOR))   # 同一主区号在整批中最多出现次数
    reject_at = SP.filters["group_overlap_reject_at"]
    sub_single = SP.sub["pick"] == 1

    if sub_single:
        # 副区只有一个号：尽量让每注覆盖不同号码，比重复押同一个更均衡
        sub_sequence = weighted_sample(rng, sw, min(groups, SP.sub["max"]))
        if len(sub_sequence) < groups:
            sub_sequence += [rng.randint(1, SP.sub["max"])
                             for _ in range(groups - len(sub_sequence))]
        rng.shuffle(sub_sequence)
    else:
        sub_usage = Counter()
        sub_cap = max(2, math.ceil(groups / SUB_REUSE_DIVISOR))  # 批内同一副区号上限
        sub_sequence = None

    guard = 0
    while len(tickets) < groups and guard < groups * 6000:
        guard += 1
        main = sorted(weighted_sample(rng, mw, SP.main["pick"]))
        if not main_filters_ok(main, an, latest_main, use_filter):
            continue
        if any(len(set(main) & set(t["main"])) >= reject_at for t in tickets):
            continue  # 组间重合达到 reject_at 即拒绝，保证分散
        if any(usage[x] >= cap for x in main):
            continue
        if sub_single:
            sub = [sub_sequence[len(tickets)]]
        else:
            sub = None
            for _ in range(200):  # 每注最多重试 200 次取合法副区组合
                cand = sorted(weighted_sample(rng, sw, SP.sub["pick"]))
                if sub_filter_ok(cand, use_filter):
                    sub = cand
                    break
            if sub is None:
                sub = sorted(rng.sample(range(1, SP.sub["max"] + 1), SP.sub["pick"]))
            if any(sub_usage[x] >= sub_cap for x in sub):
                continue
        if any(main == t["main"] and sub == t["sub"] for t in tickets):
            continue
        tickets.append({"main": main, "sub": sub})
        usage.update(main)
        if not sub_single:
            sub_usage.update(sub)

    if len(tickets) < groups:
        # 过滤条件过严时兜底，保证数量
        if sub_single:
            used = {t["sub"][0] for t in tickets}
            spare = [x for x in range(1, SP.sub["max"] + 1) if x not in used]
            while len(tickets) < groups:
                main = sorted(rng.sample(range(1, SP.main["max"] + 1), SP.main["pick"]))
                if spare:
                    value = rng.choice(spare)
                    spare.remove(value)
                else:
                    value = rng.randint(1, SP.sub["max"])
                sub = [value]
                if any(main == t["main"] and sub == t["sub"] for t in tickets):
                    continue
                tickets.append({"main": main, "sub": sub})
        else:
            while len(tickets) < groups:
                main = sorted(rng.sample(range(1, SP.main["max"] + 1), SP.main["pick"]))
                sub = sorted(rng.sample(range(1, SP.sub["max"] + 1), SP.sub["pick"]))
                if any(main == t["main"] and sub == t["sub"] for t in tickets):
                    continue
                tickets.append({"main": main, "sub": sub})
    return tickets


def ticket_metrics(ticket: dict, an: dict) -> dict:
    r = ticket["main"]
    m = {
        "sum": sum(r),
        "odd": sum(x % 2 for x in r),
        "span": max(r) - min(r),
        "zones": _zone_counts(r),
        "repeat": len(set(r) & set(an["latest"]["main"])),
        "sub_sum": sum(ticket["sub"]),
    }
    return m


def ticket_code(ticket: dict) -> str:
    return (" ".join(f"{x:02d}" for x in ticket["main"]) + " + "
            + " ".join(f"{x:02d}" for x in ticket["sub"]))


def print_tickets(tickets: list, an: dict) -> None:
    ml, sl = SP.main["label"], SP.sub["label"]
    pick = SP.main["pick"]
    print(f"\n=== 推荐号码（模拟）===")
    for i, t in enumerate(tickets, 1):
        m = ticket_metrics(t, an)
        main = " ".join(f"{x:02d}" for x in t["main"])
        sub = " ".join(f"{x:02d}" for x in t["sub"])
        print(f"第 {i} 组  {ml} {main}  {sl} {sub}   "
              f"和值 {m['sum']:>3}  奇偶 {m['odd']}:{pick - m['odd']}  "
              f"跨度 {m['span']:>2}  区间 {m['zones'][0]}-{m['zones'][1]}-{m['zones'][2]}")


def write_recommendations(tickets: list, an: dict) -> None:
    RT.out_dir.mkdir(parents=True, exist_ok=True)
    pick = SP.main["pick"]
    header = ["组号"]
    header += [f"{SP.main['label']}{i}" for i in range(1, pick + 1)]
    header += [f"{SP.sub['label']}{i}" for i in range(1, SP.sub["pick"] + 1)]
    header += ["和值", "奇偶比", "跨度", "三区比", "与上期重号"]
    with REC_CSV.open("w", newline="", encoding="utf-8-sig") as fh:
        w = csv.writer(fh)
        w.writerow(header)
        for i, t in enumerate(tickets, 1):
            m = ticket_metrics(t, an)
            w.writerow([i, *[f"{x:02d}" for x in t["main"]],
                        *[f"{x:02d}" for x in t["sub"]],
                        m["sum"], f"{m['odd']}:{pick - m['odd']}", m["span"],
                        f"{m['zones'][0]}-{m['zones'][1]}-{m['zones'][2]}", m["repeat"]])


# ---------------------------------------------------------------------------
# 五、精确概率与蒙特卡洛回测
# ---------------------------------------------------------------------------
def prize_table(an: dict) -> list:
    """各奖级精确概率：组合数由规格 conditions 派生，浮动奖用近 N 期均值估算。"""
    avg_by_rank = dict(zip(SP.floating_ranks,
                           [round(an["first_prize_avg"]), round(an["second_prize_avg"])]))
    rows = []
    for r in SP.rank_rows:
        floating = r["prize"] is None
        prize = avg_by_rank[r["rank"]] if floating else int(r["prize"])
        combos = r["combos"]
        prob = combos / SP.total_combos
        rows.append({
            "rank": r["rank"], "name": r["name"],
            "cond": SP.cond_text(r["conditions"]),
            "combos": combos, "prob": prob, "one_in": 1 / prob if prob else float("inf"),
            "prize": prize, "floating": floating,
            "ev": combos * prize / SP.total_combos,
        })
    return rows


def _rank(main_hit: int, sub_hit: int) -> int:
    """命中点 → 奖级；奖级矩阵由规格 conditions 构建，未覆盖点为 0（未中奖）。"""
    return SP.rank_matrix.get((main_hit, sub_hit), 0)


def _eval_draw(tickets, dm: set, ds: set, amounts: dict):
    total = 0.0
    tiers = Counter()
    for main, sub in tickets:
        r = _rank(len(main & dm), len(sub & ds))
        if r:
            tiers[r] += 1
            total += amounts[r]
    return total, tiers


def _random_draw(rng: random.Random):
    dm = frozenset(rng.sample(range(1, SP.main["max"] + 1), SP.main["pick"]))
    if SP.sub["pick"] == 1:
        ds = frozenset([rng.randint(1, SP.sub["max"])])
    else:
        ds = frozenset(rng.sample(range(1, SP.sub["max"] + 1), SP.sub["pick"]))
    return dm, ds


def run_backtest(an: dict, tickets: list, sims: int = 200000, seed: int = 2026) -> dict:
    price = SP.ticket_price
    rows = prize_table(an)
    amounts = {r["rank"]: r["prize"] for r in rows}
    strat = [(frozenset(t["main"]), frozenset(t["sub"])) for t in tickets]

    rng = random.Random(seed)
    random_set = []
    if SP.sub["pick"] == 1:
        # 副区单球：轮转分配，避免对照组重复押同一个副球
        subs = list(range(1, SP.sub["max"] + 1))
        rng.shuffle(subs)
    while len(random_set) < len(tickets):
        dm = frozenset(rng.sample(range(1, SP.main["max"] + 1), SP.main["pick"]))
        if SP.sub["pick"] == 1:
            ds = frozenset([subs[len(random_set) % len(subs)]])
        else:
            ds = frozenset(rng.sample(range(1, SP.sub["max"] + 1), SP.sub["pick"]))
        if (dm, ds) not in random_set:
            random_set.append((dm, ds))

    stats = {
        "strategy": {"tiers": Counter(), "returns": [], "total": 0.0, "fixed_total": 0.0,
                     "any": 0, "profit": 0},
        "random": {"tiers": Counter(), "returns": [], "total": 0.0, "fixed_total": 0.0,
                   "any": 0, "profit": 0},
    }
    n_tickets = len(tickets)
    cost = n_tickets * price

    for _ in range(sims):
        dm, ds = _random_draw(rng)
        for key, tset in (("strategy", strat), ("random", random_set)):
            st = stats[key]
            ret, tiers = _eval_draw(tset, dm, ds, amounts)
            st["returns"].append(ret)
            st["total"] += ret
            st["tiers"].update(tiers)
            # 一、二等奖是浮动奖，不在 FIXED_PRIZE 里，必须跳过以免 KeyError
            st["fixed_total"] += sum(cnt * SP.fixed_prize[rk] for rk, cnt in tiers.items()
                                     if rk in SP.fixed_prize)
            if ret > 0:
                st["any"] += 1
            if ret > cost:
                st["profit"] += 1

    for key in ("strategy", "random"):
        st = stats[key]
        st["hits"] = sum(st["tiers"].values())
        st["hit_rate"] = st["hits"] / (sims * n_tickets)
        st["any_rate"] = st["any"] / sims
        st["profit_rate"] = st["profit"] / sims
        st["roi"] = st["total"] / (sims * n_tickets * price)
        st["roi_fixed"] = st["fixed_total"] / (sims * n_tickets * price)
        st["avg_return"] = st["total"] / sims
        st["avg_return_fixed"] = st["fixed_total"] / sims
        st["p50"] = quantile(st["returns"], .5)
        st["p90"] = quantile(st["returns"], .9)
        st["p99"] = quantile(st["returns"], .99)
        st["max"] = max(st["returns"])

    p1, p2 = stats["strategy"]["hit_rate"], stats["random"]["hit_rate"]
    n_eff = sims * n_tickets
    se = math.sqrt(p1 * (1 - p1) / n_eff + p2 * (1 - p2) / n_eff)
    stats["z"] = (p1 - p2) / se if se else 0.0
    stats["sims"] = sims
    stats["tickets"] = n_tickets
    stats["cost"] = cost
    stats["price"] = price
    stats["amounts"] = amounts
    stats["p_any_theory"] = sum(r["prob"] for r in rows)
    stats["ev"] = sum(r["ev"] for r in rows)
    stats["return_rate"] = stats["ev"] / price
    stats["ev_fixed"] = sum(r["ev"] for r in rows if not r["floating"])
    stats["return_rate_fixed"] = stats["ev_fixed"] / price
    stats["jackpot_odds"] = SP.total_combos
    return stats


def print_backtest(bt: dict) -> None:
    price = SP.ticket_price
    print("\n=== 概率与回测 ===")
    print(f"单注中头奖概率   1 / {SP.total_combos:,}")
    print(f"单注命中任意奖   {bt['p_any_theory']:.4%}（约 1/{1 / bt['p_any_theory']:.1f}）")
    print(f"单注期望奖金     {bt['ev']:.2f} 元 / {price} 元（返奖率 {bt['return_rate']:.1%}，"
          f"其中固定奖 {bt['return_rate_fixed']:.1%}）")
    for key, label in (("strategy", f"策略{bt['tickets']}注"), ("random", f"机选{bt['tickets']}注")):
        st = bt[key]
        print(f"{label}  命中率 {st['hit_rate']:.4%}  任意奖期占比 {st['any_rate']:.2%}  "
              f"固定奖返奖率 {st['roi_fixed']:.1%}  每期固定奖回收 {st['avg_return_fixed']:.2f} 元  "
              f"盈利期占比 {st['profit_rate']:.2%}")
    print(f"策略 vs 机选差异 z = {bt['z']:.2f}（|z|<2 视为无显著差异）")
    print(f"注：{'、'.join(SP.rank_names[r] for r in SP.floating_ranks)}为浮动奖，在有限样本中几乎不会出现，"
          f"故回测比较固定奖返奖率；含浮动奖的理论总返奖率约 {bt['return_rate']:.1%}。")


# ---------------------------------------------------------------------------
# 六、HTML 报告
# ---------------------------------------------------------------------------
def blend(c1, c2, t):
    t = max(0.0, min(1.0, t))
    return tuple(round(a + (b - a) * t) for a, b in zip(c1, c2))


def rgb(c):
    return f"rgb({c[0]},{c[1]},{c[2]})"


def _hex_rgb(text: str) -> tuple:
    text = text.strip().lstrip("#")
    if len(text) == 3:
        text = "".join(ch * 2 for ch in text)
    return tuple(int(text[i:i + 2], 16) for i in (0, 2, 4))


def ball(n: int, area: str) -> str:
    return f'<span class="ball {area}">{n:02d}</span>'


def balls(main, sub) -> str:
    m = "".join(ball(x, "main") for x in main)
    s = "".join(ball(x, "sub") for x in sub)
    return f'<span class="ball-row">{m}<span class="ball-sep">+</span>{s}</span>'


def bar_svg(labels, values, color, h=210, label_every=1, unit="期"):
    W, L, R, T, B = 580, 36, 10, 16, 34
    maxv = max(values) or 1
    n = len(values)
    step = (W - L - R) / max(1, n)
    bw = step * 0.62
    parts = [f'<svg viewBox="0 0 {W} {h}" preserveAspectRatio="xMidYMid meet" role="img">']
    for g in range(5):
        val = maxv * g / 4
        y = T + (h - T - B) * (1 - g / 4)
        parts.append(f'<line x1="{L}" y1="{y:.1f}" x2="{W - R}" y2="{y:.1f}" stroke="#eceef4"/>')
        parts.append(f'<text x="{L - 6}" y="{y + 3:.1f}" text-anchor="end" class="axis">{val:.0f}</text>')
    for i, v in enumerate(values):
        x = L + step * i + (step - bw) / 2
        bh = (h - T - B) * v / maxv
        y = h - B - bh
        parts.append(f'<rect x="{x:.1f}" y="{y:.1f}" width="{bw:.1f}" height="{max(bh, 0):.1f}" '
                     f'rx="3" fill="{color}" opacity="{0.55 + 0.45 * v / maxv:.2f}"/>')
        if v:
            parts.append(f'<text x="{x + bw / 2:.1f}" y="{y - 4:.1f}" text-anchor="middle" '
                         f'class="val">{v}</text>')
        if i % label_every == 0:
            parts.append(f'<text x="{x + bw / 2:.1f}" y="{h - B + 14}" text-anchor="middle" '
                         f'class="axis">{labels[i]}</text>')
    parts.append(f'<text x="{W - R}" y="{h - 4}" text-anchor="end" class="axis">单位：{unit}</text>')
    parts.append("</svg>")
    return "".join(parts)


def binned(values, width, lo=None, hi=None):
    if lo is None:
        lo = (min(values) // width) * width
    if hi is None:
        hi = (max(values) // width + 1) * width
    labels, counts = [], []
    x = lo
    while x < hi:
        labels.append(f"{x}-{x + width - 1}")
        counts.append(sum(1 for v in values if x <= v < x + width))
        x += width
    return labels, counts


def temp_grid(an, zi: int) -> str:
    """号码温度网格；每行格数取规格 zones[].grid_cols。"""
    zone = _zone(zi)
    freq, om, nmax = an["freq"][zi], an["om"][zi], zone["max"]
    if zi == 0:
        hot, cold = set(an["hot"]), set(an["cold"])
        base = tuple(SP.style["main_rgb"])
    else:
        hot = set(an["sub_hot"])
        cold = set()
        base = _hex_rgb(SP.style["sub_ball"][1])
    lo, hi = min(freq.values()), max(freq.values())
    cells = []
    for i in range(1, nmax + 1):
        t = (freq[i] - lo) / (hi - lo) if hi > lo else 0.5
        bg = rgb(blend((242, 244, 249), base, 0.10 + 0.82 * t))
        fg = "#ffffff" if t > 0.52 else "#20242e"
        tag = '<em class="tag hot">热</em>' if i in hot else (
            '<em class="tag cold">冷</em>' if i in cold else "")
        cells.append(
            f'<div class="cell" style="background:{bg};color:{fg}">'
            f'<div class="cell-n">{i:02d}</div>'
            f'<div class="cell-f">{freq[i]}次</div>'
            f'<div class="cell-o">遗 {om[i]}</div>{tag}</div>'
        )
    per_row = zone["grid_cols"]
    return (f'<div class="temp-grid" style="grid-template-columns:repeat({per_row},1fr)">'
            + "".join(cells) + "</div>")


def zh_pct(x, digits=2):
    return f"{x * 100:.{digits}f}%"


def filter_summary_text() -> str:
    """把规格里的形态阈值如实写成一句话（含真实的阈值语义）。"""
    f = SP.filters
    pick = SP.main["pick"]
    ratios = " / ".join(f"{k}:{pick - k}" for k in sorted(f["odd_allowed"]))
    b = SP.stats["zone_bounds"]
    return (f"和值 P20~P80、奇偶 {ratios}、跨度 {f['span_min']}~{f['span_max']}、"
            f"连号 ≤{f['adjacent_reject_above']}、"
            f"单区（{b[0][0]}–{b[0][1]} / {b[1][0]}–{b[1][1]} / {b[2][0]}–{b[2][1]}）"
            f"落点 ≤{f['zone_cell_reject_at'] - 1}、"
            f"与上期重号 ≤{f['prev_overlap_reject_above']}、"
            f"组间重合 <{f['group_overlap_reject_at']}")


def _apply_style(css: str) -> str:
    """把 CSS 里的配色占位符换成规格值。"""
    st = SP.style
    main_rgb = ", ".join(str(x) for x in st["main_rgb"])
    sub_rgb = ", ".join(str(x) for x in _hex_rgb(st["sub_ball"][0]))
    dark_rgb = ", ".join(str(x) for x in _hex_rgb(st["css_red_dark"]))
    pairs = [
        ("@@RED@@", st["css_red"]),
        ("@@RED_DARK@@", st["css_red_dark"]),
        ("@@SUB@@", st["sub_ball"][0]),
        ("@@SUB_DARK@@", st["sub_ball"][1]),
        ("@@MAIN_GRAD@@", f"linear-gradient(145deg,{st['main_ball'][0]},{st['main_ball'][1]})"),
        ("@@SUB_GRAD@@", f"linear-gradient(145deg,{st['sub_ball'][0]},{st['sub_ball'][1]})"),
        ("@@HERO@@", st["hero_accent"]),
        ("@@HERO_SUB@@", f"rgba({sub_rgb},.30)"),
        ("@@SHADOW_MAIN@@", f"rgba({dark_rgb},.28)"),
        ("@@SHADOW_RGB@@", f"rgba({main_rgb},.06)"),
        ("@@BALL_FLEX@@", st["ball_flex"]),
    ]
    for a, b in pairs:
        css = css.replace(a, b)
    return css


def build_report(an: dict, tickets: list, bt: dict, strategy: str) -> str:
    rows = prize_table(an)
    p_any = bt["p_any_theory"]
    ss = an["sum_stats"]
    price = SP.ticket_price
    ml, sl = SP.main["label"], SP.sub["label"]
    pick = SP.main["pick"]
    f = SP.filters
    rows_n = len(rows)
    main_max, sub_max = SP.main["max"], SP.sub["max"]
    main_expected = an["n"] * pick / main_max
    main_sd = _hyper_sd(an["n"], pick, main_max)
    sub_expected = an["n"] * SP.sub["pick"] / sub_max
    sub_sd = _hyper_sd(an["n"], SP.sub["pick"], sub_max)
    ratios = " / ".join(f"{k}:{pick - k}" for k in sorted(f["odd_allowed"]))
    zb = SP.stats["zone_bounds"]

    # --- KPI ---
    mf, sf = an["freq"][0], an["freq"][1]
    hot_main = max(mf, key=lambda k: mf[k])
    cold_main = min(mf, key=lambda k: mf[k])
    hot_sub = max(sf, key=lambda k: sf[k])
    kpis = [
        ("样本期数", f"{an['n']} 期", f"{an['start']} → {an['end']}"),
        (f"{ml}最热", f"{hot_main:02d}", f"出现 {mf[hot_main]} 次"),
        (f"{ml}最冷", f"{cold_main:02d}", f"仅 {mf[cold_main]} 次"),
        (f"{sl}最热", f"{hot_sub:02d}", f"出现 {sf[hot_sub]} 次"),
        ("和值中枢", f"{ss['median']:.0f}", f"P20~P80：{ss['p20']:.0f}~{ss['p80']:.0f}"),
        ("单注头奖概率", f"1/{SP.total_combos // 10000}万", "与选号方式无关"),
    ]
    kpi_html = "".join(
        f'<div class="kpi"><div class="kpi-label">{a}</div>'
        f'<div class="kpi-value">{b}</div><div class="kpi-sub">{c}</div></div>'
        for a, b, c in kpis)

    # --- 图表 ---
    sum_labels, sum_counts = binned(an["sums"], 10)
    odd_labels = [f"{k}:{pick - k}" for k in range(pick + 1)]
    odd_counts = [an["odd"][k] for k in range(pick + 1)]
    span_labels, span_counts = binned(an["spans"], 5)
    odd_mid = sum(an["odd"][k] for k in f["odd_allowed"]) / an["n"]
    z = []
    for i in range(3):
        z.append(sum(k[i] * c for k, c in an["zone_dist"].items()) / an["n"] / pick)
    zsum = sum(z) or 1.0
    z = [v / zsum for v in z]
    adj_any = sum(c for k, c in an["adjacent"].items() if k >= 1) / an["n"]
    repeat_mean = (sum(k * c for k, c in an["repeat"].items()) / sum(an["repeat"].values())
                   if an["repeat"] else 0.0)

    if SP.sub["pick"] >= 2:
        sub_chart_title = f"{sl}和值分布"
        sub_chart_cap = f"近 {an['n']} 期，均值 {an['sub_sum_stats']['mean']:.1f}"
        sub_labels, sub_counts = binned(an["sub_sums"], 3)
    else:
        sub_chart_title = f"{sl}分布（1–{sub_max}）"
        sub_chart_cap = (f"理论每号约 {sub_expected:.2f} 次，"
                         f"{an['n']} 期样本的随机波动标准差约 {sub_sd:.1f} 次")
        sub_labels = [f"{i:02d}" for i in range(1, sub_max + 1)]
        sub_counts = [sf[i] for i in range(1, sub_max + 1)]

    charts = f"""
    <div class="grid2">
      <div class="card chart">
        <h3>{ml}和值分布</h3>
        <p class="cap">近 {an['n']} 期，中位数 {ss['median']:.0f}，均值 {ss['mean']:.1f}</p>
        {bar_svg(sum_labels, sum_counts, SP.style['css_red'])}
      </div>
      <div class="card chart">
        <h3>{ml}奇偶比</h3>
        <p class="cap">奇数 : 偶数，{ratios} 合计约占 {zh_pct(odd_mid, 1)}</p>
        {bar_svg(odd_labels, odd_counts, SP.style['css_red_dark'])}
      </div>
      <div class="card chart">
        <h3>{ml}跨度分布</h3>
        <p class="cap">最大号 − 最小号，均值 {an['span_stats']['mean']:.1f}</p>
        {bar_svg(span_labels, span_counts, "#c9a227")}
      </div>
      <div class="card chart">
        <h3>{sub_chart_title}</h3>
        <p class="cap">{sub_chart_cap}</p>
        {bar_svg(sub_labels, sub_counts, SP.style['sub_ball'][0], label_every=1)}
      </div>
    </div>
    <div class="card zones">
      <h3>{ml}三区落点（{zb[0][0]}–{zb[0][1]} / {zb[1][0]}–{zb[1][1]} / {zb[2][0]}–{zb[2][1]}）</h3>
      <div class="zonebar">
        <span style="width:{z[0]*100:.1f}%;background:{SP.style['css_red']}">一区 {z[0]*100:.0f}%</span>
        <span style="width:{z[1]*100:.1f}%;background:#e07a5f">二区 {z[1]*100:.0f}%</span>
        <span style="width:{z[2]*100:.1f}%;background:#f2b134">三区 {z[2]*100:.0f}%</span>
      </div>
      <p class="cap">{ml}每个号码出现次数的理论期望约 {main_expected:.1f} 次；
        样本中的冷热差异大部分是随机噪声（标准差约 {main_sd:.1f} 次）。</p>
    </div>
    """

    # --- 推荐 ---
    ticket_cards = []
    for i, t in enumerate(tickets, 1):
        m = ticket_metrics(t, an)
        code = ticket_code(t)
        ticket_cards.append(f"""
        <div class="ticket">
          <div class="ticket-head"><span class="ticket-no">第 {i} 组</span>
            <button class="copy" data-copy="{code}">复制</button></div>
          <div class="ticket-balls">{balls(t['main'], t['sub'])}</div>
          <div class="ticket-meta">
            <span>和值 <b>{m['sum']}</b></span>
            <span>奇偶 <b>{m['odd']}:{pick - m['odd']}</b></span>
            <span>跨度 <b>{m['span']}</b></span>
            <span>三区 <b>{m['zones'][0]}-{m['zones'][1]}-{m['zones'][2]}</b></span>
            <span>与上期重号 <b>{m['repeat']}</b></span>
          </div>
        </div>""")
    tickets_html = f'<div class="tickets">{"".join(ticket_cards)}</div>'

    # --- 概率表 ---
    prob_rows = []
    for r in rows:
        cls = ' class="jackpot"' if r["rank"] == 1 else ""
        prize_txt = (f'≈ {r["prize"]:,} 元<span class="mini">（浮动奖·近{an["n"]}期均值）</span>'
                     if r["floating"] else f'{r["prize"]:,} 元')
        one_txt = (f"1 / {r['one_in']:,.1f}" if r["one_in"] < 100
                   else f"1 / {r['one_in']:,.0f}")
        prob_rows.append(
            f"<tr{cls}><td><b>{r['name']}</b></td><td>{r['cond']}</td>"
            f"<td class='num'>{r['combos']:,}</td>"
            f"<td class='num'>{r['prob']:.6%}</td>"
            f"<td class='num'>{one_txt}</td>"
            f"<td class='num'>{prize_txt}</td></tr>")
    prob_table = "".join(prob_rows)

    ev_cards = [
        ("单注成本", f"{price} 元", "基本投注"),
        ("单注期望奖金", f"{bt['ev']:.2f} 元", f"含浮动奖近 {an['n']} 期均值"),
        ("理论返奖率", zh_pct(bt["return_rate"], 1),
         f"固定奖部分 {zh_pct(bt['return_rate_fixed'], 1)}"),
        (f"{bt['tickets']} 注命中任意奖", zh_pct(bt["strategy"]["any_rate"], 2),
         f"同一期 {bt['tickets']} 注（模拟）"),
        (f"{bt['tickets']} 注盈利概率", zh_pct(bt["strategy"]["profit_rate"], 2),
         f"回收 > {bt['cost']} 元"),
        ("平均中头奖需", f"{SP.total_combos:,} 注",
         f"约 {SP.total_combos * price // 10000:,} 万元"),
    ]
    ev_html = "".join(
        f'<div class="ev"><div class="ev-label">{a}</div><div class="ev-value">{b}</div>'
        f'<div class="ev-sub">{c}</div></div>' for a, b, c in ev_cards)

    # --- 回测 ---
    s, rd = bt["strategy"], bt["random"]
    tier_names = {r["rank"]: r["name"] for r in rows}
    bt_rows = []
    for rank in range(1, SP.rank_count + 1):
        bt_rows.append(
            f"<tr><td>{tier_names[rank]}</td><td class='num'>{s['tiers'][rank]:,}</td>"
            f"<td class='num'>{rd['tiers'][rank]:,}</td></tr>")
    bt_table = "".join(bt_rows)
    diff_txt = "无统计显著差异" if abs(bt["z"]) < 2 else "存在显著差异（需复核样本）"

    # --- 近 10 期 ---
    recent_html = "".join(
        f"<tr><td>{d['period']}</td><td>{d['date']}</td>"
        f"<td>{balls(d['main'], d['sub'])}</td>"
        f"<td class='num'>{sum(d['main'])}</td>"
        f"<td class='num'>{sum(x % 2 for x in d['main'])}:"
        f"{pick - sum(x % 2 for x in d['main'])}</td></tr>"
        for d in reversed(_recent_draws(10)))

    generated = datetime.now().strftime("%Y-%m-%d %H:%M")
    fixed_txt = " / ".join(f"{SP.fixed_prize[r]} 元" for r in sorted(SP.fixed_prize))

    html = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{SP.display['name']} · 近{an['n']}期数据模拟报告</title>
<style>{REPORT_CSS}</style>
</head>
<body>

<header class="hero">
  <div class="hero-inner">
    <div class="badge">数据模拟 · 非投注建议</div>
    <h1>{SP.display['name']} <span>近 {an['n']} 期</span> 数据模拟</h1>
    <p class="sub">期号 {an['start']} → {an['end']} · {an['start_date']} ~ {an['end_date']} · 生成于 {generated}</p>
    <div class="hero-notes">
      <span>{ml} {main_max} 选 {pick}</span><span>{sl} {sub_max} 选 {SP.sub['pick']}</span>
      <span>单注 {price} 元</span><span>总组合 {SP.total_combos:,}</span>
    </div>
  </div>
</header>

<main>
  <section class="kpis">{kpi_html}</section>

  <section id="sec-temp">
    <div class="sec-head"><span class="sec-no">01</span><h2>号码温度与遗漏</h2>
      <p>颜色越深 = 近 {an['n']} 期出现次数越多；“遗 x” 表示距今多少期未出现。</p></div>
    <div class="grid2 start">
      <div class="card">
        <h3>{ml} 1–{main_max}</h3>
        {temp_grid(an, 0)}
        <div class="legend"><span class="lg-hot"></span>热号 Top{len(an['hot'])}
          <span class="lg-cold"></span>冷号 Bottom{len(an['cold'])}</div>
        <h4 class="mini-title">{ml}热度榜</h4>
        <p class="rankline">热：{' · '.join(f"{x:02d}({mf[x]})" for x in an['hot'])}</p>
        <p class="rankline">冷：{' · '.join(f"{x:02d}({mf[x]})" for x in an['cold'])}</p>
        <p class="cap" style="margin-top:8px">单号理论期望 {main_expected:.1f} 次，
          {an['n']} 期样本的随机波动标准差约 {main_sd:.1f} 次。</p>
      </div>
      <div class="side-stack">
        <div class="card">
          <h3>{sl} 1–{sub_max}</h3>
          {temp_grid(an, 1)}
          <h4 class="mini-title">{sl}热度榜</h4>
          <p class="rankline">热：{' · '.join(f"{x:02d}({sf[x]})" for x in an['sub_hot'])}</p>
          <p class="rankline">最长遗漏：{max(an['om'][1], key=an['om'][1].get):02d}（{max(an['om'][1].values())} 期未出）</p>
        </div>
        <div class="card">
          <h3>形态速览</h3>
          <div class="facts">
            <div class="fact"><span>{ml}和值中位数</span><b>{ss['median']:.0f}</b></div>
            <div class="fact"><span>和值 P20 ~ P80</span><b>{ss['p20']:.0f} ~ {ss['p80']:.0f}</b></div>
            <div class="fact"><span>奇偶 {ratios} 占比</span><b>{zh_pct(odd_mid, 1)}</b></div>
            <div class="fact"><span>出现连号的期数占比</span><b>{zh_pct(adj_any, 1)}</b></div>
            <div class="fact"><span>与上期平均重号</span><b>{repeat_mean:.2f} 个</b></div>
            <div class="fact"><span>三区平均落点</span><b>{' / '.join(f"{v * pick:.2f}" for v in z)}</b></div>
            <div class="fact"><span>{sl}单号理论期望</span><b>{sub_expected:.1f} 次</b></div>
            <div class="fact"><span>{sl}随机波动标准差</span><b>约 {sub_sd:.1f} 次</b></div>
          </div>
          <p class="cap" style="margin-top:8px">{sl}共 {SP.sub_combos()} 种组合，
            冷热差异更可能被直觉放大。</p>
        </div>
      </div>
    </div>
  </section>

  <section id="sec-shape">
    <div class="sec-head"><span class="sec-no">02</span><h2>形态分布</h2>
      <p>和值、奇偶、跨度、三区落点决定号码“像不像”历史开奖。</p></div>
    {charts}
  </section>

  <section id="sec-tickets">
    <div class="sec-head"><span class="sec-no">03</span><h2>推荐号码组</h2>
      <p>策略：{STRATEGY_NAMES.get(strategy, strategy)}加权随机 + 形态过滤（{filter_summary_text()}）。</p></div>
    {tickets_html}
    <div class="note">生成器只改变号码的<b>分布形态</b>，不改变每一注的中奖概率。每组的理论概率完全相同：
      命中任意奖 {zh_pct(p_any, 4)}（约 1/{1 / p_any:.2f}），头奖恒为 1 / {SP.total_combos:,}；
      {bt['tickets']} 组中至少一组命中任意奖约 {zh_pct(bt['strategy']['any_rate'], 1)}。每期 {bt['tickets']} 组的期望中奖注数约 {bt['tickets'] * p_any:.2f} 注。</div>
  </section>

  <section id="sec-prob">
    <div class="sec-head"><span class="sec-no">04</span><h2>各奖级精确概率</h2>
      <p>组合数学精确计算，与历史数据无关；浮动奖按近 {an['n']} 期均值估算。</p></div>
    <div class="card">
      <div class="table-wrap">
        <table>
          <thead><tr><th>奖级</th><th>中奖条件</th><th class="num">中奖组合数</th>
          <th class="num">单注概率</th><th class="num">约合</th><th class="num">单注奖金（估）</th></tr></thead>
          <tbody>{prob_table}</tbody>
        </table>
      </div>
      <p class="cap">合计：{SP.any_combos:,} 种中奖可能 / {SP.total_combos:,}，命中任意奖 {zh_pct(p_any)}（约 1/{1/p_any:.2f}）。</p>
    </div>
    <div class="ev-grid">{ev_html}</div>
    <div class="note warn">单注期望奖金 {bt['ev']:.2f} 元 &lt; 成本 {price} 元，长期返奖率约 {zh_pct(bt['return_rate'], 1)}。这是彩票的数学设计，不是选号能改变的。</div>
  </section>

  <section id="sec-backtest">
    <div class="sec-head"><span class="sec-no">05</span><h2>蒙特卡洛回测</h2>
      <p>模拟 {bt['sims']:,} 期开奖（每期 {bt['tickets']} 注，成本 {bt['cost']} 元），策略选号与固定机选对比。</p></div>
    <div class="compare">
      <div class="cmp-card">
        <div class="cmp-tag">策略 {bt['tickets']} 注</div>
        <div class="cmp-big">{zh_pct(s['hit_rate'], 3)}</div>
        <div class="cmp-label">单注命中任意奖</div>
        <div class="cmp-line"><span>固定奖返奖率</span><b>{zh_pct(s['roi_fixed'], 1)}</b></div>
        <div class="cmp-line"><span>每期固定奖回收</span><b>{s['avg_return_fixed']:.2f} 元</b></div>
        <div class="cmp-line"><span>盈利期占比</span><b>{zh_pct(s['profit_rate'], 2)}</b></div>
        <div class="cmp-line"><span>单期最高回收</span><b>{s['max']:,.0f} 元</b></div>
      </div>
      <div class="cmp-card alt">
        <div class="cmp-tag">机选 {bt['tickets']} 注</div>
        <div class="cmp-big">{zh_pct(rd['hit_rate'], 3)}</div>
        <div class="cmp-label">单注命中任意奖</div>
        <div class="cmp-line"><span>固定奖返奖率</span><b>{zh_pct(rd['roi_fixed'], 1)}</b></div>
        <div class="cmp-line"><span>每期固定奖回收</span><b>{rd['avg_return_fixed']:.2f} 元</b></div>
        <div class="cmp-line"><span>盈利期占比</span><b>{zh_pct(rd['profit_rate'], 2)}</b></div>
        <div class="cmp-line"><span>单期最高回收</span><b>{rd['max']:,.0f} 元</b></div>
      </div>
    </div>
    <div class="note">{'、'.join(SP.rank_names[r] for r in SP.floating_ranks)}为浮动奖，在 {bt['sims']:,} 期 × {bt['tickets']} 注的样本中几乎不会出现，
      因此回测采用<b>固定奖返奖率</b>比较（理论值 {zh_pct(bt['return_rate_fixed'], 1)}）；含浮动奖的理论总返奖率约
      {zh_pct(bt['return_rate'], 1)}，需要数千万注量级才能体现。两列返奖率的小幅差异主要来自
      固定奖各奖级的随机波动，命中率差异并不显著（z = {bt['z']:.2f}）。</div>
    <div class="card" style="margin-top:18px">
      <div class="table-wrap">
        <table>
          <thead><tr><th>奖级</th><th class="num">策略命中次数</th><th class="num">机选命中次数</th></tr></thead>
          <tbody>{bt_table}</tbody>
        </table>
      </div>
      <p class="cap">差异检验 z = {bt['z']:.2f}，{diff_txt}（|z| &lt; 2 即与随机无异）。策略命中率 {zh_pct(s['hit_rate'], 3)} vs 理论 {zh_pct(p_any, 3)}。</p>
    </div>
  </section>

  <section id="sec-recent">
    <div class="sec-head"><span class="sec-no">06</span><h2>最近 10 期开奖</h2></div>
    <div class="card">
      <div class="table-wrap">
        <table class="recent">
          <thead><tr><th>期号</th><th>开奖日</th><th>开奖号码</th><th class="num">和值</th><th class="num">奇偶</th></tr></thead>
          <tbody>{recent_html}</tbody>
        </table>
      </div>
    </div>
  </section>

  <footer>
    <p><b>免责声明</b>：本页面由历史数据统计与蒙特卡洛模拟生成，仅用于数据分析、概率教学与程序演示，不构成任何购彩建议。彩票开奖相互独立，历史规律不能预测未来；请理性对待，未成年人不得购彩。</p>
    <p>数据来源：500.com {SP.display['org']}·{SP.display['name']}历史开奖页（{an['start']}–{an['end']}） · 概率按官方奖级规则用组合数学计算 · 生成工具：lottery_sim.py --game {SP.id} · 固定奖={fixed_txt}</p>
  </footer>
</main>

<script>
document.querySelectorAll('.copy').forEach(function(btn){{
  btn.addEventListener('click', function(){{
    var text = btn.getAttribute('data-copy');
    function done(){{ btn.textContent='已复制'; setTimeout(function(){{ btn.textContent='复制'; }}, 1200); }}
    if (navigator.clipboard && window.isSecureContext) {{
      navigator.clipboard.writeText(text).then(done).catch(fallback);
    }} else {{ fallback(); }}
    function fallback(){{
      var ta = document.createElement('textarea');
      ta.value = text; ta.style.position='fixed'; ta.style.opacity='0';
      document.body.appendChild(ta); ta.select();
      try {{ document.execCommand('copy'); done(); }} catch(e) {{ btn.textContent='复制失败'; }}
      document.body.removeChild(ta);
    }}
  }});
}});
</script>
</body>
</html>
"""
    return _apply_style(html)


REPORT_CSS = """
*{box-sizing:border-box;margin:0;padding:0}
:root{
  --red:@@RED@@;--red-dark:@@RED_DARK@@;--blue:@@SUB@@;--gold:#c9a227;
  --ink:#171a22;--muted:#697086;--line:#e7e9f1;--bg:#f4f5f9;--card:#fff;
}
html{-webkit-font-smoothing:antialiased}
body{
  font-family:-apple-system,BlinkMacSystemFont,"PingFang SC","Hiragino Sans GB","Microsoft YaHei",sans-serif;
  background:var(--bg);color:var(--ink);line-height:1.6;
}
.hero{
  background:radial-gradient(1200px 420px at 12% -18%,@@HERO@@,transparent 60%),
             radial-gradient(900px 380px at 92% 0%,@@HERO_SUB@@,transparent 62%),
             linear-gradient(135deg,#11141c 0%,#1a1f2c 55%,#2a1019 100%);
  color:#fff;padding:54px 24px 44px;
}
.hero-inner{max-width:1160px;margin:0 auto}
.badge{
  display:inline-block;font-size:12px;letter-spacing:.12em;padding:5px 12px;border-radius:999px;
  background:rgba(255,255,255,.10);border:1px solid rgba(255,255,255,.22);color:#ffd9df;margin-bottom:18px;
}
.hero h1{font-size:clamp(26px,3.4vw,42px);font-weight:800;letter-spacing:-.01em}
.hero h1 span{color:#ff5a70}
.sub{color:#aab1c4;margin-top:10px;font-size:14px}
.hero-notes{display:flex;gap:10px;flex-wrap:wrap;margin-top:20px}
.hero-notes span{
  font-size:12px;color:#d8dce8;background:rgba(255,255,255,.07);
  border:1px solid rgba(255,255,255,.12);padding:5px 12px;border-radius:999px;
}
main{max-width:1160px;margin:0 auto;padding:34px 22px 60px}
section{margin-bottom:44px}
.kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(165px,1fr));gap:14px;margin-top:-58px;position:relative;z-index:2}
.kpi{
  background:var(--card);border:1px solid var(--line);border-radius:16px;padding:16px 18px;
  box-shadow:0 10px 30px rgba(18,22,36,.07);
}
.kpi-label{font-size:12px;color:var(--muted);letter-spacing:.02em}
.kpi-value{font-size:24px;font-weight:800;margin-top:3px;letter-spacing:-.02em}
.kpi-sub{font-size:11px;color:#9aa0b2;margin-top:2px}
.sec-head{display:flex;align-items:baseline;gap:12px;flex-wrap:wrap;margin-bottom:16px}
.sec-no{
  display:inline-grid;place-items:center;min-width:38px;height:26px;border-radius:8px;
  background:var(--ink);color:#fff;font-size:12px;font-weight:700;letter-spacing:.08em;
}
.sec-head h2{font-size:20px;letter-spacing:-.01em}
.sec-head p{flex:1 1 320px;color:var(--muted);font-size:13px}
.grid2{display:grid;grid-template-columns:1fr 1fr;gap:18px}
.grid2.start{align-items:start}
.side-stack{display:grid;gap:18px;align-content:start}
.facts{display:grid;margin-top:2px}
.fact{display:flex;justify-content:space-between;gap:12px;font-size:12.5px;padding:7px 0;border-bottom:1px dashed #eef0f6;color:#5b6276}
.fact:last-child{border-bottom:none}
.fact b{color:#222634;font-weight:700;font-variant-numeric:tabular-nums}
.card{
  background:var(--card);border:1px solid var(--line);border-radius:18px;padding:20px;
  box-shadow:0 8px 26px rgba(18,22,36,.05);
}
.card h3{font-size:15px;margin-bottom:10px}
.card h4{font-size:13px}
.chart svg{width:100%;height:auto;display:block;margin-top:6px}
.chart .cap{margin-bottom:2px}
.cap{font-size:12px;color:var(--muted)}
.axis{font-size:9px;fill:#9aa0b2;font-family:inherit}
.val{font-size:9px;fill:#6b7280;font-family:inherit}
.temp-grid{display:grid;gap:8px}
.cell{
  position:relative;border-radius:12px;padding:10px 6px 8px;text-align:center;
  border:1px solid rgba(20,24,40,.05);transition:transform .15s ease;
}
.cell:hover{transform:translateY(-2px)}
.cell-n{font-size:17px;font-weight:800;letter-spacing:.02em}
.cell-f{font-size:10px;opacity:.85;margin-top:1px}
.cell-o{font-size:9px;opacity:.65}
.tag{
  position:absolute;top:5px;right:5px;font-style:normal;font-size:9px;line-height:1;
  padding:2px 4px;border-radius:5px;font-weight:700;
}
.tag.hot{background:rgba(255,255,255,.22);color:#fff}
.tag.cold{background:rgba(23,26,34,.58);color:#fff}
.legend{display:flex;align-items:center;gap:6px;font-size:11px;color:var(--muted);margin-top:12px}
.lg-hot,.lg-cold{width:10px;height:10px;border-radius:3px;display:inline-block}
.lg-hot{background:var(--red);margin-left:2px}
.lg-cold{background:#c3c8d6;margin-left:10px}
.mini-title{margin-top:16px;margin-bottom:4px;color:#3a4052}
.rankline{font-size:12px;color:#4b5164;margin-top:2px}
.zones{margin-top:18px}
.zonebar{display:flex;height:30px;border-radius:9px;overflow:hidden;margin:10px 0 8px;font-size:11px;color:#fff;font-weight:600}
.zonebar span{display:grid;place-items:center;white-space:nowrap}
.tickets{display:grid;grid-template-columns:1fr;gap:12px}
.ticket{
  background:var(--card);border:1px solid var(--line);border-left:4px solid var(--red);
  border-radius:14px;padding:14px 18px;display:flex;flex-wrap:wrap;align-items:center;gap:14px;
  box-shadow:0 6px 18px rgba(18,22,36,.04);
}
.ticket-head{display:flex;align-items:center;gap:10px;min-width:86px}
.ticket-no{font-size:12px;font-weight:700;color:var(--muted);letter-spacing:.04em}
.copy{
  border:1px solid var(--line);background:#fafbfe;color:#555c70;font-size:11px;
  padding:3px 9px;border-radius:999px;cursor:pointer;font-family:inherit;
}
.copy:hover{border-color:var(--red);color:var(--red)}
.ticket-balls{flex:1 1 @@BALL_FLEX@@}
.ball-row{display:inline-flex;align-items:center;gap:6px;flex-wrap:wrap}
.ball{
  display:inline-grid;place-items:center;width:38px;height:38px;border-radius:50%;
  color:#fff;font-weight:800;font-size:14px;letter-spacing:.02em;
  box-shadow:inset 0 -2px 5px rgba(0,0,0,.16),0 3px 8px rgba(18,22,36,.12);
}
.ball.main{background:@@MAIN_GRAD@@}
.ball.sub{background:@@SUB_GRAD@@}
.ball-sep{color:#b6bccb;font-weight:700;padding:0 2px}
.ticket-meta{display:flex;gap:14px;flex-wrap:wrap;font-size:11px;color:var(--muted)}
.ticket-meta b{color:#2b3040;font-weight:700}
.note{
  margin-top:14px;background:#eef4ff;border:1px solid #d9e5ff;color:#324a78;
  padding:12px 15px;border-radius:12px;font-size:12.5px;
}
.note.warn{background:#fff8e8;border-color:#f3e2b8;color:#6b5320}
.table-wrap{overflow-x:auto}
table{width:100%;border-collapse:collapse;font-size:13px}
thead th{
  text-align:left;font-size:11px;font-weight:700;color:#8a90a2;letter-spacing:.04em;
  padding:8px 10px;border-bottom:1px solid var(--line);white-space:nowrap;
}
tbody td{padding:9px 10px;border-bottom:1px solid #f0f1f6;vertical-align:middle}
tbody tr:last-child td{border-bottom:none}
tbody tr:hover{background:#fafbff}
tr.jackpot{background:#fff6f7}
tr.jackpot td:first-child{color:var(--red-dark)}
.num{text-align:right;font-variant-numeric:tabular-nums}
.mini{font-size:10px;color:#9aa0b2;margin-left:2px}
.recent .ball{width:30px;height:30px;font-size:12px;box-shadow:none}
.ev-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));gap:12px;margin-top:16px}
.ev{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:14px 16px}
.ev-label{font-size:11px;color:var(--muted)}
.ev-value{font-size:20px;font-weight:800;margin-top:2px}
.ev-sub{font-size:10.5px;color:#9aa0b2;margin-top:1px}
.compare{display:grid;grid-template-columns:1fr 1fr;gap:18px}
.cmp-card{
  background:linear-gradient(160deg,#fff,#fff8f8);border:1px solid #f3d7dc;border-radius:18px;padding:20px;
  box-shadow:0 8px 26px @@SHADOW_MAIN@@;
}
.cmp-card.alt{background:linear-gradient(160deg,#fff,#f6f9ff);border-color:#d9e5ff;box-shadow:0 8px 26px rgba(31,111,235,.06)}
.cmp-tag{font-size:12px;font-weight:700;color:var(--muted);letter-spacing:.06em}
.cmp-big{font-size:34px;font-weight:800;letter-spacing:-.02em;margin-top:6px;color:var(--red-dark)}
.cmp-card.alt .cmp-big{color:@@SUB_DARK@@}
.cmp-label{font-size:11px;color:var(--muted);margin-bottom:12px}
.cmp-line{display:flex;justify-content:space-between;font-size:12px;padding:6px 0;border-top:1px dashed #eef0f6;color:#5b6276}
.cmp-line b{color:#222634}
footer{border-top:1px solid var(--line);padding-top:20px;font-size:11.5px;color:#8a90a2}
footer p+p{margin-top:8px}
@media (max-width:900px){
  .grid2,.compare{grid-template-columns:1fr}
  .kpis{margin-top:22px}
  .hero{padding:38px 18px 30px}
  .ticket{gap:10px}
}
@media print{
  body{background:#fff}
  .hero{background:#1a1f2c !important;-webkit-print-color-adjust:exact;print-color-adjust:exact}
  .copy{display:none}
  .card,.kpi,.ticket,.ev,.cmp-card{box-shadow:none}
  section{break-inside:avoid}
}
"""


def write_report(an: dict, tickets: list, bt: dict, strategy: str) -> None:
    RT.out_dir.mkdir(parents=True, exist_ok=True)
    html = build_report(an, tickets, bt, strategy)
    _assert_rendered(html, REPORT_HTML)
    REPORT_HTML.write_text(html, encoding="utf-8")
    print(f"\n✓ 报告已生成：{REPORT_HTML}")


def _assert_rendered(html: str, path: Path) -> None:
    """交付前闸门：不允许有未替换的注入/样式占位符残留。"""
    for token in ("/*__", "@@"):
        if token in html:
            head = html[html.index(token) - 40:html.index(token) + 40].replace("\n", " ")
            raise SystemExit(f"{path} 存在未替换的占位符 {token!r}：…{head}…")


# ---------------------------------------------------------------------------
# 七、战绩台账（canonical 数据模型 + 跨进程文件锁）
# ---------------------------------------------------------------------------
STATUS_LABEL = {"pending": "待开奖", "settled": "已结算"}

# 台账内部一律用 {"main": [...], "sub": [...]}；旧键（front/back、red/blue）只用于读取。
_LEDGER_DEPTH = 0


def _now_text() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


@contextlib.contextmanager
def _ledger_lock():
    """台账 read-modify-write 的互斥：同进程用可重入锁，跨进程再加 fcntl.flock。

    两个玩法各自的 runtime/<game>/data/ledger.lock 互不影响；可重入计数保证
    嵌套调用（sync_once → register_batch → save_ledger）只上一次文件锁。
    """
    global _LEDGER_DEPTH
    LOCK.acquire()
    _LEDGER_DEPTH += 1
    handle = None
    try:
        if _LEDGER_DEPTH == 1 and fcntl is not None:
            RT.ensure()
            handle = open(str(LEDGER_LOCK), "a+")
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        yield
    finally:
        _LEDGER_DEPTH -= 1
        if handle is not None:
            with contextlib.suppress(OSError):
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
            handle.close()
        LOCK.release()


def _next_draw(latest: dict, now: datetime | None = None) -> tuple:
    """推算下一期期号与开奖日；已过当期停售时刻则顺延到下一期。"""
    now = now or datetime.now()
    day = datetime.strptime(latest["date"], "%Y-%m-%d").date()
    period = int(latest["period"])
    close_time = datetime.strptime(SP.schedule["sales_close"], "%H:%M").time()
    while True:
        day += timedelta(days=1)
        if day.weekday() not in SP.draw_weekdays:
            continue
        period += 1
        if day.year % 100 != period // 1000:
            period = (day.year % 100) * 1000 + 1
        cutoff = datetime.combine(day, close_time)
        if cutoff > now:
            break
    return period, day.isoformat()


def _draw_datetime(date_text: str) -> datetime:
    return datetime.strptime(f"{date_text} {SP.schedule['draw_clock']}", "%Y-%m-%d %H:%M")


def _ticket_body(t: dict) -> str:
    """批次指纹的号码串：主区 + 副区都用两位数字补零，与旧实现逐字符一致。"""
    return (",".join(f"{x:02d}" for x in t["main"]) + "+"
            + ",".join(f"{x:02d}" for x in t["sub"]))


def _batch_fingerprint(target_period: int, tickets: list) -> str:
    body = f"{target_period}|" + ";".join(_ticket_body(t) for t in tickets)
    return hashlib.sha1(body.encode("utf-8")).hexdigest()


def _as_int_list(value, zone: dict) -> list:
    seq = list(value) if isinstance(value, (list, tuple)) else [value]
    if len(seq) != zone["pick"]:
        raise ValueError(f"{zone['label']}必须是 {zone['pick']} 个号码")
    try:
        return sorted({int(x) for x in seq})
    except (TypeError, ValueError):
        raise ValueError("号码必须是整数") from None


def _zone_list(item: dict, zi: int) -> list:
    """取一张票某区的号码：优先 canonical key，其次规格 legacy_keys（含标量蓝球）。"""
    zone = _zone(zi)
    if zone["key"] in item:
        return _as_int_list(item[zone["key"]], zone)
    for legacy in zone["legacy_keys"]:
        if legacy in item:
            return _as_int_list(item[legacy], zone)
    names = [zone["key"]] + list(zone["legacy_keys"])
    raise ValueError(f"缺少{zone['label']}号码（键名应为 {' / '.join(names)}）")


def _migrate_ticket(t):
    """把旧写法（red/blue、front/back）换成 canonical；无法识别时原样返回，不丢数据。"""
    if not isinstance(t, dict):
        return t
    if all(z["key"] in t for z in SP.zones):
        return {"main": list(t["main"]), "sub": list(t["sub"])}
    try:
        return {"main": _zone_list(t, 0), "sub": _zone_list(t, 1)}
    except ValueError:
        return t


def _prize_zone(p: dict, zi: int) -> list:
    """已结算明细里的号码：新记录读 canonical，旧记录读 legacy 键。"""
    zone = _zone(zi)
    if zone["key"] in p:
        return [int(x) for x in p[zone["key"]]]
    for legacy in zone["legacy_keys"]:
        if legacy in p:
            value = p[legacy]
            return [int(value)] if isinstance(value, int) else [int(x) for x in value]
    return []


def _prize_hit(p: dict, zi: int) -> int:
    """已结算明细里的命中数：新记录读 main_hit/sub_hit，旧记录读 red_hit 等 legacy 键。"""
    zone = _zone(zi)
    for name in [zone["key"]] + list(zone["legacy_keys"]):
        key = f"{name}_hit"
        if key in p:
            return int(p[key])
    return 0


def load_ledger() -> dict:
    data: dict = {}
    if LEDGER.exists():
        try:
            data = json.loads(LEDGER.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            data = {}
    if not isinstance(data, dict):
        data = {}
    data.setdefault("version", 1)
    data.setdefault("updated_at", "")
    batches = data.get("batches")
    if not isinstance(batches, list):
        batches = []
    out = []
    for b in batches:
        if not isinstance(b, dict):
            continue
        # 只补默认值、只改号码写法：status / late / settled 一律保留，已结算的批次不重算
        b.setdefault("status", "pending")
        b.setdefault("late", False)
        b.setdefault("tickets", [])
        b["tickets"] = [_migrate_ticket(t) for t in b["tickets"]]
        out.append(b)
    data["batches"] = out
    return data


def save_ledger(ledger: dict) -> None:
    RT.ensure()
    ledger["updated_at"] = _now_text()
    tmp = LEDGER.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(ledger, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(LEDGER)   # 原子替换：并发读不到半个文件


def _clean_tickets(raw) -> list:
    if not isinstance(raw, list):
        raise ValueError("tickets 必须是数组")
    out, seen = [], set()
    for item in raw:
        if not isinstance(item, dict):
            raise ValueError("每组号码必须是对象")
        zones = []
        for zi, zone in enumerate(SP.zones):
            vals = _zone_list(item, zi)
            if len(vals) != zone["pick"] or not all(1 <= x <= zone["max"] for x in vals):
                shape = "整数" if zone["pick"] == 1 else "不重复整数"
                raise ValueError(
                    f"{zone['label']}必须是 {zone['pick']} 个 1~{zone['max']} 的{shape}")
            zones.append(vals)
        key = (tuple(zones[0]), tuple(zones[1]))
        if key in seen:
            continue
        seen.add(key)
        out.append({"main": zones[0], "sub": zones[1]})
    if not out:
        raise ValueError("至少要有 1 组号码")
    return out


def _floating_estimate(draws: list, period: int, rank: int) -> int:
    first_rank = min(SP.floating_ranks)
    key = "first_prize" if rank == first_rank else "second_prize"
    vals = [d.get(key, 0) for d in draws if d["period"] <= period and d.get(key, 0) > 0]
    if vals:
        return round(sum(vals) / len(vals))
    return SP.floating_fallback["first" if key == "first_prize" else "second"]


def _ticket_zones(t: dict) -> tuple:
    """结算时取号码：canonical 优先，未迁移的旧票也能按 legacy 键读出来。"""
    try:
        return _zone_list(t, 0), _zone_list(t, 1)
    except ValueError as exc:
        raise SystemExit(f"台账里有无法识别的号码组：{exc}") from None


def settle_ledger(ledger: dict, draws: list) -> int:
    """把所有已到开奖期、但仍待结算的批次逐一比对。返回本次结算批次数。"""
    price = SP.ticket_price
    by_period = {d["period"]: d for d in draws}
    first_rank = min(SP.floating_ranks)
    changed = 0
    for b in ledger.get("batches", []):
        if b.get("status") == "settled":
            continue
        draw = by_period.get(b.get("target_period"))
        if not draw:
            continue
        try:
            created = datetime.fromisoformat(b.get("created_at", "2000-01-01 00:00:00"))
        except ValueError:
            created = datetime(2000, 1, 1)
        late = created > _draw_datetime(draw["date"])

        prizes = []
        total = 0.0
        wins = 0
        best = 0
        estimated = False
        for i, t in enumerate(b.get("tickets", []), 1):
            t_main, t_sub = _ticket_zones(t)
            main_hit = len(set(t_main) & set(draw["main"]))
            sub_hit = len(set(t_sub) & set(draw["sub"]))
            rank = _rank(main_hit, sub_hit)
            amount = 0.0
            note = ""
            if rank in SP.floating_ranks:
                key = "first_prize" if rank == first_rank else "second_prize"
                actual = draw.get(key) or 0
                if actual > 0:
                    amount = float(actual)
                else:
                    amount = float(_floating_estimate(draws, draw["period"], rank))
                    note = "浮动奖当期无人中，按历史均值估算"
                    estimated = True
            elif rank:
                amount = float(SP.fixed_prize[rank])
            if rank:
                wins += 1
                total += amount
                best = rank if best == 0 else min(best, rank)
            prizes.append({
                "no": i,
                "main": t_main, "sub": t_sub,
                "main_hit": main_hit, "sub_hit": sub_hit,
                "rank": rank, "amount": amount, "note": note,
            })
        b["status"] = "settled"
        b["late"] = late
        b["settled"] = {
            "period": draw["period"],
            "date": draw["date"],
            "main": draw["main"], "sub": draw["sub"],
            "first_prize": draw["first_prize"],
            "second_prize": draw["second_prize"],
            "cost": len(b.get("tickets", [])) * price,
            "total": total,
            "wins": wins,
            "best_rank": best,
            "estimated": estimated,
            "prizes": prizes,
        }
        changed += 1
    return changed


def register_batch(tickets, strategy: str = "balanced", seed: str = "",
                   source: str = "app", draws: list | None = None,
                   target_period: int | None = None,
                   now: datetime | None = None) -> dict:
    """登记一批推荐号码；同一目标期内完全相同的号码只记一次。"""
    cleaned = _clean_tickets(tickets)
    with _ledger_lock():
        ledger = load_ledger()
        if draws is None:
            draws = load_history()
        settle_ledger(ledger, draws)
        latest = draws[-1]
        auto_period, auto_date = _next_draw(latest, now)
        tp = int(target_period or auto_period)
        drawn = next((d for d in draws if d["period"] == tp), None)
        target_date = drawn["date"] if drawn else auto_date
        fp = _batch_fingerprint(tp, cleaned)
        for b in ledger["batches"]:
            if b.get("fingerprint") == fp:
                save_ledger(ledger)
                write_ledger_outputs(ledger, draws)
                return {"batch": b, "duplicate": True}

        stamp = datetime.now().strftime("%Y%m%d%H%M%S")
        batch = {
            "id": f"{tp}-{stamp}-{fp[:4]}",
            "fingerprint": fp,
            "created_at": _now_text(),
            "source": source,
            "strategy": strategy,
            "seed": str(seed),
            "target_period": tp,
            "target_date": target_date,
            "status": "pending",
            "late": False,
            "tickets": cleaned,
        }
        ledger["batches"].append(batch)
        settle_ledger(ledger, draws)
        save_ledger(ledger)
        write_ledger_outputs(ledger, draws)
        return {"batch": batch, "duplicate": False}


def ledger_stats(ledger: dict) -> dict:
    price = SP.ticket_price
    batches = ledger.get("batches", [])
    valid = [b for b in batches if b.get("status") == "settled" and not b.get("late")]
    pending = [b for b in batches if b.get("status") == "pending"]
    late = [b for b in batches if b.get("status") == "settled" and b.get("late")]
    tickets = sum(len(b.get("tickets", [])) for b in valid)
    cost = tickets * price
    winnings = sum(b["settled"]["total"] for b in valid if b.get("settled"))
    wins = sum(b["settled"]["wins"] for b in valid if b.get("settled"))
    rank_counts: Counter = Counter()
    for b in valid:
        for p in (b.get("settled") or {}).get("prizes", []):
            if p.get("rank"):
                rank_counts[p["rank"]] += 1
    best = min(rank_counts) if rank_counts else 0
    return {
        "batches": len(batches),
        "settled": len(valid),
        "pending": len(pending),
        "late": len(late),
        "tickets": tickets,
        "wins": wins,
        "hit_rate": wins / tickets if tickets else 0.0,
        "cost": cost,
        "winnings": winnings,
        "net": winnings - cost,
        "roi": winnings / cost if cost else 0.0,
        "pending_cost": sum(len(b.get("tickets", [])) * price for b in pending),
        "all_cost": sum(len(b.get("tickets", [])) * price for b in batches),
        "rank_counts": {str(r): rank_counts.get(r, 0) for r in range(1, SP.rank_count + 1)},
        "best_rank": best,
    }


def _batch_status_text(b: dict) -> str:
    if b.get("status") == "pending":
        return "待开奖"
    return "补录" if b.get("late") else "已结算"


def _balls_text(nums: list) -> str:
    return " ".join(f"{x:02d}" for x in nums)


def write_ledger_csv(ledger: dict) -> None:
    RT.ensure()
    price = SP.ticket_price
    rows = sorted(ledger.get("batches", []), key=lambda b: b.get("created_at", ""))
    with LEDGER_CSV.open("w", newline="", encoding="utf-8-sig") as fh:
        w = csv.writer(fh)
        w.writerow(["批次号", "生成时间", "目标期号", "目标开奖日", "状态",
                    "组数", f"投入(元)", "中奖注数", "奖金(元)", "盈亏(元)",
                    "最高奖级", "备注"])
        for b in rows:
            n = len(b.get("tickets", []))
            s = b.get("settled") or {}
            settled = b.get("status") == "settled"
            best = s.get("best_rank", 0)
            note = ""
            if b.get("late"):
                note = "开奖后补录，不计入战绩"
            elif s.get("estimated"):
                note = "含估算奖金"
            w.writerow([
                b.get("id", ""), b.get("created_at", ""), b.get("target_period", ""),
                b.get("target_date", ""), _batch_status_text(b), n, n * price,
                s.get("wins", "") if settled else "",
                round(s.get("total", 0), 2) if settled else "",
                round(s.get("total", 0) - n * price, 2) if settled else "",
                SP.rank_names.get(best, "未中奖") if settled else "",
                note,
            ])


def write_ledger_detail_csv(ledger: dict) -> None:
    RT.ensure()
    ml, sl = SP.main["label"], SP.sub["label"]
    batches = sorted(ledger.get("batches", []), key=lambda b: b.get("created_at", ""))
    with LEDGER_DETAIL_CSV.open("w", newline="", encoding="utf-8-sig") as fh:
        w = csv.writer(fh)
        w.writerow(["批次号", "目标期号", "开奖期号", "组号", ml, sl,
                    f"命中{ml}", f"命中{sl}", "奖级", "奖金(元)", "备注"])
        for b in batches:
            s = b.get("settled") or {}
            if b.get("status") != "settled":
                continue
            for p in s.get("prizes", []):
                w.writerow([
                    b.get("id", ""), b.get("target_period", ""), s.get("period", ""),
                    p["no"], _balls_text(_prize_zone(p, 0)),
                    _balls_text(_prize_zone(p, 1)),
                    _prize_hit(p, 0), _prize_hit(p, 1),
                    SP.rank_names.get(p["rank"], "未中奖"),
                    round(p["amount"], 2), p.get("note", ""),
                ])


def _avg_from_draws(draws: list) -> dict:
    """只取概率表需要的两个均值字段，让战绩页返奖率也现场推导。"""
    first = [d["first_prize"] for d in draws if d.get("first_prize")]
    second = [d["second_prize"] for d in draws if d.get("second_prize")]
    return {
        "first_prize_avg": statistics.mean(first) if first else SP.prize_avg_fallback["first"],
        "second_prize_avg": statistics.mean(second) if second else SP.prize_avg_fallback["second"],
    }


def fixed_prize_text() -> str:
    """固定奖说明文案：奖级名与金额都来自规格。"""
    items = sorted(SP.fixed_prize.items())
    return "、".join(f"{SP.rank_names[r]} {v} 元" for r, v in items)


def settle_rule_text() -> str:
    floating = "、".join(SP.rank_names[r] for r in sorted(SP.floating_ranks))
    return (f"结算规则：每注按 {SP.ticket_price} 元计；固定奖用规格里的奖级金额"
            f"（{fixed_prize_text()}）；{floating}用当期开奖公告的单注奖金，"
            f"若当期该奖级无人中则按历史均值估算并在明细里标注。"
            f"统计只包含开奖前登记的有效批次。")


LEDGER_CSS = """
*{box-sizing:border-box;margin:0;padding:0}
:root{--red:@@RED@@;--blue:@@SUB@@;--ink:#171a22;--muted:#6b7285;--line:#e6e9f1;
  --bg:#f4f5f9;--card:#fff;--green:#0f8a4a}
body{font-family:-apple-system,BlinkMacSystemFont,"PingFang SC","Hiragino Sans GB","Microsoft YaHei",sans-serif;
  background:var(--bg);color:var(--ink);line-height:1.6;-webkit-font-smoothing:antialiased}
.hero{background:radial-gradient(900px 340px at 8% -20%,@@HERO@@,transparent 60%),
  radial-gradient(760px 320px at 96% 0%,@@HERO_SUB@@,transparent 62%),
  linear-gradient(135deg,#11141c,#1b2030 58%,#2b1019);color:#fff;padding:38px 22px 58px}
.hero-inner{max-width:1080px;margin:0 auto}
.badge{display:inline-block;font-size:11px;letter-spacing:.12em;padding:4px 11px;border-radius:999px;
  background:rgba(255,255,255,.1);border:1px solid rgba(255,255,255,.22);color:#ffd9df;margin-bottom:13px}
h1{font-size:clamp(24px,3.2vw,34px);font-weight:800;letter-spacing:-.01em}
h1 span{color:#ff5a70}
.sub{color:#aab1c4;font-size:12.5px;margin-top:7px}
main{max-width:1080px;margin:0 auto;padding:0 22px 54px}
.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));gap:12px;
  margin-top:-30px;position:relative;z-index:2}
.card{background:var(--card);border:1px solid var(--line);border-radius:16px;padding:14px 16px;
  box-shadow:0 12px 30px rgba(18,22,36,.08)}
.card .lab{font-size:10.5px;color:var(--muted);letter-spacing:.04em}
.card .val{font-size:20px;font-weight:800;margin-top:3px;letter-spacing:-.01em}
.card .sub2{font-size:10.5px;color:#9aa0b2;margin-top:1px}
.pos{color:var(--green)}.neg{color:var(--red)}
.note{margin-top:16px;background:#eef4ff;border:1px solid #d9e5ff;color:#324a78;padding:11px 14px;
  border-radius:11px;font-size:12.5px}
.warn{margin-top:10px;background:#fff7e8;border:1px solid #f3dfb6;color:#7a5a16;padding:11px 14px;
  border-radius:11px;font-size:12.5px}
.section{margin-top:28px}
.section-head{display:flex;align-items:flex-end;justify-content:space-between;gap:14px;flex-wrap:wrap;margin-bottom:11px}
.section-head h2{font-size:18px}
.section-head p{font-size:11.5px;color:var(--muted);margin-top:2px}
.tablewrap{background:var(--card);border:1px solid var(--line);border-radius:16px;overflow:auto}
table{width:100%;border-collapse:collapse;font-size:12.3px;min-width:760px}
th{text-align:left;font-size:10.4px;color:#8a90a2;letter-spacing:.04em;padding:10px 13px;
  border-bottom:1px solid var(--line);font-weight:700;white-space:nowrap}
td{padding:9px 13px;border-bottom:1px solid #f0f1f6;vertical-align:middle}
tr:last-child td{border-bottom:none}
td.num{text-align:right;font-variant-numeric:tabular-nums;color:#5b6276}
code{font-size:10.8px;color:#6b7285;background:#f4f5f9;padding:2px 6px;border-radius:5px}
.ball{display:inline-grid;place-items:center;width:24px;height:24px;border-radius:50%;color:#fff;
  font-weight:800;font-size:10.5px;margin-right:2px}
.ball.main{background:@@MAIN_GRAD@@}
.ball.sub{background:@@SUB_GRAD@@}
.sep{color:#b6bccb;font-weight:700;padding:0 2px}
.tag{display:inline-block;font-size:10.5px;padding:2px 8px;border-radius:999px;white-space:nowrap}
.tag.pending{background:#eef1f8;color:#5b6276}
.tag.settled{background:#e7f6ee;color:#0f7a43}
.tag.late{background:#fff1df;color:#98601a}
.tag.win{background:#fdebee;color:@@RED_DARK@@}
.muted{color:#9aa0b2}
.empty{padding:26px;text-align:center;color:#9aa0b2;font-size:12.5px}
footer{margin-top:30px;border-top:1px solid var(--line);padding-top:15px;font-size:11px;color:#8a90a2}
footer p+p{margin-top:5px}
@media (max-width:760px){.hero{padding:30px 18px 50px}main{padding:0 16px 44px}.cards{grid-template-columns:repeat(2,1fr)}}
"""


def _ledger_ball_html(nums, zi: int) -> str:
    cls = "main" if zi == 0 else "sub"
    return "".join(f'<span class="ball {cls}">{x:02d}</span>' for x in nums)


def build_ledger_report(ledger: dict, draws: list) -> str:
    st = ledger_stats(ledger)
    price = SP.ticket_price
    ml, sl = SP.main["label"], SP.sub["label"]
    latest = draws[-1] if draws else None
    next_period, next_date = _next_draw(latest) if latest else ("—", "—")
    batches = sorted(ledger.get("batches", []), key=lambda b: b.get("created_at", ""), reverse=True)
    pending = [b for b in batches if b.get("status") == "pending"]
    settled = [b for b in batches if b.get("status") == "settled"]

    def batch_row(b: dict) -> str:
        n = len(b.get("tickets", []))
        s = b.get("settled") or {}
        status = _batch_status_text(b)
        tag_cls = "late" if b.get("late") else ("pending" if b.get("status") == "pending" else "settled")
        if b.get("status") == "settled":
            best = SP.rank_names.get(s.get("best_rank", 0), "未中奖")
            net = s.get("total", 0) - n * price
            net_cls = "pos" if net > 0 else ("neg" if net < 0 else "muted")
            wins = f'{s.get("wins", 0)} 注' if s.get("wins") else '<span class="muted">—</span>'
            amount = f'¥{s.get("total", 0):,.0f}'
            net_txt = f'{"+" if net > 0 else ""}¥{net:,.0f}'
            money = (f'<td class="num">{wins}</td><td class="num">{amount}</td>'
                     f'<td class="num {net_cls}">{net_txt}</td><td>{best}</td>')
        else:
            money = ('<td class="num muted">—</td><td class="num muted">—</td>'
                     '<td class="num muted">—</td><td class="muted">—</td>')
        return (f'<tr><td><code>{b.get("id", "")}</code><div class="muted" style="font-size:10.5px">'
                f'{b.get("created_at", "")}</div></td>'
                f'<td>{b.get("target_period", "")}<div class="muted" style="font-size:10.5px">'
                f'{b.get("target_date", "")}</div></td>'
                f'<td class="num">{n}</td><td class="num">¥{n * price:,}</td>'
                f'{money}<td><span class="tag {tag_cls}">{status}</span></td></tr>')

    batch_head = ('<tr><th>批次</th><th>目标期</th><th class="num">组数</th>'
                  '<th class="num">投入</th><th class="num">中奖</th>'
                  '<th class="num">奖金</th><th class="num">盈亏</th>'
                  '<th>最高奖级</th><th>状态</th></tr>')
    pending_rows = "".join(batch_row(b) for b in pending) or (
        '<tr><td colspan="9" class="empty">暂无待开奖批次。在模拟器里点“生成号码”即可自动登记。</td></tr>')
    settled_rows = "".join(batch_row(b) for b in settled[:80]) or (
        '<tr><td colspan="9" class="empty">还没有已结算批次。开奖后会自动比对。</td></tr>')

    detail_rows = []
    for b in settled:
        s = b.get("settled") or {}
        for p in s.get("prizes", []):
            rank = SP.rank_names.get(p.get("rank", 0), "未中奖")
            win_cls = ' class="tag win"' if p.get("rank") else ' class="muted"'
            detail_rows.append(
                f'<tr><td><code>{b.get("id", "")}</code></td><td>{s.get("period", "")}</td>'
                f'<td class="num">{p.get("no", "")}</td>'
                f'<td>{_ledger_ball_html(_prize_zone(p, 0), 0)}<span class="sep">+</span>'
                f'{_ledger_ball_html(_prize_zone(p, 1), 1)}</td>'
                f'<td>{_prize_hit(p, 0)}+{_prize_hit(p, 1)}</td>'
                f'<td><span{win_cls}>{rank}</span></td>'
                f'<td class="num">¥{p.get("amount", 0):,.0f}</td>'
                f'<td class="muted" style="font-size:10.5px">{p.get("note", "")}</td></tr>')
    detail_rows = detail_rows[:400]
    detail_html = "".join(detail_rows) or (
        '<tr><td colspan="8" class="empty">暂无已结算明细。</td></tr>')

    best = SP.rank_names.get(st["best_rank"], "暂无")
    net_cls = "pos" if st["net"] > 0 else ("neg" if st["net"] < 0 else "")
    latest_txt = (f'{latest["period"]} 期 · {latest["date"]} · '
                  f'{_balls_text(latest["main"])} + {_balls_text(latest["sub"])}') if latest else "—"
    updated = ledger.get("updated_at") or _now_text()
    warning = ""
    if st["late"]:
        warning = (f'<div class="warn">有 {st["late"]} 个批次是在开奖之后补录的，'
                   f'已单独标记、<b>不计入</b>上面的战绩统计。</div>')

    ev_rows = prize_table(_avg_from_draws(draws)) if draws else []
    ev_total = sum(r["ev"] for r in ev_rows)
    ev_fixed = sum(r["ev"] for r in ev_rows if not r["floating"])
    p_any = SP.any_combos / SP.total_combos
    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{SP.display['short']}推荐战绩 · 自动结算</title>
<style>{LEDGER_CSS}</style>
</head>
<body>
<header class="hero"><div class="hero-inner">
  <div class="badge">自动结算 · 仅用于数据模拟</div>
  <h1>{SP.display['short']} <span>推荐战绩台账</span></h1>
  <p class="sub">最近开奖：{latest_txt}　·　下一期：{next_period} 期（{next_date}）　·　更新于 {updated}</p>
</div></header>
<main>
  <div class="cards">
    <div class="card"><div class="lab">已结算批次</div><div class="val">{st["settled"]}</div>
      <div class="sub2">待开奖 {st["pending"]} 批 · 补录 {st["late"]} 批</div></div>
    <div class="card"><div class="lab">已结算投入</div><div class="val">¥{st["cost"]:,}</div>
      <div class="sub2">{st["tickets"]} 注 × {price} 元</div></div>
    <div class="card"><div class="lab">累计奖金</div><div class="val">¥{st["winnings"]:,.0f}</div>
      <div class="sub2">返奖率 {zh_pct(st["roi"], 1)}</div></div>
    <div class="card"><div class="lab">净收益</div><div class="val {net_cls}">{"+" if st["net"] > 0 else ""}¥{st["net"]:,.0f}</div>
      <div class="sub2">奖金 − 投入</div></div>
    <div class="card"><div class="lab">中奖注数</div><div class="val">{st["wins"]} / {st["tickets"]}</div>
      <div class="sub2">命中率 {zh_pct(st["hit_rate"], 2)}</div></div>
    <div class="card"><div class="lab">最高奖级</div><div class="val">{best}</div>
      <div class="sub2">待开奖投入 ¥{st["pending_cost"]:,}</div></div>
  </div>
  <div class="note">{settle_rule_text()}</div>
  {warning}
  <section class="section">
    <div class="section-head"><div><h2>待开奖批次</h2>
      <p>开奖数据更新后会自动比对，无需手动操作。</p></div></div>
    <div class="tablewrap"><table><thead>{batch_head}</thead><tbody>{pending_rows}</tbody></table></div>
  </section>
  <section class="section">
    <div class="section-head"><div><h2>已结算批次</h2>
      <p>最近 {min(len(settled), 80)} 批 · 点击模拟器里的“刷新战绩”可重新载入。</p></div></div>
    <div class="tablewrap"><table><thead>{batch_head}</thead><tbody>{settled_rows}</tbody></table></div>
  </section>
  <section class="section">
    <div class="section-head"><div><h2>逐注明细</h2>
      <p>展示最近 {len(detail_rows)} 注（最多 400 注）。</p></div></div>
    <div class="tablewrap"><table><thead><tr><th>批次</th><th>开奖期</th><th class="num">组</th>
      <th>号码（{ml} + {sl}）</th><th>命中</th><th>奖级</th><th class="num">奖金</th><th>备注</th></tr></thead>
      <tbody>{detail_html}</tbody></table></div>
  </section>
  <footer>
    <p><b>说明</b>：{SP.display['short']}单注头奖概率恒为 1/{SP.total_combos:,}，
      命中任意奖 {zh_pct(p_any, 4)}。按本页历史公告均值推算，单注期望奖金 {ev_total:.2f} 元
      （固定奖部分 {ev_fixed:.2f} 元），对应理论返奖率约 {zh_pct(ev_total / price, 1)}，
      长期波动很大。</p>
    <p>本页面仅用于数据统计与程序演示，不构成任何购彩建议。理性购彩，未成年人不得购彩。</p>
    <p>生成工具：lottery_sim.py --game {SP.id}</p>
  </footer>
</main>
</body>
</html>
"""


def write_ledger_report(ledger: dict, draws: list) -> None:
    RT.ensure()
    html = _apply_style(build_ledger_report(ledger, draws))
    _assert_rendered(html, LEDGER_HTML)
    LEDGER_HTML.write_text(html, encoding="utf-8")


def write_ledger_outputs(ledger: dict | None = None, draws: list | None = None) -> None:
    if ledger is None:
        ledger = load_ledger()
    if draws is None:
        draws = load_history()
    write_ledger_csv(ledger)
    write_ledger_detail_csv(ledger)
    write_ledger_report(ledger, draws)


def print_ledger(st: dict) -> None:
    price = SP.ticket_price
    print("\n=== 推荐战绩 ===")
    print(f"已结算 {st['settled']} 批 / 待开奖 {st['pending']} 批 / 补录 {st['late']} 批")
    print(f"投入 ¥{st['cost']:,}　奖金 ¥{st['winnings']:,.0f}　"
          f"净收益 {'+' if st['net'] > 0 else ''}¥{st['net']:,.0f}　"
          f"返奖率 {zh_pct(st['roi'], 1)}")
    print(f"中奖 {st['wins']} / {st['tickets']} 注　命中率 {zh_pct(st['hit_rate'], 2)}　"
          f"最高 {SP.rank_names.get(st['best_rank'], '暂无')}")
    print(f"待开奖投入 ¥{st['pending_cost']:,}（{st['pending_cost'] // price} 注，开奖后自动结算）")


# ---------------------------------------------------------------------------
# 八、数据同步
# ---------------------------------------------------------------------------
def _expected_latest_date(now: datetime | None = None) -> date:
    """闸门小时取规格 draw_clock 向上取整（21:15→22、21:25→22），不重复存两份。"""
    now = now or datetime.now()
    day = now.date()
    if day.weekday() in SP.draw_weekdays and now.hour < SP.gate_hour:
        day -= timedelta(days=1)
    while day.weekday() not in SP.draw_weekdays:
        day -= timedelta(days=1)
    return day


def _should_fetch(draws: list, now: datetime | None = None) -> bool:
    if not draws:
        return True
    latest_day = datetime.strptime(draws[-1]["date"], "%Y-%m-%d").date()
    return latest_day < _expected_latest_date(now)


def _draw_public(d: dict) -> dict:
    return {"period": d["period"], "date": d["date"], "main": d["main"], "sub": d["sub"]}


def sync_once(force: bool = False, verbose: bool = True) -> dict:
    """更新开奖数据 → 自动结算待开奖批次 → 重写模拟器/战绩页面。"""
    with LOCK:
        before = load_history() if HISTORY_CSV.exists() else []
        old_latest = before[-1]["period"] if before else None
        fetched = False
        error = ""
        if force or _should_fetch(before):
            try:
                draws = fetch_history(100, force=True)
                fetched = True
            except SystemExit as exc:
                error = str(exc)
                draws = before or load_history()
                if verbose:
                    print(f"  ⚠ 联网更新失败：{error}")
        else:
            draws = before or load_history()

        with _ledger_lock():
            ledger = load_ledger()
            settled = settle_ledger(ledger, draws)
            save_ledger(ledger)
        write_ledger_outputs(ledger, draws)
        write_app(draws)
        latest = draws[-1]
        next_period, next_date = _next_draw(latest)
        new_periods = [d["period"] for d in draws
                       if old_latest is None or d["period"] > old_latest]
        res = {
            "ok": not error,
            "error": error,
            "fetched": fetched,
            "latest": _draw_public(latest),
            "new_periods": new_periods,
            "next_period": next_period,
            "next_date": next_date,
            "settled_batches": settled,
            "stats": ledger_stats(ledger),
        }
        if verbose:
            print(f"✓ 数据已更新：最新 {latest['period']} 期（{latest['date']}）"
                  f"{'，新增 ' + str(len(new_periods)) + ' 期' if new_periods else '，无新开奖'}")
            if settled:
                print(f"✓ 本次自动结算 {settled} 个批次")
            print_ledger(res["stats"])
            print(f"  下一期：{next_period} 期（{next_date}）")
        return res


def _sync_loop(stop: threading.Event, interval: int = 1200) -> None:
    RT.ensure()
    while not stop.wait(interval):
        try:
            res = sync_once(force=False, verbose=False)
            line = (f"{_now_text()} 最新 {res['latest']['period']} 期，"
                    f"结算 {res['settled_batches']} 批\n")
        except Exception as exc:  # noqa: BLE001
            line = f"{_now_text()} 同步失败：{exc}\n"
        try:
            with SYNC_LOG.open("a", encoding="utf-8") as fh:
                fh.write(line)
        except OSError:
            pass


# ---------------------------------------------------------------------------
# 九、可双击运行的模拟器与本地服务
# ---------------------------------------------------------------------------
@lru_cache(maxsize=1)
def _interpreter_path() -> str:
    """launchd plist 与 .command 启动器共用同一个解释器来源，避免两处不一致。

    基线里 plist 用 sys.executable、.command 也用 sys.executable，但两者分别在不同
    时刻生成，一旦 PATH 或虚拟环境变化就会指向不同 python，导致定时任务 EX_CONFIG/78。
    这里统一取当前进程的解释器并校验可执行。
    """
    py = sys.executable or ""
    if not py:
        raise SystemExit("无法定位 Python 解释器（sys.executable 为空），"
                         "请直接用 python3 lottery_sim.py … 运行，或在安装定时任务前修复环境。")
    path = Path(py)
    if not path.exists() or not os.access(path, os.X_OK):
        raise SystemExit(
            f"当前 Python 解释器不可执行：{py}\n"
            f"定时任务（LaunchAgent）与“启动模拟器.command”都要写入这个路径，"
            f"请先换成可用的 python3 再执行 app / schedule --install。")
    return str(path)


def _engine_path() -> str:
    return str(Path(__file__).resolve())


def schedule_time_text() -> str:
    days = "/".join(WEEKDAY_CN[w] for w in sorted(SP.draw_weekdays))
    return (f"开奖夜（{days}）21:50、22:20、22:50、23:20，每天 09:10 补更"
            f"（开奖时刻 {SP.schedule['draw_clock']}，停售 {SP.schedule['sales_close']}）")


def game_payload() -> dict:
    """注入模板的玩法规格：模板 JS 不再出现任何号码范围/阈值/配色字面量。"""
    st = SP.style
    return {
        "id": SP.id,
        "name": SP.display["name"],
        "short": SP.display["short"],
        "org": SP.display["org"],
        "title": SP.display["app_title"],
        "csvPrefix": SP.display["csv_prefix"],
        "rulesLine": SP.display["rules_line"],
        "price": SP.ticket_price,
        "zones": [{"key": z["key"], "label": z["label"], "max": z["max"],
                   "pick": z["pick"], "single": z["pick"] == 1} for z in SP.zones],
        "totalCombos": SP.total_combos,
        "anyCombos": SP.any_combos,
        "ranks": [{"rank": r["rank"], "name": r["name"], "cond": SP.cond_text(r["conditions"]),
                  "combos": r["combos"],
                  "prize": (None if r["prize"] is None else int(r["prize"])),
                  "floating": r["prize"] is None} for r in SP.rank_rows],
        "rankMatrix": [[mh, sh, rank] for (mh, sh), rank in sorted(SP.rank_matrix.items())],
        "fixedPrize": {str(k): v for k, v in SP.fixed_prize.items()},
        "floatingRanks": sorted(SP.floating_ranks),
        "strategies": dict(STRATEGY_NAMES),
        "strategyCoef": {"hot": STRATEGY_COEF["hot"], "cold": STRATEGY_COEF["cold"],
                         "balanced": list(STRATEGY_COEF["balanced"]),
                         "floor": STRATEGY_COEF["floor"]},
        "reuse": {"mainDivisor": MAIN_REUSE_DIVISOR, "subDivisor": SUB_REUSE_DIVISOR},
        "filters": {
            "odd": list(SP.filters["odd_allowed"]),
            "spanMin": SP.filters["span_min"], "spanMax": SP.filters["span_max"],
            "adjacentAbove": SP.filters["adjacent_reject_above"],
            "zoneRejectAt": SP.filters["zone_cell_reject_at"],
            "prevAbove": SP.filters["prev_overlap_reject_above"],
            "groupRejectAt": SP.filters["group_overlap_reject_at"],
            "sub": dict(SP.sub["filter"]),
        },
        "zoneBounds": SP.stats["zone_bounds"],
        "hotTop": SP.stats["hot_top"],
        "subHotTop": SP.stats["sub_hot_top"],
        "avgFallback": dict(SP.prize_avg_fallback),
        "style": {
            "red": st["css_red"], "redDark": st["css_red_dark"],
            "mainRgb": list(st["main_rgb"]),
            "mainGrad": f"linear-gradient(145deg,{st['main_ball'][0]},{st['main_ball'][1]})",
            "subGrad": f"linear-gradient(145deg,{st['sub_ball'][0]},{st['sub_ball'][1]})",
            "sub": st["sub_ball"][0], "subDark": st["sub_ball"][1],
            "hero": st["hero_accent"], "ballFlex": st["ball_flex"],
        },
        "schedule": {"weekdays": list(SP.schedule["weekdays"]),
                     "drawClock": SP.schedule["draw_clock"],
                     "salesClose": SP.schedule["sales_close"],
                     "port": int(SP.schedule["port"])},
        "filterText": filter_summary_text(),
    }


def _launcher_script() -> str:
    py = _interpreter_path()
    port = int(SP.schedule["port"])
    return f'''#!/bin/zsh
cd "$(dirname "$0")"
PORT={port}
if ! curl -fsS --max-time 1 "http://127.0.0.1:$PORT/api/summary" >/dev/null 2>&1; then
  mkdir -p logs
  nohup "{py}" "{_engine_path()}" --game {SP.id} serve --port $PORT >> logs/server.log 2>&1 &
  for i in {{1..40}}; do
    sleep 0.25
    curl -fsS --max-time 1 "http://127.0.0.1:$PORT/api/summary" >/dev/null 2>&1 && break
  done
fi
open "http://127.0.0.1:$PORT/"
'''


def write_app(draws: list | None = None) -> Path:
    """把玩法规格与最新数据注入通用模板，并写好启动本地战绩服务的双击脚本。"""
    if draws is None:
        draws = load_history()
    if not APP_TEMPLATE.exists():
        raise SystemExit(
            f"缺少通用模板：{APP_TEMPLATE}\n"
            f"两个玩法共用同一份模板，注入点为 /*__GAME__*/ 与 /*__DATA__*/。")
    payload = [
        {
            "p": d["period"], "d": d["date"],
            "m": d[SP.main["key"]], "s": d[SP.sub["key"]],
            "p1": d["first_prize"], "p2": d["second_prize"],
        }
        for d in draws
    ]
    js_data = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    js_game = json.dumps(game_payload(), ensure_ascii=False, separators=(",", ":"))
    html = APP_TEMPLATE.read_text(encoding="utf-8")
    if "/*__GAME__*/{}" not in html:
        raise SystemExit(f"模板 {APP_TEMPLATE} 缺少注入点 /*__GAME__*/{{}}")
    html = html.replace("/*__GAME__*/{}", js_game).replace("/*__DATA__*/[]", js_data)
    _assert_rendered(html, APP_HTML)
    RT.base.mkdir(parents=True, exist_ok=True)
    APP_HTML.write_text(html, encoding="utf-8")

    APP_LAUNCHER.write_text(_launcher_script(), encoding="utf-8")
    APP_LAUNCHER.chmod(0o755)
    return APP_HTML


def _server_alive(port: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/summary", timeout=1):
            return True
    except Exception:  # noqa: BLE001
        return False


def _batch_public(b: dict) -> dict:
    price = SP.ticket_price
    n = len(b.get("tickets", []))
    out = {
        "id": b.get("id", ""),
        "created_at": b.get("created_at", ""),
        "source": b.get("source", ""),
        "strategy": b.get("strategy", ""),
        "seed": b.get("seed", ""),
        "target_period": b.get("target_period"),
        "target_date": b.get("target_date", ""),
        "status": b.get("status", "pending"),
        "late": bool(b.get("late")),
        "groups": n,
        "cost": n * price,
        "price": price,
    }
    s = b.get("settled") or {}
    if s:
        out.update({
            "settled_period": s.get("period"),
            "settled_date": s.get("date"),
            "wins": s.get("wins", 0),
            "total": s.get("total", 0),
            "best_rank": s.get("best_rank", 0),
            "best_rank_name": SP.rank_names.get(s.get("best_rank", 0), "未中奖"),
            "net": s.get("total", 0) - n * price,
            "estimated": bool(s.get("estimated")),
        })
    return out


def build_summary() -> dict:
    draws = load_history()
    ledger = load_ledger()
    st = ledger_stats(ledger)
    latest = draws[-1]
    next_period, next_date = _next_draw(latest)
    recent = sorted(ledger.get("batches", []),
                    key=lambda b: b.get("created_at", ""), reverse=True)[:12]
    return {
        "ok": True,
        "game": game_payload(),
        "updated_at": ledger.get("updated_at") or _now_text(),
        "latest": _draw_public(latest),
        "next": {"period": next_period, "date": next_date},
        "stats": st,
        "recent_batches": [_batch_public(b) for b in recent],
    }


class LedgerHandler(BaseHTTPRequestHandler):
    server_version = "LotteryLocal/1.0"   # cmd_serve 里按规格 schedule.server_version 覆盖

    def log_message(self, fmt, *args):  # noqa: A002
        pass

    def _json(self, obj, code: int = 200) -> None:
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _html(self, path: Path) -> None:
        if not path.exists():
            self._json({"ok": False, "error": f"文件不存在：{path.name}"}, 404)
            return
        body = path.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _read_json(self) -> dict:
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            raise ValueError("Content-Length 不合法") from None
        if length <= 0:
            raise ValueError("请求体为空")
        if length > 200_000:
            raise ValueError("请求体过大")
        try:
            data = json.loads(self.rfile.read(length).decode("utf-8"))
        except Exception:
            raise ValueError("JSON 格式错误") from None
        if not isinstance(data, dict):
            raise ValueError("请求体必须是 JSON 对象")
        return data

    def do_GET(self):  # noqa: N802
        path = unquote(urlparse(self.path).path)
        try:
            if path in ("/", "/index.html"):
                self._html(APP_HTML)
            elif path in ("/战绩.html", "/ledger"):
                self._html(LEDGER_HTML)
            elif path == "/api/summary":
                self._json(build_summary())
            elif path == "/api/ledger":
                self._json({"ok": True, "ledger": load_ledger()})
            elif path == "/favicon.ico":
                self.send_response(204)
                self.end_headers()
            else:
                self._json({"ok": False, "error": "not found"}, 404)
        except Exception as exc:  # noqa: BLE001
            self._json({"ok": False, "error": str(exc)}, 500)

    def do_POST(self):  # noqa: N802
        path = unquote(urlparse(self.path).path)
        try:
            if path == "/api/batches":
                payload = self._read_json()
                res = register_batch(
                    payload.get("tickets", []),
                    strategy=str(payload.get("strategy", "balanced")),
                    seed=str(payload.get("seed", "")),
                    source=str(payload.get("source", "app")),
                )
                b = res["batch"]
                self._json({
                    "ok": True,
                    "duplicate": res["duplicate"],
                    "batch": _batch_public(b),
                    "stats": ledger_stats(load_ledger()),
                    "next": {"period": b["target_period"], "date": b["target_date"]},
                })
            elif path == "/api/sync":
                self._json(sync_once(force=True, verbose=False))
            else:
                self._json({"ok": False, "error": "not found"}, 404)
        except ValueError as exc:
            self._json({"ok": False, "error": str(exc)}, 400)
        except Exception as exc:  # noqa: BLE001
            self._json({"ok": False, "error": str(exc)}, 500)


def cmd_serve(args):
    port = args.port or int(SP.schedule["port"])
    url = f"http://127.0.0.1:{port}/"
    LedgerHandler.server_version = SP.schedule["server_version"]
    if _server_alive(port):
        print(f"本地服务已在运行：{url}")
        if args.open:
            webbrowser.open(url)
        return

    try:
        sync_once(force=False, verbose=True)
    except Exception as exc:  # noqa: BLE001
        print(f"⚠ 启动前更新失败（不影响使用）：{exc}")

    stop = threading.Event()
    threading.Thread(target=_sync_loop, args=(stop,), daemon=True).start()
    try:
        httpd = ThreadingHTTPServer(("127.0.0.1", port), LedgerHandler)
    except OSError as exc:
        raise SystemExit(f"端口 {port} 无法使用：{exc}") from exc

    print(f"\n✓ 本地战绩服务已启动：{url}")
    print(f"  玩法：{SP.display['name']}（--game {SP.id}）")
    print("  保持这个窗口开着即可；关掉窗口后战绩不再自动结算。")
    print(f"  完整台账：{LEDGER_HTML}")
    if args.open:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
        httpd.server_close()


# ---------------------------------------------------------------------------
# 十、定时更新（macOS LaunchAgent）
# ---------------------------------------------------------------------------
PLIST_DIR = Path.home() / "Library" / "LaunchAgents"


def _launchctl(*args: str):
    try:
        return subprocess.run(["launchctl", *args], capture_output=True,
                              text=True, timeout=20)
    except Exception:  # noqa: BLE001
        return None


def _plist_path() -> Path:
    return PLIST_DIR / f"{SP.schedule['launch_agent']}.plist"


def schedule_status() -> tuple:
    path = _plist_path()
    if not path.exists():
        return False, "未安装"
    res = _launchctl("print", f"gui/{os.getuid()}/{SP.schedule['launch_agent']}")
    if res is not None and res.returncode == 0:
        return True, "已加载"
    return False, "已安装但未加载"


def install_schedule() -> None:
    py = _interpreter_path()      # 与 .command 同一个来源
    RT.ensure()
    intervals = [
        {"Weekday": weekday, "Hour": hour, "Minute": minute}
        for weekday in SP.launchd_weekdays    # 由规格 weekdays 派生：launchd 0=周日
        for hour, minute in ((21, 50), (22, 20), (22, 50), (23, 20))
    ]
    intervals.append({"Hour": 9, "Minute": 10})  # 每天上午补更，防止开奖夜数据延迟
    path = _plist_path()
    payload = {
        "Label": SP.schedule["launch_agent"],
        "ProgramArguments": [py, _engine_path(), "--game", SP.id, "sync", "--quiet"],
        "WorkingDirectory": str(RT.base),
        "RunAtLoad": False,
        "ProcessType": "Background",
        "StandardOutPath": str(SYNC_LOG),
        "StandardErrorPath": str(SYNC_LOG),
        "StartCalendarInterval": intervals,
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(plistlib.dumps(payload))
    _launchctl("bootout", f"gui/{os.getuid()}", str(path))
    res = _launchctl("bootstrap", f"gui/{os.getuid()}", str(path))
    if res is None or res.returncode != 0:
        res2 = _launchctl("load", "-w", str(path))
        if res2 is None or res2.returncode != 0:
            detail = (res.stderr or res.stdout) if res else "launchctl 不可用"
            raise SystemExit(f"定时任务安装失败：{detail.strip()}")
    print(f"✓ 定时更新已安装：{schedule_time_text()}")
    print(f"  解释器：{py}")
    print(f"  plist：{path}")
    print(f"  日志：{SYNC_LOG}")


def uninstall_schedule() -> None:
    path = _plist_path()
    _launchctl("bootout", f"gui/{os.getuid()}", str(path))
    if path.exists():
        path.unlink()
    print("✓ 定时更新已移除；现有数据和战绩不受影响。")


def cmd_schedule(args):
    if args.install:
        install_schedule()
        return
    if args.uninstall:
        uninstall_schedule()
        return
    loaded, text = schedule_status()
    print(f"定时更新（--game {SP.id}）：{text}")
    print(f"  label：{SP.schedule['launch_agent']}")
    print(f"  plist：{_plist_path()}")
    if loaded:
        print(f"  时间：{schedule_time_text()}")
        print(f"  日志：{SYNC_LOG}")


# ---------------------------------------------------------------------------
# 十一、CLI
# ---------------------------------------------------------------------------
def _track_batch(tickets, args, seed: int, draws: list, source: str = "cli") -> None:
    if getattr(args, "no_track", False):
        print("  （已跳过台账登记：--no-track）")
        return
    res = register_batch(tickets, strategy=args.strategy, seed=str(seed),
                         source=source, draws=draws)
    b = res["batch"]
    if res["duplicate"]:
        print(f"  本批与已有批次 {b['id']} 完全相同，未重复登记。")
    else:
        print(f"  ✓ 已登记批次 {b['id']} → 目标 {b['target_period']} 期"
              f"（{b['target_date']} 开奖后自动结算）")


def cmd_fetch(args):
    draws = fetch_history(args.n, force=not args.offline)
    with _ledger_lock():
        ledger = load_ledger()
        settled = settle_ledger(ledger, draws)
        save_ledger(ledger)
    write_ledger_outputs(ledger, draws)
    if APP_TEMPLATE.exists():
        write_app(draws)
        print(f"  模拟器已同步更新：{APP_HTML.name}")
    if settled:
        print(f"✓ 自动结算 {settled} 个批次")


def cmd_analyze(args):
    draws = load_history()
    print_analysis(analyze(draws))


def cmd_generate(args):
    draws = load_history()
    an = analyze(draws)
    seed = resolve_seed(args.seed)
    tickets = make_tickets(an, args.groups, args.strategy, seed, not args.no_filter)
    print_tickets(tickets, an)
    write_recommendations(tickets, an)
    print(f"\n✓ 已写入 {REC_CSV}")
    _track_batch(tickets, args, seed, draws)


def cmd_backtest(args):
    draws = load_history()
    an = analyze(draws)
    seed = resolve_seed(args.seed)
    tickets = make_tickets(an, args.groups, args.strategy, seed, not args.no_filter)
    print_backtest(run_backtest(an, tickets, args.sims, seed + 1))


def cmd_report(args):
    draws = load_history()
    an = analyze(draws)
    seed = resolve_seed(args.seed)
    tickets = make_tickets(an, args.groups, args.strategy, seed, not args.no_filter)
    bt = run_backtest(an, tickets, args.sims, seed + 1)
    print_analysis(an)
    print_tickets(tickets, an)
    print_backtest(bt)
    write_recommendations(tickets, an)
    write_report(an, tickets, bt, args.strategy)
    _track_batch(tickets, args, seed, draws)
    if args.open:
        webbrowser.open(REPORT_HTML.as_uri())


def cmd_sync(args):
    res = sync_once(force=not args.offline, verbose=not args.quiet)
    if not args.quiet:
        print(f"\n✓ 战绩已更新：{LEDGER_HTML}")
    if not res["ok"] and res["error"]:
        raise SystemExit(1)


def cmd_ledger(args):
    draws = load_history()
    with _ledger_lock():
        ledger = load_ledger()
        settled = settle_ledger(ledger, draws)
        save_ledger(ledger)
    write_ledger_outputs(ledger, draws)
    print_ledger(ledger_stats(ledger))
    if settled:
        print(f"✓ 本次结算 {settled} 个批次")
    print(f"✓ 台账已写入：{LEDGER_HTML}")
    if args.open:
        webbrowser.open(LEDGER_HTML.as_uri())


def cmd_app(args):
    path = write_app(load_history())
    print(f"✓ 模拟器已生成：{path}")
    print("  双击“启动模拟器.command”会启动本地战绩服务并打开页面。")
    if args.open:
        webbrowser.open(path.as_uri())


def cmd_games(args):
    print("games/ 下可用玩法：")
    for gid in available_games():
        try:
            spec = load_spec(gid)
        except SpecError as exc:
            print(f"  {gid:<8} 规格有误：{exc}")
            continue
        print(f"  {gid:<8} {spec.display['name']}（{spec.display['rules_line']}，"
              f"端口 {spec.schedule['port']}，奖级 {spec.rank_count} 档）")


def resolve_seed(value) -> int:
    """支持 --seed random，每次生成不同号码并打印种子以便复现。"""
    if isinstance(value, int):
        return value
    text = str(value).strip().lower()
    if text in ("random", "rand", "r", ""):
        seed = random.SystemRandom().randrange(1, 10**9)
        print(f"本次随机种子：{seed}（记录下来可复现同一批号码）")
        return seed
    try:
        return int(text)
    except ValueError:
        raise SystemExit(f"种子必须是整数或 random，收到：{value}") from None


def _common(p):
    p.add_argument("--groups", type=int, default=5, help="生成几组，默认 5")
    p.add_argument("--strategy", choices=list(STRATEGY_NAMES), default="balanced",
                   help="加权策略，默认 balanced")
    p.add_argument("--seed", default="42", help="随机种子；填 random 则每次不同")
    p.add_argument("--no-filter", action="store_true", help="关闭形态过滤")
    p.add_argument("--no-track", action="store_true", help="只生成，不登记到战绩台账")
    p.add_argument("--sims", type=int, default=200000, help="回测模拟期数，默认 200000")


SUBCOMMANDS = {"fetch", "analyze", "generate", "backtest", "app", "report",
               "sync", "ledger", "serve", "schedule", "games"}


def build_parser():
    ap = argparse.ArgumentParser(
        description="彩票数据模拟通用引擎（规格驱动，仅用于数据分析，不构成投注建议）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    ap.add_argument("--game", help="玩法规格 id（games/<id>.json），可放在任意位置")
    sub = ap.add_subparsers(dest="cmd")

    p = sub.add_parser("fetch", help="抓取历史开奖")
    p.add_argument("--n", type=int, default=100, help="抓取期数，默认 100")
    p.add_argument("--offline", action="store_true", help="只读本地缓存，不联网")
    p.set_defaults(func=cmd_fetch)

    p = sub.add_parser("analyze", help="统计冷热号与形态分布")
    p.set_defaults(func=cmd_analyze)

    p = sub.add_parser("generate", help="生成号码组并写 CSV")
    _common(p)
    p.set_defaults(func=cmd_generate)

    p = sub.add_parser("backtest", help="蒙特卡洛回测")
    _common(p)
    p.set_defaults(func=cmd_backtest)

    p = sub.add_parser("app", help="生成可双击运行的模拟器")
    p.add_argument("--open", action="store_true", help="生成后自动打开")
    p.set_defaults(func=cmd_app)

    p = sub.add_parser("sync", help="更新开奖数据并自动结算战绩")
    p.add_argument("--offline", action="store_true", help="只读本地缓存，不联网")
    p.add_argument("--quiet", action="store_true", help="只写文件，不打印过程")
    p.set_defaults(func=cmd_sync)

    p = sub.add_parser("ledger", help="重新生成战绩 CSV / HTML")
    p.add_argument("--open", action="store_true", help="生成后自动打开战绩页")
    p.set_defaults(func=cmd_ledger)

    p = sub.add_parser("serve", help="启动本地战绩服务（模拟器自动登记号码）")
    p.add_argument("--port", type=int, default=None,
                   help="端口，默认取玩法规格 schedule.port")
    p.add_argument("--open", action="store_true", help="启动后自动打开浏览器")
    p.set_defaults(func=cmd_serve)

    p = sub.add_parser("schedule", help="安装/移除开奖夜的自动更新任务")
    g = p.add_mutually_exclusive_group()
    g.add_argument("--install", action="store_true", help="安装定时任务")
    g.add_argument("--uninstall", action="store_true", help="移除定时任务")
    g.add_argument("--status", action="store_true", help="查看定时任务状态")
    p.set_defaults(func=cmd_schedule)

    p = sub.add_parser("report", help="生成 HTML 报告（全流程，默认子命令）")
    _common(p)
    p.add_argument("--open", action="store_true", help="生成后自动打开")
    p.set_defaults(func=cmd_report)

    p = sub.add_parser("games", help="列出 games/ 下可用的玩法 id（不需要 --game）")
    p.set_defaults(func=cmd_games)

    return ap


def _pop_game(argv: list) -> tuple:
    """--game 允许出现在任意位置：先从 argv 摘出来，其余交给 argparse。"""
    game, rest = None, []
    i = 0
    while i < len(argv):
        token = argv[i]
        if token == "--game":
            if i + 1 >= len(argv):
                raise SpecError("--game 后面要跟玩法 id，例如 --game ssq")
            game = argv[i + 1]
            i += 2
            continue
        if token.startswith("--game="):
            game = token.split("=", 1)[1]
            i += 1
            continue
        rest.append(token)
        i += 1
    return game, rest


def main(argv=None):
    raw = list(sys.argv[1:] if argv is None else argv)
    game, rest = _pop_game(raw)
    if not rest:
        rest = ["report"]
    elif rest[0] not in SUBCOMMANDS and rest[0] not in ("-h", "--help"):
        # 未指定子命令时，默认执行 report 全流程（与基线一致）
        rest = ["report"] + rest
    ap = build_parser()
    args = ap.parse_args(rest)
    game = game or args.game
    if args.cmd == "games":
        cmd_games(args)
        return
    if not game:
        raise SpecError(_missing_game_text())
    set_game(game)
    args.func(args)


if __name__ == "__main__":
    main()
