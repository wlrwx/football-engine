"""E15 / E16 前瞻追踪（只读账本与 news.json，不影响预测、选注、EV、阈值）。

判定标准在 docs/EXPERIMENTS.md 登记行中写死；这里只是按登记的口径计数与计算，
**样本未到判定条件前一律输出 ACCUMULATING，不得提前下结论。**
"""
from __future__ import annotations

import glob
import json
import math
from pathlib import Path
from typing import Any

from engine.review.hit_layers import DRAW_ZONE_GAP, wilson_ci

# ---- E15：平局高发区提示 ----------------------------------------------------
E15_START = "2026-12-15"        # 前瞻起点（含）：此前样本是选阈值用的，不计入判定
E15_MIN_ZONE_N = 100
E15_DECISION_DATE = "2027-06-30"
E15_EXTENDED_DATE = "2027-12-31"
E15_MIN_ZONE_RATE = 0.30
E15_ALPHA = 0.10                # 与登记表 BH-FDR α 一致（单侧）

# ---- E16：独立信息（伤停/首发新闻）影子检验 -----------------------------------
E16_START = "2026-12-15"
E16_MIN_TAGGED_N = 150
E16_DECISION_DATE = "2027-03-31"
E16_ALPHA = 0.05
E16_MIN_EFFECT = 0.05           # 标注组热门失手率至少高出 5pp 才算有信息价值


def _p_one_sided_greater(x1: int, n1: int, x2: int, n2: int) -> tuple[float, float]:
    """两比例 z 检验（合并方差），单侧 H1: p1 > p2。返回 (z, p)。"""
    if n1 <= 0 or n2 <= 0:
        return (0.0, 1.0)
    p1, p2 = x1 / n1, x2 / n2
    p = (x1 + x2) / (n1 + n2)
    se = math.sqrt(p * (1 - p) * (1 / n1 + 1 / n2))
    if se == 0:
        return (0.0, 1.0)
    z = (p1 - p2) / se
    return (z, 0.5 * math.erfc(z / math.sqrt(2)))


def _v2(ledger: list[dict]) -> list[dict]:
    from engine.integrity.quarantine import clean_records

    return [r for r in clean_records(list(ledger)) if r.get("chain") == "v2" and r.get("actual_idx") in (0, 1, 2)
            and r.get("final_prob") and len(r["final_prob"]) == 3]


def e15_status(ledger: list[dict], today: str = "") -> dict[str, Any]:
    rows = [r for r in _v2(ledger) if r.get("date", "") >= E15_START]
    zone = [r for r in rows if abs(r["final_prob"][0] - r["final_prob"][2]) < DRAW_ZONE_GAP]
    out = [r for r in rows if r not in zone]
    kz = sum(1 for r in zone if r["actual_idx"] == 1)
    ko = sum(1 for r in out if r["actual_idx"] == 1)
    z, p = _p_one_sided_greater(kz, len(zone), ko, len(out))
    rz = kz / len(zone) if zone else None
    ro = ko / len(out) if out else None
    reached_n = len(zone) >= E15_MIN_ZONE_N
    due = bool(today) and today >= E15_DECISION_DATE
    verdict = "ACCUMULATING"
    if reached_n or (today and today >= E15_EXTENDED_DATE):
        if reached_n and p < E15_ALPHA and (rz or 0) >= E15_MIN_ZONE_RATE:
            verdict = "PASS"
        elif reached_n:
            verdict = "FAIL"
        else:
            verdict = "INSUFFICIENT"
    elif due:
        verdict = "EXTENDED_ACCUMULATING"
    return {
        "experiment": "E15", "gap": DRAW_ZONE_GAP, "start": E15_START,
        "n_prospective": len(rows), "zone_n": len(zone), "zone_draws": kz,
        "zone_rate": rz, "zone_ci": wilson_ci(kz, len(zone)),
        "outside_n": len(out), "outside_rate": ro, "z": z, "p_one_sided": p,
        "min_zone_n": E15_MIN_ZONE_N, "decision_date": E15_DECISION_DATE,
        "verdict": verdict,
    }


def _tagged_matches(daily_glob: str) -> set[str]:
    tagged: set[str] = set()
    for f in sorted(glob.glob(daily_glob)):
        try:
            j = json.loads(Path(f).read_text(encoding="utf-8"))
        except Exception:
            continue
        for it in j.get("items", []):
            if it.get("kind") == "injury":
                tagged.update(it.get("match_ids") or [])
    return tagged


def e16_status(ledger: list[dict], daily_glob: str, today: str = "") -> dict[str, Any]:
    tagged = _tagged_matches(daily_glob)
    rows = [r for r in _v2(ledger) if r.get("market_fair") and r.get("date", "") >= E16_START]
    t = [r for r in rows if r["match_id"] in tagged]
    u = [r for r in rows if r["match_id"] not in tagged]

    def fail(r) -> bool:
        mf = r["market_fair"]
        return max(range(3), key=lambda i: mf[i]) != r["actual_idx"]

    kt, ku = sum(1 for r in t if fail(r)), sum(1 for r in u if fail(r))
    z, p = _p_one_sided_greater(kt, len(t), ku, len(u))
    rt = kt / len(t) if t else None
    ru = ku / len(u) if u else None
    verdict = "ACCUMULATING"
    if len(t) >= E16_MIN_TAGGED_N:
        ok = p < E16_ALPHA and rt is not None and ru is not None and (rt - ru) >= E16_MIN_EFFECT
        verdict = "PASS" if ok else "FAIL"
    elif today and today >= E16_DECISION_DATE:
        verdict = "INSUFFICIENT"
    return {
        "experiment": "E16", "start": E16_START, "tagged_n": len(t), "untagged_n": len(u),
        "tagged_fav_fail": rt, "untagged_fav_fail": ru, "z": z, "p_one_sided": p,
        "min_tagged_n": E16_MIN_TAGGED_N, "decision_date": E16_DECISION_DATE, "verdict": verdict,
    }


def load_ledger(path: Path) -> list[dict]:
    rows = []
    try:
        for ln in path.read_text(encoding="utf-8").splitlines():
            if ln.strip():
                rows.append(json.loads(ln))
    except Exception:
        pass
    return rows


def render_e16_line(st: dict[str, Any]) -> str:
    if not st:
        return ""
    return (f"<div class='note' style='margin-top:4px'>E16 伤停新闻影子检验（{st['start']} 起）："
            f"有标注场次 {st['tagged_n']}/{st['min_tagged_n']}，判定日 {st['decision_date']}，状态 <b>{st['verdict']}</b>。</div>")


def render_e15_line(st: dict[str, Any]) -> str:
    if not st:
        return ""
    rate = "—" if st["zone_rate"] is None else f"{st['zone_rate']:.0%}"
    return (f"<div class='note' style='margin-top:6px'>E15 前瞻验证（{st['start']} 起，口径冻结）："
            f"区内 {st['zone_n']}/{st['min_zone_n']} 场，区内平局率 {rate}；"
            f"判定日 {st['decision_date']} 或满 {st['min_zone_n']} 场（先到为准），当前状态 <b>{st['verdict']}</b>。"
            f"未到判定条件前不据此调整任何东西。</div>")
