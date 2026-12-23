#!/usr/bin/env python3
"""E8 终判（按 docs/EXPERIMENTS.md 冻结判据，只读）：ROI>0 且单侧 p<0.10 → 采纳 ev_site，否则回退并标注失败。

- 2026-12-31 之前拒绝运行（登记约定"12-31 统一终判，不提前"，避免偷看结果）。
- 样本口径与 experiment_pace.pool 一致（ev_site 闸门、开跑后、排除 E10）；赛果判定复用 challenge_reconcile。
- 单侧检验：精确 Poisson-binomial 右尾，H0：第 i 注命中概率 = 1/o_site（与 E10 终判同一口径）。
用法: python3 scripts/eval_e8_verdict.py
"""
from __future__ import annotations

import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

VERDICT_DATE = date(2026, 12, 31)
ALPHA = 0.10


def tail_ge(probs: list[float], k: int) -> float:
    """P(命中数 ≥ k)，各注独立、命中概率分别为 probs。"""
    dist = [1.0]
    for p in probs:
        nxt = [0.0] * (len(dist) + 1)
        for i, v in enumerate(dist):
            nxt[i] += v * (1 - p)
            nxt[i + 1] += v * p
        dist = nxt
    return sum(dist[k:])


def evaluate(bets: list[tuple[float, bool]]) -> dict:
    """bets = [(站点赔率, 是否命中)]。"""
    n = len(bets)
    if not n:
        return {"n": 0, "verdict": "NO_DATA"}
    hits = sum(1 for _, h in bets if h)
    roi = sum(o * h for o, h in bets) / n - 1
    p = tail_ge([1 / o for o, _ in bets], hits)
    return {"n": n, "hits": hits, "roi": roi, "p_one_sided": p,
            "breakeven_hit_rate": sum(1 / o for o, _ in bets) / n,
            "verdict": "PASS" if (roi > 0 and p < ALPHA) else "FAIL"}


def main() -> int:
    from engine.beijing_time import beijing_today

    today = date.fromisoformat(str(beijing_today())[:10])
    if today < VERDICT_DATE:
        print(f"E8 终判日为 {VERDICT_DATE}，今天 {today}：按预登记不提前裁决。")
        return 0
    import challenge_reconcile as cr
    import experiment_pace as pace

    pool = [r for r in pace.pool(cr._records(), "E8")
            if (d := pace._day(r)) and d <= VERDICT_DATE and r.get("site_odds")]
    ctx = cr._load_ctx()
    judged, open_odds = [], []
    for r in pool:
        hit = cr._judge(r, ctx)
        if hit is None:
            open_odds.append(float(r["site_odds"]))
        else:
            judged.append((float(r["site_odds"]), bool(hit)))
    res = evaluate(judged)
    print(f"E8 样本 {len(pool)} 注，已判 {len(judged)}，未判 {len(open_odds)}")
    print(res)
    if open_odds:
        best = evaluate(judged + [(o, True) for o in open_odds])["verdict"]
        worst = evaluate(judged + [(o, False) for o in open_odds])["verdict"]
        print(f"敏感性：未判注单全中 → {best}；全不中 → {worst}。两者不一致时应先补齐赛果再定论。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
