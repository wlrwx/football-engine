"""网站赛事卡片展示鸟叫只读数据（伤停/xG/情报/多机构初即盘）单测。"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from engine.site import daily_page, match_card  # noqa: E402


def _sample_pred() -> dict:
    return {
        "match_id": "2026-12-31_周三001",
        "competition": "澳超",
        "home_team": "中央海岸",
        "away_team": "墨尔本城",
        "kickoff": "2026-12-31 16:00",
        "home_win_prob": 0.25,
        "draw_prob": 0.25,
        "away_win_prob": 0.50,
        "home_odds": 4.30,
        "draw_odds": 3.70,
        "away_odds": 1.57,
        "home_xg": 1.15,
        "away_xg": 1.65,
        "top_scores": [[1, 2, 0.11]],
    }


def _sample_nj_intel() -> dict:
    return {
        "injuries": {
            "home_count": 2,
            "home_played_rate": 40,
            "away_count": 5,
            "away_played_rate": 140,
        },
        "xg": {"home": 1.38, "home_xga": 1.79, "away": 1.45, "away_xga": 1.40},
        "intel": [
            {
                "side": "away",
                "title": "攻击线伤停 <script>alert(1)</script>",
                "summary": "主力边锋缺阵 <b>test</b>",
            }
        ],
        "odds": [
            {
                "company": "平*",
                "market": "europeOdds",
                "init": ["4.10", "3.80", "1.68"],
                "curr": ["4.35", "3.90", "1.62"],
                "changes": ["5", "2", "-4"],
            },
            {
                "company": "36*",
                "market": "handicap",
                "init": ["0.98", "-0.5", "0.83"],
                "curr": ["1.00", "-0.75", "0.80"],
                "changes": ["2", "", "-3"],
            },
        ],
    }


def test_match_card_renders_njstats_readonly_blocks_without_text_intel():
    html = match_card._match_card(_sample_pred(), set(), 0, nj_intel=_sample_nj_intel())
    assert "伤停 主2/客5" in html
    assert "赛前伤停（只读参考）" in html
    assert "累计出场占比 140%" in html
    assert "赛季场均 xG/xGA 参考（不入模）" in html
    assert "1.38" in html and "1.79" in html
    # 方案 B：公网页面不出现来源品牌词与第三方文字情报原文
    assert "鸟叫" not in html
    assert "攻击线伤停" not in html
    assert "主力边锋缺阵" not in html
    assert "<script>alert(1)</script>" not in html
    assert "多机构初/即盘参考" in html
    assert "Pinnacle" in html and "Bet365" in html
    assert "平*" not in html and "36*" not in html
    assert "4.10 / 3.80 / 1.68" in html and "4.35 / 3.90 / 1.62" in html


def test_match_card_without_nj_intel_unchanged():
    html = match_card._match_card(_sample_pred(), set(), 0, nj_intel=None)
    assert "赛前伤停（只读参考）" not in html
    assert "赛季场均 xG/xGA 参考" not in html
    assert "多机构初/即盘参考" not in html


def test_render_html_reads_daily_njstats_intel_json(tmp_path, monkeypatch):
    day = "2026-12-31"
    day_dir = tmp_path / "data" / "daily" / day
    day_dir.mkdir(parents=True)
    (day_dir / "njstats_intel.json").write_text(
        json.dumps({"by_match_id": {"2026-12-31_周三001": _sample_nj_intel()}}, ensure_ascii=False),
        encoding="utf-8",
    )
    monkeypatch.setattr(daily_page, "_root", lambda: tmp_path)

    page = daily_page._render_html(
        day,
        [_sample_pred()],
        {},
        {"stable": [], "value": [], "lottery": []},
        {},
        {},
    )
    assert "伤停 主2/客5" in page
    assert "多机构初/即盘参考" in page
    assert "Pinnacle" in page
    assert "鸟叫" not in page
