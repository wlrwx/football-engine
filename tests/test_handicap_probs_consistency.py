from engine.build_site import _brief_handicap, _handicap_probs


def _p(**kw):
    base = {"handicap": -1.0, "handicap_home_prob": 0.0671, "handicap_draw_prob": 0.0991, "handicap_away_prob": 0.8338,
            "handicap_ev": {"probs": {"home": 0.3526, "draw": 0.2172, "away": 0.4302}}}
    base.update(kw)
    return base


def test_prefers_final_over_raw_model():
    assert _handicap_probs(_p()) == (0.3526, 0.2172, 0.4302)
    html = _brief_handicap(_p())
    assert "43%" in html and "83%" not in html


def test_fallback_chain():
    p = _p(handicap_ev={}, posterior_handicap_probs={"home": 0.3, "draw": 0.2, "away": 0.5})
    assert _handicap_probs(p) == (0.3, 0.2, 0.5)
    q = _p(handicap_ev={})
    assert _handicap_probs(q) == (0.0671, 0.0991, 0.8338)
    assert _brief_handicap({"handicap": None}) == ""
