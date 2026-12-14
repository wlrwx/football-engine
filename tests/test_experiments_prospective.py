import json
from pathlib import Path

from engine.review.experiments_prospective import e15_status, e16_status


def _r(date, fp, actual, mid, mf=None):
    return {"chain": "v2", "date": date, "final_prob": fp, "actual_idx": actual,
            "market_fair": mf or fp, "match_id": mid}


def test_e15_ignores_pre_start_samples():
    old = [_r("2026-11-01", [0.36, 0.30, 0.34], 1, f"o{i}") for i in range(200)]
    st = e15_status(old, "2026-12-20")
    assert st["zone_n"] == 0 and st["verdict"] == "ACCUMULATING"


def test_e15_pass_and_fail_only_after_min_n():
    z = lambda k, d: _r("2026-12-16", [0.36, 0.30, 0.34], 1 if k else 0, f"z{d}{k}")
    far = lambda k: _r("2026-12-16", [0.8, 0.1, 0.1], 0, f"f{k}")
    rows_small = [z(i < 20, "a") for i in range(40)] + [far(i) for i in range(200)]
    assert e15_status(rows_small, "2026-12-20")["verdict"] == "ACCUMULATING"     # n<100 不得判定
    rows = [z(i < 45, "b") for i in range(100)] + [far(i) for i in range(300)]
    # 区内平局率 45%，区外 0% → PASS
    assert e15_status(rows, "2026-12-20")["verdict"] == "PASS"
    rows_fail = [z(i < 20, "c") for i in range(100)] + [far(i) for i in range(300)]
    assert e15_status(rows_fail, "2026-12-20")["verdict"] == "FAIL"             # 20% < 30%


def test_e16_joins_news(tmp_path: Path):
    d = tmp_path / "2026-12-16"
    d.mkdir()
    (d / "news.json").write_text(json.dumps({"items": [
        {"kind": "injury", "match_ids": ["m1"]}, {"kind": "other", "match_ids": ["m2"]}]}), encoding="utf-8")
    rows = [_r("2026-12-16", [0.6, 0.2, 0.2], 2, "m1"), _r("2026-12-16", [0.6, 0.2, 0.2], 0, "m2")]
    st = e16_status(rows, str(tmp_path / "*" / "news.json"), "2026-12-20")
    assert st["tagged_n"] == 1 and st["untagged_n"] == 1 and st["verdict"] == "ACCUMULATING"


def test_score_parlay_stays_disabled_in_config():
    cfg = json.loads((Path(__file__).resolve().parents[1] / "config" / "strategy.json").read_text(encoding="utf-8"))
    assert cfg["exact_score_parlay"]["enabled"] is False
    assert "draw_zone_hint" in cfg
