"""赛事战意不对称与临场 t-50m 首发 XI 差值模型。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

MOTIVATION_SCORES: dict[str, float] = {
    "relegation_fight": 1.00,
    "title_race": 0.95,
    "cup_must_win": 0.90,
    "european_spot": 0.80,
    "normal_league": 0.60,
    "cup_first_leg_balanced": 0.55,
    "mid_table_dead_rubber": 0.30,
    "cup_second_leg_safe_lead": 0.25,
}


@dataclass
class LineupAbsence:
    missing_top_scorer: bool = False
    missing_primary_gk: bool = False
    missing_key_defenders: int = 0
    missing_key_midfielders: int = 0
    rotation_count: int = 0
    confirmed: bool = False


def compute_lineup_strength_diff(
    home_xi: LineupAbsence,
    away_xi: LineupAbsence,
) -> dict[str, Any]:
    """计算临场确认首发的战力净差（正=利于主队，负=利于客队）与 λ 修正系数。"""
    def _penalty(xi: LineupAbsence) -> float:
        p = 0.0
        if xi.missing_top_scorer:
            p += 0.14
        if xi.missing_primary_gk:
            p += 0.08
        p += 0.05 * max(0, xi.missing_key_defenders)
        p += 0.04 * max(0, xi.missing_key_midfielders)
        p += 0.02 * max(0, xi.rotation_count)
        return min(0.45, p)

    h_pen = _penalty(home_xi)
    a_pen = _penalty(away_xi)
    diff = round(a_pen - h_pen, 4)

    notes: list[str] = []
    if not (home_xi.confirmed and away_xi.confirmed):
        notes.append("临场首发尚未完全确认（距开赛 >50 分钟）")
    else:
        if home_xi.missing_top_scorer:
            notes.append("主队头号射手缺阵")
        if away_xi.missing_top_scorer:
            notes.append("客队头号射手缺阵")
        if home_xi.rotation_count >= 4:
            notes.append(f"主队大幅轮换 {home_xi.rotation_count} 人")
        if away_xi.rotation_count >= 4:
            notes.append(f"客队大幅轮换 {away_xi.rotation_count} 人")

    return {
        "lineup_strength_diff": diff,
        "home_lambda_mult": round(max(0.72, 1.0 - h_pen), 4),
        "away_lambda_mult": round(max(0.72, 1.0 - a_pen), 4),
        "confirmed": bool(home_xi.confirmed and away_xi.confirmed),
        "note": "；".join(notes) if notes else "双方主力框架完整，无重大临场缺阵",
    }


def compute_motivation_asymmetry(
    home_state: str = "normal_league",
    away_state: str = "normal_league",
) -> dict[str, Any]:
    """量化保级/争冠/无欲无求/两回合领先轮换的战意不对称与有界 λ 修正。"""
    h_s = MOTIVATION_SCORES.get(home_state, 0.60)
    a_s = MOTIVATION_SCORES.get(away_state, 0.60)
    diff = round(h_s - a_s, 4)
    home_mult = max(0.88, min(1.12, round(1.0 + 0.11 * diff, 4)))
    away_mult = max(0.88, min(1.12, round(1.0 - 0.11 * diff, 4)))

    note = None
    if abs(diff) >= 0.35:
        stronger = "主队" if diff > 0 else "客队"
        note = f"战意显著不对称：{stronger}求胜欲极强（差值 {diff:+.2f}）"

    return {
        "motivation_diff": diff,
        "home_lambda_mult": home_mult,
        "away_lambda_mult": away_mult,
        "note": note,
    }
