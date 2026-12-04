"""回归与单测：LGBM 残差强制校验、特征屏蔽、Pinnacle 尖锐先验、Steam 时差与战意/首发信号。"""

from __future__ import annotations

from pathlib import Path
import numpy as np
import pytest

from engine.prediction.context_signals import (
    LineupAbsence,
    compute_lineup_strength_diff,
    compute_motivation_asymmetry,
)
from engine.prediction.lgbm_model import FEATURE_NAMES, HAS_LGBM, LGBMConfig, LGBMModel
from engine.prediction.sharp_prior import cross_market_ev, select_sharp_market_prior
from engine.prediction.steam_features import compute_steam_lag_features


def test_sharp_prior_blend_and_fallback():
    cm = {"pin_implied_home": 0.56, "pin_implied_draw": 0.25, "pin_implied_away": 0.19, "cross_market_missing": False}
    sp = (0.49, 0.28, 0.23)
    prior, src = select_sharp_market_prior(cm, sp, pin_weight=0.85)
    assert src == "pinnacle_blend" and prior is not None
    assert prior[0] > 0.54 and sum(prior) == pytest.approx(1.0, abs=1e-6)

    prior_fb, src_fb = select_sharp_market_prior({"cross_market_missing": True}, sp)
    assert src_fb == "sporttery_fallback" and prior_fb[0] == pytest.approx(0.49, abs=1e-6)

    ev = cross_market_ev(prior, (1.96, 3.25, 3.55))
    assert ev["best_idx"] == 0 and ev["best_ev"] > 0.05


def test_steam_lag_and_context_signals():
    cm = {
        "pin_implied_home": 0.55, "pin_implied_draw": 0.25, "pin_implied_away": 0.20,
        "pin_move_home": 0.04, "pin_move_draw": -0.02, "pin_move_away": -0.02,
        "cross_market_missing": False,
    }
    steam = compute_steam_lag_features(cm, (0.50, 0.27, 0.23))
    assert steam["best_outcome"] == 0 and steam["alert"] is not None
    assert steam["features"]["steam_lag_interact_home"] > 0.001

    xi = compute_lineup_strength_diff(
        LineupAbsence(missing_top_scorer=True, rotation_count=4, confirmed=True),
        LineupAbsence(confirmed=True),
    )
    assert xi["lineup_strength_diff"] < -0.15 and "头号射手缺阵" in xi["note"]

    mot = compute_motivation_asymmetry("mid_table_dead_rubber", "relegation_fight")
    assert mot["motivation_diff"] == pytest.approx(-0.7) and mot["away_lambda_mult"] > 1.05


@pytest.mark.skipif(not HAS_LGBM, reason="lightgbm not installed")
def test_lgbm_residual_strict_base_probs_and_djyy_mask(tmp_path: Path):
    rng = np.random.default_rng(7)
    n = 120
    X = rng.normal(size=(n, len(FEATURE_NAMES)))
    y = rng.choice([0, 1, 2], size=n, p=[0.5, 0.25, 0.25])
    base = np.tile(np.array([[0.5, 0.25, 0.25]]), (n, 1))

    cfg = LGBMConfig(
        n_estimators=10, max_depth=2, num_leaves=4, min_child_samples=10,
        min_train_samples=50, use_djyy_features=False, residual_mode=True,
    )
    m = LGBMModel(tmp_path / "m.txt", config=cfg)

    with pytest.raises(ValueError, match="residual_mode=True requires base_probs"):
        m.train(X, y, base_probs=None)

    masked = m._mask_features(np.ones((1, len(FEATURE_NAMES))))
    assert np.isnan(masked[0, FEATURE_NAMES.index("djyy_missing")])

    m.train(X, y, base_probs=base)
    with pytest.raises(ValueError, match="residual_mode=True requires base_probs"):
        m.predict_proba(X[:2], base_probs=None)


def test_build_site_focus_bar_mutually_exclusive_and_fallback():
    from engine.build_site import _sporttery_focus_bar

    preds = [
        {
            "match_id": "2026-12-01_001",
            "home_team": "风险主",
            "away_team": "风险客",
            "home_win_prob": 0.72,
            "draw_prob": 0.16,
            "away_win_prob": 0.12,
            "home_odds": 1.80,
            "draw_odds": 3.50,
            "away_odds": 4.50,
            "league_forbidden": True,
            "draw_alert": True,
        },
        {
            "match_id": "2026-12-01_002",
            "home_team": "价值主",
            "away_team": "价值客",
            "home_win_prob": 0.58,
            "draw_prob": 0.24,
            "away_win_prob": 0.18,
            "home_odds": 2.00,
            "draw_odds": 3.30,
            "away_odds": 3.80,
        },
        {
            "match_id": "2026-12-01_003",
            "home_team": "稳胆主",
            "away_team": "稳胆客",
            "home_win_prob": 0.68,
            "draw_prob": 0.20,
            "away_win_prob": 0.12,
            "home_odds": 1.40,
            "draw_odds": 4.20,
            "away_odds": 7.00,
        },
    ]
    html = _sporttery_focus_bar(preds)
    # 风险场次只能出现在防冷避坑卡，不得同时出现在 EV 雷达或稳胆卡
    assert html.count("风险主 vs 风险客") == 1
    assert "价值主 vs 价值客" in html
    assert "稳胆主 vs 稳胆客" in html

    # 全场均含风险时，稳胆卡应给出干净的观望提示而非强推风险场
    only_risk = [preds[0]]
    html_risk_only = _sporttery_focus_bar(only_risk)
    assert "暂无无风险稳胆" in html_risk_only
    assert html_risk_only.count("风险主 vs 风险客") == 1


def test_build_site_match_card_settled_disabled_and_xg_label():
    from engine.build_site import _match_card

    p = {
        "match_id": "2026-12-01_001",
        "competition": "英超",
        "home_team": "阿森纳",
        "away_team": "切尔西",
        "home_win_prob": 0.55,
        "draw_prob": 0.25,
        "away_win_prob": 0.20,
        "home_odds": 2.10,
        "draw_odds": 3.40,
        "away_odds": 3.50,
        "home_xg": 1.82,
        "away_xg": 1.05,
    }
    html_pre = _match_card(p, set(), 0, results_map={})
    assert "xG 1.82" in html_pre
    assert "xG 1.05" in html_pre
    assert "已完赛不可选号" not in html_pre

    res_map = {"2026-12-01_001": {"match_id": "2026-12-01_001", "home_score": 2, "away_score": 1}}
    html_post = _match_card(p, set(), 0, results_map=res_map)
    assert 'title="终场比分"' in html_post
    assert 'title="已完赛不可选号"' in html_post
    assert " disabled" in html_post


def test_build_site_tab_odds_and_zero_pnl_formatting():
    from engine.build_site import _tab_odds, _results_section, _system_panel

    p = {
        "home_odds": 2.10,
        "draw_odds": 3.30,
        "away_odds": 3.40,
        "home_win_prob": 0.45,
        "draw_win_prob": 0.28,
        "draw_prob": 0.28,
        "away_win_prob": 0.27,
        "same_odds_matched": 0,
        "same_odds_bias": [0.0, 0.0, 0.0],
        "combo_boost": 0.0,
    }
    odds_html = _tab_odds(p, "u1")
    assert "[0.0, 0.0, 0.0]" not in odds_html
    assert "样本不足（未启用）" in odds_html
    assert "+0.00" not in odds_html
    assert "—" in odds_html

    p_matched = dict(p, same_odds_matched=12, same_odds_bias=[0.04, -0.01, -0.03], combo_boost=0.15)
    odds_html2 = _tab_odds(p_matched, "u2")
    assert "主+4.0% / 平-1.0% / 客-3.0%" in odds_html2
    assert "+0.15" in odds_html2

    res_html = _results_section(
        results=[{"match_id": "2026-12-01_001", "home_score": 1, "away_score": 0, "pnl": 0}],
        predictions=[{
            "match_id": "2026-12-01_001",
            "home_team": "A",
            "away_team": "B",
            "home_win_prob": 0.6,
            "draw_prob": 0.2,
            "away_win_prob": 0.2,
        }],
    )
    assert "&yen;+0" not in res_html
    assert "&yen;0" in res_html

    sys_html = _system_panel(
        breaker={"current_streak": 0, "total_wins": 5, "total_losses": 3, "daily_pnl": 0, "weekly_pnl": -120},
        bundle={"bundle_sha256": "abc", "created_at": "2026-12-01T00:00:00"},
        tier=0,
        mult=1.0,
    )
    assert "&yen;+0" not in sys_html
    assert "&yen;0" in sys_html
    assert "&yen;-120" in sys_html
    assert ">+0<" not in sys_html

    sys_html_win = _system_panel(
        breaker={"current_streak": 3, "total_wins": 5, "total_losses": 3, "daily_pnl": 50, "weekly_pnl": 50},
        bundle={},
        tier=0,
        mult=1.0,
    )
    assert "3连胜" in sys_html_win


def test_main_and_config_v32_wiring():
    root = Path(__file__).resolve().parents[1]
    src = (root / "engine" / "main.py").read_text(encoding="utf-8")
    assert "select_sharp_market_prior" in src
    assert "compute_steam_lag_features" in src
    assert "predict_single(feature_dict, base_probs=_lgbm_base)" in src
    assert 'strat_cfg.get("exact_score_parlay", {}).get("enabled", True)' in src


def test_lgbm_shadow_build_training_rows_populates_model_raw(tmp_path: Path):
    import json
    from engine.learning.lgbm_shadow import build_training_rows

    day_dir = tmp_path / "2026-12-01"
    day_dir.mkdir(parents=True)
    preds = [
        {
            "match_id": "2026-12-01_001",
            "elo_home": 1600,
            "elo_away": 1500,
            "model_raw": {"home": 0.55, "draw": 0.25, "away": 0.20},
        },
        {
            "match_id": "2026-12-01_002",
            "elo_home": 1520,
            "elo_away": 1510,
        },
        {
            "match_id": "2026-12-01_003",
            "elo_home": 1500,
            "elo_away": 1500,
        },
    ]
    (day_dir / "predictions.json").write_text(json.dumps(preds), encoding="utf-8")

    records = [
        {"match_id": "2026-12-01_001", "date": "2026-12-01", "actual_idx": 0, "chain": "v2"},
        {
            "match_id": "2026-12-01_002",
            "date": "2026-12-01",
            "actual_idx": 1,
            "chain": "v2",
            "model_raw": [0.42, 0.30, 0.28],
        },
        {
            "match_id": "2026-12-01_003",
            "date": "2026-12-01",
            "actual_idx": 2,
            "chain": "v2",
            "model_prob": [0.40, 0.30, 0.30],
        },
    ]
    rows = build_training_rows(records, tmp_path)
    assert len(rows) == 3
    assert rows[0]["model_raw"] == {"home": 0.55, "draw": 0.25, "away": 0.20}
    assert rows[1]["model_raw"] == [0.42, 0.30, 0.28]
    assert rows[2]["model_raw"] == [0.40, 0.30, 0.30]

