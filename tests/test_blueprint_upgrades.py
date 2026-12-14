"""回归与单测：统一后验进球矩阵、跨联赛强度偏移、市场隔离与站点 Workbench 2.0。"""
from __future__ import annotations

import json
import re
from html.parser import HTMLParser
from pathlib import Path

import pytest

import engine.build_site as bs
from engine.prediction.base import TeamRating
from engine.prediction.dixon_coles import DixonColesConfig, DixonColesModel
from engine.prediction.league_strength import (
    cross_league_elo_adjustment,
    is_cross_league_competition,
    soft_cap_xg_pair,
)
from engine.prediction.monte_carlo import MonteCarloConfig, MonteCarloModel
from engine.prediction.posterior_matrix import invert_posterior_distribution
from engine.site import (
    DAILY_STYLES_CSS,
    render_experiments_board_html,
    render_fusion_waterfall_html,
    render_odds_sparkline_svg,
    render_track_cumulative_brier_svg,
    write_site_assets,
)
from engine.strategy.handicap_ev import evaluate_handicap_ev


class _DivBalance(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack: list[str] = []
        self.extra: list[int] = []

    def handle_starttag(self, tag, attrs):
        if tag.lower() == "div":
            self.stack.append(dict(attrs).get("class", ""))

    def handle_endtag(self, tag):
        if tag.lower() == "div":
            if not self.stack:
                self.extra.append(self.getpos()[0])
            else:
                self.stack.pop()


def test_posterior_matrix_marginal_coherence_and_full_tail():
    target = (0.68, 0.19, 0.13)
    dist = invert_posterior_distribution(target, total_goals_prior=2.95, rho=-0.0884)
    assert dist.fit_error < 0.015
    assert float(dist.score_matrix.sum()) == pytest.approx(1.0, abs=1e-6)

    # 0 球盘精确回归 1X2
    h0 = dist.handicap_probs(0.0)
    assert h0["home"] == pytest.approx(dist.probs_1x2[0], abs=0.005)
    assert h0["draw"] == pytest.approx(dist.probs_1x2[1], abs=0.005)

    # -2 球深盘包含完整 3+ 球尾部质量，不会被 Top-8 截断归零
    h_m2 = dist.handicap_probs(-2.0)
    assert h_m2["home"] > 0.12
    assert sum(h_m2.values()) == pytest.approx(1.0, abs=0.002)

    # 总进球 0..7+ 与 5x5 热力图总和均为 1
    tg = dist.total_goals_dist()
    assert len(tg) == 8 and tg[-1][0] == 7
    assert sum(x[1] for x in tg) == pytest.approx(1.0, abs=0.005)

    grid = dist.score_heatmap_5x5()
    assert len(grid) == 5 and all(len(r) == 5 for r in grid)
    assert sum(v for r in grid for v in r) == pytest.approx(1.0, abs=0.005)

    # 双半场卷积半全场概率和为 1
    htft = dist.htft_probs(ht_ratio=0.43)
    assert len(htft) == 9
    assert sum(htft.values()) == pytest.approx(1.0, abs=0.005)
    assert htft["HH"] > htft["HA"]


def test_monte_carlo_nonzero_handicap_does_not_blend_1x2():
    home = TeamRating(name="强队", elo=1820.0, attack=1.45, defense=0.72)
    away = TeamRating(name="弱队", elo=1350.0, attack=0.75, defense=1.35)
    mc_smooth = MonteCarloModel(MonteCarloConfig(simulations=20000, handicap_smoothing=0.274))
    mc_zero = MonteCarloModel(MonteCarloConfig(simulations=20000, handicap_smoothing=0.0))

    p_s = mc_smooth.predict(home, away, handicap=-2.0)
    p_z = mc_zero.predict(home, away, handicap=-2.0)
    # 非零让球线不再把直胜 1X2 掺进让球概率，两者应逐位一致
    assert p_s.handicap_home_prob == pytest.approx(p_z.handicap_home_prob, abs=1e-6)
    assert p_s.handicap_home_prob < p_s.home_win_prob - 0.25


def test_handicap_ev_prefers_posterior_handicap_probs():
    pred = {
        "match_id": "2026-12-01_001",
        "home_team": "曼城",
        "away_team": "弱旅",
        "handicap": -2.0,
        "handicap_home_odds": 2.40,
        "handicap_draw_odds": 3.80,
        "handicap_away_odds": 2.30,
        # 故意放一份截断后全为小比分的 top_scores（不含 3-0）
        "top_scores": [[1, 0, 0.3], [2, 0, 0.3], [1, 1, 0.2], [0, 0, 0.2]],
        "posterior_handicap_probs": {"home": 0.42, "draw": 0.23, "away": 0.35},
    }
    hev = evaluate_handicap_ev(pred, market_weight=0.0)
    assert hev is not None
    assert hev.probs["home"] == pytest.approx(0.42, abs=0.01)


def test_cross_league_strength_and_soft_xg_cap():
    assert is_cross_league_competition("亚冠精英") is True
    assert is_cross_league_competition("英超") is False

    # 同联赛返回 0
    assert cross_league_elo_adjustment("中超", "中超", "中超") == 0.0
    # 亚冠韩职主场 vs 中超客场，应给出正向跨联赛等级修正
    adj = cross_league_elo_adjustment("韩职", "中超", "亚冠精英")
    assert adj == pytest.approx(75.0)
    # 英超 vs 英乙（足总杯）偏移有界封顶 220
    adj_cap = cross_league_elo_adjustment("英超", "英乙", "足总杯")
    assert adj_cap == pytest.approx(220.0)

    # 平滑 tanh 饱和不粗暴硬折断在 1.5
    h_s, a_s = soft_cap_xg_pair(3.2, 0.6, soft_gap=2.2)
    assert (h_s - a_s) > 1.5 and (h_s - a_s) < 2.2

    dc_soft = DixonColesModel(DixonColesConfig(use_soft_xg_cap=True, market_blend_weight=0.0))
    dc_hard = DixonColesModel(DixonColesConfig(use_soft_xg_cap=False, market_blend_weight=0.0))
    strong = TeamRating(name="强", elo=1850, attack=1.6, defense=0.65)
    weak = TeamRating(name="弱", elo=1300, attack=0.65, defense=1.5)
    ps = dc_soft.predict(strong, weak)
    ph = dc_hard.predict(strong, weak)
    assert ps.draw_prob < ph.draw_prob


def test_lgbm_shadow_residual_base_excludes_target_market_fair():
    root = Path(__file__).resolve().parents[1]
    src = (root / "engine" / "learning" / "lgbm_shadow.py").read_text(encoding="utf-8")
    m = re.search(r"def _row_base_prob\(.*?\n        def _base_probs", src, re.S)
    assert m is not None
    assert "market_fair" not in m.group(0)
    assert "model_raw" in m.group(0)


def test_mobile_media_queries_win_css_cascade():
    idx_focus = DAILY_STYLES_CSS.index(".focus-strip {")
    idx_slip = DAILY_STYLES_CSS.index(".slip-panel {")
    idx_m780 = DAILY_STYLES_CSS.index("@media (max-width:780px)")
    idx_m560 = DAILY_STYLES_CSS.index("@media (max-width:560px)")
    assert idx_m780 > idx_focus and idx_m780 > idx_slip
    assert idx_m560 > idx_m780


def test_site_v2_svg_visuals_workbench_and_incremental_build(tmp_path, monkeypatch):
    # 1) 独立组件测试：瀑布图 / 走势图 / 实验看板 / 累计 ΔBrier
    pred = {
        "match_id": "2026-12-01_周二001",
        "competition": "英超",
        "home_team": "利物浦",
        "away_team": "纽卡斯尔",
        "kickoff": "2026-12-01 23:00",
        "home_win_prob": 0.62,
        "draw_prob": 0.21,
        "away_win_prob": 0.17,
        "direction": "home",
        "home_odds": 1.65,
        "draw_odds": 3.80,
        "away_odds": 4.90,
        "had_single": True,
        "handicap": -1.0,
        "posterior_handicap_probs": {"home": 0.39, "draw": 0.25, "away": 0.36},
        "handicap_home_odds": 2.65,
        "handicap_draw_odds": 3.55,
        "handicap_away_odds": 2.15,
        "home_xg": 2.05,
        "away_xg": 0.92,
        "top_scores": [[2, 0, 0.13], [2, 1, 0.12], [1, 0, 0.11]],
        "total_goals": [[0, 0.06], [1, 0.16], [2, 0.26], [3, 0.23]],
        "crs_odds": {"s02s00": "7.20", "s02s01": "7.80"},
        "ttg_odds": {"s2": "3.45", "s3": "3.90"},
        "hafu_odds": {"hh": "2.35", "dh": "4.20"},
        "htft": {"HH": 0.45, "DH": 0.19},
        "fusion_trace": [
            {"step": "base_model", "after": [0.55, 0.24, 0.21]},
            {"step": "fuse_two_way", "delta": [0.07, -0.03, -0.04], "after": [0.62, 0.21, 0.17]},
        ],
        "sina_odds": {
            "initial_odds": {"home": 1.78, "draw": 3.60, "away": 4.40},
            "current_odds": {"home": 1.65, "draw": 3.80, "away": 4.90},
        },
        "market_fair": [0.60, 0.22, 0.18],
        "model_raw": {"home": 0.55, "draw": 0.24, "away": 0.21},
    }
    wf_html = render_fusion_waterfall_html(pred)
    assert "融合归因瀑布图" in wf_html and "+7.0pp" in wf_html

    sp_html = render_odds_sparkline_svg(pred)
    assert "<svg" in sp_html and "盘口隐含概率走势" in sp_html

    ledger = [
        {"chain": "v2", "date": f"2026-11-{10+i:02d}", "brier_final": 0.54, "brier_market": 0.56, "hit": True}
        for i in range(8)
    ]
    tr_svg = render_track_cumulative_brier_svg(ledger)
    assert "<svg" in tr_svg and "累计配对 ΔBrier" in tr_svg

    exp_html = render_experiments_board_html(Path(__file__).resolve().parents[1])
    assert "预注册实验看板" in exp_html and "E8" in exp_html

    # 2) 外置资源 + 增量构建端到端验证
    monkeypatch.setattr(bs, "ROOT", tmp_path)
    (tmp_path / "data" / "state").mkdir(parents=True)
    for d in ("2026-11-29", "2026-11-30", "2026-12-01"):
        ddir = tmp_path / "data" / "daily" / d
        ddir.mkdir(parents=True)
        (ddir / "predictions.json").write_text(json.dumps([pred], ensure_ascii=False), encoding="utf-8")

    # 首次全建（3 天），生成外置哈希资源
    bs.build_site(recent_days=1, force_all=False)
    web_dir = tmp_path / "web"
    assert (web_dir / "index.html").exists()
    assert (web_dir / "track-record.html").exists()
    assets = write_site_assets(web_dir)
    assert (web_dir / assets["daily_css"]).exists()
    assert (web_dir / assets["workbench_js"]).exists()

    idx_html = (web_dir / "index.html").read_text(encoding="utf-8")
    assert 'id="theme-toggle"' in idx_html
    assert 'id="match-search"' in idx_html
    assert 'id="slip-pass-bar"' in idx_html
    assert 'id="slip-save"' in idx_html
    assert 'data-target-mid="2026-12-01_周二001"' in idx_html
    assert "5×5 比分联合热力图" in idx_html
    assert "融合归因瀑布图" in idx_html
    assert "window.PAGE_RESULTS =" in idx_html

    bal = _DivBalance()
    bal.feed(idx_html)
    assert bal.stack == [] and bal.extra == []

    # 第二次增量构建：仅重建最近 1 天，前 2 天归档跳过
    bs.build_site(recent_days=1, force_all=False)
    st = json.loads((web_dir / "report-status.json").read_text(encoding="utf-8"))
    assert st["rebuilt_pages"] == 1
    assert st["skipped_pages"] == 2
    assert st["inputs_digest"]

    # 防空转跳过：输入与模板未变时完全跳过重写，不刷新 generated_at
    prev_gen_at = st["generated_at"]
    res_skip = bs.build_site(recent_days=1, force_all=False, skip_if_unchanged=True)
    assert isinstance(res_skip, dict) and res_skip.get("skipped") is True
    st_after_skip = json.loads((web_dir / "report-status.json").read_text(encoding="utf-8"))
    assert st_after_skip["generated_at"] == prev_gen_at

    # 仅改 review.json 的 generated_at + sha256（无实质内容变化）依然判定可跳过
    (tmp_path / "data" / "daily" / "2026-12-01" / "review.json").write_text(
        json.dumps({"total_pnl": 10.0, "generated_at": "2026-12-01T00:00:00", "sha256": "aaa"}, ensure_ascii=False),
        encoding="utf-8",
    )
    res_first_rev = bs.build_site(recent_days=1, force_all=False, skip_if_unchanged=True)
    assert res_first_rev is None  # review.json 新增，触发构建
    (tmp_path / "data" / "daily" / "2026-12-01" / "review.json").write_text(
        json.dumps({"total_pnl": 10.0, "generated_at": "2026-12-01T01:00:00", "sha256": "bbb"}, ensure_ascii=False),
        encoding="utf-8",
    )
    res_volatile = bs.build_site(recent_days=1, force_all=False, skip_if_unchanged=True)
    assert isinstance(res_volatile, dict) and res_volatile.get("skipped") is True

    # 实质数据变更：predictions.json 变化后必须打破缓存并重建
    (tmp_path / "data" / "daily" / "2026-12-01" / "predictions.json").write_text(
        json.dumps([{**pred, "confidence": 0.99}], ensure_ascii=False), encoding="utf-8"
    )
    res_rebuild = bs.build_site(recent_days=1, force_all=False, skip_if_unchanged=True)
    assert res_rebuild is None


def test_phase3_sina_reference_cross_market_and_pinnacle_snapshot():
    from engine.prediction.cross_market import (
        extract_cross_market_features,
        parse_handicap_line_str,
        sina_to_cross_market_inputs,
    )
    from scripts.fetch_sina_odds import extract_odds_snapshot

    assert parse_handicap_line_str("+0/0.5") == pytest.approx(0.25)
    assert parse_handicap_line_str("-0.5/1") == pytest.approx(-0.75)
    assert parse_handicap_line_str("2.5/3") == pytest.approx(2.75)
    assert parse_handicap_line_str("0") == pytest.approx(0.0)

    snap = extract_odds_snapshot(
        match={"matchId": "999", "matchNo": "周二001", "team1": "A", "team2": "B", "league": "英超"},
        euro=[
            {"companyId": "7", "companyName": "Bet365", "o1Ini": "2.10", "o2Ini": "3.40", "o3Ini": "3.40", "o1New": "2.00", "o2New": "3.50", "o3New": "3.60"},
            {"companyId": "9", "companyName": "平博", "o1Ini": "2.15", "o2Ini": "3.45", "o3Ini": "3.55", "o1New": "1.95", "o2New": "3.60", "o3New": "3.90"},
        ],
        asia=[{"companyName": "Bet365", "o1Ini": "1.92", "o3IniStr": "-0.5", "o2Ini": "1.94", "o1New": "1.86", "o3NewStr": "-0.5", "o2New": "2.00"}],
        totals=[{"companyName": "Bet365", "o1Ini": "1.90", "o3IniStr": "2.5/3", "o2Ini": "1.96", "o1New": "1.82", "o3NewStr": "2.5/3", "o2New": "2.04"}],
        changes=[],
    )
    assert snap["pinnacle"]["current"]["home"] == pytest.approx(1.95)

    om, ref = sina_to_cross_market_inputs(snap)
    assert ref == pytest.approx((1.95, 3.60, 3.90))
    cm = extract_cross_market_features(opening_movement=om, pinnacle_odds=ref)
    assert cm["cross_market_missing"] == 0.0
    assert cm["pin_implied_home"] > 0.45
    assert cm["pin_move_home"] > 0.03
    assert cm["pin_total_xg"] > 2.0

    # 回退：仅用 odds_series 快照列表也能恢复完整参考特征
    series_rows = [
        {"euro": {"home": 2.43, "draw": 3.73, "away": 2.23}, "asia": {"home": 1.67, "handicap": "+0/0.5", "away": 2.0}, "totals": {"over": 2.3, "line": "3.5", "under": 1.57}},
        {"euro": {"home": 3.17, "draw": 3.75, "away": 1.85}, "asia": {"home": 1.85, "handicap": "+0.5", "away": 1.85}, "totals": {"over": 2.2, "line": "3.5", "under": 1.62}},
    ]
    om_s, ref_s = sina_to_cross_market_inputs(None, series_rows)
    cm_s = extract_cross_market_features(opening_movement=om_s, pinnacle_odds=ref_s)
    assert cm_s["cross_market_missing"] == 0.0
    assert cm_s["pin_move_away"] > 0.05
    assert cm_s["pin_total_xg"] > 2.5


def test_elo_updater_records_domestic_league_only_for_domestic_comps(tmp_path):
    from engine.learning.elo_updater import EloUpdater

    eu = EloUpdater(tmp_path / "ratings.json")
    eu.update("上海海港", "山东泰山", 2, 0, competition="中超")
    assert eu.get_rating("上海海港").domestic_league == "中超"
    # 踢亚冠不会把 domestic_league 覆盖成杯赛名
    eu.update("浦项制铁", "上海海港", 1, 1, competition="亚冠精英")
    assert eu.get_rating("上海海港").domestic_league == "中超"
    eu.save()
    eu2 = EloUpdater(tmp_path / "ratings.json")
    assert eu2.get_rating("上海海港").domestic_league == "中超"


def test_shin_devig_reduces_longshot_overpricing_and_preserves_zero_vig():
    from engine.prediction.cross_market import devig_three_way, devig_three_way_shin

    # 高抽水盘口（overround ~ 12%）：Shin 应压低高赔冷门概率、抬高热门概率，且严格归一
    odds = (1.35, 4.50, 7.50)
    p_prop = devig_three_way(*odds, method="proportional")
    p_shin = devig_three_way_shin(*odds)
    p_default = devig_three_way(*odds)
    assert p_prop is not None and p_shin is not None and p_default is not None
    assert p_default == pytest.approx(p_shin)
    assert sum(p_shin) == pytest.approx(1.0, abs=1e-9)
    assert p_shin[0] > p_prop[0]  # 热门上升
    assert p_shin[2] < p_prop[2]  # 冷门下降

    # 零抽水盘口：Shin 与比例去水一致
    fair_odds = (2.0, 4.0, 4.0)
    assert devig_three_way_shin(*fair_odds) == pytest.approx((0.5, 0.25, 0.25), abs=1e-6)


def test_infer_domestic_leagues_from_db_and_daily_ignores_cups(tmp_path):
    import sqlite3
    from engine.prediction.league_strength import infer_domestic_leagues

    db = tmp_path / "match_history.db"
    con = sqlite3.connect(str(db))
    con.execute("CREATE TABLE match_history (home_team TEXT, away_team TEXT, league TEXT)")
    con.execute("CREATE TABLE team_season_stats (team_name TEXT, league TEXT, matches_played INT)")
    con.execute("INSERT INTO match_history VALUES ('阿森纳', '切尔西', '英超')")
    con.execute("INSERT INTO match_history VALUES ('阿森纳', '拜仁', '欧冠')")
    con.execute("INSERT INTO team_season_stats VALUES ('拜仁', '德甲', 20)")
    con.commit()
    con.close()

    daily = tmp_path / "daily" / "2026-12-01"
    daily.mkdir(parents=True)
    (daily / "predictions.json").write_text(
        json.dumps([
            {"home_team": "上海海港", "away_team": "山东泰山", "competition": "中超"},
            {"home_team": "浦项制铁", "away_team": "上海海港", "competition": "亚冠精英"},
        ], ensure_ascii=False),
        encoding="utf-8",
    )

    inferred = infer_domestic_leagues(db, tmp_path / "daily")
    assert inferred["阿森纳"] == "英超"
    assert inferred["拜仁"] == "德甲"
    assert inferred["上海海港"] == "中超"
    assert "浦项制铁" not in inferred  # 仅在亚冠杯赛出现，不乱猜国内联赛


def test_e12_cross_league_flag_enabled_in_prediction_config():
    repo_root = Path(__file__).resolve().parents[1]
    cfg = json.loads((repo_root / "config" / "prediction.json").read_text(encoding="utf-8"))
    assert cfg["prediction"]["use_cross_league_offset"] is True


def test_focus_radar_expands_exact_ttg_outcome_and_single_bet_tag():
    preds = [
        {
            "match_id": "2026-12-01_周二002",
            "home_team": "柔佛",
            "away_team": "大田市民",
            "home_win_prob": 0.45,
            "draw_prob": 0.28,
            "away_win_prob": 0.27,
            "home_xg": 1.578,
            "away_xg": 1.274,
            "had_single": False,
            "hhad_single": False,
            "play_ev": {"ttg": 0.2807},
            "total_goals": [[0, 0.0582], [1, 0.1621], [2, 0.2266], [3, 0.2236], [4, 0.1618], [5, 0.0952], [6, 0.0465], [7, 0.0260]],
            "ttg_odds": {"s0": "22.00", "s1": "7.00", "s2": "4.20", "s3": "3.55", "s4": "4.50", "s5": "6.25", "s6": "11.50", "s7": "13.00"},
        },
        {
            "match_id": "2026-12-01_周二007",
            "home_team": "国际米兰",
            "away_team": "热那亚",
            "home_win_prob": 0.82,
            "draw_prob": 0.12,
            "away_win_prob": 0.06,
            "home_odds": 1.13,
            "draw_odds": 6.5,
            "away_odds": 16.0,
            "had_single": False,
        },
    ]
    html = bs._sporttery_focus_bar(preds)
    assert "总进球·0球" in html
    assert "@22.00" in html
    assert "可单关" in html
    assert "全玩法" not in html
    assert "适合做稳胆（需配1场）" in html


def test_focus_radar_rejects_low_probability_match_as_steady_banker():
    preds = [
        {
            "match_id": "2026-12-04_周五001",
            "home_team": "主队A",
            "away_team": "客队B",
            "home_win_prob": 0.28,
            "draw_prob": 0.26,
            "away_win_prob": 0.46,
            "home_odds": 3.10,
            "draw_odds": 3.20,
            "away_odds": 1.95,
            "had_single": False,
        }
    ]
    html = bs._sporttery_focus_bar(preds)
    assert "暂无高胜率稳胆" in html
    assert "未达稳胆门槛" in html
    assert "适合做稳胆" not in html


def test_e14_posterior_totals_prior_anchoring_and_evaluate_ttg_prefers_posterior():
    from engine.strategy.multi_play_ev import evaluate_ttg

    repo_root = Path(__file__).resolve().parents[1]
    cfg = json.loads((repo_root / "config" / "prediction.json").read_text(encoding="utf-8"))
    w = float(cfg["prediction"]["posterior_totals_prior_weight"])
    assert 0.02 <= w <= 0.05

    # 高进球参考盘先验（3.4 球）应明显拉高后验总进球并压低 0 球概率（相对低估 2.2 球先验）
    low_pm = invert_posterior_distribution((0.45, 0.27, 0.28), total_goals_prior=2.2, total_prior_weight=w)
    high_pm = invert_posterior_distribution((0.45, 0.27, 0.28), total_goals_prior=3.4, total_prior_weight=w)
    assert (high_pm.lambda_home + high_pm.lambda_away) > (low_pm.lambda_home + low_pm.lambda_away) + 0.35
    assert high_pm.total_goals_dist()[0][1] < low_pm.total_goals_dist()[0][1] - 0.02

    # evaluate_ttg 必须优先消费 posterior_total_goals 而非陈旧的 raw total_goals
    pred = {
        "match_id": "2026-12-04_周五001",
        "home_team": "主队",
        "away_team": "客队",
        "total_goals": [[0, 0.20], [1, 0.20], [2, 0.20], [3, 0.20], [4, 0.10], [5, 0.05], [6, 0.03], [7, 0.02]],
        "posterior_total_goals": high_pm.total_goals_dist(),
        "ttg_odds": {"s0": "22.00", "s1": "7.00", "s2": "4.20", "s3": "3.55", "s4": "4.50", "s5": "6.25", "s6": "11.50", "s7": "13.00"},
    }
    ev = evaluate_ttg(pred)
    assert ev is not None
    # 若误用旧 total_goals (p0=0.20)，0球赔率 22 会算出荒谬的 +340% edge；用 posterior 后 p0≈0.05 附近
    assert ev.probs[0] < 0.10


def test_evaluate_crs_uses_untruncated_posterior_matrix():
    from engine.strategy.multi_play_ev import evaluate_crs

    pm = invert_posterior_distribution((0.48, 0.27, 0.25), total_goals_prior=3.0, total_prior_weight=0.03)
    # 故意把旧 top_scores 写成虚高 0-0=0.30（截断重归一化会算成 ~100% 假 edge），
    # 验证 evaluate_crs 优先使用完整 11×11 posterior_xg 矩阵（非截断重归一化、不过度放大热门比分）。
    pred = {
        "match_id": "2026-12-08_周二001",
        "home_team": "主队",
        "away_team": "客队",
        "posterior_xg": {"home": pm.lambda_home, "away": pm.lambda_away, "rho": pm.rho},
        "top_scores": [[0, 0, 0.30], [1, 0, 0.25]],
        "crs_odds": {"s00s00": "15.00", "s01s00": "8.00", "s05s00": "45.00"},
    }
    ev = evaluate_crs(pred)
    assert ev is not None
    expected_00 = float(pm.score_matrix[0, 0])
    expected_50 = float(pm.score_matrix[5, 0])
    assert ev.probs[(0, 0)] == pytest.approx(expected_00, abs=1e-4)
    # 5-0 超出 5×5 网格，完整 11×11 矩阵仍可精确覆盖
    assert ev.probs[(5, 0)] == pytest.approx(expected_50, abs=1e-4)
    # 绝不发生截断重归一化（部分赔率比分概率之和严格 < 1.0）
    assert sum(ev.probs.values()) < 0.50
