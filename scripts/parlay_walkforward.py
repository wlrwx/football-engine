#!/usr/bin/env python3
"""串关"价值选腿"规则的样本外走查回放。

每个比赛日 D：校准表只用 D 之前的账本（与线上随账本增长的方式一致），用 ParlayBuilder._build_pool
的真实选腿规则选腿，再用实际赛果计算入选腿的逐腿平注 ROI，并与"同赔率区间的全部方向腿"基线对比。
结论口径：入选腿 ROI 是否显著高于基线（= 规则是否有样本外优势）。只读；输出 data/state/parlay_walkforward.json。
用法: python3 scripts/parlay_walkforward.py [起始日期，默认 2026-08-13]
"""
from __future__ import annotations

import collections
import json
import os
import random
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from engine.strategy.parlay import ParlayBuilder, ParlayConfig, load_calibration  # noqa: E402

SEL = ["home", "draw", "away"]
E17_START = "2026-12-15"      # 与 docs/EXPERIMENTS.md E17 一致：只有此后的入选腿计入判定
E17_MIN_N = 200


def prospective_block(sel_legs, seed: int = 17) -> dict:
    """E17 前瞻统计：仅 E17_START 起的入选腿；样本未到不下结论。"""
    legs = [l for l in sel_legs if l[0] >= E17_START]
    out = {"start": E17_START, "n": len(legs), "min_n": E17_MIN_N, "roi": _roi(legs), "roi_ci95": None,
           "verdict": "ACCUMULATING"}
    if len(legs) >= E17_MIN_N:
        byday = collections.defaultdict(list)
        for l in legs:
            byday[l[0]].append(l)
        days, rng = sorted(byday), random.Random(seed)
        boots = sorted(_roi([x for d in (days[rng.randrange(len(days))] for _ in days) for x in byday[d]])
                       for _ in range(3000))
        out["roi_ci95"] = [boots[int(0.025 * 2999)], boots[int(0.975 * 2999)]]
        out["verdict"] = "PASS" if out["roi_ci95"][0] > 0 else "FAIL"
    return out


def _roi(legs) -> float | None:
    return (sum(o * h for _, o, h, *_ in legs) / len(legs) - 1.0) if legs else None


def main(start: str = "2026-08-13") -> dict:
    led = [json.loads(l) for l in (ROOT / "data/state/review_ledger.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    byid = {r["match_id"]: r for r in led}
    dates = sorted({r["date"] for r in led if r["date"] >= start})
    sel_legs, base_legs = [], []
    with tempfile.TemporaryDirectory() as tmp:
        fp = os.path.join(tmp, "ledger.jsonl")
        for d in dates:
            pf = ROOT / f"data/daily/{d}/predictions.json"
            if not pf.exists():
                continue
            P = json.loads(pf.read_text(encoding="utf-8")); P = P if isinstance(P, list) else P.get("predictions", [])
            prior = [r for r in led if r["date"] < d]
            if len(prior) < 100:
                continue
            with open(fp, "w", encoding="utf-8") as f:
                for r in prior:
                    f.write(json.dumps(r, ensure_ascii=False) + "\n")
            b = ParlayBuilder(bankroll=5000, limits={"max_parlay_legs": 3, "max_parlay_stake": 30},
                              config=ParlayConfig(), calibration=load_calibration(fp))
            for l in b._build_pool([], P):
                r = byid.get(l.match_id)
                if r and r.get("actual_idx") in (0, 1, 2):
                    sel_legs.append((d, l.odds, int(SEL[r["actual_idx"]] == l.selection), l.selection))
            for p in P:
                dd = p.get("direction")
                o = p.get(f"{dd}_odds") if dd in SEL else None
                r = byid.get(p["match_id"])
                if o and 1.45 <= o <= 4.5 and r and r.get("actual_idx") in (0, 1, 2):
                    base_legs.append((d, float(o), int(SEL[r["actual_idx"]] == dd), dd))
    rng = random.Random(3)
    days = sorted({l[0] for l in sel_legs}); byday = collections.defaultdict(list)
    for l in sel_legs:
        byday[l[0]].append(l)
    boots = sorted(_roi([x for dd in (days[rng.randrange(len(days))] for _ in days) for x in byday[dd]]) for _ in range(3000)) if days else [0, 0]
    # 配对按日聚类 bootstrap：入选腿 ROI 与基线 ROI 之差（同一批比赛日重抽样）
    bday = collections.defaultdict(list)
    for l in base_legs:
        bday[l[0]].append(l)
    deltas = []
    for _ in range(3000):
        pick = [days[rng.randrange(len(days))] for _ in days] if days else []
        a = _roi([x for dd in pick for x in byday[dd]])
        c = _roi([x for dd in pick for x in bday[dd]])
        if a is not None and c is not None:
            deltas.append(a - c)
    deltas.sort()
    d_ci = [deltas[int(0.025 * (len(deltas) - 1))], deltas[int(0.975 * (len(deltas) - 1))]] if deltas else [0.0, 0.0]
    out = {
        "start": start, "end": dates[-1] if dates else None,
        "selected": {"n": len(sel_legs), "days": len(days), "roi": _roi(sel_legs),
                     "hit": (sum(l[2] for l in sel_legs) / len(sel_legs)) if sel_legs else None,
                     "roi_ci95": [boots[int(0.025 * (len(boots) - 1))], boots[int(0.975 * (len(boots) - 1))]]},
        "baseline": {"n": len(base_legs), "roi": _roi(base_legs)},
        "delta_vs_baseline_ci95": d_ci,
        "prospective_e17": prospective_block(sel_legs),
        "by_selection": {s: {"n": sum(1 for l in sel_legs if l[3] == s), "roi": _roi([l for l in sel_legs if l[3] == s])} for s in SEL},
        # 判定：入选腿 ROI 的 95% 区间下限 > 0 才算"有正期望候选"；否则无显著优势（点估计仍为负时更不能加注）
        "verdict": "EDGE_CANDIDATE" if boots[int(0.025 * (len(boots) - 1))] > 0 else "NO_SIGNIFICANT_EDGE",
        "caveat": "逐腿平注、回放口径；基线=同赔率区间(1.45-4.5)全部方向腿。不含串关组合效应（串只会让抽水连乘）。",
    }
    (ROOT / "data/state/parlay_walkforward.json").write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return out


if __name__ == "__main__":
    main(*(sys.argv[1:2]))
