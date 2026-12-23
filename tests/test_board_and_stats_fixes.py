from pathlib import Path

from engine.site.match_view import _market_follow_summary
from engine.site.svg_charts import _experiment_badge

ROOT = Path(__file__).resolve().parents[1]


def _rows():
    out = {}
    for ln in (ROOT / "docs" / "EXPERIMENTS.md").read_text(encoding="utf-8").splitlines():
        c = [x.strip() for x in ln.strip().strip("|").split("|")]
        if ln.startswith("| E") and len(c) >= 7:
            out[c[0]] = c[6]
    return out


def test_accumulating_is_not_failed_and_failed_is_not_passed():
    assert _experiment_badge("**前瞻累积中**。否则永久保持关闭")[1] == "进行中"
    assert _experiment_badge("**终判失败**：前置曾通过")[1] == "否 / 未通过"
    assert _experiment_badge("**回放显著通过，已上线并进入前瞻验证**")[1] == "进行中"


def test_registered_experiments_have_expected_badges():
    rows = _rows()
    for eid in ("E13", "E15", "E16", "E17"):
        assert _experiment_badge(rows[eid])[1] == "进行中", eid
    assert _experiment_badge(rows["E10"])[1] == "否 / 未通过"
    assert _experiment_badge(rows["E9"])[1] == "阻塞"


def test_market_weight_average_ignores_matches_without_market():
    with_mkt = {"market_fair": [0.6, 0.25, 0.15], "home_win_prob": 0.6, "draw_prob": 0.25, "away_win_prob": 0.15,
                "fusion_effective_weights": {"market": 0.84}}
    no_mkt = {"home_win_prob": 0.74, "draw_prob": 0.14, "away_win_prob": 0.12,
              "fusion_effective_weights": {"market": 0.0}}
    assert "84%" in _market_follow_summary([with_mkt, with_mkt, no_mkt])
