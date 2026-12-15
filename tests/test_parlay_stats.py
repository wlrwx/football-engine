from engine.review.parlay_stats import render_parlay_robustness_html, robust_parlay_stats


def _t(date, stake, ret, legs=(("m1", "home"),)):
    return {"date": date, "stake": stake, "return": ret, "won": ret > 0, "pending": False,
            "legs": [{"match": m, "sel": s} for m, s in legs]}


def test_luck_driven_roi_flagged():
    ts = [_t(f"d{i}", 2, 0, (("m%d" % i, "home"),)) for i in range(30)]
    ts += [_t("d30", 2, 100, (("m30", "home"),))]          # 单张大赢家撑起正 ROI
    st = robust_parlay_stats(ts, n_boot=500)
    assert st["roi"] > 0 and st["roi_ex_top"] < 0
    assert st["days"] == 31 and st["unique_matches"] == 31
    assert "不能证明" in render_parlay_robustness_html(st)


def test_clustering_counts_days_not_tickets():
    ts = [_t("d1", 2, 0, (("a", "home"),)), _t("d1", 2, 0, (("a", "home"),)), _t("d2", 2, 5, (("b", "away"),))]
    st = robust_parlay_stats(ts, n_boot=200)
    assert st["n"] == 3 and st["days"] == 2 and st["unique_matches"] == 2


def test_empty():
    assert robust_parlay_stats([]) == {"n": 0}
    assert render_parlay_robustness_html({"n": 0}) == ""


def test_oos_block_does_not_overwrite_ticket_ci():
    ts = [_t(f"2026-10-{i + 1:02d}", 2, 0, (("m%d" % i, "home"),)) for i in range(20)] + [_t("2026-10-21", 2, 30, (("m20", "home"),))]
    st = robust_parlay_stats(ts, n_boot=300)
    oos = {"selected": {"n": 5, "roi": -0.07, "roi_ci95": [-0.2, 0.1]}, "baseline": {"roi": -0.1},
           "delta_vs_baseline_ci95": [-0.111, 0.222], "verdict": "NO_SIGNIFICANT_EDGE"}
    html = render_parlay_robustness_html(st, oos=oos, latest_date="2027-01-01")
    lo, hi = st["ci"]
    assert f"{lo:+.0%} ~ {hi:+.0%}" in html            # 票的 ROI 区间保持不变
    assert "-11%~+22%" in html                          # 差值区间只出现在 OOS 句子里
    assert "未再出串票" in html
