from engine.review.hit_layers import (
    DRAW_ZONE_GAP, confidence_layers, draw_zone_hint, draw_zone_stats, render_hit_layers_html, wilson_ci,
)


def _row(fp, actual, mf=None, date="2026-12-01"):
    return {"chain": "v2", "final_prob": fp, "actual_idx": actual, "market_fair": mf or fp, "date": date}


def test_wilson_ci_bounds():
    lo, hi = wilson_ci(50, 100)
    assert 0.40 < lo < 0.5 < hi < 0.60
    assert wilson_ci(0, 0) == (0.0, 0.0)


def test_layers_top2_and_cumulative():
    rows = [_row([0.7, 0.2, 0.1], 0), _row([0.7, 0.2, 0.1], 1), _row([0.7, 0.2, 0.1], 2),
            _row([0.4, 0.3, 0.3], 0)]
    lay = confidence_layers(rows)
    assert lay["n"] == 4
    assert lay["top1"]["hits"] == 2          # 第1、4行首选命中
    assert lay["top2"]["hits"] == 3          # 第2行平局在前二
    c70 = next(c for c in lay["cumulative"] if c["threshold"] == 0.70)
    assert c70["n"] == 3 and c70["hits"] == 1


def test_legacy_chain_excluded():
    r = _row([0.5, 0.3, 0.2], 0); r["chain"] = None
    assert confidence_layers([r])["n"] == 0


def test_draw_zone_and_hint():
    rows = [_row([0.36, 0.30, 0.34], 1)] * 3 + [_row([0.36, 0.30, 0.34], 0)] + [_row([0.8, 0.1, 0.1], 0)] * 4
    dz = draw_zone_stats(rows)
    assert dz["zone"]["n"] == 4 and abs(dz["zone"]["rate"] - 0.75) < 1e-9
    close = {"home_win_prob": 0.36, "draw_prob": 0.30, "away_win_prob": 0.34}
    h = draw_zone_hint(close, dz)
    assert h["zone"] and h["double"] == "主/客" and "双选" in h["text"]
    far = {"home_win_prob": 0.7, "draw_prob": 0.2, "away_win_prob": 0.1}
    assert draw_zone_hint(far, dz)["zone"] is False
    assert draw_zone_hint({}, dz) is None
    assert abs(0.36 - 0.34) < DRAW_ZONE_GAP


def test_render_has_sections():
    rows = [_row([0.6, 0.25, 0.15], i % 3) for i in range(30)]
    html = render_hit_layers_html(rows, "2026-12-14")
    assert "双选覆盖" in html and "提示位" in html
