import sys
from pathlib import Path

from engine.site.track_record import _league_matrix_section

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from eval_e8_verdict import evaluate, tail_ge  # noqa: E402


def test_tail_matches_binomial():
    assert abs(tail_ge([0.5] * 4, 3) - 5 / 16) < 1e-12
    assert abs(tail_ge([0.3, 0.6], 0) - 1.0) < 1e-12


def test_verdict_needs_both_positive_roi_and_significance():
    assert evaluate([(2.0, True)] * 40 + [(2.0, False)] * 20)["verdict"] == "PASS"
    weak = evaluate([(2.0, True)] * 31 + [(2.0, False)] * 29)      # ROI>0 但不显著
    assert weak["roi"] > 0 and weak["verdict"] == "FAIL"


def _matrix(gen):
    return {"generated_at": gen, "leagues": [{"name_zh": "英超", "matches": 10}]}


def test_long_stale_matrix_is_hidden_and_recent_one_shown():
    assert _league_matrix_section(_matrix("2026-08-13"), [], ref_date="2026-12-22") == ""
    assert "英超" in _league_matrix_section(_matrix("2026-12-20"), [], ref_date="2026-12-22")
