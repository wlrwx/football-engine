from engine.build_site import _match_card


def _pred():
    return {
        "match_id": "2026-12-26_周六009", "competition": "英超",
        "home_team": "阿森纳", "away_team": "切尔西",
        "home_win_prob": 0.55, "draw_prob": 0.25, "away_win_prob": 0.20,
        "home_odds": 2.10, "draw_odds": 3.40, "away_odds": 3.50,
        "home_xg": 1.82, "away_xg": 1.05,
    }


def test_unsettled_card_has_no_left_score_and_shows_xg():
    html = _match_card(_pred(), set(), 0, results_map={})
    assert "m-score-left" not in html
    assert "xG 1.82" in html and "xG 1.05" in html


def test_settled_card_keeps_xg_and_moves_score_to_team_left():
    res_map = {"2026-12-26_周六009": {"match_id": "2026-12-26_周六009", "home_score": 2, "away_score": 1}}
    html = _match_card(_pred(), set(), 0, results_map=res_map)
    # xG 原位保留，不再被终场比分顶掉
    assert "xG 1.82" in html and "xG 1.05" in html
    assert '<span class="m-score-left" title="终场比分">2</span>' in html
    assert '<span class="m-score-left" title="终场比分">1</span>' in html
    # 比分在队名左侧；旧的占位类 m-team-stat score 不再出现
    assert html.find('title="终场比分">2') < html.find("阿森纳")
    assert "m-team-stat score" not in html
    # 命中 ✓/✗ 徽章仍在主推区
    assert "ar-hit" in html
