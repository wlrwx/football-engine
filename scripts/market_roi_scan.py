#!/usr/bin/env python3
"""全玩法"逐项平注"实证扫描：用历史出票时点赔率 + 实际赛果，看每个玩法/赔率区间的真实回报率与抽水。

目的：回答"哪个玩法、哪个赔率区间亏得最少，有没有结构性可利用点"。只读，不写生产状态。
注意：这是对**所有选项无差别平注**的回报率（衡量玩法本身的价格结构），不是策略回测。
用法: python3 scripts/market_roi_scan.py
"""
from __future__ import annotations

import glob
import json
import random
import statistics
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BANDS = [(1.0, 1.5), (1.5, 2.0), (2.0, 3.0), (3.0, 5.0), (5.0, 10.0), (10.0, 30.0), (30.0, 1e9)]


def _f(x):
    try:
        v = float(x)
        return v if v > 1.0 else None
    except Exception:
        return None


def _sel_list(p, res):
    """yield (market, selection, odds, hit) for one settled match."""
    hs, as_ = res["home_score"], res["away_score"]
    hh, ha = res.get("half_home_score"), res.get("half_away_score")
    o = [_f(p.get("home_odds")), _f(p.get("draw_odds")), _f(p.get("away_odds"))]
    if all(o) and not p.get("odds_synthetic"):
        w = 0 if hs > as_ else (1 if hs == as_ else 2)
        for i, nm in enumerate(("主胜", "平", "客胜")):
            yield "胜平负", nm, o[i], int(i == w)
    hc = p.get("handicap")
    ho = [_f(p.get("handicap_home_odds")), _f(p.get("handicap_draw_odds")), _f(p.get("handicap_away_odds"))]
    if hc is not None and all(ho):
        d = hs + float(hc) - as_
        w = 0 if d > 0 else (1 if d == 0 else 2)
        for i, nm in enumerate(("让主胜", "让平", "让客胜")):
            yield "让球胜平负", nm, ho[i], int(i == w)
    t = p.get("ttg_odds") or {}
    tot = hs + as_
    for k in range(8):
        v = _f(t.get(f"s{k}"))
        if v:
            yield "总进球", f"{k}{'+' if k == 7 else ''}球", v, int((tot == k) or (k == 7 and tot >= 7))
    c = p.get("crs_odds") or {}
    for key, v in c.items():
        v = _f(v)
        if not v or key in ("goalLine", "goalLineValue") or key.endswith("f"):
            continue
        if key in ("s1sh", "s1sd", "s1sa"):
            if key == "s1sh":
                hit = hs > as_ and (hs, as_) not in {(1, 0), (2, 0), (2, 1), (3, 0), (3, 1), (3, 2), (4, 0), (4, 1), (4, 2), (5, 0), (5, 1), (5, 2)}
            elif key == "s1sd":
                hit = hs == as_ and (hs, as_) not in {(0, 0), (1, 1), (2, 2), (3, 3)}
            else:
                hit = as_ > hs and (hs, as_) not in {(0, 1), (0, 2), (1, 2), (0, 3), (1, 3), (2, 3), (0, 4), (1, 4), (2, 4), (0, 5), (1, 5), (2, 5)}
            yield "比分", {"s1sh": "胜其他", "s1sd": "平其他", "s1sa": "负其他"}[key], v, int(hit)
        elif key.startswith("s") and len(key) == 6:
            yield "比分", f"{int(key[1:3])}-{int(key[4:6])}", v, int(hs == int(key[1:3]) and as_ == int(key[4:6]))
    h = p.get("hafu_odds") or {}
    if hh is not None and ha is not None:
        def r(a, b):
            return "h" if a > b else ("d" if a == b else "a")
        act = r(hh, ha) + r(hs, as_)
        for key in ("hh", "hd", "ha", "dh", "dd", "da", "ah", "ad", "aa"):
            v = _f(h.get(key))
            if v:
                yield "半全场", key, v, int(act == key)


def main():
    stake = defaultdict(float); ret = defaultdict(float); n = defaultdict(int)
    band = defaultdict(lambda: [0.0, 0.0, 0])
    byday = defaultdict(lambda: defaultdict(lambda: [0.0, 0.0]))
    over = defaultdict(list)
    matches = 0
    for pf in sorted(glob.glob(str(ROOT / "data/daily/*/predictions.json"))):
        d = Path(pf).parent
        rf = d / "results.json"
        if not rf.exists():
            continue
        try:
            P = json.loads(Path(pf).read_text(encoding="utf-8")); P = P if isinstance(P, list) else P.get("predictions", [])
            R = {x["match_id"]: x for x in json.loads(rf.read_text(encoding="utf-8")) if x.get("home_score") is not None}
            sf = d / "results_sina.json"
            if sf.exists():  # 新浪结果按场次号补充（match_no 与预测 match_id 的后缀一致）
                for x in json.loads(sf.read_text(encoding="utf-8")):
                    if x.get("home_score") is not None and x.get("match_no"):
                        R.setdefault(f"{d.name}_{x['match_no']}", x)
        except Exception:
            continue
        date = d.name
        for p in P:
            res = R.get(p.get("match_id")) or R.get(f"{date}_{p.get('_djyy_id')}")
            if not res:
                continue
            matches += 1
            per_mkt = defaultdict(float)
            for mk, sel, odds, hit in _sel_list(p, res):
                stake[mk] += 1; ret[mk] += odds * hit; n[mk] += 1
                for lo, hi in BANDS:
                    if lo <= odds < hi:
                        b = band[(mk, f"{lo:g}-{hi:g}" if hi < 1e8 else f"{lo:g}+")]
                        b[0] += 1; b[1] += odds * hit; b[2] += hit
                byday[mk][date][0] += 1; byday[mk][date][1] += odds * hit
                per_mkt[mk] += 1.0 / odds
            for mk, s in per_mkt.items():
                over[mk].append(s)
    print(f"已结算且有赔率的比赛: {matches}\n")
    print(f"{'玩法':<8}{'注数':>8}{'回报率':>9}{'95%区间(按日bootstrap)':>26}{'中位 Σ1/赔率(含抽水)':>22}")
    rng = random.Random(7)
    for mk in ("胜平负", "让球胜平负", "总进球", "比分", "半全场"):
        if not n[mk]:
            continue
        days = list(byday[mk]); bs = []
        for _ in range(1500):
            pick = [days[rng.randrange(len(days))] for _ in days]
            s = sum(byday[mk][x][0] for x in pick); r = sum(byday[mk][x][1] for x in pick)
            bs.append(r / s - 1)
        bs.sort()
        print(f"{mk:<8}{int(stake[mk]):>8}{ret[mk]/stake[mk]-1:>+9.1%}"
              f"   [{bs[int(.025*1499)]:+.1%}, {bs[int(.975*1499)]:+.1%}]{statistics.median(over[mk]):>16.3f}")
    print("\n按赔率区间（逐项平注回报率；注数<150 的格子噪声很大，仅供参考）")
    for mk in ("胜平负", "让球胜平负", "总进球", "比分", "半全场"):
        rows = [(k[1], v) for k, v in band.items() if k[0] == mk and v[0] >= 30]
        rows.sort(key=lambda kv: float(kv[0].split('-')[0].rstrip('+')))
        print(f"  {mk}: " + "  ".join(f"[{b}] n={int(v[0])} {v[1]/v[0]-1:+.0%}" for b, v in rows))


if __name__ == "__main__":
    main()
