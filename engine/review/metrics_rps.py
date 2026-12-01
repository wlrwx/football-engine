"""Ranked Probability Score (RPS), LogLoss, and Closing Line Value (CLV) utilities."""

from __future__ import annotations

import math
from typing import Sequence


def ranked_probability_score(probs: Sequence[float], outcome_idx: int) -> float:
    """Computes Constantinou & Fenton (2012) RPS for 3-way football outcomes (0=H, 1=D, 2=A).

    Lower is better (0.0 = perfect forecast, 1.0 = worst possible).
    """
    if len(probs) != 3 or outcome_idx not in (0, 1, 2):
        raise ValueError("probs must have length 3 and outcome_idx in {0, 1, 2}")
    values = [float(value) for value in probs]
    if not all(math.isfinite(value) and value >= 0.0 for value in values) or sum(values) <= 0.0:
        raise ValueError("probs must be finite, non-negative, and have a positive sum")
    total = sum(values)
    values = [value / total for value in values]
    obs = [1.0 if i == outcome_idx else 0.0 for i in range(3)]
    cum_p = 0.0
    cum_o = 0.0
    sq_sum = 0.0
    for i in range(2):  # r - 1 cumulative bins
        cum_p += values[i]
        cum_o += obs[i]
        sq_sum += (cum_p - cum_o) ** 2
    return sq_sum / 2.0


def multiclass_logloss(probs: Sequence[float], outcome_idx: int, eps: float = 1e-6) -> float:
    """Computes single-match negative log-likelihood (LogLoss)."""
    values = [float(value) for value in probs]
    if len(values) != 3 or outcome_idx not in (0, 1, 2):
        raise ValueError("probs must have length 3 and outcome_idx in {0, 1, 2}")
    if not all(math.isfinite(value) and value >= 0.0 for value in values) or sum(values) <= 0.0:
        raise ValueError("probs must be finite, non-negative, and have a positive sum")
    p = values[outcome_idx] / sum(values)
    p = max(eps, min(1.0 - eps, p))
    return -math.log(p)


def closing_line_value(bet_odds: float, fair_closing_odds: float) -> float:
    """Computes percentage CLV = (bet_odds / fair_closing_odds) - 1."""
    bet = float(bet_odds)
    fair = float(fair_closing_odds)
    if not (math.isfinite(bet) and math.isfinite(fair)) or bet <= 1.0 or fair <= 1.0:
        raise ValueError("bet_odds and fair_closing_odds must be finite and > 1.0")
    return (bet / fair) - 1.0


def evaluate_batch(
    probs_list: Sequence[Sequence[float]],
    outcomes: Sequence[int],
) -> dict[str, float]:
    """Returns mean RPS, Brier Score, and LogLoss over a match batch."""
    n = len(outcomes)
    if len(probs_list) != n:
        raise ValueError("probs_list and outcomes must have the same length")
    if n == 0:
        return {"n": 0, "rps": 0.0, "brier": 0.0, "logloss": 0.0}
    rps_sum = 0.0
    brier_sum = 0.0
    ll_sum = 0.0
    for p, y in zip(probs_list, outcomes):
        rps_sum += ranked_probability_score(p, y)
        ll_sum += multiclass_logloss(p, y)
        obs = [1.0 if i == y else 0.0 for i in range(3)]
        brier_sum += sum((float(p[i]) - obs[i]) ** 2 for i in range(3))
    return {
        "n": n,
        "rps": round(rps_sum / n, 5),
        "brier": round(brier_sum / n, 5),
        "logloss": round(ll_sum / n, 5),
    }
