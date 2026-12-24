"""全量战绩页：各分区与整页渲染（含联赛矩阵、进化仪表盘、EV 报告）。"""
from __future__ import annotations

import json
from pathlib import Path
from engine.review.experiments_prospective import e16_status, render_e16_line
from engine.review.hit_layers import render_hit_layers_html
from engine.review.parlay_stats import render_parlay_robustness_html, robust_parlay_stats
from engine.site import THEME_TOKENS_CSS, TRACK_RECORD_JS, TRACK_RECORD_STYLES_CSS, render_experiments_board_html, render_reliability_curve_svg, render_track_cumulative_brier_svg
from engine.site.common import _load_json, _pipeline_desc, _root, _site_build_stamp


def _evo_state():
    """加载四个进化状态文件（upgrade_tracker / edge_calibration / calibration_status / lgbm_status）"""
    out = {}
    for key, rel in (("tracker", "data/state/upgrade_tracker.json"),
                     ("edge", "data/state/edge_calibration.json"),
                     ("calib", "data/state/calibration_status.json"),
                     ("lgbm", "data/state/lgbm_status.json")):
        try:
            _p = _root() / rel
            out[key] = json.loads(_p.read_text(encoding="utf-8")) if _p.exists() else None
        except Exception:
            out[key] = None
    return out


def _league_layers_section(state_dir: Path, fallback_rows: str = "") -> str:
    """联赛分层表格（送钱区禁投 · 回暖自动解禁 · 判平强度自适应）"""
    try:
        _lrep_path = state_dir / "league_report.json"
        _lrep = _load_json(_lrep_path, {})
        _rows = _lrep.get("leagues", [])[:15]
        _lp = _load_json(state_dir / "league_params.json", {})
        if _rows:
            def _draw_cell(league):
                p = _lp.get(league, {})
                dp = p.get("draw_predictions", 0)
                dh = p.get("draw_hits", 0)
                if dp == 0:
                    return '<td style="color:var(--dim)">—</td>'
                prec = dh / dp
                st = 0.85 if (dp >= 4 and dh >= 3) else (0.35 if dp >= 2 else 0.40)
                _c = "var(--green)" if prec >= 0.5 else ("var(--amber)" if prec > 0 else "var(--red)")
                return f'<td style="color:{_c}">{dh}/{dp} ({prec*100:.0f}%)<br><span style="font-size:0.62rem;color:var(--dim)">强度 {st:.2f}</span></td>'

            _rows_html = "".join(
                f'<tr><td>{r["league"]}</td><td>{r["n"]}</td>'
                f'<td>{r["hit_rate"]*100:.0f}%</td><td>{r["avg_odds"]:.2f}</td>'
                f'<td style="color:{"var(--green)" if r["roi"] > 0 else "var(--red)"};font-weight:700">{r["roi"]*100:+.1f}%</td>'
                f'{_verdict_cell(r)}'
                f'{_recent_cell(r)}'
                f'{_recent10_cell(r)}'
                f'{_draw_cell(r["league"])}</tr>'
                for r in _rows if r.get("n", 0) >= 3
            )
            if _rows_html:
                return f'''
  <details class="deep-fold" open>
    <summary>
      <span class="deep-fold-title">联赛分层（送钱区禁投 · 回暖自动解禁 · 判平强度自适应）</span>
      <span class="deep-fold-meta">三窗口对照：全部累计 · 近10场 · 近5场</span>
      <span class="deep-fold-hint">点击折叠 ▾</span>
    </summary>
    <div class="deep-fold-body" style="overflow-x:auto">
      <table class="edge-table">
        <tr><th>联赛</th><th>场数</th><th>命中率</th><th>均赔</th><th>ROI</th><th>判断</th><th>近5场</th><th>近10场</th><th>判平(命中/次数·强度)</th></tr>
        {_rows_html}
      </table>
      <div class="note">回暖解禁 = 累计口径送钱区，但近5场命中≥60% <b>且</b> 近10场≥50% → 解除禁投观察；再拉胯自动打回送钱区。</div>
    </div>
  </details>'''
    except Exception:
        pass
    if fallback_rows:
        return f'''
  <details class="deep-fold" open>
    <summary>
      <span class="deep-fold-title">联赛表现（样本≥5）</span>
      <span class="deep-fold-meta">按联赛分桶的命中率与平局率</span>
      <span class="deep-fold-hint">点击折叠 ▾</span>
    </summary>
    <div class="deep-fold-body" style="overflow-x:auto"><table>
      <tr><th>联赛</th><th>场次</th><th>命中率</th><th>实际平局率</th></tr>
      {fallback_rows}
    </table></div>
  </details>'''
    return ""


def _hcr_section(state_dir: Path) -> str:
    """高置信反向样本库（独立归档复核）"""
    _hcr_path = state_dir / "high_conf_reversals.jsonl"
    if not _hcr_path.exists():
        return ""
    _hcr_items = []
    try:
        for _line in _hcr_path.read_text(encoding="utf-8").splitlines():
            _line = _line.strip()
            if not _line:
                continue
            try:
                _hcr_items.append(json.loads(_line))
            except Exception:
                continue
    except Exception:
        return ""
    if not _hcr_items:
        return ""
    _hcr_rows = "".join(
        f'<tr><td>{_s.get("date","")}</td><td>{_s.get("league","")}</td>'
        f'<td>{_s.get("teams","")}</td>'
        f'<td>预测{_s.get("direction","")} <b>{_s.get("conf",0)*100:.0f}%</b></td>'
        f'<td style="color:var(--red)">实际{_s.get("actual_dir","")}</td></tr>'
        for _s in _hcr_items[-10:][::-1]
    )
    return f'''
  <details class="deep-fold">
    <summary>
      <span class="deep-fold-title">高置信反向样本库（{len(_hcr_items)} 场 · 预测≥60% + 市场同向却翻车）</span>
      <span class="deep-fold-meta">最近 {min(10, len(_hcr_items))} 条反向案例归档</span>
      <span class="deep-fold-hint">点击展开 ▾</span>
    </summary>
    <div class="deep-fold-body" style="overflow-x:auto">
      <table class="edge-table">
        <tr><th>日期</th><th>联赛</th><th>对阵</th><th>预测</th><th>实际</th></tr>
        {_hcr_rows}
      </table>
      <div class="note">独立归档复核（借鉴 MBS AIK 案例），不归因于模型-市场分歧；与 50-60% 段降档互补：60%+ 段虽整体命中最好，但反向样本单独跟踪。</div>
    </div>
  </details>'''


def _accuracy_trend_section(at: dict) -> str:
    """准确率趋势（近10日滚动表现 vs 前期）"""
    _daily = (at or {}).get("daily", [])[-10:]
    if not _daily:
        return ""
    _v = at.get("verdict", "样本不足")
    _v_color = "var(--green)" if "提升" in _v else ("var(--red)" if "下降" in _v else "var(--amber)")
    _rows_html = "".join(
        f'<tr><td>{d["date"]}</td><td>{d["n"]}</td><td>{d["hits"]}/{d["n"]}</td>'
        f'<td style="font-weight:700">{d["hit_rate"]*100:.0f}%</td>'
        f'<td>{d["brier_final"]:.2f}</td><td>{d["cum_hit_rate"]*100:.0f}%</td>'
        f'<td style="color:{"var(--green)" if d["pnl"] > 0 else ("var(--red)" if d["pnl"] < 0 else "var(--dim)")}">{d["pnl"]:+.0f}</td></tr>'
        for d in reversed(_daily)
    )
    return f'''
  <div class="section-title">准确率趋势（最近7天 vs 前7天: <span style="color:{_v_color}">{_v}</span>）</div>
  <div class="card" style="overflow-x:auto">
    <table class="edge-table">
      <tr><th>日期</th><th>场次</th><th>命中</th><th>命中率</th><th>Brier</th><th>累计命中率</th><th>盈亏</th></tr>
      {_rows_html}
    </table>
    <div class="note">⚠ 置信度不预示盈亏：高置信 ≈ 低赔热门 ≈ 抽水最大。收益依赖<b>正 EV 门槛</b>与校准质量，实时状态见上方「🧬 进化仪表盘」。</div>
  </div>'''


def _score_and_signal_section(ledger: list, ref_date: str) -> str:
    """比分命中率分层 · 双源候选对比 · 盘口压缩信号验证"""
    if not ledger:
        return ""
    _n = len(ledger)
    def _rate(cond):
        return sum(1 for r in ledger if cond(r)) / _n
    _cutoff = ref_date
    try:
        from datetime import datetime as _dtm
        from datetime import timedelta as _td
        if ref_date:
            _cutoff = (_dtm.strptime(ref_date[:10], "%Y-%m-%d") - _td(days=7)).strftime("%Y-%m-%d")
    except Exception:
        _cutoff = ref_date
    _recent = [r for r in ledger if r.get("date", "") >= _cutoff] if _cutoff else ledger
    _rn = len(_recent)
    def _rate7(cond):
        return sum(1 for r in _recent if cond(r)) / _rn if _rn else 0

    _parts = [f'''
  <div class="section-title" style="margin-top:8px">比分命中率（全量 {_n} 场 · 近7天 {_rn} 场）<span class="st-note">top1=精确比分；top8 仅表示实际比分落在候选池内，不等于"押中"</span></div>
  <div style="overflow-x:auto">
    <table class="edge-table">
      <tr><th>推荐档</th><th>全量命中</th><th>全量命中率</th><th>近7天命中</th><th>近7天命中率</th><th>说明</th></tr>
      <tr><td>主推 top1</td><td>{sum(1 for r in ledger if r.get('score_rank')==1)}</td><td style="font-weight:700">{_rate(lambda r: r.get('score_rank')==1)*100:.0f}%</td><td>{sum(1 for r in _recent if r.get('score_rank')==1)}</td><td>{_rate7(lambda r: r.get('score_rank')==1)*100:.0f}%</td><td style="color:var(--dim)">只押最可能比分</td></tr>
      <tr><td>主推 top3</td><td>{sum(1 for r in ledger if r.get('score_top3_hit'))}</td><td style="font-weight:700">{_rate(lambda r: r.get('score_top3_hit'))*100:.0f}%</td><td>{sum(1 for r in _recent if r.get('score_top3_hit'))}</td><td>{_rate7(lambda r: r.get('score_top3_hit'))*100:.0f}%</td><td style="color:var(--dim)">原主推 3 个</td></tr>
      <tr><td>主推 top5</td><td>{sum(1 for r in ledger if r.get('score_top5_hit'))}</td><td style="font-weight:700;color:var(--green)">{_rate(lambda r: r.get('score_top5_hit'))*100:.0f}%</td><td>{sum(1 for r in _recent if r.get('score_top5_hit'))}</td><td style="color:var(--green)">{_rate7(lambda r: r.get('score_top5_hit'))*100:.0f}%</td><td style="color:var(--dim)">当前主推 5 个</td></tr>
      <tr><td>候选 top8</td><td>{sum(1 for r in ledger if r.get('score_top8_hit'))}</td><td style="font-weight:700">{_rate(lambda r: r.get('score_top8_hit'))*100:.0f}%</td><td>{sum(1 for r in _recent if r.get('score_top8_hit'))}</td><td>{_rate7(lambda r: r.get('score_top8_hit'))*100:.0f}%</td><td style="color:var(--dim)">DJYY 完整候选列表</td></tr>
    </table>
  </div>''']

    _dj_items = [r for r in ledger if r.get('score_djyy_rank', -1) >= 0]
    _mc_items = [r for r in ledger if r.get('score_mc_rank', -1) >= 0]
    _src_rows = ""
    if _dj_items:
        _dh = sum(1 for r in _dj_items if 1 <= r.get('score_djyy_rank', 0) <= 5)
        _src_rows += f'<tr><td>DJYY 分析源</td><td>{_dh}/{len(_dj_items)}</td><td style="font-weight:700">{_dh/len(_dj_items)*100:.0f}%</td><td style="color:var(--dim)">分析文本提取的比分候选</td></tr>'
    if _mc_items:
        _mh = sum(1 for r in _mc_items if 1 <= r.get('score_mc_rank', 0) <= 5)
        _src_rows += f'<tr><td>MC 模拟源</td><td>{_mh}/{len(_mc_items)}</td><td style="font-weight:700">{_mh/len(_mc_items)*100:.0f}%</td><td style="color:var(--dim)">泊松蒙特卡洛模拟</td></tr>'
    if _src_rows:
        _parts.append(f'''
  <div class="section-title">比分候选来源对比（DJYY vs MC · 主推前5命中率）</div>
  <div style="overflow-x:auto">
    <table class="edge-table">
      <tr><th>来源</th><th>命中/场次</th><th>命中率</th><th>说明</th></tr>
      {_src_rows}
    </table>
  </div>''')

    _ms_items = [r for r in ledger if r.get('market_signal_hit') is not None]
    if _ms_items:
        _msh = sum(1 for r in _ms_items if r.get('market_signal_hit'))
        _msr = _msh / len(_ms_items)
        _ms_color = "var(--green)" if _msr >= 0.45 else ("var(--red)" if _msr <= 0.35 else "var(--amber)")
        _ms_verdict = ("≥基线(44%)，信号有预测力" if _msr >= 0.45
                       else ("显著低于基线，信号待观察" if _msr <= 0.35 else "与基线接近，继续累积样本"))
        _parts.append(f'''
  <div class="section-title">盘口信号命中率（压缩比资金流向）</div>
  <div style="overflow-x:auto">
    <table class="edge-table">
      <tr><th>信号</th><th>命中/场次</th><th>命中率</th><th>模型方向基线</th><th>判断</th></tr>
      <tr><td>欧赔压缩方向</td><td>{_msh}/{len(_ms_items)}</td><td style="font-weight:700;color:{_ms_color}">{_msr*100:.0f}%</td><td>{sum(1 for r in ledger if r.get('hit'))}/{_n} ({sum(1 for r in ledger if r.get('hit'))/_n*100:.0f}%)</td><td style="color:{_ms_color}">{_ms_verdict}</td></tr>
    </table>
  </div>''')

    return f'''
  <details class="deep-fold">
    <summary>
      <span class="deep-fold-title">比分命中率 · 候选来源 · 盘口信号</span>
      <span class="deep-fold-meta">全量累计 vs 近7天 · DJYY/MC 双源 · 资金流向信号验证</span>
      <span class="deep-fold-hint">点击展开 ▾</span>
    </summary>
    <div class="deep-fold-body">{"".join(_parts)}</div>
  </details>'''


def _weekly_backtest_section(wb: dict) -> str:
    """预测时点分桶 + Dixon-Coles 分层收缩挑战者对照"""
    _steps = (wb or {}).get("steps") or {}
    _parts = []
    _hor = _steps.get("horizon_eval") or {}
    _buckets = _hor.get("buckets") or []
    if _buckets:
        _bh = _hor.get("best_horizon") or ""
        _rows = ""
        for _b in _buckets:
            _n = _b.get("n", 0)
            _brier = _b.get("brier") or 0
            _hit = _b.get("hit_rate") or 0
            _ev = _b.get("total_ev") or 0
            _ev_c = "var(--green)" if _ev > 0 else ("var(--red)" if _ev < 0 else "var(--dim)")
            _rows += (f'<tr><td>{_b.get("label", _b.get("horizon", ""))}</td>'
                      f'<td>{_n}</td><td>{_brier:.4f}</td><td>{_hit*100:.1f}%</td>'
                      f'<td style="color:{_ev_c};font-weight:700">{_ev:+.2f}u</td></tr>')
        _parts.append(f'''
  <div class="section-title" style="margin-top:8px">预测时点分桶（提前多久预测最准）</div>
  <div class="note" style="margin-bottom:6px">按预测截点距开赛时长分桶评估。最佳时点: <b>{_bh or "待积累"}</b>。</div>
  <div style="overflow-x:auto"><table class="edge-table">
    <tr><th>时点</th><th>场次</th><th>Brier</th><th>命中率</th><th>总EV</th></tr>
    {_rows}
  </table></div>''')

    _sd = _steps.get("shrinkage_dc") or {}
    _n_ev = _sd.get("n_evaluated", 0)
    if _n_ev:
        _verdict = _sd.get("verdict", "hold")
        _v_color = "var(--amber)" if _verdict == "hold" else ("var(--green)" if _verdict == "promote" else "var(--red)")
        def _brier_row(_label, _key):
            _v = _sd.get(_key)
            if _v is None:
                return ""
            return f'<tr><td>{_label}</td><td style="font-weight:700">{_v:.4f}</td></tr>'
        _parts.append(f'''
  <div class="section-title">Dixon-Coles 分层收缩挑战者（vs 生产模型）</div>
  <div class="note" style="margin-bottom:6px">滚动拟合（只用评估日之前历史，防泄漏）对比 Brier，n={_n_ev} 场。Verdict: <b style="color:{_v_color}">{_verdict}</b>。</div>
  <div style="overflow-x:auto"><table class="edge-table">
    <tr><th>模型</th><th>Brier</th></tr>
    {_brier_row("shrinkage_dc（挑战者）", "shrinkage_dc_brier")}
    {_brier_row("生产 final（现役）", "final_brier")}
    {_brier_row("模型原始（未融合）", "model_raw_brier")}
    {_brier_row("市场基准（去水）", "market_brier")}
  </table></div>''')

    if not _parts:
        return ""
    return f'''
  <details class="deep-fold">
    <summary>
      <span class="deep-fold-title">预测时点分桶 · Dixon-Coles 挑战者</span>
      <span class="deep-fold-meta">提前多久预测最准 · 分层收缩模型 vs 生产模型</span>
      <span class="deep-fold-hint">点击展开 ▾</span>
    </summary>
    <div class="deep-fold-body">{"".join(_parts)}</div>
  </details>'''


def _render_track_record(state_dir: Path, web_dir: Path, asset_paths: dict[str, str] | None = None) -> str:
    """生成公开 Track Record 页（v2洁净口径优先 · 内联SVG曲线 · 预注册实验看板）"""
    ledger = []
    lp = state_dir / "review_ledger.jsonl"
    if lp.exists():
        for _line in lp.read_text(encoding="utf-8").strip().split("\n"):
            if _line.strip():
                try:
                    ledger.append(json.loads(_line))
                except Exception:
                    continue
    at = _load_json(state_dir / "accuracy_trend.json", {})
    wb = _load_json(state_dir / "weekly_backtest.json", {})
    ps = _load_json(state_dir / "parlay_settle.json", {})
    ut = _load_json(state_dir / "upgrade_tracker.json", {})

    n = len(ledger)
    hits = sum(1 for r in ledger if r.get("hit"))
    hit_rate = hits / n if n else 0
    draws_actual = sum(1 for r in ledger if r.get("actual_idx") == 1)
    draws_hit = sum(1 for r in ledger if r.get("hit") and r.get("actual_idx") == 1)

    from collections import defaultdict
    by_day = defaultdict(lambda: [0, 0])
    for r in ledger:
        by_day[r.get("date", "")][1] += 1
        if r.get("hit"):
            by_day[r.get("date", "")][0] += 1
    day_rows = ""
    for d in sorted(by_day.keys())[-14:]:
        h, t = by_day[d]
        _r = h / t if t else 0
        _c = "var(--green)" if _r >= 0.5 else ("var(--amber)" if _r >= 0.4 else "var(--red)")
        day_rows += f'<tr><td>{d}</td><td>{t}</td><td>{h}</td><td style="color:{_c};font-weight:700">{_r*100:.0f}%</td></tr>'

    by_league = defaultdict(lambda: [0, 0, 0])
    for r in ledger:
        lg = r.get("league") or "未知"
        by_league[lg][0] += 1
        if r.get("hit"):
            by_league[lg][1] += 1
        if r.get("actual_idx") == 1:
            by_league[lg][2] += 1
    lg_rows = ""
    for lg, (t, h, d) in sorted(by_league.items(), key=lambda x: -x[1][0]):
        if t < 5:
            continue
        _r = h / t
        _dr = d / t
        _c = "var(--green)" if _r >= 0.5 else ("var(--amber)" if _r >= 0.4 else "var(--red)")
        lg_rows += (f'<tr><td>{lg}</td><td>{t}</td>'
                    f'<td style="color:{_c};font-weight:700">{_r*100:.0f}%</td>'
                    f'<td>{_dr*100:.0f}%</td></tr>')

    _sd = wb.get("steps", {}).get("shrinkage_dc", {})
    _ov = at.get("overall", {})

    def _brier_cell(v):
        return f'<td style="font-weight:700">{v:.4f}</td>' if v is not None else "<td>—</td>"

    _ov_b = _ov.get("brier")
    _ov_m = _ov.get("brier_market")
    _ov_mdl = _ov.get("brier_model")
    _sd_b = _sd.get("shrinkage_dc_brier")
    _sd_f = _sd.get("final_brier")

    # v2-first KPI 口径
    _v2 = ut.get("v2_clean") or {}
    _v2_n = _v2.get("n") or 0
    _v2_hr = _v2.get("hit_rate")
    _v2_brier = _v2.get("brier")
    _pvm = ut.get("paired_vs_market") or {}
    _pvm_n = _pvm.get("n") or 0
    _pvm_v = _pvm.get("verdict") or ""
    _pvm_map = {"BEATING": ("优于市场", "green"), "LOSING": ("劣于市场", "red"),
                "TIED": ("与市场持平", "amber"), "WARMING_UP": ("样本预热", "")}
    _pvm_lbl, _pvm_cls = _pvm_map.get(_pvm_v, (_pvm_v or "待样本", ""))
    _r7 = at.get("rolling7") or {}
    _r7_hr = _r7.get("hit_rate", 0)
    _r7_n = _r7.get("n", 0)

    # 串关/波胆真实复盘（2026-08-13：Track Record 页补齐串关战绩）
    def _ps_stat_card(title, s):
        if not s or not s.get("n_tickets"):
            return ""
        hr = f"{s.get('hit_rate', 0):.0%}" if s.get("hit_rate") is not None else "—"
        roi = s.get("roi") or 0
        roi_c = "var(--green)" if roi > 0 else "var(--red)"
        by_type = ""
        if s.get("by_type"):
            by_type = " · ".join(
                f"{k} {v.get('n',0)}张中{v.get('won',0)} ROI {(v.get('roi') or 0):+.0%}"
                for k, v in s["by_type"].items()
            )
        extra_leg = ""
        if s.get("leg_hit_rate") is not None:
            extra_leg = f'<tr><td>单腿命中</td><td>{s["leg_hit_rate"]:.0%}（{s.get("n_legs_settled",0)} 腿）</td></tr>'
        return f"""
        <div class="card">
          <div class="section-title" style="margin-top:0">{title}</div>
          <table>
            <tr><th>指标</th><th>值</th></tr>
            <tr><td>出票 / 已结算</td><td>{s['n_tickets']} / {s.get('n_settled', s['n_tickets'])}</td></tr>
            <tr><td>命中</td><td>{s.get('n_won',0)} 张（命中率 {hr}）</td></tr>
            <tr><td>已出票投入</td><td>¥{s.get('stake_committed', s.get('stake',0)):.2f}</td></tr>
            <tr><td>已结算投入 / 回报</td><td>¥{s.get('stake',0):.2f} / ¥{s.get('return',0):.2f}</td></tr>
            <tr><td>ROI</td><td style="color:{roi_c};font-weight:700">{roi:+.1%}</td></tr>
            {extra_leg}
          </table>
          {f'<div class="note" style="margin-top:6px">{by_type}</div>' if by_type else ''}
        </div>"""

    _parlay_html = ""
    _parlay_robust_html = ""
    if ps:
        _pl = ps.get("parlay") or {}
        _sp = ps.get("score_parlay") or {}
        _cards = "".join(x for x in (_ps_stat_card("📋 胜平负串", _pl), _ps_stat_card("🎰 比分串（波胆）", _sp)) if x)
        if _cards:
            _verdict = ps.get("verdict", "")
            _verdict_html = f'<div class="note" style="margin-top:8px">{_verdict}</div>' if _verdict else ""
            _note_parts = []
            if _pl and _pl.get("n_tickets"):
                _pl_roi = _pl.get("roi")
                _pl_roi_txt = "—" if _pl_roi is None else f"{_pl_roi:+.0%}"
                _note_parts.append(
                    f"胜平负串 {_pl['n_tickets']}张/已结算{_pl.get('n_settled', 0)} · ROI {_pl_roi_txt}"
                )
            if _sp and _sp.get("n_tickets"):
                _sp_roi = _sp.get("roi")
                _sp_roi_txt = "—" if _sp_roi is None else f"{_sp_roi:+.0%}"
                _note_parts.append(
                    f"比分串 {_sp['n_tickets']}张/已结算{_sp.get('n_settled', 0)} · ROI {_sp_roi_txt}"
                )
            try:
                _oos = None
                try:
                    _oos = json.loads((_root() / "data" / "state" / "parlay_walkforward.json").read_text(encoding="utf-8"))
                except Exception:
                    _oos = None
                _parlay_robust_html = render_parlay_robustness_html(
                    robust_parlay_stats(((ps.get("tickets") or {}).get("parlay") or [])),
                    oos=_oos,
                    latest_date=max((r.get("date") or "" for r in ledger), default=""),
                )
            except Exception as _e:
                print(f"[build_site] ⚠ 串关稳健性统计跳过: {_e}")
                _parlay_robust_html = ""
            _settle_note = "历史真实出票（非回测）：" + "；".join(_note_parts) + "。比分串当前<b>已停止出票</b>（<code>exact_score_parlay.enabled=false</code>，历史 0 命中仅作记录；最后一张票 2026-11-28）。"
            _parlay_html = f'''
  <div class="section-title">串关 / 波胆真实复盘（历史累计 · 非回测）</div>
  <div style="padding:6px 2px 10px;font-size:0.68rem;color:var(--dim)">{_settle_note}</div>
  <div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(240px,1fr));gap:12px">
    {_cards}
  </div>
  {_verdict_html}
  {_parlay_robust_html}'''

    # 校准可靠性（2026-08-16 新增；2026-12-01 升级为表格 + 内联 SVG 可靠性校准曲线）
    _rel_html = ""
    _rel_svg_html = ""
    try:
        import numpy as np
        from engine.prediction.reliability_curve import compute_outcome_reliability
        from engine.integrity.quarantine import clean_records

        _rel_recs = [r for r in clean_records(ledger) if r.get("final_prob") and r.get("actual_idx") is not None]
        if _rel_recs:
            _probs = np.array([r["final_prob"] for r in _rel_recs])
            _actuals = np.array([r["actual_idx"] for r in _rel_recs], dtype=int)
            _reports = compute_outcome_reliability(_probs, _actuals, n_bins=10)
            _rel_svg_html = render_reliability_curve_svg(_reports)
            _rel_rows = ""
            for _label, _rep in _reports.items():
                if not _rep.bins:
                    continue
                _rel_rows += (
                    f"<tr><td>{_label}</td><td>{_rep.ece:.4f}</td><td>{_rep.mce:.4f}</td>"
                    f"<td>{_rep.n_samples}</td><td>{_rep.well_calibrated_ratio:.0%}</td></tr>"
                )
            if _rel_rows:
                _rel_html = f'''
  <div class="section-title">校准可靠性（ECE / MCE，越低越好）</div>
  <div class="card"><table>
    <tr><th>结果类</th><th>ECE</th><th>MCE</th><th>样本</th><th>良好校准箱占比</th></tr>
    {_rel_rows}
  </table></div>'''
    except Exception:
        _rel_html = ""
        _rel_svg_html = ""

    _cum_brier_svg_html = render_track_cumulative_brier_svg(ledger)
    _exp_board_html = render_experiments_board_html(_root())

    # 数据覆盖率（全量预测关键字段，2026-08-16 新增）
    _coverage_html = ""
    try:
        _daily_root = state_dir.parent / "daily"
        _fields = ("crs_odds", "ttg_odds", "hafu_odds", "handicap", "market_fair", "sina_odds")
        _total = 0
        _covered = {f: 0 for f in _fields}
        for _pf in sorted(_daily_root.glob("*/predictions.json")):
            try:
                _preds = json.loads(_pf.read_text(encoding="utf-8"))
            except Exception:
                continue
            if isinstance(_preds, dict):
                _preds = _preds.get("predictions", [])
            for _pred in _preds or []:
                _total += 1
                for _f in _fields:
                    _v = _pred.get(_f)
                    if _f == "handicap":
                        _ok = _v is not None
                    elif _f == "market_fair":
                        _ok = _v not in (None, [])
                    else:
                        _ok = _v not in (None, {})
                    if _ok:
                        _covered[_f] += 1
        if _total:
            _labels = {
                "crs_odds": "波胆赔率", "ttg_odds": "总进球赔率", "hafu_odds": "半全场赔率",
                "handicap": "让球", "market_fair": "市场去水", "sina_odds": "新浪赔率",
            }
            _cov_rows = "".join(
                f"<tr><td>{_labels[_f]}</td><td>{_covered[_f]}/{_total}</td>"
                f"<td>{_covered[_f] / _total:.0%}</td></tr>"
                for _f in _fields
            )
            _coverage_html = f'''
  <div class="section-title">数据覆盖率（全量预测）</div>
  <div class="card"><table>
    <tr><th>字段</th><th>覆盖</th><th>覆盖率</th></tr>
    {_cov_rows}
  </table></div>'''
    except Exception:
        _coverage_html = ""

    _ev_report = _load_json(state_dir / "ev_report.json", {})
    _ev_html = _ev_section(_ev_report) if _ev_report else ""

    _dr = at.get("date_range") or []
    if isinstance(_dr, list) and len(_dr) >= 2:
        _dr_text = f"{_dr[0]} ~ {_dr[-1]}"
    else:
        _dr_text = str(_dr or "")

    _ref_date = ""
    if ledger:
        _ref_date = max((r.get("date") or "" for r in ledger), default="")
    elif isinstance(_dr, list) and _dr:
        _ref_date = str(_dr[-1])

    _evo_html = _evo_dashboard(state_dir=state_dir)
    try:
        _e16_html = render_e16_line(
            e16_status(ledger, str(_root() / "data" / "daily" / "*" / "news.json"), _ref_date)
        )
        _hit_layers_html = render_hit_layers_html(ledger, _ref_date, extra_html=_e16_html)
    except Exception as _e:
        print(f"[build_site] ⚠ 命中率分层跳过: {_e}")
        _hit_layers_html = ""
    if _evo_html:
        _evo_html = (
            '<details class="deep-fold"><summary>'
            '<span class="deep-fold-title">🧬 进化诊断（校准层/LGBM/升级效果）</span>'
            '<span class="deep-fold-meta">截至当前四项均未改变线上预测 · 仅作诊断</span>'
            '<span class="deep-fold-hint">点击展开 ▾</span></summary>'
            f'<div class="deep-fold-body">{_evo_html}</div></details>'
        )
    _trend_html = _accuracy_trend_section(at)
    if not _trend_html and day_rows:
        _trend_html = f'''
  <div class="section-title">每日命中率（近14天）</div>
  <div class="card tabular" style="overflow-x:auto"><table>
    <tr><th>日期</th><th>场次</th><th>命中</th><th>命中率</th></tr>
    {day_rows}
  </table></div>'''
    _layers_html = _league_layers_section(state_dir, fallback_rows=lg_rows)
    _hcr_html = _hcr_section(state_dir)
    _score_html = _score_and_signal_section(ledger, _ref_date)
    _wb_html = _weekly_backtest_section(wb)

    _lm_path = state_dir.parent / "league_matrix.json"
    _lm = _load_league_matrix(_lm_path) if _lm_path.exists() else {}
    _lm_html = ""
    if _lm and _lm.get("leagues"):
        _lm_inner = _league_matrix_section(_lm, [], ref_date=_ref_date, embedded=True)
        _lm_html = "" if not _lm_inner else f'''
  <details class="deep-fold">
    <summary>
      <span class="deep-fold-title">联赛矩阵（DJYY 参考数据 · {len(_lm.get("leagues", []))} 联赛）</span>
      <span class="deep-fold-meta">场均进球 / xG / BTTS / 胜平负分布</span>
      <span class="deep-fold-hint">点击展开 ▾</span>
    </summary>
    <div class="deep-fold-body">{_lm_inner}</div>
  </details>'''

    _pvm_row = ""
    if _pvm_n:
        _pvm_d = _pvm.get("delta_brier")
        _pvm_d_txt = f"{_pvm_d:+.4f}" if _pvm_d is not None else "—"
        _pvm_row = (
            f'<tr><td><b>v2 final（配对同样本 n={_pvm_n}）</b></td>'
            f'{_brier_cell(_pvm.get("brier_final"))}</tr>'
            f'<tr><td><b>市场去水基准（配对同样本 n={_pvm_n}）</b></td>'
            f'<td style="font-weight:700">{_pvm.get("brier_market"):.4f} '
            f'<span style="font-size:0.74rem;color:var(--dim)">(Δ={_pvm_d_txt} · t={_pvm.get("t", 0):+.2f})</span></td></tr>'
            if _pvm.get("brier_market") is not None else ""
        )

    if asset_paths and asset_paths.get("track_css"):
        _tr_style_head = f'<style>{THEME_TOKENS_CSS}</style>\n<link rel="stylesheet" href="{asset_paths["track_css"]}">'
    else:
        _tr_style_head = f'<style>\n{THEME_TOKENS_CSS}\n{TRACK_RECORD_STYLES_CSS}\n</style>'

    if asset_paths and asset_paths.get("track_js"):
        _tr_script_tail = f'<script defer src="{asset_paths["track_js"]}"></script>'
    else:
        _tr_script_tail = f'<script>\n{TRACK_RECORD_JS}\n</script>'

    _tr_charts_block = ""
    if _cum_brier_svg_html or _rel_svg_html:
        _tr_charts_block = f'''
    <div class="section-title">量化表现与校准曲线<span class="st-note">纯静态内联 SVG · 实时同步洁净账本</span></div>
    <div class="two-col">
      <div>{_cum_brier_svg_html}</div>
      <div>{_rel_svg_html}</div>
    </div>'''

    html = f'''<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Track Record · 足球预测</title>
{_tr_style_head}
</head><body>
<div class="page">
  <div class="topbar">
    <div class="brand">
      <h1>Track Record</h1>
      <span class="sub">截至 {_dr_text or '最新'} · 更新 {at.get("generated_at", "")[:16]}</span>
    </div>
    <div class="seg-tabs">
      <button class="page-tab-btn active" data-panel="tr-overview">核心战绩</button>
      <button class="page-tab-btn" data-panel="tr-betting">联赛与投注</button>
      <button class="page-tab-btn" data-panel="tr-diagnostics">模型诊断</button>
    </div>
    <div class="topbar-right">
      <button type="button" id="theme-toggle" class="icon-btn" title="切换亮色/暗黑终端主题">☾ 暗黑</button>
      <a href="index.html" class="nav-link">← 今日预测</a>
    </div>
  </div>

  <div class="summary-strip">
    <div class="sum-cell"><div class="sum-label">v2 洁净场次</div><div class="sum-val blue">{_v2_n or '—'}</div><div class="sum-sub">主口径 chain=v2</div></div>
    <div class="sum-cell"><div class="sum-label">v2 方向命中率</div><div class="sum-val {'green' if (_v2_hr or 0)>=0.5 else ('amber' if (_v2_hr or 0)>=0.4 else 'red')}">{f'{_v2_hr*100:.1f}%' if _v2_hr is not None else '—'}</div><div class="sum-sub">{f'Brier {_v2_brier:.4f}' if _v2_brier is not None else '等待样本'}</div></div>
    <div class="sum-cell"><div class="sum-label">v2 vs 市场 (配对)</div><div class="sum-val {_pvm_cls}">{_pvm_lbl}</div><div class="sum-sub">{f'Δ{_pvm.get("delta_brier",0):+.4f} · t={_pvm.get("t",0):+.2f} · n={_pvm_n}' if _pvm_n else '待配对样本'}</div></div>
    <div class="sum-cell"><div class="sum-label">近7天命中率</div><div class="sum-val {'green' if _r7_hr>=0.5 else 'amber'}">{_r7_hr*100:.0f}%</div><div class="sum-sub">近7天 n={_r7_n}</div></div>
    <div class="sum-cell"><div class="sum-label">全量复盘 (含legacy)</div><div class="sum-val">{n}</div><div class="sum-sub">命中 {hit_rate*100:.1f}% · 平局 {draws_actual} ({draws_hit}中)</div></div>
  </div>

  <div class="page-tab-panel active" id="tr-overview">
    {_hit_layers_html}
    {_evo_html}
    {_tr_charts_block}
    <div class="two-col" style="margin-top:14px">
      <div>
        <div class="section-title">概率质量（Brier 越低越好）<span class="st-note">看同样本配对</span></div>
        <div class="card"><table>
          <tr><th>口径</th><th>Brier</th></tr>
          {_pvm_row}
          <tr><td>融合 final（全量生产）</td>{_brier_cell(_ov_b or _sd_f)}</tr>
          <tr><td>市场基准（全量去水）</td>{_brier_cell(_ov_m)}</tr>
          <tr><td>模型原始（全量未融合）</td>{_brier_cell(_ov_mdl)}</tr>
          <tr><td>shrinkage_dc（挑战者）</td>{_brier_cell(_sd_b)}</tr>
        </table></div>
      </div>
      <div>
        {_rel_html}
      </div>
    </div>
    {_trend_html}
  </div>

  <div class="page-tab-panel" id="tr-betting">
    <div class="tr-filter-row">
      <input type="search" id="tr-league-search" class="tr-search" placeholder="筛选联赛 / 赔率层关键词...">
    </div>
    {_parlay_html}
    {_ev_html}
    {_layers_html}
  </div>

  <div class="page-tab-panel" id="tr-diagnostics">
    {_exp_board_html}
    {_coverage_html}
    {_hcr_html}
    {_score_html}
    {_wb_html}
    {_lm_html}
    <div class="section-title">方法论</div>
    <div class="card" style="font-size:0.78rem;color:var(--text-secondary)">
      {_pipeline_desc()}（DJYY 置信&lt;0.5 不参与、与市场分歧减半）。
      融合链每一步均为 config 开关，由消融回放（scripts/ablation_replay.py）对已结算账本
      配对验证后裁决去留；校准层自进化带显著性护栏（docs/UPGRADE2_20260829.md）。
      <div class="note">全程 GitHub Actions 自动运行，零人工干预。历史胜平负概率与结算结果全部可核查（review_ledger.jsonl，{n}+ 场）。</div>
    </div>
  </div>

  <div class="footer">
    竞彩足球概率分析系统 · 数据源：体彩官方/新浪/500万/DJYY · 仅供研究，理性购彩 ·
    <a href="https://github.com/wlrwx/football-engine">源代码</a>
    <div style="margin-top:4px;font-size:0.68rem;color:var(--dim);font-variant-numeric:tabular-nums;">构建版本 {_site_build_stamp()} (北京时间)</div>
  </div>
</div>
{_tr_script_tail}
</body></html>'''
    out = web_dir / "track-record.html"
    out.write_text("\n".join(line.rstrip() for line in html.split("\n")), encoding="utf-8")
    return out.name


def _recent_cell(r):
    """近期窗口列：最近5场命中（2026-08-06）"""
    n = r.get("recent_n", 0)
    if not n:
        return '<td style="color:var(--dim)">—</td>'
    rate = r.get("recent_hit_rate", 0)
    color = "var(--green)" if rate >= 0.6 else ("var(--amber)" if rate >= 0.4 else "var(--red)")
    return (f'<td style="color:{color}">近{n}场 {r.get("recent_hits", 0)}中 ({rate*100:.0f}%)'
            f'<br><span style="font-size:0.62rem;color:var(--dim)">近ROI {r.get("recent_roi", 0)*100:+.0f}%</span></td>')


def _recent10_cell(r):
    """近期10场窗口列（2026-08-13 新增：三窗口对照，中期趋势）"""
    n = r.get("recent10_n", 0)
    if not n:
        return '<td style="color:var(--dim)">—</td>'
    rate = r.get("recent10_hit_rate", 0)
    color = "var(--green)" if rate >= 0.55 else ("var(--amber)" if rate >= 0.4 else "var(--red)")
    return (f'<td style="color:{color}">近{n}场 {r.get("recent10_hits", 0)}中 ({rate*100:.0f}%)'
            f'<br><span style="font-size:0.62rem;color:var(--dim)">近ROI {r.get("recent10_roi", 0)*100:+.0f}%</span></td>')


def _verdict_cell(r):
    """联赛判断列渲染（2026-08-06 增加回暖解禁态）"""
    v = r.get("verdict", "观望")
    if v == "价值区":
        return '<td style="color:var(--green);font-weight:700">✅ 价值区</td>'
    if v == "送钱区":
        return '<td style="color:var(--red);font-weight:700">🚫 送钱区·禁投</td>'
    if v == "回暖解禁":
        return ('<td style="color:#b45309;font-weight:700" title="累计口径送钱区，但近5场命中≥60% 且近10场≥50%，已自动解除禁投（双窗口判定，2026-08-13）">'
                '✅ 回暖解禁·观察</td>')
    if v == "谨慎":
        return '<td style="color:var(--amber)">⚠️ 谨慎</td>'
    return '<td style="color:var(--dim)">👀 观望</td>'


def _load_league_matrix(path):
    """加载 DJYY 联赛矩阵数据"""
    import json
    try:
        if path.exists():
            return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        pass
    return {"leagues": []}


def _league_matrix_section(league_matrix, predictions, ref_date=None, embedded=False):
    """联赛矩阵面板：展示联赛统计数据，带静态快照过期检测"""
    if not league_matrix or not league_matrix.get("leagues"):
        return ""

    leagues = league_matrix["leagues"]
    predicted_leagues = set()
    # 联赛名称映射（竞彩名称 → DJYY 矩阵名称）
    name_map = {
        "K1联赛": "韩K联", "韩K联": "韩K联",
        "巴甲": "巴西甲", "巴西甲": "巴西甲",
        "K联赛": "韩K联",
    }
    for p in predictions or []:
        comp = p.get("competition", "")
        if comp:
            predicted_leagues.add(comp)
            mapped = name_map.get(comp, comp)
            if mapped != comp:
                predicted_leagues.add(mapped)

    sorted_leagues = sorted(leagues, key=lambda x: -x.get("avg_goals", 0))

    rows = ""
    for lg in sorted_leagues:
        name = lg["name_zh"]
        is_active = name in predicted_leagues
        row_cls = "active" if is_active else ""
        cat = lg.get("category", "other")
        cat_label = {"tier1": "顶级", "tier2": "次级", "world": "全球", "other": "其他"}.get(cat, cat)
        cat_cls = cat

        rows += '<tr class="lm-row ' + row_cls + '">'
        rows += '<td><span class="lm-cat lm-cat-' + cat_cls + '">' + cat_label + '</span></td>'
        rows += '<td class="lm-name">' + name + '</td>'
        rows += '<td class="lm-num">' + str(lg.get("matches", 0)) + '</td>'
        rows += '<td class="lm-num">' + f'{lg.get("avg_goals", 0):.1f}' + '</td>'
        rows += '<td class="lm-num">' + f'{lg.get("avg_xg", 0):.2f}' + '</td>'
        rows += '<td class="lm-pct">' + f'{lg.get("btts_pct", 0):.0f}%' + '</td>'
        rows += '<td class="lm-pct">' + f'{lg.get("home_win_pct", 0):.0f}%' + '</td>'
        rows += '<td class="lm-pct">' + f'{lg.get("draw_pct", 0):.0f}%' + '</td>'
        rows += '<td class="lm-pct">' + f'{lg.get("away_win_pct", 0):.0f}%' + '</td>'
        rows += '<td class="lm-pct">' + f'{lg.get("clean_sheet_pct", 0):.0f}%' + '</td>'
        rows += '<td class="lm-num">' + f'{lg.get("avg_corners", 0):.1f}' + '</td>'
        rows += '<td class="lm-num">' + f'{lg.get("avg_yellow", 0):.1f}' + '</td>'
        rows += '</tr>'

    # 补充 DJYY 矩阵中缺失的联赛（杯赛/国际赛事等）
    matrix_names = {lg["name_zh"] for lg in sorted_leagues}
    missing_comps = set()
    for p in predictions or []:
        comp = p.get("competition", "")
        if comp and comp not in matrix_names and name_map.get(comp, comp) not in matrix_names:
            missing_comps.add(comp)

    if missing_comps:
        for comp in sorted(missing_comps):
            rows += '<tr class="lm-row active">'
            rows += '<td><span class="lm-cat lm-cat-cup">杯赛</span></td>'
            rows += '<td class="lm-name">' + comp + '</td>'
            rows += '<td class="lm-num" style="color:var(--dim)">—</td>'
            rows += '<td class="lm-num" style="color:var(--dim)">—</td>'
            rows += '<td class="lm-num" style="color:var(--dim)">—</td>'
            rows += '<td class="lm-pct" style="color:var(--dim)">—</td>'
            rows += '<td class="lm-pct" style="color:var(--dim)">—</td>'
            rows += '<td class="lm-pct" style="color:var(--dim)">—</td>'
            rows += '<td class="lm-pct" style="color:var(--dim)">—</td>'
            rows += '<td class="lm-pct" style="color:var(--dim)">—</td>'
            rows += '<td class="lm-num" style="color:var(--dim)">—</td>'
            rows += '<td class="lm-num" style="color:var(--dim)">—</td>'
            rows += '</tr>'

    gen_time = (league_matrix.get("generated_at") or "")[:10]
    age_days = None
    if gen_time:
        try:
            from datetime import datetime as _dtm
            _gen_dt = _dtm.strptime(gen_time, "%Y-%m-%d").date()
            _ref_dt = _dtm.strptime(ref_date[:10], "%Y-%m-%d").date() if ref_date else _dtm.now().date()
            age_days = (_ref_dt - _gen_dt).days
        except Exception:
            age_days = None

    # 超过 30 天的静态快照直接不展示（数据源恢复、快照更新后自动重新出现）；7~30 天仅提示过期。
    if age_days is not None and age_days > 30:
        return ""
    is_stale = age_days is not None and age_days > 7
    if is_stale:
        freshness_html = f'<div class="stale-warn">⚠ 快照停留在 {gen_time}（已过期 {age_days} 天，非实时）</div>'
        sync_label = f'⚠ 快照停留在 {gen_time}（已过期 {age_days} 天）'
    else:
        freshness_html = ''
        sync_label = f'⚡ 数据来自 DJYY（{gen_time or "最新"}）'

    active_count = sum(1 for lg in sorted_leagues if lg["name_zh"] in predicted_leagues)
    active_count += len(missing_comps)

    # 今日赛事提醒横幅
    alert_html = freshness_html
    if active_count > 0:
        _src_tag = sync_label if is_stale else f'数据源: DJYY · {gen_time or "最新"}'
        alert_html += (
            '<div style="display:flex;align-items:center;gap:8px;padding:10px 14px;margin:0 0 2px;'
            'background:linear-gradient(135deg,rgba(34,197,94,0.12),rgba(6,182,212,0.08));'
            'border:1px solid rgba(34,197,94,0.25);border-radius:var(--radius-sm);font-size:0.78rem">'
            '<span style="display:inline-flex;align-items:center;gap:4px;font-weight:800;color:var(--green)">'
            '<span style="display:inline-block;width:8px;height:8px;border-radius:50%;background:var(--green);'
            'animation:pulse 2s infinite"></span>'
            '今日赛事</span>'
            '<span style="color:var(--text-secondary)">' + str(active_count) + ' 个联赛有比赛</span>'
            f'<span style="font-size:0.62rem;color:var(--dim);margin-left:auto">{_src_tag}</span>'
            '</div>'
        )

    table_block = (
        '<div class="lm-wrap"><table class="lm-table">'
        + '<thead><tr><th>级别</th><th>联赛</th><th>场次</th><th>场均进球</th><th>场均xG</th>'
        + '<th>BTTS</th><th>主胜</th><th>平局</th><th>客胜</th><th>零封</th>'
        + '<th>角球</th><th>黄牌</th></tr></thead>'
        + '<tbody>' + rows + '</tbody></table></div>'
        + '<div style="padding:8px 12px;font-size:0.62rem;color:var(--dim);display:flex;gap:12px;flex-wrap:wrap">'
        + '<span>数据来源: <a href="https://djyylive.com" style="color:var(--blue)">DJYY</a></span>'
        + ('<span>&#x25cf; <span style="color:var(--green)">高亮行</span> = 当天有预测的联赛</span>' if active_count > 0 else '')
        + '<span>BTTS = 双方进球率</span>'
        + f'<span>{sync_label}</span></div>'
    )
    if embedded:
        return alert_html + f'<div id="league-matrix">{table_block}</div>'

    return (
        '<div class="section-title" onclick="document.getElementById(\'league-matrix\').classList.toggle(\'collapsed\')" style="cursor:pointer">'
        + '联赛矩阵 &middot; ' + str(len(leagues) + len(missing_comps)) + ' 联赛/杯赛 &middot; ' + gen_time
        + ' <span style="font-size:0.65rem;color:var(--dim)">&#9654; 点击展开</span></div>'
        + alert_html
        + '<div id="league-matrix" class="collapsed">' + table_block + '</div>'
    )


def _ev_section(ev_report):
    """EV 价值区报告：全量已结算预测按赔率区间×联赛分层的 ROI"""
    if not ev_report or not ev_report.get("total"):
        return ""
    t = ev_report["total"]
    layers = ev_report.get("layers", {})
    leagues = ev_report.get("leagues", {})
    takeaways = ev_report.get("takeaways", [])

    def _cls(roi):
        return "green" if roi > 0 else ("red" if roi < -0.10 else "amber")

    rows = "".join(
        f"<tr><td>{k}</td><td>{v['n']}</td><td>{v['hit_rate']*100:.1f}%</td>"
        f"<td class='{_cls(v['roi'])}'>{v['roi']*100:+.1f}%</td>"
        f"<td class='{_cls(v['roi'])}'>{v['verdict']}</td></tr>"
        for k, v in layers.items()
    )
    lg_rows = "".join(
        f"<tr><td>{k}</td><td>{v['n']}</td><td>{v['hit_rate']*100:.1f}%</td>"
        f"<td class='{_cls(v['roi'])}'>{v['roi']*100:+.1f}%</td></tr>"
        for k, v in leagues.items()
    )
    tk = "".join(f"<li style='color:var(--text-secondary);font-size:0.82rem;margin:3px 0;'>{x}</li>" for x in takeaways)

    return f"""
  <div class="section-title">🎯 EV 价值区报告（全量复盘）</div>
  <div class="card" style="padding:20px;margin-bottom:14px;">
    <div style="display:flex;gap:24px;flex-wrap:wrap;margin-bottom:16px;">
      <div class="stat"><div class="label">已结算场次</div><div class="value">{t['n']}</div></div>
      <div class="stat"><div class="label">方向命中率</div><div class="value">{t['hit_rate']*100:.1f}%</div></div>
      <div class="stat"><div class="label">整体 ROI（每场押1单位）</div><div class="value {_cls(t['roi'])}">{t['roi']*100:+.1f}%</div></div>
    </div>
    <ul style="padding-left:18px;margin-bottom:16px;">{tk}</ul>
    <div class="ev-grid">
      <div class="ev-table-wrap">
        <div style="font-weight:700;font-size:0.85rem;margin-bottom:8px;color:var(--text);">按赔率区间（押注结构诊断）</div>
        <table class="data-table" style="width:100%;font-size:0.82rem;">
          <tr><th>区间</th><th>场数</th><th>命中率</th><th>ROI</th><th>判读</th></tr>
          {rows}
        </table>
      </div>
      <div class="ev-table-wrap">
        <div style="font-weight:700;font-size:0.85rem;margin-bottom:8px;color:var(--text);">按联赛（≥3场）</div>
        <table class="data-table" style="width:100%;font-size:0.82rem;">
          <tr><th>联赛</th><th>场数</th><th>命中率</th><th>ROI</th></tr>
          {lg_rows}
        </table>
      </div>
    </div>
  </div>
"""


def _evo_dashboard(evo=None, state_dir=None):
    """🧬 进化仪表盘（2026-08-30）：系统自进化的四个状态面统一上页面。"""
    if evo is None:
        if state_dir is not None:
            _sd = Path(state_dir)
            evo = {
                "tracker": _load_json(_sd / "upgrade_tracker.json", None),
                "edge": _load_json(_sd / "edge_calibration.json", None),
                "calib": _load_json(_sd / "calibration_status.json", None),
                "lgbm": _load_json(_sd / "lgbm_status.json", None),
            }
        else:
            evo = _evo_state()
    cards = []

    tr = evo.get("tracker")
    if tr:
        verdict = tr.get("verdict", "WARMING_UP")
        v2 = tr.get("v2_clean") or {}
        base = tr.get("baseline_pre_upgrade") or {}
        v_map = {"IMPROVED": ("修复生效", "var(--green)"), "REGRESSED": ("效果退化", "var(--red)"),
                 "NEUTRAL": ("效果中性", "var(--amber)"), "WARMING_UP": ("样本预热中", "var(--dim)"),
                 "WAITING_DATA": ("等待数据", "var(--dim)")}
        label, color = v_map.get(verdict, (verdict, "var(--dim)"))
        _detail = ""
        if v2 and v2.get("n"):
            _detail = f"洁净组 n={v2['n']} · Brier {v2.get('brier', 0):.4f} / 命中 {v2.get('hit_rate', 0)*100:.1f}%"
            if base and base.get("brier"):
                _detail += f" · 基线 {base['brier']:.4f}"
        pvm = tr.get("paired_vs_market") or {}
        if pvm.get("n", 0) >= 2:
            m_map = {"BEATING": ("优于市场", "var(--green)"),
                     "LOSING": ("劣于市场", "var(--red)"),
                     "TIED": ("与市场持平", "var(--amber)"),
                     "WARMING_UP": ("与市场持平(样本少)", "var(--dim)"),
                     "NO_DATA": ("无市场对照", "var(--dim)")}
            m_label, m_color = m_map.get(pvm.get("verdict"),
                                          (pvm.get("verdict", "-"), "var(--dim)"))
            _detail += (f"<br><span style='color:{m_color}'>vs 市场 "
                        f"{m_label}</span>"
                        f"（Δ{pvm.get('delta_brier', 0):+.4f} · t={pvm.get('t', 0):+.2f}"
                        f" · n={pvm.get('n')}）")
        ew = tr.get("effective_fusion_weights") or {}
        if ew.get("effective"):
            e = ew["effective"]
            raw = ew.get("raw") or {}
            dj_rate = ew.get("djyy_hit_rate")
            if e.get("djyy"):
                _w_line = (f"有效权重 model {e['model']*100:.1f}% / market {e['market']*100:.1f}%"
                           f" / djyy {e['djyy']*100:.1f}%")
            elif raw.get("djyy") and dj_rate is not None:
                _w_line = (f"DJYY 覆盖 {dj_rate*100:.1f}% · 命中时 "
                           f"{raw.get('model', 0)*100:.0f}/{raw.get('market', 0)*100:.0f}/{raw.get('djyy', 0)*100:.0f}"
                           f" · 缺失时 {e['model']*100:.1f}/{e['market']*100:.1f}")
            else:
                _w_line = f"有效权重 model {e['model']*100:.1f}% / market {e['market']*100:.1f}%（DJYY未启用）"
            _detail += f"<br><span style='color:var(--dim)'>{_w_line}</span>"
        cards.append('<div class="evo-card"><div class="evo-title">升级效果（Q1·vs 旧链，不代表有 edge）</div>'
                     f'<div class="evo-verdict" style="color:{color}">{label}</div>'
                     f'<div class="evo-detail">{_detail or "chain=v2 样本随结算累积"}</div></div>')

    eg = evo.get("edge")
    if eg and eg.get("edge_buckets"):
        _rows = "".join(
            f'<span class="evo-chip">{b["bucket"]}: '
            f'<b style="color:{"var(--green)" if b.get("roi_proxy", 0) > 0 else "var(--red)"}">{b.get("roi_proxy", 0)*100:+.0f}%</b>'
            f'<i>(n={b["n"]})</i></span>'
            for b in eg["edge_buckets"] if b.get("n"))
        cards.append('<div class="evo-card"><div class="evo-title">EV 校准体检（价值幻觉监控）</div>'
                     f'<div class="evo-detail">实际ROI代理 vs 声称edge: {_rows}</div></div>')

    cb = evo.get("calib")
    if cb:
        _c_color = "var(--green)" if cb.get("enabled") else "var(--dim)"
        _c_label = "已启用" if cb.get("enabled") else "待样本"
        cards.append('<div class="evo-card"><div class="evo-title">校准层自进化</div>'
                     f'<div class="evo-verdict" style="color:{_c_color}">{_c_label}</div>'
                     f'<div class="evo-detail">洁净样本 {cb.get("clean_n", 0)} · {str(cb.get("reason", ""))[:60]}</div></div>')

    lb = evo.get("lgbm")
    if lb:
        _l_color = "var(--green)" if lb.get("ready") else "var(--dim)"
        if lb.get("ready"):
            _l_label = "可评估启用"
        elif lb.get("trained"):
            _l_label = "已训练·未达标"
        else:
            _l_label = "待样本"
        if lb.get("trained") and lb.get("holdout_n"):
            _d_v2 = lb.get("delta_vs_fusion_v2")
            _d_txt = f" · Δvs融合 {_d_v2:+.4f}" if _d_v2 is not None else ""
            _lb_detail = (f"可用 {lb.get('usable_rows', 0)} 条 · holdout n={lb.get('holdout_n')}{_d_txt}"
                          f" · {str(lb.get('reason', ''))[:60]}")
        else:
            _lb_detail = f"可用 {lb.get('usable_rows', 0)} 条 / 门槛 500 · {str(lb.get('reason', ''))[:60]}"
        cards.append('<div class="evo-card"><div class="evo-title">LGBM 影子</div>'
                     f'<div class="evo-verdict" style="color:{_l_color}">{_l_label}</div>'
                     f'<div class="evo-detail">{_lb_detail}</div></div>')

    if not cards:
        return ""
    return f'''
  <div class="section-title">🧬 进化仪表盘<span class="st-note">系统自进化四状态 · 每次结算自动更新 · 判定口径见 docs/UPGRADE2_20260829.md</span></div>
  <div class="evo-grid">{''.join(cards)}</div>'''
