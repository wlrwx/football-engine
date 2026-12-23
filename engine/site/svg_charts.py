"""纯静态零依赖内联 SVG 与量化可视化组件（供每日看板抽屉与 Track Record 2.0 使用）。"""
from __future__ import annotations

import math
from html import escape as _esc
from pathlib import Path
from typing import Any


_STEP_LABELS = {
    "base_model": "原始统计模型 (DC+MC)",
    "fuse_three_way": "三源融合 (模型+市场+DJYY)",
    "fuse_two_way": "双源融合 (模型+市场)",
    "fuse_djyy_only": "模型+DJYY 融合",
    "fuse_model_only": "仅原始模型",
    "same_odds_bias": "同赔历史偏差微调",
    "combo_boost": "组合挖掘加成",
    "lgbm_blend": "LGBM 非线性残差",
    "market_draw_pull": "市场平局拉力",
    "league_draw_baseline": "联赛平局基线",
    "sina_odds_movement": "新浪水位信号",
    "isotonic": "保序校准",
    "temperature": "温度缩放",
    "freshness": "新鲜度收缩",
    "league_draw_anchor": "联赛平局锚定",
}


def render_fusion_waterfall_html(p: dict[str, Any]) -> str:
    """将 predictions.json 中的 fusion_trace 渲染为可视化融合归因瀑布图。"""
    trace = p.get("fusion_trace") or []
    if not isinstance(trace, list) or not trace:
        return ""

    # 确定主推方向（瀑布图聚焦主推方向的概率演进，同时展示三项完整末态）
    ph = float(p.get("home_win_prob") or 0)
    pd = float(p.get("draw_prob") or 0)
    pa = float(p.get("away_win_prob") or 0)
    d_field = p.get("direction") or ""
    if d_field in ("home", "draw", "away"):
        focus_idx = ("home", "draw", "away").index(d_field)
    else:
        focus_idx = max(range(3), key=lambda i: (ph, pd, pa)[i])
    focus_name = ("主胜", "平局", "客胜")[focus_idx]
    focus_cls = ("home", "draw", "away")[focus_idx]

    rows_html = ""
    for step_item in trace:
        if not isinstance(step_item, dict):
            continue
        step_key = str(step_item.get("step", ""))
        label = _STEP_LABELS.get(step_key, step_key)
        after = step_item.get("after")
        delta = step_item.get("delta")
        if not isinstance(after, (list, tuple)) or len(after) < 3:
            continue
        val = float(after[focus_idx] or 0.0)
        pct = max(0.0, min(100.0, val * 100.0))

        delta_html = '<span class="wf-delta base">起点</span>'
        if isinstance(delta, (list, tuple)) and len(delta) >= 3:
            dv = float(delta[focus_idx] or 0.0) * 100.0
            if abs(dv) >= 0.05:
                d_cls = "pos" if dv > 0 else "neg"
                delta_html = f'<span class="wf-delta {d_cls}">{dv:+.1f}pp</span>'
            else:
                delta_html = '<span class="wf-delta flat">0.0pp</span>'

        rows_html += (
            f'<div class="wf-row">'
            f'<span class="wf-label" title="{_esc(step_key)}">{_esc(label)}</span>'
            f'<div class="wf-track">'
            f'<div class="wf-bar {focus_cls}" style="width:{pct:.1f}%"></div>'
            f'</div>'
            f'<span class="wf-val">{pct:.1f}%</span>'
            f'{delta_html}'
            f'</div>'
        )

    if not rows_html:
        return ""
    return (
        f'<div class="waterfall-card">'
        f'<div class="wf-head"><span>融合归因瀑布图 · 聚焦 <b>{focus_name}</b></span>'
        f'<span class="wf-sub">共 {len(trace)} 步可审计追踪</span></div>'
        f'{rows_html}'
        f'</div>'
    )


def render_odds_sparkline_svg(p: dict[str, Any]) -> str:
    """用纯静态内联 SVG 绘制开盘→即时隐含概率位移折线微图（零外部 JS 依赖）。"""
    sina = p.get("sina_odds") or {}
    if not isinstance(sina, dict):
        return ""
    init_o = sina.get("initial_odds") or sina.get("initial") or {}
    curr_o = sina.get("current_odds") or sina.get("current") or {}
    ser = sina.get("series") or {}

    def _to_fair(o_dict: dict[str, Any]) -> tuple[float, float, float] | None:
        try:
            oh = float(o_dict.get("home") or 0)
            od = float(o_dict.get("draw") or 0)
            oa = float(o_dict.get("away") or 0)
            if min(oh, od, oa) <= 1.0:
                return None
            ih, id_, ia = 1.0 / oh, 1.0 / od, 1.0 / oa
            s = ih + id_ + ia
            return (ih / s, id_ / s, ia / s)
        except (TypeError, ValueError):
            return None

    pts: list[tuple[float, float, float]] = []
    # 如果 series 中包含历史点数组，优先使用多点轨迹；否则用初盘 → 即时构造轨迹
    raw_hist = ser.get("history") if isinstance(ser, dict) else None
    if isinstance(raw_hist, list) and len(raw_hist) >= 2:
        for item in raw_hist[-12:]:
            if isinstance(item, dict):
                fp = _to_fair(item)
                if fp:
                    pts.append(fp)
    if len(pts) < 2:
        p0 = _to_fair(init_o)
        p1 = _to_fair(curr_o)
        if p0 and p1:
            pts = [p0, p1]
    if len(pts) < 2:
        return ""

    w, h = 260, 66
    pad_x, pad_y = 14, 10
    flat_vals = [v for pt in pts for v in pt]
    lo = max(0.0, min(flat_vals) - 0.04)
    hi = min(1.0, max(flat_vals) + 0.04)
    span = max(0.08, hi - lo)

    def _coords(idx: int) -> str:
        out = []
        n = len(pts)
        for i, pt in enumerate(pts):
            x = pad_x + (w - 2 * pad_x) * (i / max(1, n - 1))
            y = pad_y + (h - 2 * pad_y) * (1.0 - (pt[idx] - lo) / span)
            out.append(f"{x:.1f},{y:.1f}")
        return " ".join(out)

    d_h = (pts[-1][0] - pts[0][0]) * 100
    d_d = (pts[-1][1] - pts[0][1]) * 100
    d_a = (pts[-1][2] - pts[0][2]) * 100
    n_pts = ser.get("points") if isinstance(ser, dict) and ser.get("points") else len(pts)

    return (
        f'<div class="spark-card">'
        f'<div class="spark-head"><span>盘口隐含概率走势（初盘 → 即时）</span>'
        f'<span class="spark-meta">快照 {n_pts} 点 · '
        f'<b style="color:var(--blue)">主{d_h:+.1f}pp</b> · '
        f'<b style="color:var(--dim)">平{d_d:+.1f}pp</b> · '
        f'<b style="color:var(--red)">客{d_a:+.1f}pp</b></span></div>'
        f'<svg class="spark-svg" viewBox="0 0 {w} {h}" width="100%" height="{h}" preserveAspectRatio="none" role="img" aria-label="盘口概率走势">'
        f'<line x1="{pad_x}" y1="{h/2:.1f}" x2="{w-pad_x}" y2="{h/2:.1f}" stroke="var(--border)" stroke-dasharray="3,3" stroke-width="1"/>'
        f'<polyline fill="none" stroke="var(--blue)" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" points="{_coords(0)}"/>'
        f'<polyline fill="none" stroke="var(--dim)" stroke-width="1.5" stroke-dasharray="3,2" points="{_coords(1)}"/>'
        f'<polyline fill="none" stroke="var(--red)" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" points="{_coords(2)}"/>'
        f'</svg></div>'
    )


def _fallback_5x5_grid(p: dict[str, Any]) -> list[list[float]] | None:
    """历史记录缺 posterior_score_grid 时，由 home_xg / away_xg 快速构造 5×5 泊松热力网格。"""
    grid = p.get("posterior_score_grid")
    if isinstance(grid, list) and len(grid) == 5 and all(isinstance(r, list) and len(r) == 5 for r in grid):
        return grid
    try:
        lh = float(p.get("home_xg") or 0)
        la = float(p.get("away_xg") or 0)
    except (TypeError, ValueError):
        return None
    if lh <= 0.05 or la <= 0.05:
        return None
    out = [[0.0] * 5 for _ in range(5)]
    tot = 0.0
    for i in range(9):
        pi = math.exp(-lh) * (lh ** i) / math.factorial(i)
        bi = min(i, 4)
        for j in range(9):
            pj = math.exp(-la) * (la ** j) / math.factorial(j)
            val = pi * pj
            out[bi][min(j, 4)] += val
            tot += val
    if tot <= 0.0:
        return None
    return [[round(v / tot, 4) for v in row] for row in out]


def render_score_heatmap_html(
    p: dict[str, Any],
    crs_map: dict[tuple[int, int], float],
    match_id: str,
    jc_no: str,
    match_title: str,
    is_settled: bool,
) -> str:
    """渲染 5×5（主 0~4+ × 客 0~4+）二维比分热力矩阵，支持官方波胆赔率直接点选入串关单。"""
    grid = _fallback_5x5_grid(p)
    if not grid:
        return ""
    max_p = max((v for row in grid for v in row), default=0.01) or 0.01
    labels = ("0", "1", "2", "3", "4+")
    head_cells = "".join(f'<div class="hm-ax">客{lbl}</div>' for lbl in labels)
    rows_html = ""
    for r in range(5):
        row_cells = f'<div class="hm-ax">主{labels[r]}</div>'
        for c in range(5):
            prob = float(grid[r][c] or 0.0)
            alpha = min(0.85, max(0.05, (prob / max_p) * 0.72))
            if r > c:
                bg = f"rgba(37,99,235,{alpha:.2f})"
            elif r == c:
                bg = f"rgba(100,116,139,{alpha:.2f})"
            else:
                bg = f"rgba(190,18,60,{alpha:.2f})"
            txt_color = "#ffffff" if alpha >= 0.42 else "var(--text)"
            odd = crs_map.get((r, c), 0.0) if (r < 4 and c < 4) else 0.0
            ev = (prob * odd - 1.0) if (odd > 1.0 and prob > 0) else 0.0
            is_pos = (0.01 < ev <= 0.30) and not is_settled
            score_lbl = f"{r}-{c}" if (r < 4 and c < 4) else f"{labels[r]}:{labels[c]}"
            odd_sub = f'<span class="hm-o">@{odd:.0f}</span>' if odd >= 10 else (f'<span class="hm-o">@{odd:.1f}</span>' if odd > 1.0 else "")
            if odd > 1.0 and not is_settled and r < 4 and c < 4:
                row_cells += (
                    f'<button type="button" class="hm-cell odd-cell{" pos-ev" if is_pos else ""}"'
                    f' style="background:{bg};color:{txt_color}"'
                    f' title="波胆 {score_lbl} · 概率 {prob*100:.1f}% · 赔率 @{odd:.2f}'
                    f'{f" · EV {ev:+.0%}" if odd > 1.0 else ""}（点击加入模拟串关）"'
                    f' data-mid="{_esc(match_id, quote=True)}"'
                    f' data-jc="{_esc(jc_no, quote=True)}"'
                    f' data-match="{_esc(match_title, quote=True)}"'
                    f' data-mkt="crs" data-mkt-label="波胆"'
                    f' data-sel="{r}:{c}" data-sel-label="波胆{r}-{c}"'
                    f' data-odd="{odd:.2f}" data-prob="{prob:.4f}" data-is-top="0" data-single="1">'
                    f'<span class="hm-p">{prob*100:.1f}%</span>{odd_sub}'
                    f'</button>'
                )
            else:
                row_cells += (
                    f'<div class="hm-cell" style="background:{bg};color:{txt_color}"'
                    f' title="比分 {score_lbl} · 联合概率 {prob*100:.1f}%">'
                    f'<span class="hm-p">{prob*100:.1f}%</span>{odd_sub}</div>'
                )
        rows_html += f'<div class="hm-row">{row_cells}</div>'

    src_hint = "后验自洽矩阵" if p.get("posterior_score_grid") else "泊松近似矩阵"
    return (
        f'<div class="heatmap-wrap">'
        f'<div class="hm-title"><span>5×5 比分联合热力图（{src_hint}）</span>'
        f'<span class="hm-legend"><i class="lg-h"></i>主胜 <i class="lg-d"></i>平局 <i class="lg-a"></i>客胜 · 有官方赔率格可点击入单</span></div>'
        f'<div class="hm-grid"><div class="hm-row hm-head"><div class="hm-ax">主\\客</div>{head_cells}</div>{rows_html}</div>'
        f'</div>'
    )


def render_track_cumulative_brier_svg(ledger: list[dict[str, Any]]) -> str:
    """Track Record 2.0：累计配对 ΔBrier (Final − Market) 走势图 + 滚动命中率内联 SVG。"""
    from engine.integrity.quarantine import clean_records

    ledger = clean_records(ledger)
    v2 = [
        r for r in ledger
        if r.get("chain") == "v2"
        and not r.get("contaminated")
        and r.get("brier_final") is not None
        and r.get("brier_market") is not None
    ]
    if len(v2) < 5:
        # 兜底：小样本测试夹具可能无 chain=v2，用全部有 hit 的行绘制累计命中率
        valid = [r for r in ledger if r.get("hit") is not None]
        if len(valid) < 3:
            return ""
        cum_hr = []
        h_cnt = 0
        for i, r in enumerate(valid, 1):
            if r.get("hit"):
                h_cnt += 1
            cum_hr.append((i, h_cnt / i))
        w, h = 520, 140
        px, py = 36, 16
        pts = []
        for idx, (_, hr) in enumerate(cum_hr):
            x = px + (w - 2 * px) * (idx / max(1, len(cum_hr) - 1))
            y = py + (h - 2 * py) * (1.0 - max(0.0, min(1.0, hr)))
            pts.append(f"{x:.1f},{y:.1f}")
        y50 = py + (h - 2 * py) * 0.5
        return (
            f'<div class="card chart-card">'
            f'<div class="chart-head"><span>累计方向命中率曲线（n={len(valid)}）</span>'
            f'<span class="chart-sub">最新 {cum_hr[-1][1]*100:.1f}%</span></div>'
            f'<svg class="tr-svg" viewBox="0 0 {w} {h}" width="100%" height="{h}" role="img" aria-label="累计命中率曲线">'
            f'<line x1="{px}" y1="{y50:.1f}" x2="{w-px}" y2="{y50:.1f}" stroke="var(--border-light)" stroke-dasharray="4,3"/>'
            f'<text x="4" y="{y50+4:.1f}" fill="var(--dim)" font-size="10">50%</text>'
            f'<polyline fill="none" stroke="var(--blue)" stroke-width="2.2" points="{" ".join(pts)}"/>'
            f'</svg></div>'
        )

    # 按顺序计算累计平均 ΔBrier（负值 = 优于市场）
    cum_deltas: list[tuple[str, float]] = []
    running = 0.0
    for i, r in enumerate(v2, 1):
        running += float(r["brier_final"]) - float(r["brier_market"])
        cum_deltas.append((str(r.get("date", "")), running / i))

    # 下采样至最多 90 点以保持 SVG 轻量
    step = max(1, len(cum_deltas) // 90)
    sampled = cum_deltas[::step]
    if sampled[-1] != cum_deltas[-1]:
        sampled.append(cum_deltas[-1])

    w, h = 540, 155
    px, py = 46, 18
    vals = [v for _, v in sampled]
    max_abs = max(0.005, max(abs(v) for v in vals) * 1.25)
    y_zero = py + (h - 2 * py) * 0.5

    pts = []
    for i, (_, v) in enumerate(sampled):
        x = px + (w - 2 * px) * (i / max(1, len(sampled) - 1))
        y = y_zero - (v / max_abs) * ((h - 2 * py) * 0.45)
        pts.append(f"{x:.1f},{y:.1f}")

    latest = cum_deltas[-1][1]
    line_color = "var(--green)" if latest <= 0 else "var(--amber)"
    verdict = "略优于市场" if latest < -0.0005 else ("与市场持平" if abs(latest) <= 0.0005 else "略逊于市场")
    return (
        f'<div class="card chart-card">'
        f'<div class="chart-head"><span>v2 累计配对 ΔBrier（Final − Market，0 线下方为优于市场）</span>'
        f'<span class="chart-sub" style="color:{line_color}">当前 {latest:+.4f} · {verdict} (n={len(v2)})</span></div>'
        f'<svg class="tr-svg" viewBox="0 0 {w} {h}" width="100%" height="{h}" role="img" aria-label="累计配对Brier差值曲线">'
        f'<line x1="{px}" y1="{y_zero:.1f}" x2="{w-px}" y2="{y_zero:.1f}" stroke="var(--border-light)" stroke-dasharray="4,3" stroke-width="1.2"/>'
        f'<text x="4" y="{py+6}" fill="var(--red)" font-size="9.5">+{max_abs:.3f}</text>'
        f'<text x="12" y="{y_zero+3:.1f}" fill="var(--dim)" font-size="9.5">0.000</text>'
        f'<text x="4" y="{h-py}" fill="var(--green)" font-size="9.5">-{max_abs:.3f}</text>'
        f'<polyline fill="none" stroke="{line_color}" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" points="{" ".join(pts)}"/>'
        f'<text x="{px}" y="{h-4}" fill="var(--dim)" font-size="9.5">{_esc(sampled[0][0])}</text>'
        f'<text x="{w-px-58}" y="{h-4}" fill="var(--dim)" font-size="9.5">{_esc(sampled[-1][0])}</text>'
        f'</svg></div>'
    )


def render_reliability_curve_svg(reports: dict[str, Any]) -> str:
    """Track Record 2.0：基于 compute_outcome_reliability 输出绘制真·可靠性校准曲线 SVG。"""
    if not reports:
        return ""
    colors = {"home": "var(--blue)", "draw": "var(--amber)", "away": "var(--red)",
              "主胜": "var(--blue)", "平局": "var(--amber)", "客胜": "var(--red)"}
    w, h = 340, 210
    px, py = 36, 18
    pw, ph = w - 2 * px, h - 2 * py

    def _xy(pred_p: float, obs_p: float) -> tuple[float, float]:
        x = px + max(0.0, min(1.0, pred_p)) * pw
        y = py + (1.0 - max(0.0, min(1.0, obs_p))) * ph
        return x, y

    series_svg = ""
    legend_parts = []
    for label, rep in reports.items():
        bins = getattr(rep, "bins", None) or []
        valid_bins = [b for b in bins if getattr(b, "count", 0) >= 3]
        if not valid_bins:
            continue
        clr = colors.get(str(label), "var(--purple)")
        pts = []
        circles = ""
        for b in valid_bins:
            mp = float(getattr(b, "bin_center", getattr(b, "mean_pred", 0.0)))
            ob = float(getattr(b, "empirical_freq", getattr(b, "observed_freq", 0.0)))
            cnt = int(getattr(b, "count", 0))
            x, y = _xy(mp, ob)
            pts.append(f"{x:.1f},{y:.1f}")
            rad = min(6.5, max(2.5, math.sqrt(cnt) * 0.45))
            circles += f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{rad:.1f}" fill="{clr}" fill-opacity="0.78"><title>{_esc(str(label))}: 预测 {mp*100:.0f}% vs 实际 {ob*100:.0f}% (n={cnt})</title></circle>'
        if len(pts) >= 2:
            series_svg += f'<polyline fill="none" stroke="{clr}" stroke-width="1.8" points="{" ".join(pts)}"/>'
        series_svg += circles
        legend_parts.append(f'<span style="color:{clr};font-weight:700">● {_esc(str(label))}</span>')

    if not series_svg:
        return ""
    x0, y0 = _xy(0.0, 0.0)
    x1, y1 = _xy(1.0, 1.0)
    return (
        f'<div class="card chart-card">'
        f'<div class="chart-head"><span>校准可靠性曲线（越贴近虚线 y=x 越准）</span>'
        f'<span class="chart-sub">{" · ".join(legend_parts)}</span></div>'
        f'<svg class="tr-svg" viewBox="0 0 {w} {h}" width="100%" height="{h}" role="img" aria-label="概率可靠性校准曲线">'
        f'<rect x="{px}" y="{py}" width="{pw}" height="{ph}" fill="none" stroke="var(--border)" stroke-width="1"/>'
        f'<line x1="{x0:.1f}" y1="{y0:.1f}" x2="{x1:.1f}" y2="{y1:.1f}" stroke="var(--dim)" stroke-dasharray="4,3" stroke-width="1.2"/>'
        f'<text x="4" y="{py+5}" fill="var(--dim)" font-size="9">100%</text>'
        f'<text x="10" y="{py+ph/2+3:.1f}" fill="var(--dim)" font-size="9">50%</text>'
        f'<text x="16" y="{py+ph}" fill="var(--dim)" font-size="9">0%</text>'
        f'<text x="{px}" y="{h-3}" fill="var(--dim)" font-size="9">预测 0%</text>'
        f'<text x="{px+pw/2-12:.1f}" y="{h-3}" fill="var(--dim)" font-size="9">50%</text>'
        f'<text x="{w-px-24}" y="{h-3}" fill="var(--dim)" font-size="9">100%</text>'
        f'{series_svg}'
        f'</svg></div>'
    )


def _experiment_badge(result: str) -> tuple[str, str]:
    """按结果栏**开头的加粗结论**判定状态。

    此前在整段文字里搜关键词：出现"否则…"的累积中实验被标成"否 / 未通过"，
    出现"通过"二字的终判失败实验被标成"已通过"。
    """
    head = result.split("**")[1] if result.startswith("**") and result.count("**") >= 2 else result[:30]
    if head.startswith("否") or any(k in head for k in ("失败", "未通过", "无实质收益", "翻不了正")):
        return "exp-fail", "否 / 未通过"
    if "阻塞" in head:
        return "exp-blocked", "阻塞"
    if any(k in head for k in ("进行中", "观察中", "观测中", "累积中", "采集中", "前瞻验证")):
        return "exp-active", "进行中"
    if any(k in head for k in ("通过", "采纳")):
        return "exp-pass", "已通过"
    return "exp-active", "待确认"


def render_experiments_board_html(root_dir: Path) -> str:
    """解析 docs/EXPERIMENTS.md 登记表，在 Track Record 呈现预注册科研实验进度看板。"""
    exp_path = root_dir / "docs" / "EXPERIMENTS.md"
    if not exp_path.exists():
        return ""
    try:
        lines = exp_path.read_text(encoding="utf-8").splitlines()
    except Exception:
        return ""

    cards = ""
    in_table = False
    for ln in lines:
        s = ln.strip()
        if s.startswith("| ID |"):
            in_table = True
            continue
        if in_table:
            if not s.startswith("|"):
                break
            if s.startswith("|---"):
                continue
            parts = [c.strip() for c in s.strip("|").split("|")]
            if len(parts) < 7:
                continue
            eid, hyp, _, metric, sample, deadline, result = parts[:7]
            if not eid or eid == "—":
                continue
            res_clean = result.replace("**", "")
            badge_cls, badge_txt = _experiment_badge(result)

            cards += (
                f'<div class="exp-card">'
                f'<div class="exp-top"><span class="exp-id">{_esc(eid)}</span>'
                f'<span class="exp-badge {badge_cls}">{badge_txt}</span></div>'
                f'<div class="exp-hyp">{_esc(hyp[:76])}{"…" if len(hyp) > 76 else ""}</div>'
                f'<div class="exp-meta">指标: {_esc(metric[:34])} · 样本: {_esc(sample[:26])} · 判定: {_esc(deadline[:18])}</div>'
                f'<div class="exp-res">{_esc(res_clean[:110])}{"…" if len(res_clean) > 110 else ""}</div>'
                f'</div>'
            )

    if not cards:
        return ""
    return (
        f'<details class="deep-fold" open>'
        f'<summary>'
        f'<span class="deep-fold-title">🧪 预注册实验看板（同步自 docs/EXPERIMENTS.md）</span>'
        f'<span class="deep-fold-meta">判据冻结 · 失败保留 · BH-FDR 多重比较护栏</span>'
        f'<span class="deep-fold-hint">点击折叠 ▾</span>'
        f'</summary>'
        f'<div class="deep-fold-body"><div class="exp-grid">{cards}</div></div>'
        f'</details>'
    )
