"""A 方案：只用胜平负/让球、校准后正 EV 才下注。"""

import single_eligibility as SE

WDL = ["主胜", "平局", "客胜"]
HC = ["让胜", "让平", "让负"]


def kelly_stake(edge, odds, bankroll, daily_remaining, max_ticket):
    if edge <= 0 or odds <= 1 or bankroll <= 0:
        return 0.0
    full_kelly = edge / (odds - 1.0)
    stake = bankroll * full_kelly * 0.25
    return round(max(0.0, min(stake, daily_remaining, max_ticket)), 2)


def _candidates(m):
    spf_p = m.get("spf_probs") or []
    spf_o = m.get("spf_odds") or []
    if len(spf_p) == 3 and len(spf_o) == 3 and SE.single_allowed(m, "胜平负"):
        for i in range(3):
            yield {
                "no": m.get("no", ""),
                "match": f"{m.get('home', '')}-{m.get('away', '')}",
                "league": m.get("league", ""),
                "kickoff": m.get("kickoff", ""),
                "play": "胜平负",
                "type": "单关",
                "code": i,
                "label": WDL[i],
                "p": float(spf_p[i]),
                "odds": float(spf_o[i]),
            }
    hc = m.get("hc") or {}
    hc_p = m.get("hc_probs") or []
    hc_o = hc.get("odds") or []
    if len(hc_p) == 3 and len(hc_o) == 3 and SE.single_allowed(m, "让球"):
        for i in range(3):
            yield {
                "no": m.get("no", ""),
                "match": f"{m.get('home', '')}-{m.get('away', '')}",
                "league": m.get("league", ""),
                "kickoff": m.get("kickoff", ""),
                "play": "让球",
                "type": "单关",
                "code": i,
                "label": HC[i],
                "line": hc.get("h"),
                "p": float(hc_p[i]),
                "odds": float(hc_o[i]),
            }


def select_value_bets(pool, bankroll, min_edge=0.05, daily_limit=50.0, max_ticket=10.0):
    candidates = []
    for m in pool:
        for c in _candidates(m):
            if c["odds"] <= 1.0 or not 0.0 < c["p"] < 1.0:
                continue
            c["edge"] = c["p"] * c["odds"] - 1.0
            if c["edge"] > min_edge:
                candidates.append(c)
    candidates.sort(key=lambda x: (-x["edge"], x["kickoff"], x["no"]))
    out, used, remaining = [], set(), float(daily_limit)
    for c in candidates:
        if c["no"] in used or remaining <= 0:
            continue
        stake = kelly_stake(c["edge"], c["odds"], bankroll, remaining, max_ticket)
        if stake <= 0:
            continue
        c["stake"] = stake
        out.append(c)
        used.add(c["no"])
        remaining -= stake
    return out
