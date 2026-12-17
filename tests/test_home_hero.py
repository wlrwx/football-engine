from engine.site.home_hero import render_hero, tier_chip, tier_for

CTX = {
    "bands": [
        {"lo": 0.0, "hi": 0.45, "n": 100, "rate": 0.42, "ci": (0.33, 0.52)},
        {"lo": 0.45, "hi": 0.55, "n": 100, "rate": 0.45, "ci": (0.35, 0.55)},
        {"lo": 0.55, "hi": 0.65, "n": 100, "rate": 0.60, "ci": (0.50, 0.69)},
        {"lo": 0.65, "hi": 0.75, "n": 100, "rate": 0.70, "ci": (0.60, 0.78)},
        {"lo": 0.75, "hi": 1.0, "n": 50, "rate": 0.84, "ci": (0.71, 0.92)},
    ],
    "cumulative": [{"threshold": 0.6, "n": 449, "rate": 0.716, "ci": (0.67, 0.76), "share": 0.36}],
    "top2": {"rate": 0.803},
}


def _p(h, d, a):
    return {"home_win_prob": h, "draw_prob": d, "away_win_prob": a}


def test_tier_lookup_and_chip():
    assert tier_for(0.70, CTX)["rate"] == 0.70
    assert tier_for(0.99, CTX)["rate"] == 0.84
    chip = tier_chip(_p(0.70, 0.2, 0.1), CTX)
    assert "同档历史 70%" in chip and "conf-hi" in chip and "不是对本场的保证" in chip
    assert "conf-lo" in tier_chip(_p(0.40, 0.30, 0.30), CTX)
    assert tier_chip({}, CTX) == "" and tier_chip(_p(0.7, 0.2, 0.1), {}) == ""


def test_hero_counts_and_no_money_cells():
    preds = [_p(0.70, 0.2, 0.1), _p(0.36, 0.30, 0.34), _p(0.45, 0.28, 0.27), _p(0.62, 0.2, 0.18)]
    html = render_hero(preds, CTX, "<span>跟随市场</span>")
    assert "高置信" in html and "历史同档命中 71.6%" in html and "双选覆盖 80.3%" in html
    assert "敞口" not in html and "资金池" not in html and "预期回报" not in html
    assert "跟随市场" in html
    # 高置信 2 场（0.70、0.62），平局高发 1 场（|0.36-0.34|<0.05），<0.50 共 3 场
    assert ">2</div>" in html and ">1</div>" in html


def test_hero_empty_is_safe():
    assert "今日场次" in render_hero([], {}, "")
