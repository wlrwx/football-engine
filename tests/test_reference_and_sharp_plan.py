"""硬化版双轨投注/串关方案与页脚版本号测试。"""
from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

from engine.build_site import _parlay_section, _site_build_stamp, _ticket_section
from engine.prediction.cross_market import sina_to_cross_market_inputs
from engine.prediction.sharp_prior import select_sharp_market_prior
from engine.strategy.reference_plan import (
    build_reference_plan,
    extract_sharp_pinnacle_candidate,
)
from engine.strategy.three_ticket import ThreeTicketAllocator

ROOT = Path(__file__).resolve().parents[1]


def test_sina_bookmaker_provenance_prevents_bet365_spoofing_pinnacle():
    # 仅含 Bet365 欧赔时不得标为 Pinnacle
    sina_b365 = {
        "fetched_at": "2026-12-02 08:00:00",
        "euro": {"current": {"home": 1.85, "draw": 3.50, "away": 4.20}},
    }
    om_b, _ = sina_to_cross_market_inputs(sina_b365)
    assert om_b["1x2_fulltime"]["bookmaker"] == "Bet365"

    _, src_b = select_sharp_market_prior(
        {"cross_market_missing": False, "pin_implied_home": 0.52, "pin_implied_draw": 0.26, "pin_implied_away": 0.22},
        (0.50, 0.27, 0.23),
        ref_bookmaker="Bet365",
    )
    assert src_b == "reference_blend"

    # 显式含 Pinnacle 时才标为 Pinnacle -> pinnacle_blend
    sina_pin = {
        "fetched_at": "2026-12-02 08:00:00",
        "pinnacle": {"current": {"home": 1.88, "draw": 3.60, "away": 4.30}},
    }
    om_p, _ = sina_to_cross_market_inputs(sina_pin)
    assert om_p["1x2_fulltime"]["bookmaker"] == "Pinnacle"

    _, src_p = select_sharp_market_prior(
        {"cross_market_missing": False, "pin_implied_home": 0.52, "pin_implied_draw": 0.26, "pin_implied_away": 0.22},
        (0.50, 0.27, 0.23),
        ref_bookmaker="Pinnacle",
    )
    assert src_p == "pinnacle_blend"


def test_sharp_pinnacle_candidate_hardened_guards():
    base_pred = {
        "match_id": "2026-12-02_周三001",
        "odds_synthetic": False,
        "sharp_prior_source": "pinnacle_blend",
        "sharp_ref_bookmaker": "Pinnacle",
        "sharp_ref_ts": "2026-12-02 08:00:00",
        "as_of": "2026-12-02 08:05:00",
        "home_odds": 2.15,
        "draw_odds": 3.20,
        "away_odds": 3.40,
        "lgbm_inputs": {
            "cross_market": {
                "pin_implied_home": 0.52,
                "pin_implied_draw": 0.25,
                "pin_implied_away": 0.23,
            }
        },
    }
    # 1) 默认关闭（受 E13 约束）
    assert extract_sharp_pinnacle_candidate(base_pred, {}) is None

    # 2) 策略配置默认必须关闭
    strat = json.loads((ROOT / "config" / "strategy.json").read_text(encoding="utf-8"))
    assert strat["sharp_ev_gate"]["enabled"] is False

    # 3) Shadow 模式（或开启后）真 Pinnacle + 新鲜行情可通过
    cand = extract_sharp_pinnacle_candidate(base_pred, {"enabled": True, "max_quote_age_diff_min": 15})
    assert cand is not None
    assert cand["selection"] == "home"
    assert cand["ev"] > 0.10

    # 4) 拒绝 Bet365 / 拒绝 reference_blend
    b365_pred = dict(base_pred, sharp_ref_bookmaker="Bet365")
    assert extract_sharp_pinnacle_candidate(b365_pred, {"enabled": True}) is None
    ref_pred = dict(base_pred, sharp_prior_source="reference_blend")
    assert extract_sharp_pinnacle_candidate(ref_pred, {"enabled": True}) is None

    # 5) 拒绝 Stale Quote（时间差 > 15 分钟）
    stale_pred = dict(base_pred, sharp_ref_ts="2026-12-02 07:30:00", as_of="2026-12-02 08:05:00")
    assert extract_sharp_pinnacle_candidate(stale_pred, {"enabled": True, "max_quote_age_diff_min": 15}) is None

    # 6) 拒绝禁投联赛与平局预警
    assert extract_sharp_pinnacle_candidate(dict(base_pred, league_forbidden=True), {"enabled": True}) is None
    assert extract_sharp_pinnacle_candidate(dict(base_pred, draw_alert=True), {"enabled": True}) is None


def test_three_ticket_deadlock_fixed_for_180_to_200_range():
    allocator = ThreeTicketAllocator(bankroll=1000.0)
    plan = allocator.allocate([
        {
            "match_id": "2026-12-02_周三001",
            "selection": "home",
            "odds": 1.90,
            "prob": 0.62,
            "kelly_fraction": 0.04,
        },
        {
            "match_id": "2026-12-02_周三002",
            "selection": "home",
            "odds": 1.95,
            "prob": 0.54,
            "kelly_fraction": 0.03,
        },
    ])
    assert len(plan.stable_picks) == 1
    assert plan.stable_picks[0].match_id == "2026-12-02_周三001"
    # 赔率 1.95 但 prob 0.54 < stable_min_prob(0.58) 应自然落入 value 档而非丢弃
    assert len(plan.value_picks) == 1
    assert plan.value_picks[0].match_id == "2026-12-02_周三002"


def test_reference_plan_and_site_rendering_single_vs_parlay_labels():
    preds = [
        {
            "match_id": "2026-12-02_周三001",
            "home_team": "阿森纳",
            "away_team": "布伦特福德",
            "competition": "英超",
            "direction": "home",
            "home_win_prob": 0.68,
            "draw_prob": 0.20,
            "away_win_prob": 0.12,
            "home_odds": 1.38,
            "draw_odds": 4.40,
            "away_odds": 7.50,
            "market_fair": [0.67, 0.21, 0.12],
            "had_single": True,
        },
        {
            "match_id": "2026-12-02_周三002",
            "home_team": "巴塞罗那",
            "away_team": "赫塔费",
            "competition": "西甲",
            "direction": "home",
            "home_win_prob": 0.65,
            "draw_prob": 0.22,
            "away_win_prob": 0.13,
            "home_odds": 1.42,
            "draw_odds": 4.10,
            "away_odds": 6.80,
            "market_fair": [0.64, 0.23, 0.13],
            "had_single": False,
        },
    ]
    ref = build_reference_plan(preds)
    assert len(ref["singles"]) == 2
    assert len(ref["parlays"]) == 1
    assert all(s["stake"] == 0.0 and s["is_reference"] for s in ref["singles"])
    assert "抽水会叠乘" in ref["note"]

    ticket = {
        "total_stake": 0.0,
        "bankroll": 1000.0,
        "breaker_multiplier": 1.0,
        "stable": [],
        "value": [],
        "lottery": [],
        "parlay": [],
        "reference_singles": ref["singles"],
        "reference_parlays": ref["parlays"],
    }
    t_html = _ticket_section(ticket, preds)
    assert "今日低损方向参考" in t_html
    assert "可单关" in t_html
    assert "需2场起串" in t_html
    assert "参考·¥0" in t_html

    p_html = _parlay_section(ticket, preds)
    assert "今日低损 2 串 1 参考" in p_html
    assert "2串1抽水会叠乘" in p_html


def test_site_build_stamp_format_and_git_fallback(monkeypatch):
    monkeypatch.setenv("GITHUB_SHA", "05b12cd2d30910fda179a2c6afdfc2200652a377")
    stamp = _site_build_stamp()
    assert stamp.endswith(" (05b12cd)"), stamp
    assert re.fullmatch(r"v\d{4}\.\d{2}\.\d{2}-\d{4} \(05b12cd\)", stamp), stamp

    monkeypatch.delenv("GITHUB_SHA", raising=False)
    real_sha = subprocess.check_output(
        ["git", "rev-parse", "--short=7", "HEAD"],
        cwd=str(ROOT),
        text=True,
        encoding="utf-8",
        errors="replace",
    ).strip()
    stamp2 = _site_build_stamp()
    assert stamp2.endswith(f" ({real_sha})"), stamp2


def test_fetch_sina_snapshot_stamps_beijing_fetched_at_for_stale_quote_guard():
    from scripts.fetch_sina_odds import extract_odds_snapshot

    snap = extract_odds_snapshot(
        match={"matchId": "1001", "matchNo": "周五001", "team1": "A", "team2": "B", "league": "英超"},
        euro=[
            {"companyId": "9", "companyName": "平博", "o1Ini": "2.00", "o2Ini": "3.50", "o3Ini": "3.80", "o1New": "1.95", "o2New": "3.55", "o3New": "3.95"},
        ],
        asia=[],
        totals=[],
        changes=[],
    )
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}", snap.get("fetched_at", ""))
    om, _ = sina_to_cross_market_inputs(snap)
    assert om["1x2_fulltime"]["bookmaker"] == "Pinnacle"
    assert om["1x2_fulltime"]["ts"] == snap["fetched_at"]
