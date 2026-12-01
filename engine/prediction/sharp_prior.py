"""Pinnacle sharp-market prior & cross-market soft-line EV calculator (v3.2).

Replaces self-referential Sporttery-vs-Sporttery probability anchoring with
Pinnacle Asian Handicap + Totals joint implied probabilities (`pin_implied_*`)
when available, then evaluates EV against slow-moving China Sporttery decimal odds.
"""

from __future__ import annotations

import math
from typing import Any


def _valid_probs(p: Any) -> tuple[float, float, float] | None:
    if not isinstance(p, (list, tuple)) or len(p) != 3:
        return None
    try:
        vals = [float(x) for x in p]
    except (TypeError, ValueError):
        return None
    if not all(math.isfinite(v) and v > 0.0 for v in vals):
        return None
    s = sum(vals)
    if s <= 0.0:
        return None
    return (vals[0] / s, vals[1] / s, vals[2] / s)


def select_sharp_market_prior(
    cross_market: dict[str, Any] | None,
    sporttery_fair: tuple[float, float, float] | list[float] | None,
    pin_weight: float = 0.85,
) -> tuple[tuple[float, float, float] | None, str]:
    """Selects the sharpest available market prior for fusion.

    Returns (prior_probs, prior_source) where prior_source is one of:
    - "pinnacle_blend": Pinnacle sharp prior blended with Sporttery de-vig (default 85/15)
    - "pinnacle_only": Pinnacle sharp prior alone (when Sporttery fair missing)
    - "sporttery_fallback": Sporttery de-vigged fair odds (when Pinnacle missing)
    - "none": Neither market source available
    """
    sp = _valid_probs(sporttery_fair)
    pin = None
    if isinstance(cross_market, dict) and not cross_market.get("cross_market_missing", False):
        pin = _valid_probs([
            cross_market.get("pin_implied_home"),
            cross_market.get("pin_implied_draw"),
            cross_market.get("pin_implied_away"),
        ])

    if pin is not None and sp is not None:
        try:
            w = max(0.0, min(1.0, float(pin_weight)))
        except (TypeError, ValueError):
            w = 0.85
        # Log-linear geometric blend preserves sharp consensus
        log_p = [w * math.log(pin[i]) + (1.0 - w) * math.log(sp[i]) for i in range(3)]
        m = max(log_p)
        exp_p = [math.exp(v - m) for v in log_p]
        s = sum(exp_p)
        return ((exp_p[0] / s, exp_p[1] / s, exp_p[2] / s), "pinnacle_blend")
    if pin is not None:
        return (pin, "pinnacle_only")
    if sp is not None:
        return (sp, "sporttery_fallback")
    return (None, "none")


def cross_market_ev(
    final_probs: tuple[float, float, float] | list[float],
    sporttery_odds: tuple[float, float, float] | list[float],
) -> dict[str, Any]:
    """Computes EV of final (Pinnacle-anchored) probabilities against Sporttery odds."""
    probs = _valid_probs(final_probs)
    if probs is None:
        raise ValueError("final_probs must contain three finite probabilities with a positive sum")
    try:
        odds = [float(value) for value in sporttery_odds]
    except (TypeError, ValueError) as exc:
        raise ValueError("sporttery_odds must contain three numeric values") from exc
    if len(odds) != 3:
        raise ValueError("sporttery_odds must have length 3")
    evs = [
        round(probs[i] * odds[i] - 1.0, 5)
        if math.isfinite(odds[i]) and odds[i] > 1.0 else -1.0
        for i in range(3)
    ]
    best_idx = max(range(3), key=lambda i: evs[i])
    return {
        "evs": evs,
        "best_idx": best_idx,
        "best_ev": evs[best_idx],
    }
