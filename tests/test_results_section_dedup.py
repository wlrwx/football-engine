from engine.site.home_sections import _results_section


def test_same_match_with_two_result_ids_is_counted_once():
    pred = {"match_id": "2026-12-26_周六009", "home_team": "斯托克城", "away_team": "雷克斯",
            "home_win_prob": 0.49, "draw_prob": 0.29, "away_win_prob": 0.22}
    base = {"home_team": "斯托克城", "away_team": "雷克斯", "home_score": 1, "away_score": 2}
    html = _results_section([{**base, "match_id": "2026-12-26_周六009"}, {**base, "match_id": "2026-12-26_1234567"}],
                            [pred])
    assert "(0/1)" in html and "(0/2)" not in html
    assert html.count("斯托克城 vs 雷克斯") == 1
