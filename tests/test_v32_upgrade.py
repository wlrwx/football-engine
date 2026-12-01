"""Regression coverage for the opt-in v3.2 alpha and isolated dashboard."""

from __future__ import annotations

import copy
import json
from pathlib import Path

import numpy as np
import pytest

from engine.export_site_data import (
    build_mutually_exclusive_radars,
    export_daily_payload,
    normalize_match,
)
from engine.prediction.alpha_v32 import run_alpha_shadow
from engine.prediction.context_signals import LineupAbsence, compute_lineup_strength_diff
from engine.prediction.npxg_dc import constrain_lambdas_with_market, dixon_coles_score_matrix
from engine.prediction.sharp_prior import cross_market_ev, select_sharp_market_prior
from engine.prediction.steam_features import compute_steam_lag_features
from engine.review.metrics_rps import closing_line_value, evaluate_batch, ranked_probability_score

ROOT = Path(__file__).resolve().parents[1]


def _raw_match(**overrides):
    raw = {
        "match_id": "M1",
        "code": "周一001",
        "competition": "意甲",
        "kickoff": "2026-11-30 01:30:00",
        "home_team": "主队",
        "away_team": "客队",
        "home_win_prob": 0.60,
        "draw_prob": 0.25,
        "away_win_prob": 0.15,
        "home_odds": 1.96,
        "draw_odds": 3.25,
        "away_odds": 3.55,
        "market_fair": [0.50, 0.28, 0.22],
        "model_raw": {"home": 0.58, "draw": 0.27, "away": 0.15},
        "home_xg": 1.8,
        "away_xg": 0.9,
        "confidence": 0.8,
        "risk_tags": [],
    }
    raw.update(overrides)
    return raw


def test_alpha_disabled_does_not_change_production_contract():
    cfg = json.loads((ROOT / "config/prediction.json").read_text(encoding="utf-8"))
    assert cfg["v3_2_alpha"]["enabled"] is False
    assert cfg["fusion"]["fusion_mode"] == "linear"
    assert cfg["lgbm"]["residual_mode"] is False
    strategy = json.loads((ROOT / "config/strategy.json").read_text(encoding="utf-8"))
    assert strategy["exact_score_parlay"]["enabled"] is False


def test_production_score_parlay_gate_is_wired():
    source = (ROOT / "engine/main.py").read_text(encoding="utf-8")
    assert 'strat_cfg.get("exact_score_parlay", {}).get("enabled", False)' in source
    assert "ScoreParlayBuilder().build(predictions)" in source


def test_unconfirmed_lineup_is_neutral():
    result = compute_lineup_strength_diff(
        LineupAbsence(missing_top_scorer=True, rotation_count=5, confirmed=False),
        LineupAbsence(confirmed=True),
    )
    assert result["lineup_strength_diff"] == 0.0
    assert result["home_lambda_mult"] == 1.0
    assert result["away_lambda_mult"] == 1.0


def test_sharp_prior_and_ev_validate_inputs():
    prior, source = select_sharp_market_prior(
        {"pin_implied_home": 0.6, "pin_implied_draw": 0.25, "pin_implied_away": 0.15},
        (0.5, 0.3, 0.2),
    )
    assert source == "pinnacle_blend" and sum(prior) == pytest.approx(1.0)
    fallback, fallback_source = select_sharp_market_prior(
        {"pin_implied_home": "bad", "pin_implied_draw": 0.3, "pin_implied_away": 0.2},
        (0.5, 0.3, 0.2),
    )
    assert fallback_source == "sporttery_fallback" and fallback == (0.5, 0.3, 0.2)
    with pytest.raises(ValueError):
        cross_market_ev((float("nan"), 0.3, 0.2), (2.0, 3.0, 4.0))
    with pytest.raises(ValueError):
        cross_market_ev((float("nan"), 0.3, 0.2), (2.0, 3.0, 4.0))


def test_steam_normalizes_probability_inputs():
    result = compute_steam_lag_features(
        {
            "pin_implied_home": 55.0,
            "pin_implied_draw": 25.0,
            "pin_implied_away": 20.0,
            "pin_move_home": 0.04,
            "cross_market_missing": 0.0,
        },
        (50.0, 27.0, 23.0),
    )
    assert result["features"]["sporttery_lag_home"] == pytest.approx(0.05, abs=1e-4)


def test_market_anchor_preserves_positive_lambdas_and_matrix_normalizes():
    home, away = constrain_lambdas_with_market(1.6, 1.0, 2.5, 10.0, 0.55)
    assert home > 0.0 and away > 0.0 and abs(home + away - 2.5) < 1e-3
    matrix = dixon_coles_score_matrix(home, away)
    assert matrix.sum() == pytest.approx(1.0)
    assert np.isfinite(matrix).all()


def test_metrics_validate_and_match_known_values():
    assert ranked_probability_score([1.0, 0.0, 0.0], 0) == 0.0
    assert ranked_probability_score([0.0, 0.0, 1.0], 0) == 1.0
    assert closing_line_value(2.1, 2.0) == pytest.approx(0.05)
    with pytest.raises(ValueError):
        closing_line_value(2.1, 1.0)
    with pytest.raises(ValueError):
        evaluate_batch([[0.5, 0.3, 0.2]], [])


def test_ev_gate_rejects_inconsistent_declared_ev_and_suspicious_edge():
    strategy = json.loads((ROOT / "config/strategy_v3.2.json").read_text(encoding="utf-8"))
    match = normalize_match(_raw_match(home_odds=1.70, best_ev=0.99), strategy)
    assert match["best_ev"] == pytest.approx(0.02, abs=1e-3)
    assert match["strategy_status"] == "NEUTRAL"
    suspicious = normalize_match(_raw_match(home_odds=2.30, home_win_prob=0.90), strategy)
    assert suspicious["strategy_status"] == "RISK_HOLD"
    assert suspicious["suggested_stake"] == 0


def test_safe_radar_excludes_blocked_matches_and_is_three_way_exclusive():
    strategy = json.loads((ROOT / "config/strategy_v3.2.json").read_text(encoding="utf-8"))
    strategy["edge_gates"]["suspicious_edge_cap"] = 1.0
    rows = [
        normalize_match(_raw_match(match_id="RISK", risk_tags=["盲点"]), strategy),
        normalize_match(_raw_match(
            match_id="BET", home_odds=2.0, home_win_prob=0.68, draw_prob=0.22, away_win_prob=0.10,
        ), strategy),
        normalize_match(_raw_match(match_id="SAFE", home_odds=1.52, home_win_prob=0.70), strategy),
        normalize_match(_raw_match(match_id="BLOCK", competition="英超", home_odds=2.0), strategy),
    ]
    radars = build_mutually_exclusive_radars(rows)
    assert radars["top_risk_id"] == "RISK"
    assert radars["best_ev_id"] == "BET"
    assert radars["safe_pick_id"] == "SAFE"
    assert len({value for value in radars.values() if value}) == 3


def test_finished_results_are_derived_not_trusted(tmp_path):
    source = tmp_path / "2026-11-30" / "predictions.json"
    source.parent.mkdir()
    source.write_text(json.dumps([_raw_match(
        finished=True,
        actual_home_score=1,
        actual_away_score=2,
        result_hit=True,
        brier=0.0,
    )], ensure_ascii=False), encoding="utf-8")
    output = tmp_path / "latest.json"
    payload = export_daily_payload(
        source,
        ROOT / "config/prediction.json",
        ROOT / "config/strategy_v3.2.json",
        output,
    )
    match = payload["matches"][0]
    assert match["score"] == [1, 2]
    assert match["result_hit"] is False
    assert match["brier"] > 0.0
    assert payload["daily_review"]["logloss"] is not None
    assert payload["meta"]["bankroll"] == 5000.0
    assert payload["track_record"]["market_brier"] is None


def test_alpha_pipeline_is_shadow_and_input_immutable():
    cfg = json.loads((ROOT / "config/prediction.json").read_text(encoding="utf-8"))
    cfg["v3_2_alpha"]["enabled"] = True
    strategy = json.loads((ROOT / "config/strategy_v3.2.json").read_text(encoding="utf-8"))
    row = _raw_match(
        elo_home=1600.0,
        elo_away=1400.0,
        form_home=0.4,
        form_away=-0.2,
        handicap=0,
        context={
            "pinnacle_odds": {"home": 0.58, "draw": 0.25, "away": 0.17},
            "opening_movement": {
                "1x2_fulltime": {
                    "bookmaker": "Pinnacle",
                    "prob_shift": {"home": 0.03, "draw": -0.01, "away": -0.02},
                },
            },
        },
    )
    before = copy.deepcopy(row)
    result = run_alpha_shadow(row, cfg, strategy)
    assert row == before
    assert result["shadow_only"] is True
    assert sum(result["probs"]) == pytest.approx(1.0, abs=1e-5)
    assert result["prior_source"] == "pinnacle_blend"
    assert result["lineup"]["confirmed"] is False
    assert result["dc_markets"]["probs_1x2"] is not None
    assert all(step["step"] in {"base_model", "fuse_two_way", "fuse_three_way", "fuse_model_only", "lgbm_blend"} for step in result["fusion_trace"])


def test_alpha_missing_market_uses_baseline_guard():
    cfg = json.loads((ROOT / "config/prediction.json").read_text(encoding="utf-8"))
    cfg["v3_2_alpha"]["enabled"] = True
    strategy = json.loads((ROOT / "config/strategy_v3.2.json").read_text(encoding="utf-8"))
    result = run_alpha_shadow(_raw_match(market_fair=None, market_is_synthetic=True), cfg, strategy)
    assert result["prior_source"] == "sporttery_synthetic_guard"
    assert sum(result["probs"]) == pytest.approx(1.0, abs=1e-5)
