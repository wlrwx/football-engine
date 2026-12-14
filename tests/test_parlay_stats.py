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
