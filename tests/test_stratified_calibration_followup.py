"""分层校准偏差增量对照脚本的测试（2026-12-01）。

覆盖：样本切分、z 值口径、overround 与去水缺口、配对 ΔBrier、符号复现判定、
样本量/攒样外推、端到端只读（账本字节不变）。
"""
from __future__ import annotations

import json
import math
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
for _p in (str(ROOT), str(ROOT / "scripts")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import stratified_calibration as sc  # noqa: E402
import stratified_calibration_followup as fu  # noqa: E402


def _row(mid="m1", final=(0.7, 0.2, 0.1), best=0, actual=0, hit=True,
         market=(0.6, 0.25, 0.15), league="意甲", date="2026-10-01",
         chain="v2", contaminated=False):
    r = {
        "match_id": mid, "date": date, "league": league,
        "final_prob": list(final), "best_selection": best, "actual_idx": actual,
        "hit": hit, "market_fair": list(market) if market is not None else None,
        "model_raw": None,
        "brier_final": sc.brier3(list(final), actual),
    }
    if chain is not None:
        r["chain"] = chain
    if contaminated:
        r["contaminated"] = True
    return r


def _pred(mid, h=1.5, d=4.0, a=6.0, synthetic=False):
    return {"match_id": mid, "home_odds": h, "draw_odds": d, "away_odds": a,
            "odds_synthetic": synthetic}


class TestSplitAt:
    def test_cutoff_inclusive(self):
        rows = [{"date": "2026-11-02"}, {"date": "2026-11-03"}, {"date": "2026-11-04"}]
        base, new = fu.split_at(rows, "2026-11-03")
        assert [r["date"] for r in base] == ["2026-11-02", "2026-11-03"]
        assert [r["date"] for r in new] == ["2026-11-04"]

    def test_missing_date_goes_baseline(self):
        base, new = fu.split_at([{}, {"date": None}, {"date": "2026-12-01"}], "2026-11-03")
        assert len(base) == 2 and len(new) == 1


class TestCalibZ:
    def test_matches_manual(self):
        # gap=0.10, hit=0.60, n=100 -> se=sqrt(.6*.4/100)=0.048990 -> z=2.0412
        m = {"calib_gap": 0.10, "hit_rate": 0.60, "n": 100}
        assert abs(fu.calib_z(m) - 0.10 / math.sqrt(0.6 * 0.4 / 100)) < 1e-12
        assert abs(fu.calib_z(m) - 2.041241) < 1e-5

    def test_guards(self):
        assert fu.calib_z({"calib_gap": None, "hit_rate": 0.5, "n": 100}) is None
        assert fu.calib_z({"calib_gap": 0.1, "hit_rate": 0.0, "n": 100}) is None
        assert fu.calib_z({"calib_gap": 0.1, "hit_rate": 1.0, "n": 100}) is None
        assert fu.calib_z({"calib_gap": 0.1, "hit_rate": 0.5, "n": 1}) is None
        assert fu.calib_z({}) is None


class TestOverround:
    def test_manual(self):
        # 1/1.5 + 1/4 + 1/6 = 0.6667+0.25+0.1667 = 1.0833
        assert abs(fu.overround([1.5, 4.0, 6.0]) - 1.0833333) < 1e-6

    def test_fair_book_is_one(self):
        assert abs(fu.overround([2.0, 3.0, 6.0]) - 1.0) < 1e-9


class TestVigProfile:
    def test_excludes_synthetic(self):
        rows = [
            {"_odds3": [1.5, 4.0, 6.0], "odds_synthetic": False},
            {"_odds3": [2.0, 3.0, 6.0], "odds_synthetic": False},
            {"_odds3": [2.0, 3.0, 6.0], "odds_synthetic": True},  # 应被排除
        ]
        p = fu.vig_profile(rows)
        assert p["n"] == 2
        assert abs(p["min"] - 1.0) < 1e-9
        assert abs(p["max"] - 1.0833333) < 1e-6

    def test_small_sample(self):
        assert fu.vig_profile([]) == {"n": 0}
        assert fu.vig_profile([{"_odds3": [1.5, 4.0, 6.0]}])["n"] == 1


class TestStratumVig:
    def test_raw_vs_devig_gap(self):
        # 命中全真：hit=1.0；raw_be=1/1.5=0.6667 -> edge_raw=0.3333
        # devig fair = (1/1.5)/1.0833 = 0.6154 -> edge_devig=0.3846
        rows = [{"_odds3": [1.5, 4.0, 6.0], "best_selection": 0, "hit": True,
                 "odds_synthetic": False} for _ in range(3)]
        m = fu.stratum_vig(rows)
        assert m["n"] == 3
        assert abs(m["hit"] - 1.0) < 1e-9
        assert abs(m["edge_raw"] - (1 - 1 / 1.5)) < 1e-9
        assert abs(m["edge_devig"] - (1 - (1 / 1.5) / (1 / 1.5 + 1 / 4 + 1 / 6))) < 1e-9
        # 去水缺口 > 原始缺口：水位把打平线抬高了
        assert m["edge_devig"] > m["edge_raw"]

    def test_synthetic_excluded_and_empty(self):
        rows = [{"_odds3": [1.5, 4.0, 6.0], "best_selection": 0, "hit": True,
                 "odds_synthetic": True}]
        assert fu.stratum_vig(rows) == {"n": 0}
        assert fu.stratum_vig([]) == {"n": 0}

    def test_devig_uses_multiplicative_normalisation(self):
        rows = [{"_odds3": [1.5, 4.0, 6.0], "best_selection": 1, "hit": False,
                 "odds_synthetic": False}]
        m = fu.stratum_vig(rows)
        fair = (1 / 4) / (1 / 1.5 + 1 / 4 + 1 / 6)
        assert abs(m["edge_devig"] - (0.0 - fair)) < 1e-9


class TestPairedBrier:
    def test_final_better_than_market(self):
        rows = [
            _row(mid="a", final=(0.8, 0.1, 0.1), best=0, actual=0, hit=True,
                 market=(0.5, 0.3, 0.2)),
            _row(mid="b", final=(0.8, 0.1, 0.1), best=0, actual=0, hit=True,
                 market=(0.5, 0.3, 0.2)),
        ]
        m = fu.paired_brier(rows)
        assert m["n"] == 2
        # brier(final)= (0.8-1)^2+0.01+0.01 = 0.06 ; brier(market)=0.25+0.09+0.04=0.38
        assert abs(m["mean"] - (0.06 - 0.38)) < 1e-9
        assert m["mean"] < 0  # 负 = 模型优于市场

    def test_requires_market_fair(self):
        rows = [_row(mid="a", market=None), _row(mid="b", market=None)]
        assert fu.paired_brier(rows) == {"n": 0}

    def test_identical_predictions_zero(self):
        rows = [_row(mid=f"a{i}", final=(0.5, 0.3, 0.2), market=(0.5, 0.3, 0.2))
                for i in range(5)]
        m = fu.paired_brier(rows)
        # ΔBrier 零方差 → z 无定义（0/0），不得当成 0 报显著
        assert abs(m["mean"]) < 1e-12 and m["se"] == 0.0 and m["z"] is None


class TestBrierReconciliation:
    def test_denominators_split_out_easier_rows(self):
        # 4 行：2 行有 market_fair（都落空、final 差），2 行无 market_fair（全命中、final 好）
        rows = [
            _row(mid="a", final=(0.2, 0.4, 0.4), best=1, actual=0, hit=False,
                 market=(0.34, 0.33, 0.33)),
            _row(mid="b", final=(0.2, 0.4, 0.4), best=1, actual=2, hit=False,
                 market=(0.34, 0.33, 0.33)),
            _row(mid="c", final=(0.9, 0.05, 0.05), best=0, actual=0, hit=True, market=None),
            _row(mid="d", final=(0.9, 0.05, 0.05), best=0, actual=0, hit=True, market=None),
        ]
        r = fu.brier_reconciliation(rows)
        assert r["n_all"] == 4 and r["n_with_mf"] == 2 and r["n_without_mf"] == 2
        # 未配对：final 用全部 4 行，market 只用 2 行 → 被 c/d 拉低，假性「优于市场」
        assert r["unpaired_diff"] is not None and r["unpaired_diff"] < 0
        # 配对：只看 a/b，final 反而更差
        assert r["paired_mean"] is not None and r["paired_mean"] > 0
        assert r["without_mf_hit"] == 1.0 and r["with_mf_hit"] == 0.0
        assert r["without_mf_brier"] < r["with_mf_brier"]

    def test_all_rows_have_market_fair_then_no_gap(self):
        rows = [_row(mid=f"a{i}", final=(0.6, 0.2, 0.2), market=(0.5, 0.3, 0.2))
                for i in range(6)]
        r = fu.brier_reconciliation(rows)
        assert r["n_without_mf"] == 0
        assert abs(r["unpaired_diff"] - r["paired_mean"]) < 1e-12

    def test_empty_rows(self):
        r = fu.brier_reconciliation([])
        assert r["n_all"] == 0 and r["unpaired_diff"] is None


class TestMarketExcess:
    def test_same_side_pairing_not_market_argmax(self):
        # 我们主推 home(0.6)，市场主推 away；excess 只看**同一选向 home** 的概率差
        rows = [
            _row(mid="a", final=(0.60, 0.25, 0.15), best=0, actual=0, hit=True,
                 market=(0.40, 0.20, 0.40)),
            _row(mid="b", final=(0.60, 0.25, 0.15), best=0, actual=2, hit=False,
                 market=(0.40, 0.20, 0.40)),
        ]
        m = fu.market_excess(rows)
        assert m["n"] == 2 and abs(m["mean"] - 0.20) < 1e-12  # 0.60 - 0.40

    def test_zero_when_we_mirror_market(self):
        rows = [_row(mid=f"a{i}", final=(0.5, 0.3, 0.2), market=(0.5, 0.3, 0.2))
                for i in range(4)]
        m = fu.market_excess(rows)
        assert abs(m["mean"]) < 1e-12 and m["se"] == 0.0 and m["z"] is None

    def test_needs_rows(self):
        assert fu.market_excess([])["n"] == 0
        assert fu.market_excess([_row(mid="a", market=None)])["n"] == 0


class TestMarketCalib:
    def test_uses_our_selection_not_markets(self):
        # 市场更看好 away(0.5)，但我们主推 home(0.4) 且命中 → 市场在**我们的选向**上低估
        rows = [_row(mid=f"a{i}", final=(0.40, 0.20, 0.40), best=0, actual=0, hit=True,
                     market=(0.30, 0.20, 0.50)) for i in range(10)]
        m = fu.market_calib(rows)
        assert m["n"] == 10
        assert abs(m["mean_p_market"] - 0.30) < 1e-12
        assert abs(m["hit"] - 1.0) < 1e-12
        assert abs(m["calib_gap_market"] - (0.30 - 1.0)) < 1e-12

    def test_market_and_ours_can_agree(self):
        rows = [_row(mid=f"a{i}", final=(0.60, 0.2, 0.2), best=0, actual=0, hit=True,
                     market=(0.60, 0.2, 0.2)) for i in range(10)]
        assert abs(fu.market_calib(rows)["calib_gap_market"] -
                   sc.stratum_metrics(rows)["calib_gap"]) < 1e-12


class TestMarketBreakdown:
    def test_structure_and_attribution(self):
        rows = [
            _row(mid=f"a{i}", league="意甲", final=(0.60, 0.2, 0.2), best=0, actual=0,
                 hit=True, market=(0.40, 0.2, 0.4)) for i in range(4)
        ]
        A = {"by_tier": sc.stratify(rows, lambda r: r.get("tier")),
             "by_side": sc.stratify(rows, lambda r: r.get("side")),
             "by_league": sc.stratify(rows, lambda r: r.get("league") or None)}
        mb = fu.market_breakdown(rows, A)
        assert mb["overall_excess"]["n"] == 4
        v = mb["layers"]["联赛:意甲"]
        assert set(v) == {"own", "excess", "market"}
        # 三列必须同一分母，否则「我方/市场/差」不是同一批比赛
        assert v["own"]["n"] == v["excess"]["n"] == v["market"]["n"]
        # 我方高估 0.6 vs 命中 1.0 => -0.4；市场同选向 0.4 => -0.6；差 = +0.2 = excess
        assert abs(v["own"]["calib_gap"] - (-0.4)) < 1e-12
        assert abs(v["market"]["calib_gap_market"] - (-0.6)) < 1e-12
        assert abs(v["excess"]["mean"] - 0.2) < 1e-12


    def test_rows_missing_final_prob_excluded_from_all_three(self):
        rows = [_row(mid=f"a{i}", league="意甲", final=(0.60, 0.2, 0.2), best=0,
                     actual=0, hit=True, market=(0.40, 0.2, 0.4)) for i in range(3)]
        broken = _row(mid="nofinal", league="意甲", best=0, actual=0, hit=True,
                      market=(0.40, 0.2, 0.4))
        broken["final_prob"] = None
        rows.append(broken)
        A = {"by_tier": sc.stratify(rows, lambda r: r.get("tier")),
             "by_side": sc.stratify(rows, lambda r: r.get("side")),
             "by_league": sc.stratify(rows, lambda r: r.get("league") or None)}
        v = fu.market_breakdown(rows, A)["layers"]["联赛:意甲"]
        # 缺 final_prob 的行必须同时从三列里剔掉，分母保持相等
        assert v["own"]["n"] == v["excess"]["n"] == v["market"]["n"] == 3


class TestUndisclosedDeviations:
    """n 展示门槛不得把「幅度大但样本小」的偏离静默吞掉。"""

    @staticmethod
    def _layers():
        return {
            # 小样本 + 大幅度：必须被补登记（真实案例 = 选向:draw，+19.6pp / n=26）
            "选向:draw": {"excess": {"n": 26, "mean": 0.196, "se": 0.022, "z": 8.7}},
            # 小样本 + 小幅度：不该占用注意力
            "联赛:小国": {"excess": {"n": 20, "mean": 0.004, "se": 0.010, "z": 0.4}},
            # 达到 n 门槛：走上表，不在这里重复
            "联赛:意甲": {"excess": {"n": 115, "mean": -0.001, "se": 0.002, "z": -0.9}},
            "赔率档:>2.50": {"excess": {"n": 37, "mean": 0.143, "se": 0.021, "z": 6.9}},
            # 无 SE / 无 excess 的行不能炸
            "坏行a": {"excess": {"n": 30, "mean": 0.5}},
            "坏行b": {},
        }

    def test_lists_only_small_but_large(self):
        got = fu.undisclosed_deviations(self._layers(), min_n=30)
        assert [k for k, _ in got] == ["选向:draw"]

    def test_sorted_by_magnitude(self):
        layers = self._layers()
        layers["赔率档:>2.50"]["excess"]["n"] = 10   # 降为小样本
        layers["联赛:小国"]["excess"]["mean"] = 0.05  # 抬为大幅度
        got = fu.undisclosed_deviations(layers, min_n=30)
        # draw(19.6pp) 仍 > 2.50(14.3pp) > 小国(5pp)；意甲 n=115 达门槛故不出现
        assert [k for k, _ in got] == ["选向:draw", "赔率档:>2.50", "联赛:小国"]

    def test_floor_is_configurable(self):
        assert fu.undisclosed_deviations(self._layers(), 30, floor=0.0)[0][0] == "选向:draw"
        assert len(fu.undisclosed_deviations(self._layers(), 30, floor=0.30)) == 0

    def test_empty_input(self):
        assert fu.undisclosed_deviations({}, 30) == []


class TestSignReplication:
    def test_same_sign(self):
        r = fu.sign_replication({"calib_gap": -0.10, "hit_rate": 0.6, "n": 50},
                                {"calib_gap": -0.03, "hit_rate": 0.6, "n": 20})
        assert r["replication"] == "复现"
        assert r["n_base"] == 50 and r["n_new"] == 20

    def test_flipped(self):
        r = fu.sign_replication({"calib_gap": -0.10, "hit_rate": 0.6, "n": 50},
                                {"calib_gap": 0.02, "hit_rate": 0.6, "n": 20})
        assert r["replication"] == "反号"

    def test_zero_or_missing_is_undetermined(self):
        # 任一层偏差恰为 0 → 方向无定义，不能算「反号」
        assert fu.sign_replication({"calib_gap": 0.0, "n": 5},
                                   {"calib_gap": 0.1, "n": 5})["replication"] == "无法判定"
        assert fu.sign_replication({"calib_gap": None}, {"calib_gap": 0.1})["replication"] == "无法判定"
        assert fu.sign_replication({}, {})["replication"] == "无法判定"


class TestRequiredN:
    def test_seven_pp_uncorrected_is_about_400(self):
        # #86 §4 写死 n≥400 的出处：7pp / α=.05 双侧 / power .8
        assert fu.required_n(0.05) == 401

    def test_monotone_in_alpha_and_effect(self):
        assert fu.required_n(0.05 / 5) > fu.required_n(0.05)
        assert fu.required_n(0.05, effect=0.10) < fu.required_n(0.05, effect=0.07)

    def test_closed_form(self):
        n = fu.required_n(0.05, effect=0.07)
        za = abs(statistics.NormalDist().inv_cdf(0.025))
        assert n == math.ceil((za + 0.8416) ** 2 * 0.25 / 0.07 ** 2)


class TestAccrualEta:
    def test_linear_extrapolation(self):
        r = fu.accrual_eta(n_now=100, n_base=80, cutoff="2026-11-03",
                           sample_max="2026-11-23", target=200)
        assert abs(r["per_day"] - 1.0) < 1e-9      # 20 场 / 20 天
        assert abs(r["days_left"] - 100.0) < 1e-9  # 还差 100 场
        assert r["eta"] == "2027-03-03"

    def test_no_accumulation_unreachable(self):
        r = fu.accrual_eta(100, 100, "2026-11-03", "2026-11-23")
        assert r["per_day"] == 0.0 and r["eta"] is None and r["days_left"] is None
        r2 = fu.accrual_eta(100, 110, "2026-11-03", "2026-11-23")
        assert r2["per_day"] < 0 and r2["eta"] is None

    def test_already_targeted(self):
        r = fu.accrual_eta(450, 400, "2026-11-03", "2026-11-23")
        assert r["eta"] is None and r["days_left"] is None and r["per_day"] > 0

    def test_same_day_cutoff_clamped(self):
        r = fu.accrual_eta(50, 45, "2026-11-03", "2026-11-03")
        assert r["per_day"] == 5.0


class TestLoadRows:
    def test_odds3_attached_only_for_valid_selection(self):
        lp, daily = self._fixture()
        rows, excluded = fu.load_rows(lp, daily)
        by = {r["match_id"]: r for r in rows}
        assert by["ok"]["_odds3"] == [1.5, 4.0, 6.0]
        assert excluded == {}
        # best_selection 非法 → 不挂赔率
        assert by["bad_sel"]["_odds3"] is None

    def _fixture(self):
        import tempfile
        tmp = Path(tempfile.mkdtemp())
        ledger = [
            _row(mid="ok", best=0, actual=0, hit=True),
            _row(mid="bad_sel", best=9, actual=0, hit=False),
        ]
        lp = tmp / "review_ledger.jsonl"
        lp.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in ledger) + "\n",
                      encoding="utf-8")
        day = tmp / "daily" / "2026-10-01"
        day.mkdir(parents=True)
        (day / "predictions.json").write_text(json.dumps([
            _pred("ok"), _pred("bad_sel"),
        ]), encoding="utf-8")
        return lp, tmp / "daily"


class TestEndToEnd:
    def _fixture(self, tmp_path):
        ledger = [
            # 基线窗口（<=11-03）：意甲低估，两场均真
            _row(mid="b1", league="意甲", date="2026-11-01", final=(0.5, 0.3, 0.2),
                 best=0, actual=0, hit=True, market=(0.45, 0.3, 0.25)),
            _row(mid="b2", league="意甲", date="2026-11-02", final=(0.5, 0.3, 0.2),
                 best=0, actual=0, hit=True, market=(0.45, 0.3, 0.25)),
            # 新增窗口：同层反而高估
            _row(mid="n1", league="意甲", date="2026-11-10", final=(0.5, 0.3, 0.2),
                 best=0, actual=2, hit=False, market=(0.45, 0.3, 0.25)),
            # 非 v2 与污染样本必须被排除
            _row(mid="leg", chain=None), _row(mid="dirty", contaminated=True),
        ]
        lp = tmp_path / "review_ledger.jsonl"
        lp.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in ledger) + "\n",
                      encoding="utf-8")
        day = tmp_path / "daily" / "2026-11-01"
        day.mkdir(parents=True)
        (day / "predictions.json").write_text(json.dumps(
            [_pred("b1"), _pred("b2"), _pred("n1")]), encoding="utf-8")
        return lp, tmp_path / "daily"

    def test_analyze_shape(self, tmp_path):
        lp, daily = self._fixture(tmp_path)
        before = lp.read_bytes()
        res = fu.analyze(lp, daily, "2026-11-03")
        assert res["n_full"] == 3 and res["n_base"] == 2 and res["n_new"] == 1
        assert res["cutoff"] == "2026-11-03"
        assert res["excluded"] == {"legacy_or_other_chain": 1, "contaminated": 1}
        assert res["date_min"] == "2026-11-01" and res["date_max"] == "2026-11-10"
        # 基线两场均命中（低估），新增一场落空（高估）→ 反号
        rep = res["sign_replication"]["by_league:意甲"]
        assert rep["replication"] == "反号"
        assert rep["gap_base"] < 0 < rep["gap_new"]
        assert rep["n_base"] == 2 and rep["n_new"] == 1
        # 公开值字段不能被 sign_replication() 的返回覆盖成 bool
        assert rep["n_pub"] == 89 and isinstance(rep["n_pub"], int)
        assert res["replication_tally"]["反号"] == 1
        # 多重比较账：小样本无可检验层
        assert res["multiplicity"]["strata_testable"] == 0
        assert res["multiplicity"]["max_abs_z"] is None
        # 只读：账本字节不变
        assert lp.read_bytes() == before

    def test_vig_fields_present(self, tmp_path):
        lp, daily = self._fixture(tmp_path)
        res = fu.analyze(lp, daily, "2026-11-03")
        v = res["overall"]["full"]["vig"]
        assert v["n"] == 3
        assert abs(v["overround"] - 1.0833333) < 1e-6
        assert abs(v["edge_raw"] - (v["hit"] - 1 / 1.5)) < 1e-9
        p = res["vig_profile"]
        assert p["n"] == 3 and abs(p["mean"] - 1.0833333) < 1e-6
        assert res["overall"]["full"]["paired"]["n"] == 3
        assert res["brier_reconciliation"]["n_all"] == 3
        assert res["market"]["overall_excess"]["n"] == 3
        assert "联赛:意甲" in res["market"]["layers"]

    def test_synthetic_odds_left_out_of_vig(self, tmp_path):
        lp, daily = self._fixture(tmp_path)
        pf = daily / "2026-11-01" / "predictions.json"
        preds = json.loads(pf.read_text(encoding="utf-8"))
        preds[0]["odds_synthetic"] = True
        pf.write_text(json.dumps(preds), encoding="utf-8")
        res = fu.analyze(lp, daily, "2026-11-03")
        assert res["vig_profile"]["n"] == 2

    def test_feasibility_only_lists_candidate_leagues(self, tmp_path):
        lp, daily = self._fixture(tmp_path)
        res = fu.analyze(lp, daily, "2026-11-03")
        pl = res["feasibility"]["per_league"]
        assert set(pl) <= {"意甲", "英超", "德甲", "欧冠", "法甲"}
        assert pl["意甲"]["n_now"] == 3 and pl["意甲"]["n_base"] == 2
        assert res["feasibility"]["required_n_uncorrected"] == fu.required_n(0.05)

    def test_main_json_and_markdown(self, tmp_path, capsys):
        lp, daily = self._fixture(tmp_path)
        assert fu.main(["--ledger", str(lp), "--daily-root", str(daily), "--json"]) == 0
        res = json.loads(capsys.readouterr().out)
        assert res["n_full"] == 3
        assert fu.main(["--ledger", str(lp), "--daily-root", str(daily),
                        "--cutoff", "2026-11-03"]) == 0
        out = capsys.readouterr().out
        for section in ("## 1. 总体三段对照", "## 2. Brier「是否优于市场」的口径核对",
                        "## 3. 偏差归属：是「我们的」还是「市场的」",
                        "## 4. #86 候选层的样本外符号复现",
                        "## 5. 多重比较账", "## 6. 攒样可行性", "## 7. 逐层去水缺口"):
            assert section in out


class TestRealLedgerReadonly:
    """跑真实账本，确认只读且核心数字与手工口径一致。"""

    def test_does_not_mutate_ledger(self):
        if not sc.LEDGER.exists():
            import pytest
            pytest.skip("无账本（CI 精简 checkout）")
        before = sc.LEDGER.read_bytes()
        res = fu.analyze(sc.LEDGER, sc.DAILY_ROOT)
        assert sc.LEDGER.read_bytes() == before
        assert res["n_full"] == res["n_base"] + res["n_new"]
        assert res["min_n"] == sc.MIN_N
