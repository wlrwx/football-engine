"""Time-decayed npxG/npxGA + Pinnacle-constrained Dixon-Coles engine (v3.2).

Upgrades raw Dixon-Coles expected goals in two stages:
1. Blends Elo-implied lambdas with time-decayed non-penalty xG (npxG/npxGA),
   schedule congestion, and confirmed Starting XI absences.
2. Regularizes (lambda_h, lambda_a) toward Pinnacle market-implied total goals
   (`pin_total_xg`) and goal-difference (`pin_xg_diff`), then builds a coherent
   Dixon-Coles score matrix from which 1X2, Asian Handicap, and Totals are derived
   jointly without internal probability contradictions.
"""

from __future__ import annotations

from dataclasses import dataclass
import math
import numpy as np


@dataclass
class TeamNPxGProfile:
    name: str
    npxg_for_avg: float
    npxg_against_avg: float
    matches_7d: int = 1
    key_xi_missing: int = 0


def compute_time_decay_weights(days_ago: list[float], half_life_days: float = 180.0) -> np.ndarray:
    arr = np.asarray(days_ago, dtype=np.float64)
    lam = math.log(2.0) / max(1.0, half_life_days)
    w = np.exp(-lam * np.maximum(0.0, arr))
    return w / max(1e-9, w.sum())


def enhanced_expected_goals(
    elo_lambda_h: float,
    elo_lambda_a: float,
    home_prof: TeamNPxGProfile | None = None,
    away_prof: TeamNPxGProfile | None = None,
    league_avg_goals: float = 2.65,
    npxg_blend_weight: float = 0.55,
    is_cup: bool = False,
) -> tuple[float, float]:
    """Blends Elo-implied lambdas with time-decayed npxG attack/defense rates."""
    if home_prof is None or away_prof is None:
        return (max(0.25, float(elo_lambda_h)), max(0.25, float(elo_lambda_a)))

    league_half = max(0.6, league_avg_goals / 2.0)
    npxg_h = (home_prof.npxg_for_avg * away_prof.npxg_against_avg) / league_half * 1.08
    npxg_a = (away_prof.npxg_for_avg * home_prof.npxg_against_avg) / league_half * 0.92

    if home_prof.matches_7d >= 2:
        npxg_h *= 0.95
    if away_prof.matches_7d >= 2:
        npxg_a *= 0.95
    npxg_h *= max(0.75, 1.0 - 0.06 * home_prof.key_xi_missing)
    npxg_a *= max(0.75, 1.0 - 0.06 * away_prof.key_xi_missing)

    w = max(0.0, min(1.0, npxg_blend_weight))
    lam_h = (1.0 - w) * elo_lambda_h + w * npxg_h
    lam_a = (1.0 - w) * elo_lambda_a + w * npxg_a

    if is_cup:
        lam_h = 0.80 * lam_h + 0.20 * league_half
        lam_a = 0.80 * lam_a + 0.20 * league_half

    return (max(0.25, round(lam_h, 4)), max(0.25, round(lam_a, 4)))


def constrain_lambdas_with_market(
    raw_lam_h: float,
    raw_lam_a: float,
    pin_total_xg: float | None = None,
    pin_xg_diff: float | None = None,
    market_anchor_weight: float = 0.55,
) -> tuple[float, float]:
    """Regularizes (lam_h, lam_a) toward Pinnacle Totals + AH implied lambdas.

    Solves lam_h_mkt + lam_a_mkt = pin_total_xg and lam_h_mkt - lam_a_mkt = pin_xg_diff,
    then geometrically interpolates raw lambdas toward market-implied lambdas.
    """
    lh = max(0.25, float(raw_lam_h))
    la = max(0.25, float(raw_lam_a))
    if (
        pin_total_xg is None
        or pin_xg_diff is None
        or not (math.isfinite(float(pin_total_xg)) and math.isfinite(float(pin_xg_diff)))
        or pin_total_xg <= 0.5
    ):
        return (round(lh, 4), round(la, 4))

    total_xg = float(pin_total_xg)
    goal_diff = max(-total_xg + 0.5, min(total_xg - 0.5, float(pin_xg_diff)))
    mkt_h = max(0.05, (total_xg + goal_diff) / 2.0)
    mkt_a = max(0.05, (total_xg - goal_diff) / 2.0)
    w = max(0.0, min(1.0, float(market_anchor_weight)))
    market_total = mkt_h + mkt_a
    mkt_h *= total_xg / market_total
    mkt_a *= total_xg / market_total

    # Geometric blend keeps positive rates and preserves relative ratios smoothly
    out_h = (lh ** (1.0 - w)) * (mkt_h ** w)
    out_a = (la ** (1.0 - w)) * (mkt_a ** w)
    blended_total = out_h + out_a
    out_h *= total_xg / blended_total
    out_a *= total_xg / blended_total
    return (max(0.05, round(out_h, 4)), max(0.05, round(out_a, 4)))


def dixon_coles_score_matrix(
    lam_h: float,
    lam_a: float,
    rho: float = -0.0884,
    max_goals: int = 10,
) -> np.ndarray:
    """Builds normalized (max_goals+1, max_goals+1) Dixon-Coles score probability matrix."""
    if not (math.isfinite(float(lam_h)) and math.isfinite(float(lam_a))):
        raise ValueError("lambda_h and lambda_a must be finite")
    if float(lam_h) <= 0.0 or float(lam_a) <= 0.0:
        raise ValueError("lambda_h and lambda_a must be positive")
    if max_goals < 1:
        raise ValueError("max_goals must be at least 1")
    if not math.isfinite(float(rho)):
        raise ValueError("rho must be finite")
    g = np.arange(max_goals + 1)
    fact = np.array([math.factorial(int(k)) for k in g], dtype=np.float64)
    ph = np.exp(-lam_h) * (lam_h ** g) / fact
    pa = np.exp(-lam_a) * (lam_a ** g) / fact
    mat = np.outer(ph, pa)

    # Low-score correlation adjustment tau(x, y)
    mat[0, 0] *= max(0.0, 1.0 - lam_h * lam_a * rho)
    mat[0, 1] *= max(0.0, 1.0 + lam_h * rho)
    mat[1, 0] *= max(0.0, 1.0 + lam_a * rho)
    mat[1, 1] *= max(0.0, 1.0 - rho)

    total = mat.sum()
    return mat / total if total > 0 else mat


def derive_markets_from_matrix(mat: np.ndarray, handicap: int = -1) -> dict[str, object]:
    """Derives mutually coherent 1X2, integer Handicap, and Total Goals from one DC matrix."""
    n = mat.shape[0]
    p_home = float(np.tril(mat, k=-1).sum())
    p_draw = float(np.trace(mat))
    p_away = float(np.triu(mat, k=1).sum())

    # Handicap (e.g. home -1: home wins if hg + handicap > ag)
    hc_h = hc_d = hc_a = 0.0
    totals = np.zeros(2 * n - 1, dtype=np.float64)
    for hg in range(n):
        for ag in range(n):
            p = float(mat[hg, ag])
            totals[hg + ag] += p
            diff = hg + handicap - ag
            if diff > 0:
                hc_h += p
            elif diff == 0:
                hc_d += p
            else:
                hc_a += p

    return {
        "probs_1x2": (round(p_home, 5), round(p_draw, 5), round(p_away, 5)),
        "probs_handicap": (round(hc_h, 5), round(hc_d, 5), round(hc_a, 5)),
        "over_2_5": round(float(totals[3:].sum()), 5),
        "under_2_5": round(float(totals[:3].sum()), 5),
    }
