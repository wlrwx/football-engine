"""Pinnacle 尖锐市场先验与跨庄家软赔率 EV 引擎。"""

from __future__ import annotations

import math
from typing import Any


def _valid_probs(p: Any) -> tuple[float, float, float] | None:
    if not isinstance(p, (list, tuple)) or len(p) != 3:
        return None
    vals = [float(x) for x in p]
    if not all(math.isfinite(v) and v > 0.0 for v in vals):
        return None
    s = sum(vals)
    if s <= 0.0:
        return None
    return (vals[0] / s, vals[1] / s, vals[2] / s)


def _is_pinnacle_bookmaker(bookmaker: str | None) -> bool:
    """判断参考盘口机构是否为真正的 Pinnacle/平博（None 保留给旧直传 Pinnacle 的调用兼容）。"""
    if bookmaker is None:
        return True
    b = str(bookmaker).strip().lower()
    return ("pinnacle" in b) or ("平博" in b)


def select_sharp_market_prior(
    cross_market: dict[str, Any] | None,
    sporttery_fair: tuple[float, float, float] | list[float] | None,
    pin_weight: float = 0.85,
    *,
    ref_bookmaker: str | None = None,
) -> tuple[tuple[float, float, float] | None, str]:
    """优先用 Pinnacle 尖锐先验与体彩去水按 85/15 几何融合；缺失时平滑回退体彩先验。

    当显式传入非 Pinnacle 机构名（如 Bet365）时，返回 `reference_blend` / `reference_only`，
    绝不将其误标为 `pinnacle_blend` 混入尖锐错价通道。
    """
    sp = _valid_probs(sporttery_fair)
    pin = None
    if isinstance(cross_market, dict) and not cross_market.get("cross_market_missing", False):
        pin = _valid_probs([
            cross_market.get("pin_implied_home"),
            cross_market.get("pin_implied_draw"),
            cross_market.get("pin_implied_away"),
        ])

    is_pin = _is_pinnacle_bookmaker(ref_bookmaker)
    if pin is not None and sp is not None:
        w = max(0.0, min(1.0, float(pin_weight)))
        log_p = [w * math.log(pin[i]) + (1.0 - w) * math.log(sp[i]) for i in range(3)]
        m = max(log_p)
        exp_p = [math.exp(v - m) for v in log_p]
        s = sum(exp_p)
        return ((exp_p[0] / s, exp_p[1] / s, exp_p[2] / s), "pinnacle_blend" if is_pin else "reference_blend")
    if pin is not None:
        return (pin, "pinnacle_only" if is_pin else "reference_only")
    if sp is not None:
        return (sp, "sporttery_fallback")
    return (None, "none")


def cross_market_ev(
    final_probs: tuple[float, float, float] | list[float],
    sporttery_odds: tuple[float, float, float] | list[float],
) -> dict[str, Any]:
    """计算尖锐先验最终概率相对体彩欧赔的跨市场 EV。"""
    evs = [
        round(float(final_probs[i]) * float(sporttery_odds[i]) - 1.0, 5)
        if float(sporttery_odds[i]) > 1.0 else -1.0
        for i in range(3)
    ]
    best_idx = max(range(3), key=lambda i: evs[i])
    return {"evs": evs, "best_idx": best_idx, "best_ev": evs[best_idx]}
