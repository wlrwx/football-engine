"""跨庄家 Pinnacle Steam 与体彩滞后时差特征引擎。"""

from __future__ import annotations

import math
from typing import Any

STEAM_FEATURE_NAMES = [
    "pin_steam_home", "pin_steam_draw", "pin_steam_away",
    "sporttery_lag_home", "sporttery_lag_draw", "sporttery_lag_away",
    "steam_lag_interact_home", "steam_lag_interact_draw", "steam_lag_interact_away",
    "max_steam_lag_score",
]


def _safe_float(val: Any, default: float = 0.0) -> float:
    try:
        v = float(val)
        return v if math.isfinite(v) else default
    except (TypeError, ValueError):
        return default


def compute_steam_lag_features(
    cross_market: dict[str, Any] | None,
    sporttery_fair: tuple[float, float, float] | list[float] | None,
    steam_threshold: float = 0.025,
    lag_threshold: float = 0.020,
) -> dict[str, Any]:
    """计算 Pinnacle 急升位移与体彩价格滞后的连续交互特征及预警。"""
    empty_feats = {k: 0.0 for k in STEAM_FEATURE_NAMES}
    if (
        not isinstance(cross_market, dict)
        or cross_market.get("cross_market_missing", False)
        or not sporttery_fair
        or len(sporttery_fair) != 3
    ):
        return {"features": empty_feats, "alert": None, "best_outcome": None}

    pin_p = [
        _safe_float(cross_market.get("pin_implied_home")),
        _safe_float(cross_market.get("pin_implied_draw")),
        _safe_float(cross_market.get("pin_implied_away")),
    ]
    if sum(pin_p) <= 0.1:
        return {"features": empty_feats, "alert": None, "best_outcome": None}

    pin_move = [
        _safe_float(cross_market.get("pin_move_home")),
        _safe_float(cross_market.get("pin_move_draw")),
        _safe_float(cross_market.get("pin_move_away")),
    ]
    sp = [_safe_float(sporttery_fair[i]) for i in range(3)]
    lag = [pin_p[i] - sp[i] for i in range(3)]
    interact = [max(0.0, pin_move[i]) * max(0.0, lag[i]) for i in range(3)]

    feats = {
        "pin_steam_home": round(pin_move[0], 5),
        "pin_steam_draw": round(pin_move[1], 5),
        "pin_steam_away": round(pin_move[2], 5),
        "sporttery_lag_home": round(lag[0], 5),
        "sporttery_lag_draw": round(lag[1], 5),
        "sporttery_lag_away": round(lag[2], 5),
        "steam_lag_interact_home": round(interact[0], 6),
        "steam_lag_interact_draw": round(interact[1], 6),
        "steam_lag_interact_away": round(interact[2], 6),
        "max_steam_lag_score": round(max(interact), 6),
    }

    labels = ("主胜", "平局", "客胜")
    best_i = max(range(3), key=lambda i: interact[i])
    alert = None
    best_outcome = None
    if pin_move[best_i] >= steam_threshold and lag[best_i] >= lag_threshold:
        best_outcome = best_i
        alert = (
            f"Pinnacle {labels[best_i]}急升 +{pin_move[best_i]*100:.1f}%，"
            f"体彩滞后 {lag[best_i]*100:.1f}%（存在跨庄家时差窗口）"
        )
    return {"features": feats, "alert": alert, "best_outcome": best_outcome}
