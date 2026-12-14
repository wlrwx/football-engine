"""回归：可靠性曲线 SVG 必须使用 ReliabilityReport 的真实字段（曾因字段名错配全部画在原点）。"""
import numpy as np

from engine.prediction.reliability_curve import compute_outcome_reliability
from engine.site.svg_charts import render_reliability_curve_svg


def test_reliability_svg_points_not_all_zero():
    rng = np.random.default_rng(0)
    p = rng.dirichlet([2, 1.5, 2], size=600)
    y = np.array([rng.choice(3, p=row) for row in p])
    svg = render_reliability_curve_svg(compute_outcome_reliability(p, y, n_bins=10))
    assert "预测 0% vs 实际 0%" not in svg
    assert "<circle" in svg
