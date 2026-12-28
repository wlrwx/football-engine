#!/usr/bin/env python3
"""E18：冷门高赔"正EV"选项（模型概率<10% 且估计EV>0）逐项平注累积统计。只读生产数据。

覆盖胜平负/让球/总进球/比分/半全场的**全部**达标选项（不只首页那一条），样本累积快得多。
历史段（< E18_START）仅供参考；判定只看前瞻段，判据见 docs/EXPERIMENTS.md E18。
注意：总进球/比分/半全场的概率由当前版本的 multi_play_ev 按预测当时的存档字段重算；
若该模块算法改动，需在登记表注明并重开实验。
用法: python3 scripts/longshot_ev_scan.py
"""
from __future__ import annotations

import collections
import json
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from engine.strategy.multi_play_ev import evaluate_all_plays  # noqa: E402

E18_START = "2026-12-29"
MAX_PROB = 0.10
MIN_N = 1000


def is_hit(play: str, sel, res: dict) -> bool | None:
    """该选项是否命中；无法判定（缺半场比分、'其他'类比分）返回 None，不计入。"""
    hs, as_ = res["home_score"], res["away_score"]
    if play == "ttg":
        return min(7, hs + as_) == int(sel)
    if play == "crs":
        return (hs, as_) == tuple(sel) if isinstance(sel, (tuple, list)) else None
    if play == "hafu":
        hh, ha = res.get("half_home_score"), res.get("half_away_score")
        if hh is None or ha is None:
            return None
        side = lambda a, b: "H" if a > b else ("D" if a == b else "A")
        return side(hh, ha) + side(hs, as_) == str(sel).upper()
    idx = {"home": 0, "draw": 1, "away": 2}[sel]
    margin = hs - as_ + (float(res["_handicap"]) if play == "hhad" else 0)
    return idx == (0 if margin > 0 else (1 if margin == 0 else 2))


def candidates(p: dict):
    """yield (play, selection, prob, odds)：达标（概率<MAX_PROB 且 EV>0）的全部选项。"""
    pools = []
    if not p.get("odds_synthetic"):
        pools.append(("had", {k: p.get(f"{n}_win_prob" if k != "draw" else "draw_prob")
                              for k, n in (("home", "home"), ("draw", ""), ("away", "away"))},
                      {k: p.get(f"{k}_odds") for k in ("home", "draw", "away")}))
    hev = p.get("handicap_ev") or {}
    if p.get("handicap") is not None:
        pools.append(("hhad", hev.get("probs") or {}, hev.get("odds") or {}))
    pools += [(r.play, r.probs or {}, r.odds or {}) for r in evaluate_all_plays(p, min_edge=-1.0)]
    for play, probs, odds in pools:
        for sel, pr in probs.items():
            try:
                pr, od = float(pr), float(odds.get(sel))
            except (TypeError, ValueError):
                continue
            if 0 < pr < MAX_PROB and od > 1 and pr * od > 1:
                yield play, sel, pr, od


def summarize(rows: list[tuple], seed: int = 18, n_boot: int = 2000) -> dict:
    """rows = [(date, odds, hit, prob)]。ROI 区间按比赛日聚类 bootstrap（同场多个选项高度相关）。"""
    n = len(rows)
    if not n:
        return {"n": 0, "roi": None, "roi_ci95": None}
    byday = collections.defaultdict(lambda: [0.0, 0])
    for d, od, hit, _ in rows:
        byday[d][0] += od * hit
        byday[d][1] += 1
    days, rng = sorted(byday), random.Random(seed)
    boots = []
    for _ in range(n_boot):
        pick = [byday[days[rng.randrange(len(days))]] for _ in days]
        boots.append(sum(x[0] for x in pick) / sum(x[1] for x in pick) - 1)
    boots.sort()
    return {"n": n, "days": len(days), "hits": int(sum(r[2] for r in rows)),
            "expected_hits_by_model": round(sum(r[3] for r in rows), 1),
            "roi": sum(r[1] * r[2] for r in rows) / n - 1,
            "roi_ci95": [boots[int(0.025 * (n_boot - 1))], boots[int(0.975 * (n_boot - 1))]]}


def verdict(pro: dict) -> str:
    if pro.get("n", 0) < MIN_N:
        return "ACCUMULATING"
    return "PASS" if pro["roi_ci95"][0] > 0 else "FAIL"


def _results(day: Path) -> dict:
    out = {}
    for name, key in (("results.json", "match_id"), ("results_sina.json", "match_no")):
        f = day / name
        if not f.exists():
            continue
        for x in json.loads(f.read_text(encoding="utf-8")):
            if x.get("home_score") is None or x.get("away_score") is None or not x.get(key):
                continue
            out.setdefault(x[key] if key == "match_id" else f"{day.name}_{x[key]}", x)
    return out


def main() -> dict:
    hist, pro, by_play = [], [], collections.defaultdict(list)
    for pf in sorted((ROOT / "data" / "daily").glob("*/predictions.json")):
        date = pf.parent.name
        try:
            P = json.loads(pf.read_text(encoding="utf-8"))
            P = P if isinstance(P, list) else P.get("predictions", [])
            R = _results(pf.parent)
        except Exception:
            continue
        for p in P:
            res = R.get(p.get("match_id")) or R.get(f"{date}_{p.get('_djyy_id')}")
            if not res:
                continue
            res = {**res, "_handicap": p.get("handicap")}
            for play, sel, pr, od in candidates(p):
                hit = is_hit(play, sel, res)
                if hit is None:
                    continue
                row = (date, od, int(hit), pr)
                (pro if date >= E18_START else hist).append(row)
                by_play[play].append(row)
    pro_s = summarize(pro)
    out = {"start": E18_START, "max_prob": MAX_PROB, "min_n": MIN_N, "history_reference": summarize(hist),
           "prospective": pro_s, "verdict": verdict(pro_s),
           "by_play_all": {k: summarize(v) for k, v in sorted(by_play.items())}}
    (ROOT / "data" / "state" / "longshot_ev.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return out


if __name__ == "__main__":
    main()
