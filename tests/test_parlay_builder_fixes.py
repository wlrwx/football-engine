import json
from pathlib import Path

from engine.strategy.parlay import ParlayBuilder, ParlayConfig, load_calibration


def _preds(n=4, odds=2.4, prob=0.55):
    out = []
    for i in range(n):
        out.append({"match_id": f"m{i}", "home_team": f"H{i}", "away_team": f"A{i}", "competition": "L",
                    "direction": "home", "direction_prob": prob, "home_odds": odds, "draw_odds": 3.3,
                    "away_odds": 3.0, "home_win_prob": prob})
    return out


def _builder(validated: bool, max_legs: int = 2):
    cal = {"table": {0.5: 0.60}, "overall": 0.54, "n": 500}       # 校准命中率 60% × 赔率 2.4 = 1.44 → 入池且 cal_ev>0
    return ParlayBuilder(bankroll=5000, limits={"max_parlay_legs": max_legs, "max_parlay_stake": 30},
                         config=ParlayConfig(edge_validated=validated), calibration=cal)


def test_pool_not_truncated_by_max_legs():
    tk = _builder(False, 2).build([], None, _preds(4))
    assert len([t for t in tk if t.parlay_type == "2串1"]) == 3      # top6 两两组合取 3 张，而不是只剩 1 张
    assert all(len(t.legs) == 2 for t in tk)                          # max_legs=2 → 不出 3 腿票


def test_three_leg_tickets_only_when_allowed():
    tk = _builder(False, 3).build([], None, _preds(4))
    assert {t.parlay_type for t in tk} >= {"2串1", "3串1", "3串4"}


def test_unvalidated_edge_never_recommended():
    tk = _builder(False, 3).build([], None, _preds(4))
    assert tk and not any(t.recommended for t in tk)
    assert any("样本外未验证" in t.note for t in tk)
    assert all(t.stake <= 8 for t in tk)                              # 1 注 2 元 / 3串4 共 4 注 8 元，无 Kelly 加注


def test_validated_edge_can_recommend():
    tk = _builder(True, 3).build([], None, _preds(4))
    assert any(t.recommended for t in tk)


def test_calibration_prefers_v2_and_min_samples(tmp_path: Path):
    f = tmp_path / "l.jsonl"
    rows = []
    for i in range(400):                                              # v2：0.60 段命中 50%
        rows.append({"chain": "v2", "final_prob": [0.62, 0.2, 0.18], "best_selection": 0, "hit": i % 2 == 0})
    for i in range(100):                                              # 旧链：全中，若混入会抬高校准
        rows.append({"chain": None, "final_prob": [0.62, 0.2, 0.18], "best_selection": 0, "hit": True})
    f.write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")
    cal = load_calibration(f)
    assert abs(cal["table"][0.6] - 0.5) < 1e-9 and cal["n"] == 400
    small = ([{"chain": "v2", "final_prob": [0.42, 0.3, 0.28], "best_selection": 0, "hit": k % 2 == 0} for k in range(310)]
             + [{"chain": "v2", "final_prob": [0.72, 0.15, 0.13], "best_selection": 0, "hit": True} for _ in range(10)])
    f.write_text("\n".join(json.dumps(r) for r in small), encoding="utf-8")
    assert 0.7 not in load_calibration(f, min_samples=30)["table"]       # 10 场的噪声段不入表
    assert 0.7 in load_calibration(f, min_samples=8)["table"]
