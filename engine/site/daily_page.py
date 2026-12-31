"""单日页面整页渲染（拼装各分区）。"""
from __future__ import annotations

import json
from html import escape as _esc
from engine.site import DAILY_STYLES_CSS, THEME_TOKENS_CSS, WORKBENCH_JS
from engine.site.common import _breaker_tier, _extract_fixture, _health_badge, _is_value, _jc_no, _pipeline_desc, _root, _settle_index, _site_build_stamp, _slug
from engine.site.home_sections import _battle_board, _news_section, _results_section, _sporttery_focus_bar, _system_panel, _ticket_section
from engine.site.match_card import _match_card
from engine.site.match_view import _best_match_ev, _collect_match_risks, _market_follow_summary
from engine.site.parlay_section import _parlay_section, _parlay_settle_section, _score_parlay_section


def _load_njstats_intel_map(today: str) -> dict[str, dict]:
    """读取当日鸟叫整站只读情报快照（data/daily/<date>/njstats_intel.json），异常返回空字典。"""
    f = _root() / "data" / "daily" / today / "njstats_intel.json"
    try:
        data = json.loads(f.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    by_mid = data.get("by_match_id") if isinstance(data, dict) else None
    return by_mid if isinstance(by_mid, dict) else {}


def _render_html(today, predictions, bundle, ticket, breaker, health, results=None, results_preds=None, all_dates=None, review_ledger=None, asset_paths=None):
    # 计算摘要
    # 三票方案中的场次 = 真正的价值投注
    value_matches = set()
    for it in ticket.get("stable", []) + ticket.get("value", []):
        value_matches.add(it.get("match", ""))
    value_bets = [p for p in predictions if _is_value(p, value_matches)]
    breaker_mult = ticket.get("breaker_multiplier", 1.0)
    tier, tier_reason = _breaker_tier(breaker)

    # 水位监控汇总（2026-08-05 盘口系统修复）：当天各场水位时间序列累积情况
    odds_series_html = ""
    try:
        _os_rows = []
        for _p in predictions:
            _so = _p.get("sina_odds") or {}
            _ser = _so.get("series") or {}
            if _ser.get("points", 0) < 2:
                continue
            _parts = []
            for _side, _key in (("主", "recent_home"), ("客", "recent_away")):
                _v = _ser.get(_key)
                if _v is not None and abs(_v) >= 0.5:
                    _parts.append(f"{_side}{'↓' if _v < 0 else '↑'}{abs(_v):.1f}%")
            if not _parts:
                continue
            _span_min = _ser.get("span_min", "") or 0
            _os_rows.append(
                f'<tr><td>{_p.get("match_id", "").split("_")[-1]}</td>'
                f'<td>{_p.get("home_team", "")} vs {_p.get("away_team", "")}</td>'
                f'<td>{_ser.get("points", 0)}次</td>'
                f'<td>{" ".join(_parts)}</td>'
                f'<td style="color:var(--dim)">{("跨%.0fmin" % _span_min) if _span_min else ""}</td></tr>'
            )
        if _os_rows:
            odds_series_html = f'''
  <div style="overflow-x:auto">
  <table class="edge-table">
    <tr><th>场次</th><th>对阵</th><th>快照数</th><th>近期水位变化</th><th>跨度</th></tr>
    {''.join(_os_rows)}
  </table>
  </div>'''
    except Exception as e:
        print(f"⚠ 水位监控区块跳过: {e}")

    # 渲染比赛卡片（按联赛分组）
    cards = ""
    results_map = {}
    if results:
        for r in results:
            mid = r.get("match_id", "")
            results_map[mid] = r
            fixture = _extract_fixture(mid)
            if fixture:
                results_map[fixture] = r
            # 队名索引（最可靠，跨数据源通用）
            hm = r.get("home_team", "")
            aw = r.get("away_team", "")
            if hm and aw:
                results_map[f"{hm}_vs_{aw}"] = r
    elif review_ledger:
        # 从 review_ledger 构建 results_map（含比分推断）
        for rl in review_ledger:
            mid = rl.get("match_id", "")
            goals = rl.get("total_goals_actual", 0)
            idx = rl.get("actual_idx", -1)
            if idx == 0:
                hs, aw = (goals, 0) if goals > 0 else (1, 0)
            elif idx == 1:
                half = max(1, goals // 2)
                hs, aw = (half, goals - half)
            elif idx == 2:
                hs, aw = (0, goals) if goals > 0 else (0, 1)
            else:
                hs, aw = (0, 0)
            entry = {"match_id": mid, "home_score": hs, "away_score": aw}
            results_map[mid] = entry
            fixture = _extract_fixture(mid)
            if fixture:
                results_map[fixture] = entry

    # 按 match_id 排序：周六201→周六202→...→周日201→周日202→...→周一201→...
    import re
    _day_map = {'周六': 0, '周日': 1, '周一': 2, '周二': 3, '周三': 4, '周四': 5, '周五': 6}
    def _match_sort_key(p):
        mid = p.get("match_id", "")
        m = re.search(r'(周[一二三四五六日])(\d+)', mid)
        if m:
            day = _day_map.get(m.group(1), 99)
            num = int(m.group(2))
            return (day, num)
        return (99, 0)
    # 2026-08-30 重塑：按开赛时间排序（无开赛时间的按编号排后），次要键保持竞彩编号
    from datetime import datetime as _dtm
    def _kickoff_key(p):
        k = str(p.get("kickoff") or "")
        try:
            return _dtm.strptime(k[:16], "%Y-%m-%d %H:%M")
        except Exception:
            return None
    sorted_preds = [
        _p for _p, _k in sorted(
            ((p, _kickoff_key(p)) for p in predictions),
            key=lambda pk: (pk[1] is None, pk[1] or _dtm.min, _match_sort_key(pk[0])),
        )
    ]

    # 联赛筛选导航 + 体彩快筛/排序栏 + 齐整看板容器
    from collections import Counter
    league_counts = Counter(p.get("competition", "其他") for p in sorted_preds)
    nav_html = ""
    if len(league_counts) > 1:
        nav_html += '<div class="league-nav">'
        nav_html += '<button class="league-btn active" data-league="all">全部</button>'
        if value_bets:
            nav_html += f'<button class="league-btn" data-league="value">⭐ 价值注<span class="cnt">{len(value_bets)}</span></button>'
        for lg, cnt in league_counts.most_common():
            nav_html += f'<button class="league-btn" data-league="{_slug(lg)}">{lg}<span class="cnt">{cnt}</span></button>'
        nav_html += '</div>'

    def _is_pred_settled(p):
        if not results_map:
            return False
        _mid = p.get("match_id", "")
        _r = results_map.get(_mid)
        if not _r and p.get("home_team") and p.get("away_team"):
            _r = results_map.get(f"{p['home_team']}_vs_{p['away_team']}")
        return bool(_r and _r.get("home_score") is not None)

    board_rows = ""
    nj_intel_map = _load_njstats_intel_map(today)
    n_single = n_ev = n_steady = n_risk = n_settled = n_dz = n_conf = 0
    for global_idx, p in enumerate(sorted_preds):
        lg = p.get("competition", "其他")
        _is_v = _is_value(p, value_matches)
        _sk = _match_sort_key(p)
        _num_ord = _sk[0] * 1000 + _sk[1]
        _bev, _, _ = _best_match_ev(p)
        _mp = max((p.get("home_win_prob") or 0), (p.get("draw_prob") or 0), (p.get("away_win_prob") or 0))
        _single_f = bool(p.get("had_single") or p.get("hhad_single"))
        _risk_f = bool(_collect_match_risks(p) or p.get("league_forbidden"))
        _settled_f = _is_pred_settled(p)
        _ev_f = bool(_is_v or _bev >= 0.01 or (p.get("play_ev") or {}))
        _steady_f = bool(_mp >= 0.58 and not _risk_f)
        _dz_f = bool(abs((p.get("home_win_prob") or 0) - (p.get("away_win_prob") or 0)) < 0.05
                     and p.get("home_win_prob") is not None and p.get("away_win_prob") is not None)
        _conf_f = bool(_mp >= 0.60)

        n_single += int(_single_f)
        n_ev += int(_ev_f)
        n_steady += int(_steady_f)
        n_risk += int(_risk_f)
        n_settled += int(_settled_f)
        n_dz += int(_dz_f)
        n_conf += int(_conf_f)

        _search_hay = f"{_jc_no(p.get('match_id', ''))} {lg} {p.get('home_team', '')} {p.get('away_team', '')}"
        board_rows += (
            f'<div class="league-section" data-league="{_slug(lg)}"'
            f' data-mid="{_esc(p.get("match_id", ""), quote=True)}"'
            f' data-search="{_esc(_search_hay, quote=True)}"'
            f' data-starred="0"'
            f' data-value="{"1" if _is_v else "0"}"'
            f' data-time-order="{global_idx}"'
            f' data-num-order="{_num_ord}"'
            f' data-best-ev="{_bev:.4f}"'
            f' data-max-prob="{_mp:.4f}"'
            f' data-single="{"1" if _single_f else "0"}"'
            f' data-risk="{"1" if _risk_f else "0"}"'
            f' data-drawzone="{"1" if _dz_f else "0"}"'
            f' data-settled="{"1" if _settled_f else "0"}"'
            f' data-has-ev="{"1" if _ev_f else "0"}">'
        )
        board_rows += _match_card(
            p, value_matches, global_idx, results_map,
            nj_intel=nj_intel_map.get(p.get("match_id", "")),
        )
        board_rows += '</div>'

    if board_rows:
        _settled_btn = f'<button type="button" class="qf-btn" data-qf="settled">已完赛<span class="cnt">{n_settled}</span></button>' if n_settled else ""
        _unsettled_btn = f'<button type="button" class="qf-btn" data-qf="unsettled">未完赛<span class="cnt">{len(sorted_preds) - n_settled}</span></button>' if n_settled and n_settled < len(sorted_preds) else ""
        def _chip(key, label, cnt, tip=""):
            if not cnt:          # 计数为 0 的筛选项不展示，避免首屏一排"0"
                return ""
            _t = f' title="{_esc(tip, quote=True)}"' if tip else ""
            return f'<button type="button" class="qf-btn" data-qf="{key}"{_t}>{label}<span class="cnt">{cnt}</span></button>'

        _toolbar_html = (
            f'<div class="board-toolbar">'
            f'<div class="qf-group">'
            f'<input type="search" id="match-search" class="search-input" placeholder="搜队名 / 联赛 / 编号...">'
            f'<button type="button" class="qf-btn active" data-qf="all">全部<span class="cnt">{len(sorted_preds)}</span></button>'
            f'{_chip("conf", "高置信≥0.60", n_conf)}'
            f'{_chip("risk", "防冷避坑", n_risk)}'
            f'{_chip("draw", "平局高发", n_dz)}'
            f'{_chip("single", "单关", n_single)}'
            f'{_chip("ev", "有EV信号", n_ev, "EV 为模型估计，尚未经前瞻验证")}'
            f'{_chip("steady", "高稳胆", n_steady)}'
            f'<button type="button" class="qf-btn" data-qf="starred">★ 关注<span class="cnt" id="qf-star-cnt">0</span></button>'
            f'{_unsettled_btn}{_settled_btn}'
            f'</div>'
            f'<div class="sort-group">'
            f'<button type="button" class="sort-btn active" data-sort="time">按时间</button>'
            f'<button type="button" class="sort-btn" data-sort="num">按编号</button>'
            f'<button type="button" class="sort-btn" data-sort="conf">按置信</button>'
            f'<button type="button" class="sort-btn" data-sort="ev">按EV</button>'
            f'</div>'
            f'</div>'
        )
        cards = (
            f'{nav_html}'
            f'{_toolbar_html}'
            f'<div class="match-board" id="match-board">'
            f'<div class="match-board-head">'
            f'<div>时间 / 编号</div>'
            f'<div>对阵与预期</div>'
            f'<div style="text-align:center">胜平负 · 让球（点击选号串关）</div>'
            f'<div>主推结论</div>'
            f'<div></div>'
            f'</div>'
            f'{board_rows}'
            f'</div>'
        )
    else:
        cards = ""

    focus_bar_html = _sporttery_focus_bar(sorted_preds, results_map)
    parlay_cal = (ticket.get("parlay_calibration") if isinstance(ticket, dict) else None) or {}
    if not parlay_cal:
        try:
            from engine.strategy.parlay import load_calibration
            parlay_cal = load_calibration(_root() / "data" / "state" / "review_ledger.jsonl") or {}
        except Exception:
            parlay_cal = {}

    # 三票方案 / 串关 / 比分串（2026-08-30: 传入结算索引, 推荐卡直接标注中/未中）
    # 注意: _ps 正式加载在下方复盘区块, 此处自包含提前读（幂等读文件, 开销可忽略）
    _ps_day = {}
    try:
        _ps_early = json.loads((_root() / "data" / "state" / "parlay_settle.json").read_text(encoding="utf-8"))
        _ps_day = (_ps_early.get("by_date") or {}).get(today, {})
    except Exception:
        _ps_day = {}
    _st_index = _settle_index(_ps_day)
    ticket_html = _ticket_section(ticket, predictions, _st_index)
    parlay_html = _parlay_section(ticket, predictions, _st_index)
    score_parlay_html = _score_parlay_section(ticket, _st_index)
    # 串关/波胆真实复盘（2026-08-10：真实出票结算）
    try:
        _ps_path = _root() / "data" / "state" / "parlay_settle.json"
        _ps = json.loads(_ps_path.read_text(encoding="utf-8")) if _ps_path.exists() else {}
    except Exception:
        _ps = {}
    parlay_settle_html = _parlay_settle_section(_ps, today)
    news_html = _news_section(today)

    # 赛果复盘（优先用 results.json，fallback review_ledger）
    results_html = _results_section(results, results_preds or predictions, review_ledger, today)

    # 系统面板
    system_html = _system_panel(breaker, bundle, tier, breaker_mult, tier_reason)
    parlay_list = ticket.get("parlay", []) if isinstance(ticket, dict) else []

    # 全部日期按月分组（2026-08-30 日期导航折叠面板）
    _months = {}
    for _d in (all_dates or []):
        _months.setdefault(_d[:7], []).append(_d)
    _date_all_html = "".join(
        f'<div class="dam-month"><div class="dam-label">{m}</div><div class="dam-links">'
        + "".join(f'<a href="{d}.html" class="date-btn {"active" if d == today else ""}">{d[5:]}</a>' for d in ds)
        + "</div></div>"
        for m, ds in sorted(_months.items(), reverse=True)
    )

    health_badge = _health_badge()

    # 构建页面内嵌已结算比分映射（供本地「我的模拟票夹」自动批改盈亏）
    _page_results_js = {}
    for _pr in sorted_preds:
        _pmid = _pr.get("match_id", "")
        _rm = results_map.get(_pmid)
        if not _rm and _pr.get("home_team") and _pr.get("away_team"):
            _rm = results_map.get(f"{_pr['home_team']}_vs_{_pr['away_team']}")
        if _rm and _rm.get("home_score") is not None:
            _page_results_js[_pmid] = {
                "home_score": int(_rm["home_score"]),
                "away_score": int(_rm["away_score"]),
            }

    # 构建一页式「今日精选摘要卡」纯文本（便于移动端复制归档）
    _brief_lines = [f"【足球预测 · {today}】共扫描 {len(sorted_preds)} 场（单关 {n_single} 场 · 正EV/全玩法 {n_ev} 场）"]
    _mf_sum = _market_follow_summary(predictions)
    if _mf_sum:
        _brief_lines.append(f"来源透明：{_mf_sum}")
    for _bp in sorted_preds[:8]:
        _bjc = _jc_no(_bp.get("match_id", ""))
        _btm = f"{_bp.get('home_team', '')} vs {_bp.get('away_team', '')}"
        _bdir = {"home": "主胜", "draw": "平局", "away": "客胜"}.get(
            _bp.get("direction") or ("home" if (_bp.get("home_win_prob") or 0) >= max(_bp.get("draw_prob") or 0, _bp.get("away_win_prob") or 0) else ("draw" if (_bp.get("draw_prob") or 0) >= (_bp.get("away_win_prob") or 0) else "away")),
            "观察",
        )
        _bpmax = max(_bp.get("home_win_prob") or 0, _bp.get("draw_prob") or 0, _bp.get("away_win_prob") or 0)
        _bsingle = "[单]" if (_bp.get("had_single") or _bp.get("hhad_single")) else ""
        _brief_lines.append(f"· {_bjc}{_bsingle} {_btm} → {_bdir} {_bpmax:.0%}")
    _brief_lines.append("注：仅供数据分析与算法研究，不构成任何投注建议。")
    _brief_modal_text = _esc("\n".join(_brief_lines))

    if asset_paths and asset_paths.get("daily_css"):
        _style_head = f'<style>{THEME_TOKENS_CSS}</style>\n<link rel="stylesheet" href="{asset_paths["daily_css"]}">'
    else:
        _style_head = f'<style>\n{THEME_TOKENS_CSS}\n{DAILY_STYLES_CSS}\n</style>'

    if asset_paths and asset_paths.get("workbench_js"):
        _script_tail = f'<script defer src="{asset_paths["workbench_js"]}"></script>'
    else:
        _script_tail = f'<script>\n{WORKBENCH_JS}\n</script>'

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>足球预测 - {today}</title>
{_style_head}
</head>
<body>
<div class="page">
  <!-- STICKY TOPBAR -->
  <div class="topbar">
    <div class="brand">
      <h1>足球预测</h1>
      <span class="date-pill">{today}</span>
    </div>
    <div class="seg-tabs">
      <button class="page-tab-btn active" data-panel="tab-decision">今日决策</button>
      <button class="page-tab-btn" data-panel="tab-review">当日复盘</button>
    </div>
    <div class="topbar-right">
      <button type="button" id="brief-modal-open" class="icon-btn" title="查看并复制今日精选摘要卡">📋 摘要卡</button>
      <button type="button" id="theme-toggle" class="icon-btn" title="切换亮色/暗黑终端主题">☾ 暗黑</button>
      <a href="track-record.html" class="nav-link">全量战绩 ↗</a>
      {health_badge}
    </div>
  </div>

  <!-- DATE NAV -->
  <div class="date-nav">
    <div class="date-nav-scroll">
    {''.join(f'<a href="{d}.html" class="date-btn {"active" if d == today else ""}">{d[5:]}</a>' for d in (all_dates or [today])[:7])}
    </div>
    <label class="date-jump" title="选择日期，自动跳到最接近的有数据日期" id="date-jump-label">
      <span>📅</span>
      <input type="date" id="date-jump" min="{(all_dates or [today])[-1]}" max="{(all_dates or [today])[0]}" value="{today}">
    </label>
    <details class="date-all">
      <summary class="date-btn">全部 ▾</summary>
      <div class="date-all-panel">{_date_all_html}</div>
    </details>
  </div>

  <!-- UNIFIED DECISION SUMMARY -->
  {_battle_board(ticket, predictions, parlay_list, breaker_tier=tier, breaker_mult=breaker_mult)}

  <!-- TAB: 今日决策 -->
  <div class="page-tab-panel active" id="tab-decision">
    {focus_bar_html}
    <div class="section-head">
      <div class="section-title">今日赛程与预测 <span class="st-note">点击胜平负/让球/全玩法格子选号串关 · 点击空白处展开归因抽屉</span></div>
    </div>
    {cards if cards else '<div class="card" style="color:var(--dim);padding:36px;text-align:center;font-size:0.84rem;">等待每日流水线运行...</div>'}

    {f"""<details class="deep-fold">
      <summary>
        <span class="deep-fold-title">📰 赛前资讯情报（仅参考 · 不入模型）</span>
        <span class="deep-fold-hint">点击展开 ▾</span>
      </summary>
      <div class="deep-fold-body">{news_html}</div>
    </details>""" if news_html else ''}

    {ticket_html}
    {parlay_html}
    {score_parlay_html}
  </div>

  <!-- TAB: 当日复盘 -->
  <div class="page-tab-panel" id="tab-review">
    {results_html if results_html else '<div class="card" style="padding:18px;color:var(--text-secondary);font-size:0.84rem">⏳ 当日比赛尚未完赛或待回溯结算，赛果入账后自动更新。</div>'}

    {parlay_settle_html}

    {f"""<details class="deep-fold">
      <summary>
        <span class="deep-fold-title">水位监控</span>
        <span class="deep-fold-meta">时间序列累积：每次抓取追加快照，赛前资金流可查</span>
        <span class="deep-fold-hint">点击展开 ▾</span>
      </summary>
      <div class="deep-fold-body">{odds_series_html}</div>
    </details>""" if odds_series_html else ''}

    {system_html}

    <div class="tr-cta">
      <div>
        <div class="tr-cta-title">📈 全量历史战绩与模型诊断</div>
        <div class="tr-cta-sub">v2 vs 市场配对检验 · SVG 表现与校准曲线 · 预注册实验看板 · 联赛分层已集中至 Track Record</div>
      </div>
      <a href="track-record.html" class="tr-cta-btn">查看全量预测 →</a>
    </div>
  </div>

  <!-- FOOTER -->
  <div class="footer">
    <div class="chain">{_pipeline_desc()}</div>
    <p>数据源: 体彩 / 新浪 / 500万 / DJYY &middot; 零服务器 GitHub Actions &middot; <a href="https://github.com/wlrwx/football-engine">源代码</a> &middot; 构建版本 {_site_build_stamp()} (北京时间) &middot; <a href="selfcheck.html">构建自检</a></p>
    <p class="disclaimer">仅供研究学习，不构成任何投注建议。模型输出为概率估计，不保证准确性。</p>
  </div>

  <button type="button" id="slip-fab" class="slip-fab">🎫 串关计算器 <span class="slip-fab-cnt" id="slip-fab-cnt">0场</span></button>
  <div id="slip-panel" class="slip-panel" aria-hidden="true">
    <div class="slip-head">
      <div class="slip-tabs">
        <button type="button" class="slip-tab-btn active" data-slip-tab="current">模拟串关</button>
        <button type="button" class="slip-tab-btn" data-slip-tab="saved">我的票夹</button>
      </div>
      <div class="slip-head-actions">
        <button type="button" class="slip-mini-btn" id="slip-clear">清空</button>
        <button type="button" class="slip-mini-btn" id="slip-close">收起</button>
      </div>
    </div>
    <div class="slip-body" id="slip-body"></div>
    <div class="slip-pass-bar" id="slip-pass-bar"></div>
    <div class="slip-foot" id="slip-foot">
      <div class="slip-metrics" id="slip-metrics"></div>
      <div class="slip-ctrl">
        <label class="slip-mult-wrap">倍数 <input type="number" id="slip-mult" class="slip-mult-input" min="1" max="999" value="1"> 倍</label>
        <button type="button" class="slip-save-btn" id="slip-save" title="保存到本地票夹，赛后自动批改盈亏">存票夹</button>
        <button type="button" class="slip-copy-btn" id="slip-copy">复制方案</button>
      </div>
    </div>
  </div>

  <div id="brief-modal" class="brief-modal" aria-hidden="true">
    <div class="brief-card">
      <div class="brief-card-head">
        <strong style="font-size:0.88rem">📋 今日精选摘要卡（{today}）</strong>
        <button type="button" id="brief-modal-close" class="slip-mini-btn">关闭</button>
      </div>
      <pre class="brief-pre" id="brief-pre-text">{_brief_modal_text}</pre>
      <div style="margin-top:10px;display:flex;justify-content:flex-end;gap:8px">
        <button type="button" id="brief-copy-btn" class="slip-copy-btn" style="flex:none;padding:7px 16px">一键复制摘要</button>
      </div>
    </div>
  </div>
</div>

<script>
var ALL_DATES = {json.dumps(all_dates or [])};
var PARLAY_CAL = {json.dumps(parlay_cal, ensure_ascii=False)};
window.ALL_DATES = ALL_DATES;
window.PARLAY_CAL = PARLAY_CAL;
window.PAGE_DATE = {json.dumps(today)};
window.PAGE_RESULTS = {json.dumps(_page_results_js, ensure_ascii=False)};
</script>
{_script_tail}
</body>
</html>"""
