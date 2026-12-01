"""静态站点模块化组件包（样式资产、零依赖内联 SVG 可视化、增量构建支持）。"""
from __future__ import annotations

from .assets import (
    DAILY_STYLES_CSS,
    THEME_TOKENS_CSS,
    TRACK_RECORD_JS,
    TRACK_RECORD_STYLES_CSS,
    WORKBENCH_JS,
    template_fingerprint,
    write_site_assets,
)
from .svg_charts import (
    render_experiments_board_html,
    render_fusion_waterfall_html,
    render_odds_sparkline_svg,
    render_reliability_curve_svg,
    render_score_heatmap_html,
    render_track_cumulative_brier_svg,
)

__all__ = [
    "THEME_TOKENS_CSS",
    "DAILY_STYLES_CSS",
    "TRACK_RECORD_STYLES_CSS",
    "WORKBENCH_JS",
    "TRACK_RECORD_JS",
    "template_fingerprint",
    "write_site_assets",
    "render_fusion_waterfall_html",
    "render_odds_sparkline_svg",
    "render_score_heatmap_html",
    "render_track_cumulative_brier_svg",
    "render_reliability_curve_svg",
    "render_experiments_board_html",
]
