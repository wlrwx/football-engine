import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from longshot_ev_scan import is_hit, summarize, verdict  # noqa: E402


def test_hit_rules():
    res = {"home_score": 2, "away_score": 1, "half_home_score": 0, "half_away_score": 1, "_handicap": -1}
    assert is_hit("ttg", 3, res) and not is_hit("ttg", 0, res)
    assert is_hit("crs", (2, 1), res) and not is_hit("crs", (1, 1), res)
    assert is_hit("hafu", "AH", res) and not is_hit("hafu", "HH", res)
    assert is_hit("had", "home", res) and is_hit("hhad", "draw", res)
    assert is_hit("hafu", "AH", {"home_score": 1, "away_score": 0}) is None


def test_no_verdict_before_min_n():
    rows = [("2027-01-01", 30.0, 1, 0.05)] * 999
    assert verdict(summarize(rows, n_boot=50)) == "ACCUMULATING"
    assert verdict(summarize(rows + rows[:1], n_boot=50)) == "PASS"
    assert verdict(summarize([("2027-01-01", 30.0, 0, 0.05)] * 1000, n_boot=50)) == "FAIL"
