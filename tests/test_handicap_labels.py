"""Tests for clear Chinese handicap labels (主让/主受/不让/平手) and JS settlement parsing."""

from __future__ import annotations

import shutil
import subprocess

import pytest

from engine.site import assets, match_card, match_view


def _sample_pred(handicap: float) -> dict:
    return {
        "match_id": "2026-12-22_周二003",
        "competition": "葡超",
        "home_team": "葡萄牙体育",
        "away_team": "埃斯托里",
        "kickoff": "2026-12-23 04:45:00",
        "home_win_prob": 0.74,
        "draw_prob": 0.14,
        "away_win_prob": 0.12,
        "home_odds": 1.18,
        "draw_odds": 8.38,
        "away_odds": 13.69,
        "handicap": handicap,
        "handicap_home_odds": 2.13,
        "handicap_draw_odds": 3.50,
        "handicap_away_odds": 2.60,
        "handicap_ev": {
            "handicap": handicap,
            "probs": {"home": 0.4021, "draw": 0.2454, "away": 0.3524},
            "odds": {"home": 2.13, "draw": 3.50, "away": 2.60},
            "edges": {"home": 0.05, "draw": 0.0, "away": -0.02},
        },
        "direction": "home",
    }


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (-2.0, "主让2"),
        (-1, "主让1"),
        (-1.5, "主让1.5"),
        (1.0, "主受1"),
        (2, "主受2"),
        (0, "平手"),
    ],
)
def test_format_handicap_label(raw, expected):
    assert match_view._format_handicap_label(raw) == expected


def test_match_view_helpers_emit_clear_labels():
    neg = _sample_pred(-2.0)
    neg["handicap_ev"]["edges"]["home"] = 0.25
    brief = match_view._brief_handicap(neg)
    pick = match_view._handicap_pick(neg)
    ev = match_view._best_match_ev(neg)

    assert "主让2" in brief and "让-2" not in brief
    assert "让球盘 主让2" in pick and "让球盘 -2" not in pick
    assert "主队让2球" in pick
    assert "主让2·" in (ev[1] if ev else "")

    pos = _sample_pred(1.0)
    assert "主受1" in match_view._brief_handicap(pos)
    assert "让+1" not in match_view._brief_handicap(pos)
    assert "客队让1球" in match_view._handicap_pick(pos)


def test_match_card_renders_clear_tags_and_data_hcap(tmp_path, monkeypatch):
    monkeypatch.setattr(match_card, "_root", lambda: tmp_path)

    html_neg = match_card._match_card(_sample_pred(-2.0), set(), 0)
    assert '<span class="mkt-tag " title="胜平负（不让球）">不让</span>' in html_neg
    assert ">主让2</span>" in html_neg
    assert 'data-mkt-label="主让2"' in html_neg
    assert 'data-hcap="-2"' in html_neg
    assert '<div class="ob-val">主让2</div>' in html_neg

    html_pos = match_card._match_card(_sample_pred(1.0), set(), 1)
    assert ">主受1</span>" in html_pos
    assert 'data-mkt-label="主受1"' in html_pos
    assert 'data-hcap="1"' in html_pos


def test_js_handicap_parser_present_and_accurate():
    js = assets.WORKBENCH_JS
    assert "主(让|受)" in js
    assert "data-hcap" in js

    if not shutil.which("node"):
        return

    # Extract evalSelectionResult function body and verify sign semantics
    start = js.index("function evalSelectionResult(sel, res) {")
    end = js.index("function renderSavedSlipsView()")
    snippet = js[start:end] + """
const assert = require('assert');
// 3-1 主让2 -> 1-1 = hd (让平)
assert.strictEqual(evalSelectionResult({mkt:'hhad', mktLabel:'主让2', hcap:'-2', sel:'hd'}, {home_score:3, away_score:1}), true);
assert.strictEqual(evalSelectionResult({mkt:'hhad', mktLabel:'主让2', sel:'hd'}, {home_score:3, away_score:1}), true);
assert.strictEqual(evalSelectionResult({mkt:'hhad', mktLabel:'主让2', sel:'hh'}, {home_score:3, away_score:1}), false);
// 1-2 主受2 -> 3-2 = hh (让胜)
assert.strictEqual(evalSelectionResult({mkt:'hhad', mktLabel:'主受2', hcap:'2', sel:'hh'}, {home_score:1, away_score:2}), true);
assert.strictEqual(evalSelectionResult({mkt:'hhad', mktLabel:'主受2', sel:'hh'}, {home_score:1, away_score:2}), true);
// 平手 1-1 -> hd
assert.strictEqual(evalSelectionResult({mkt:'hhad', mktLabel:'平手', sel:'hd'}, {home_score:1, away_score:1}), true);
// Legacy saved slips
assert.strictEqual(evalSelectionResult({mkt:'hhad', mktLabel:'让-2', sel:'hd'}, {home_score:3, away_score:1}), true);
assert.strictEqual(evalSelectionResult({mkt:'hhad', mktLabel:'让+1', sel:'hh'}, {home_score:0, away_score:0}), true);
console.log('JS_OK');
"""
    res = subprocess.run(
        ["node", "-e", snippet],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    assert res.returncode == 0, res.stderr
    assert "JS_OK" in res.stdout
