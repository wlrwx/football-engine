from engine.site.match_view import _market_follow_summary
from engine.site.svg_charts import _experiment_badge


def test_accumulating_is_not_failed_and_failed_is_not_passed():
    assert _experiment_badge("**前瞻累积中**。否则永久保持关闭")[1] == "进行中"
    assert _experiment_badge("**终判失败**：前置曾通过")[1] == "否 / 未通过"
    assert _experiment_badge("**回放显著通过，已上线并进入前瞻验证**")[1] == "进行中"


def test_blocked_and_unknown_badges():
    # 只用合成文本：不要断言 docs/EXPERIMENTS.md 的当前状态，实验结案后状态本来就会变。
    assert _experiment_badge("阻塞（2026-10-22 标记）")[1] == "阻塞"
    assert _experiment_badge("前瞻累积中。否则永久保持关闭")[1] == "进行中"
    assert _experiment_badge("说明文字")[1] == "待确认"


def test_market_weight_average_ignores_matches_without_market():
    with_mkt = {"market_fair": [0.6, 0.25, 0.15], "home_win_prob": 0.6, "draw_prob": 0.25, "away_win_prob": 0.15,
                "fusion_effective_weights": {"market": 0.84}}
    no_mkt = {"home_win_prob": 0.74, "draw_prob": 0.14, "away_win_prob": 0.12,
              "fusion_effective_weights": {"market": 0.0}}
    assert "84%" in _market_follow_summary([with_mkt, with_mkt, no_mkt])
