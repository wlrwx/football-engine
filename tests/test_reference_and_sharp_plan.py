"""Tests for two-track betting/parlay plan (Sharp Pinnacle EV + low-drag reference plan) and footer build stamp."""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

from engine.build_site import _parlay_section, _site_build_stamp, _ticket_section
from engine.strategy.reference_plan import (
    build_reference_plan,
    extract_sharp_pinnacle_candidate,
)
from engine.strategy.three_ticket import ThreeTicketAllocator


def test_sharp_pinnacle_gate_rejects_non_pinnacle_and_accepts_true_mispricing():
    base_pred = {
        "match_id": "2026-12-01_001",
        "home_odds": 2.20,
        "draw_odds": 3.40,
        "away_odds": 3.20,
        "odds_synthetic": False,
        "sharp_prior_source": "sporttery_fallback",
        "lgbm_inputs": {
            "cross_market": {
                "pin_implied_home": 0.50,
                "pin_implied_draw": 0.25,
                "pin_implied_away": 0.25,
            }
        },
    }
    # 非 Pinnacle 来源一律拒绝
    assert extract_sharp_pinnacle_candidate(base_pred) is None

    # Pinnacle 渠道且 EV = 0.50 * 2.20 - 1 = +10% 命中
    pin_pred = dict(base_pred, sharp_prior_source="pinnacle_blend")
    cand = extract_sharp_pinnacle_candidate(pin_pred)
    assert cand is not None
    assert cand["source"] == "sharp_pinnacle"
    assert cand["selection"] == "home"
    assert cand["ev"] == 0.1
    assert 0 < cand["kelly_fraction"] <= 0.08

    # 合成赔率拒绝
    syn_pred = dict(pin_pred, odds_synthetic=True)
    assert extract_sharp_pinnacle_candidate(syn_pred) is None


def test_three_ticket_stable_value_no_deadlock_no_gap():
    alloc = ThreeTicketAllocator(bankroll=5000)
    plan = alloc.allocate([
        {"match_id": "m1", "selection": "home", "odds": 1.90, "prob": 0.65, "kelly_fraction": 0.05},
        {"match_id": "m2", "selection": "home", "odds": 1.90, "prob": 0.50, "kelly_fraction": 0.05},
    ])
    assert len(plan.stable_picks) == 1 and plan.stable_picks[0].match_id == "m1"
    assert len(plan.value_picks) == 1 and plan.value_picks[0].match_id == "m2"


def test_reference_plan_generation_and_site_rendering():
    preds = [
        {
            "match_id": "2026-12-01_周二001",
            "home_team": "阿森纳",
            "away_team": "切尔西",
            "competition": "英超",
            "direction": "home",
            "home_win_prob": 0.66,
            "draw_prob": 0.20,
            "away_win_prob": 0.14,
            "home_odds": 1.45,
            "draw_odds": 4.20,
            "away_odds": 6.50,
            "market_fair": [0.64, 0.21, 0.15],
        },
        {
            "match_id": "2026-12-01_周二002",
            "home_team": "皇马",
            "away_team": "塞维利亚",
            "competition": "西甲",
            "direction": "home",
            "home_win_prob": 0.72,
            "draw_prob": 0.18,
            "away_win_prob": 0.10,
            "home_odds": 1.32,
            "draw_odds": 4.80,
            "away_odds": 8.00,
            "market_fair": [0.71, 0.18, 0.11],
        },
        {
            "match_id": "2026-12-01_周二003",
            "home_team": "禁投主",
            "away_team": "禁投客",
            "competition": "俄超",
            "league_forbidden": True,
            "direction": "home",
            "home_win_prob": 0.80,
            "draw_prob": 0.12,
            "away_win_prob": 0.08,
            "home_odds": 1.40,
            "draw_odds": 4.50,
            "away_odds": 7.00,
        },
    ]
    cal = {"table": {"0.6": 0.66, "0.7": 0.75}}
    ref = build_reference_plan(preds, calibration=cal, league_forbid={"俄超"})
    assert len(ref["singles"]) == 2
    assert all(x["stake"] == 0.0 and x["is_reference"] for x in ref["singles"])
    assert all(x["competition"] != "俄超" for x in ref["singles"])
    assert len(ref["parlays"]) == 1
    assert ref["parlays"][0]["parlay_type"] == "2串1"
    assert ref["parlays"][0]["stake"] == 0.0
    assert ref["parlays"][0]["recommended"] is False

    empty_ticket = {
        "stable": [],
        "value": [],
        "lottery": [],
        "total_stake": 0,
        "bankroll": 3600,
        "breaker_multiplier": 1.0,
        "parlay": [],
        "parlay_pool_n": 0,
        "reference_singles": ref["singles"],
        "reference_parlays": ref["parlays"],
    }
    t_html = _ticket_section(empty_ticket, preds)
    assert "今日低损参考单关" in t_html
    assert "建议注额 &yen;0" in t_html
    assert "阿森纳 vs 切尔西" in t_html

    p_html = _parlay_section(empty_ticket, preds)
    assert "今日低损 2 串 1 参考" in p_html
    assert "建议注额 &yen;0" in p_html
    assert "2串1" in p_html


def test_site_build_stamp_format():
    stamp = _site_build_stamp()
    assert stamp.startswith("v20")
    assert "-" in stamp


def test_site_build_stamp_uses_github_sha_when_present(monkeypatch):
    """Actions 里构建（GITHUB_SHA 有值）：页脚必须带上该 commit 的短 sha，不碰子进程。"""
    monkeypatch.setenv("GITHUB_SHA", "05b12cd2d30910fda179a2c6afdfc2200652a377")
    stamp = _site_build_stamp()
    assert stamp.endswith(" (05b12cd)"), stamp
    assert re.fullmatch(r"v\d{4}\.\d{2}\.\d{2}-\d{4} \(05b12cd\)", stamp), stamp


def test_site_build_stamp_falls_back_to_real_git_repo(monkeypatch):
    """无 GITHUB_SHA 时真的执行 `git rev-parse`（run #624 之后被改的那条子进程调用）。

    这条走的是真 git、真仓库：encoding 没钉住时 Windows 本地构建会按 cp936 解码，
    异常被 `except Exception` 吞掉 → 页脚只剩日期、版本号静默丢失。
    """
    monkeypatch.delenv("GITHUB_SHA", raising=False)
    real_sha = subprocess.check_output(
        ["git", "rev-parse", "--short=7", "HEAD"],
        cwd=str(Path(__file__).resolve().parent.parent),
        text=True, encoding="utf-8", errors="replace",
    ).strip()
    stamp = _site_build_stamp()
    assert stamp.endswith(f" ({real_sha})"), (
        f"页脚版本号里的 sha 段与真实 HEAD 不一致（子进程失败会被静默降级成空）：{stamp}"
    )
