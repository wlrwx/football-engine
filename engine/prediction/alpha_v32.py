"""Opt-in v3.2 alpha shadow pipeline.

The module is intentionally isolated from the production prediction path. It
combines the existing cross-market extractor with the new sharp prior, market
lambda anchor, steam/lag, context, and residual-LGBM building blocks.
"""

from __future__ import annotations

from typing import Any

import numpy as np

from .context_signals import (
    LineupAbsence,
    compute_lineup_strength_diff,
    compute_motivation_asymmetry,
)
from .cross_market import extract_cross_market_features
from .fusion import DEFAULT_POST_FUSION, FusionInput, fuse_probabilities
from .lgbm_model import LGBMModel, build_features
from .npxg_dc import (
    constrain_lambdas_with_market,
    derive_markets_from_matrix,
    dixon_coles_score_matrix,
    enhanced_expected_goals,
    TeamNPxGProfile,
)
from .sharp_prior import cross_market_ev, select_sharp_market_prior
from .steam_features import compute_steam_lag_features


def _profile(raw: dict[str, Any] | None) -> TeamNPxGProfile | None:
    if not raw:
        return None
    return TeamNPxGProfile(
        name=str(raw.get("name", "")),
        npxg_for_avg=float(raw.get("npxg_for_avg", 0.0)),
        npxg_against_avg=float(raw.get("npxg_against_avg", 0.0)),
        matches_7d=int(raw.get("matches_7d", 1)),
        key_xi_missing=int(raw.get("key_xi_missing", 0)),
    )


def _lineup(raw: dict[str, Any] | None) -> LineupAbsence:
    raw = raw or {}
    return LineupAbsence(
        missing_top_scorer=bool(raw.get("missing_top_scorer", False)),
        missing_primary_gk=bool(raw.get("missing_primary_gk", False)),
        missing_key_defenders=int(raw.get("missing_key_defenders", 0)),
        missing_key_midfielders=int(raw.get("missing_key_midfielders", 0)),
        rotation_count=int(raw.get("rotation_count", 0)),
        confirmed=bool(raw.get("confirmed", False)),
    )


def run_alpha_shadow(
    prediction: dict[str, Any],
    prediction_cfg: dict[str, Any],
    strategy_cfg: dict[str, Any],
    *,
    lgbm_model: LGBMModel | None = None,
) -> dict[str, Any]:
    """Return a shadow prediction without mutating the production prediction."""
    if not prediction_cfg.get("v3_2_alpha", {}).get("enabled", False):
        raise ValueError("v3_2_alpha.enabled must be true to run the alpha pipeline")

    raw_market = prediction.get("market_fair")
    if not isinstance(raw_market, (list, tuple)) or len(raw_market) != 3:
        market_probs = tuple(float(prediction[key]) for key in ("home_win_prob", "draw_prob", "away_win_prob"))
    else:
        market_probs = tuple(float(value) for value in raw_market)
    cross_market = extract_cross_market_features(
        opening_movement=(prediction.get("context") or {}).get("opening_movement"),
        pinnacle_odds=(prediction.get("context") or {}).get("pinnacle_odds"),
        lineup_info=(prediction.get("context") or {}).get("injuries"),
        rho=float(prediction_cfg.get("prediction", {}).get("rho", -0.0884)),
    )
    sharp_cfg = prediction_cfg.get("sharp_prior", {})
    sharp_prior, prior_source = select_sharp_market_prior(
        cross_market,
        market_probs,
        pin_weight=float(sharp_cfg.get("pinnacle_blend_weight", 0.85)),
    )
    if sharp_prior is None:
        raise ValueError("No valid market prior available")
    if prediction.get("market_is_synthetic", False):
        sharp_prior = market_probs
        prior_source = "sporttery_synthetic_guard"

    alpha_cfg = prediction_cfg["v3_2_alpha"]
    raw_model = prediction.get("model_raw") or {}
    model_probs = tuple(float(raw_model[key]) for key in ("home", "draw", "away"))
    if not all(np.isfinite(value) for value in model_probs) or sum(model_probs) <= 0.0:
        model_probs = tuple(float(prediction[key]) for key in ("home_win_prob", "draw_prob", "away_win_prob"))
    home_profile = _profile(alpha_cfg.get("home_npxg"))
    away_profile = _profile(alpha_cfg.get("away_npxg"))
    if home_profile is None or away_profile is None:
        lambda_home = float(prediction["home_xg"])
        lambda_away = float(prediction["away_xg"])
    else:
        lambda_home, lambda_away = enhanced_expected_goals(
            float(prediction["home_xg"]),
            float(prediction["away_xg"]),
            home_profile,
            away_profile,
            league_avg_goals=float(prediction_cfg.get("prediction", {}).get("base_goals", 2.7)),
            npxg_blend_weight=float(prediction_cfg.get("prediction", {}).get("npxg_blend_weight", 0.0)),
            is_cup=bool(alpha_cfg.get("is_cup", False)),
        )
    anchor_cfg = prediction_cfg.get("market_lambda_anchor", {})
    lambda_home, lambda_away = constrain_lambdas_with_market(
        lambda_home,
        lambda_away,
        pin_total_xg=cross_market.get("pin_total_xg"),
        pin_xg_diff=cross_market.get("pin_xg_diff"),
        market_anchor_weight=float(anchor_cfg.get("anchor_weight", 0.0)),
    )
    lineup = compute_lineup_strength_diff(
        _lineup(alpha_cfg.get("home_lineup")),
        _lineup(alpha_cfg.get("away_lineup")),
    )
    motivation = compute_motivation_asymmetry(
        str(alpha_cfg.get("home_motivation", "normal_league")),
        str(alpha_cfg.get("away_motivation", "normal_league")),
    )
    lambda_home *= lineup["home_lambda_mult"] * motivation["home_lambda_mult"]
    lambda_away *= lineup["away_lambda_mult"] * motivation["away_lambda_mult"]
    matrix = dixon_coles_score_matrix(
        lambda_home,
        lambda_away,
        rho=float(prediction_cfg.get("prediction", {}).get("rho", -0.0884)),
        max_goals=int(prediction_cfg.get("prediction", {}).get("max_goals", 10)),
    )
    dc_markets = derive_markets_from_matrix(matrix, handicap=int(prediction.get("handicap", 0)))
    matrix_probs = np.asarray(dc_markets["probs_1x2"], dtype=float)
    blend = max(0.0, min(1.0, float(alpha_cfg.get("dc_blend_weight", 0.35))))
    alpha_model = (1.0 - blend) * np.asarray(model_probs) + blend * matrix_probs
    alpha_model = alpha_model / alpha_model.sum()

    steam_cfg = prediction_cfg.get("steam_lag", {})
    steam = compute_steam_lag_features(
        cross_market,
        market_probs,
        steam_threshold=float(steam_cfg.get("steam_threshold", 0.025)),
        lag_threshold=float(steam_cfg.get("lag_threshold", 0.02)),
    )
    feature_dict = build_features(
        elo_home=float(prediction.get("elo_home", 1500.0)),
        elo_away=float(prediction.get("elo_away", 1500.0)),
        odds=tuple(float(prediction[key]) for key in ("home_odds", "draw_odds", "away_odds")),
        handicap=prediction.get("handicap"),
        home_form=float(prediction.get("form_home", 0.0)),
        away_form=float(prediction.get("form_away", 0.0)),
        xg_home=float(prediction["home_xg"]),
        xg_away=float(prediction["away_xg"]),
        djyy_probs=prediction.get("djyy_model_prob"),
        cross_market={**cross_market, **steam["features"]},
    )
    lgbm_probs = None
    if lgbm_model is not None and lgbm_model.is_available:
        lgbm_probs = lgbm_model.predict_single(feature_dict, base_probs=sharp_prior)

    fusion_cfg = {
        "model_weight": float(alpha_cfg.get("model_weight", 0.15)),
        "market_weight": float(alpha_cfg.get("market_weight", 0.85)),
        "djyy_weight": 0.0,
        "fusion_mode": "logit",
    }
    post_fusion = dict(DEFAULT_POST_FUSION)
    post_fusion.update({
        "same_odds_bias": False,
        "combo_boost": False,
        "lgbm_blend": lgbm_probs is not None,
        "market_draw_pull": False,
        "league_draw_baseline": False,
        "sina_odds_movement": False,
        "isotonic": False,
        "temperature": False,
        "freshness": False,
        "league_draw_anchor": False,
    })
    fused = fuse_probabilities(FusionInput(
        model_probs=tuple(float(value) for value in alpha_model),
        market_probs=sharp_prior,
        lgbm_probs=lgbm_probs,
        cfg={**fusion_cfg, "lgbm_weight": float(alpha_cfg.get("lgbm_weight", 0.10))},
        post_fusion=post_fusion,
    ))
    final_probs = fused.probs
    ev_result = cross_market_ev(
        final_probs,
        tuple(float(prediction[key]) for key in ("home_odds", "draw_odds", "away_odds")),
    )
    direction = ev_result["best_idx"]
    strategy_status = "NEUTRAL"
    favorite_cut = float(strategy_cfg.get("favorite_band", {}).get("odds_below", 1.85))
    blacklist = set(strategy_cfg.get("league_tier_multipliers", {}).get(
        "high_efficiency_or_cup_blacklist", [],
    ))
    if prediction.get("competition") in blacklist:
        strategy_status = "BLOCKED_BLACKLIST"
    elif ev_result["best_ev"] < float(strategy_cfg.get("edge_gates", {}).get("min_ev", 0.03)):
        strategy_status = "NEUTRAL"
    elif final_probs[direction] - sharp_prior[direction] < float(strategy_cfg.get("edge_gates", {}).get("min_probability_edge", 0.03)):
        strategy_status = "NEUTRAL"
    elif ev_result["best_ev"] > float(strategy_cfg.get("edge_gates", {}).get("suspicious_edge_cap", 1.0)):
        strategy_status = "RISK_HOLD"
    elif float(prediction[("home_odds", "draw_odds", "away_odds")[direction]]) < favorite_cut:
        strategy_status = "BLOCKED_FAVORITE"
    else:
        strategy_status = "BET"

    return {
        "probs": [round(float(value), 6) for value in final_probs],
        "effective_weights": fused.effective_weights,
        "fusion_trace": fused.trace,
        "prior_source": prior_source,
        "sharp_prior": list(sharp_prior),
        "lambda_home": lambda_home,
        "lambda_away": lambda_away,
        "dc_markets": dc_markets,
        "steam": steam,
        "lineup": lineup,
        "motivation": motivation,
        "cross_market": cross_market,
        "lgbm_probs": list(lgbm_probs) if lgbm_probs is not None else None,
        "direction": direction,
        "evs": ev_result["evs"],
        "best_ev": ev_result["best_ev"],
        "strategy_status": strategy_status,
        "risk_tags": [] if strategy_status == "BET" else [f"alpha_{strategy_status.lower()}"],
        "shadow_only": True,
    }
