"""首页分区：三焦点栏、决策摘要、系统面板、出票、新闻、赛果复盘。"""
from __future__ import annotations

import json
from html import escape as _esc
from engine.site.home_hero import load_tier_ctx, render_hero
from engine.site.common import _extract_fixture, _is_value, _jc_no, _load_json, _root
from engine.site.match_view import _best_match_ev, _format_handicap_label, _market_follow_summary


def _sporttery_focus_bar(predictions, results_map=None):
    """体彩今日三焦点栏：最佳玩法机会 · 低损稳胆参考 · 头号防冷避坑。"""
    if not predictions:
        return ""

    def _is_settled_pred(p):
        if not results_map:
            return False
        mid = p.get("match_id", "")
        r = results_map.get(mid)
        if not r and p.get("home_team") and p.get("away_team"):
            r = results_map.get(f"{p['home_team']}_vs_{p['away_team']}")
        return bool(r and r.get("home_score") is not None)

    pool = [p for p in predictions if not _is_settled_pred(p)] or list(predictions)

    def _risk_profile(p):
        score = 0
        tags = []
        if p.get("league_forbidden"):
            score += 3
            tags.append("禁投联赛")
        if p.get("draw_alert"):
            score += 2
            tags.append("平局预警")
        if p.get("prob_band_60_risk"):
            score += 2
            tags.append("热门易爆冷(60%+段)")
        if p.get("prob_band_5060"):
            score += 1
            tags.append("胜负胶着(50-60%段)")
        if (p.get("freshness") or {}).get("risk") in ("watch", "alert"):
            score += 1
            tags.append("新鲜度告警")
        return score, tags

    # 1) 先评出头号防冷避坑，确保三张雷达卡互斥不自相矛盾
    risk_cands = []
    for p in pool:
        score, tags = _risk_profile(p)
        if score > 0:
            risk_cands.append((-score, p, tags))
    risk_cands.sort(key=lambda x: x[0])
    top_risk_mid = None
    if risk_cands:
        _, _rp, _rtags = risk_cands[0]
        top_risk_mid = _rp.get("match_id")
        _rjc = _esc(_jc_no(top_risk_mid or ""))
        _rtm = _esc(f"{_rp.get('home_team', '')} vs {_rp.get('away_team', '')}")
        rk_main = f"{_rjc} · {_rtm}"
        rk_sub = " · ".join(_rtags[:3])
    else:
        rk_main = "无高危避坑场次"
        rk_sub = "当前赛程无禁投联赛或强冷平告警"

    # 2) 最佳玩法机会（排除头号防冷避坑场次，且优先零风险/非禁投场次）
    best_ev_row = None
    for strict_clean in (True, False):
        for p in pool:
            mid = p.get("match_id")
            if top_risk_mid is not None and mid == top_risk_mid:
                continue
            r_score, _ = _risk_profile(p)
            if strict_clean and r_score > 0:
                continue
            if not strict_clean and p.get("league_forbidden"):
                continue
            ev, lbl, odd_s = _best_match_ev(p)
            if ev > 0.01 and (best_ev_row is None or ev > best_ev_row[0]):
                best_ev_row = (ev, lbl, odd_s, p)
        if best_ev_row:
            break

    best_ev_mid = None
    if best_ev_row:
        _ev, _lbl, _os, _ep = best_ev_row
        best_ev_mid = _ep.get("match_id")
        _ejc = _esc(_jc_no(best_ev_mid or ""))
        _etm = _esc(f"{_ep.get('home_team', '')} vs {_ep.get('away_team', '')}")
        # 体彩规则：总进球/比分/半全场天然支持单关；胜平负看 had_single，让球看 hhad_single
        if _lbl.startswith(("总进球", "比分", "半全场")):
            _ev_single = "可单关"
        elif _lbl.startswith("让"):
            _ev_single = "可单关" if _ep.get("hhad_single") else "需2场起串"
        else:
            _ev_single = "可单关" if _ep.get("had_single") else "需2场起串"
        _os_part = f" {_esc(_os)}" if _os else ""
        ev_main = f"{_ejc} · {_etm}"
        ev_sub = f"{_esc(_lbl)}{_os_part} · 模型估计EV {_ev:+.0%}（未经前瞻验证）· {_ev_single}"
    else:
        ev_main = "今日暂无显著正 EV"
        ev_sub = "不强行凑单 · 可仅观察低损稳胆或休战"

    # 3) 低损稳胆参考（排除头号防冷避坑与最佳EV场次，且仅选零风险 + 胜率≥55%场次）
    _STEADY_MIN_PROB = 0.55
    excluded_mids = {m for m in (top_risk_mid, best_ev_mid) if m is not None}
    steady_cands = []
    for p in pool:
        if p.get("match_id") in excluded_mids:
            continue
        r_score, _ = _risk_profile(p)
        if r_score > 0:
            continue
        probs = (
            ("home", "主胜", p.get("home_win_prob") or 0, p.get("home_odds") or 0),
            ("draw", "平局", p.get("draw_prob") or 0, p.get("draw_odds") or 0),
            ("away", "客胜", p.get("away_win_prob") or 0, p.get("away_odds") or 0),
        )
        top = max(probs, key=lambda x: x[2])
        steady_cands.append((-top[2], p, top))
    steady_cands.sort(key=lambda x: x[0])
    steady_mid = None
    if steady_cands and steady_cands[0][2][2] >= _STEADY_MIN_PROB:
        _, _sp, _stop = steady_cands[0]
        steady_mid = _sp.get("match_id")
        _sjc = _esc(_jc_no(steady_mid or ""))
        _stm = _esc(f"{_sp.get('home_team', '')} vs {_sp.get('away_team', '')}")
        _sodd = f" @{_stop[3]:.2f}" if _stop[3] and _stop[3] > 1.0 else ""
        _ssingle = "可单关" if _sp.get("had_single") else "适合做稳胆（需配1场）"
        st_main = f"{_sjc} · {_stm}"
        st_sub = f"{_stop[1]} {_stop[2]:.0%}{_sodd} · {_ssingle}"
    elif steady_cands:
        _top_p = steady_cands[0][2][2]
        st_main = "暂无高胜率稳胆"
        st_sub = f"零风险场次最高胜率仅 {_top_p:.0%}（未达稳胆门槛 ≥55%），建议观望"
    else:
        st_main = "暂无无风险稳胆"
        st_sub = "当前赛程均含平局或禁投风险，建议观望"

    def _focus_card(cls_name, kicker_l, kicker_r, main_txt, sub_txt, target_mid):
        if target_mid:
            return (
                f'<button type="button" class="focus-col clickable {cls_name}"'
                f' data-target-mid="{_esc(target_mid, quote=True)}" title="点击定位并展开该场比赛">'
                f'<div class="focus-kicker"><span>{kicker_l}</span><span>{kicker_r} ↗</span></div>'
                f'<div class="focus-main">{main_txt}</div>'
                f'<div class="focus-sub">{sub_txt}</div>'
                f'</button>'
            )
        return (
            f'<div class="focus-col {cls_name}">'
            f'<div class="focus-kicker"><span>{kicker_l}</span><span>{kicker_r}</span></div>'
            f'<div class="focus-main">{main_txt}</div>'
            f'<div class="focus-sub">{sub_txt}</div>'
            f'</div>'
        )

    return (
        f'\n  <div class="focus-strip">\n'
        f'    {_focus_card("focus-ev", "最佳玩法机会", "EV 雷达·未验证", ev_main, ev_sub, best_ev_mid)}\n'
        f'    {_focus_card("focus-stable", "低损稳胆参考", "高胜率优先", st_main, st_sub, steady_mid)}\n'
        f'    {_focus_card("focus-risk", "头号防冷避坑", "风险雷达", rk_main, rk_sub, top_risk_mid)}\n'
        f'  </div>'
    )


def _ticket_section(ticket, predictions, st_index=None):
    if not ticket:
        return ""
    stable = ticket.get("stable", [])
    value = ticket.get("value", [])
    lottery = ticket.get("lottery", [])
    total_stake = ticket.get("total_stake", 0)
    bankroll = ticket.get("bankroll", 0)
    breaker_mult = ticket.get("breaker_multiplier", 1.0)

    def _items(items):
        if not items:
            return '<div class="ticket-empty">暂无选择</div>'
        html = ""
        _hafu_name = {"HH": "胜胜", "HD": "胜平", "HA": "胜负", "DH": "平胜", "DD": "平平", "DA": "平负", "AH": "负胜", "AD": "负平", "AA": "负负"}
        for it in items:
            match_id = it.get("match", "")
            _play = ""
            if "#" in match_id:
                match_id, _play = match_id.split("#", 1)
            teams = match_id.split("_", 1)[-1] if "_" in match_id else match_id
            for p in predictions:
                if p.get("match_id") == match_id:
                    teams = f'{p["home_team"]} vs {p["away_team"]}'
                    break
            sel_map = {"home": "主胜", "draw": "平局", "away": "客胜"}
            sel = it.get("sel", "")
            if sel.startswith("hcap_"):
                sel_label = "让球·" + sel_map.get(sel[5:], sel[5:])
            elif sel.startswith("ttg_"):
                sel_label = "总进球" + (sel[4:] + "+" if int(sel[4:]) >= 7 else sel[4:]) + "球"
            elif sel.startswith("crs_"):
                _parts = sel[4:].split("_")
                sel_label = f"比分{_parts[0]}:{_parts[1]}" if len(_parts) == 2 else sel
            elif sel.startswith("hafu_"):
                sel_label = "半全场·" + _hafu_name.get(sel[5:], sel[5:])
            else:
                sel_label = sel_map.get(sel, sel)
            # 降档角标（2026-08-06）：50-60% 概率段 / E 规则高置信反向风险联赛
            _downgrade = ""
            _reason = it.get("downgrade_reason", "")
            if _reason == "prob_5060":
                _downgrade = ' <span class="tag-warn" title="50-60% 概率段（平局盲点区）已降档">降档·平局盲点</span>'
            elif _reason == "league_60_risk":
                _downgrade = ' <span class="tag-warn" title="联赛高置信反向样本≥2场，60%+段降一档">降档·联赛风险</span>'
            elif it.get("downgraded") == "stake_half":
                _downgrade = ' <span class="tag-warn" title="50-60% 概率段（平局盲点区）减注50%">减注</span>'
            elif it.get("prob") and 0.50 <= it.get("prob", 0) < 0.60:
                _downgrade = ' <span class="tag-warn" title="50-60% 概率段（平局盲点区）已降档">降档</span>'
            # 2026-08-30: 已赛果的单注直接标注中/未中，免手工核对
            _res_badge = ""
            if sel in ("home", "draw", "away"):
                _p = next((x for x in predictions if x.get("match_id") == match_id), None)
                if _p is not None and _p.get("actual_home_score") is not None:
                    _ah, _aa = _p.get("actual_home_score"), _p.get("actual_away_score")
                    _actual = "home" if _ah > _aa else ("away" if _aa > _ah else "draw")
                    _stake = float(it.get("stake") or 0)
                    _odds = float(it.get("odds") or 0)
                    if sel == _actual:
                        _res_badge = (f'<span style="font-size:.68em;font-weight:700;'
                                      f'color:var(--green);margin-left:6px">✅ +&yen;{_stake * _odds:.0f}</span>')
                    else:
                        _res_badge = (f'<span style="font-size:.68em;font-weight:700;'
                                      f'color:var(--red);margin-left:6px">❌ -&yen;{_stake:.0f}</span>')
            html += (f'<div class="ticket-item"><span class="ti-match"><span class="jc-no" '
                     f'style="font-size:.62rem;padding:1px 5px;margin-right:4px">{_jc_no(match_id)}</span>'
                     f'{teams} [{sel_label}]{_downgrade}</span>'
                     f'<span class="ti-odds">@{it.get("odds", 0):.2f} / &yen;{it.get("stake", 0):.0f}</span>{_res_badge}</div>')
        return html

    if not stable and not value and not lottery:
        ref_singles = ticket.get("reference_singles")
        if ref_singles is None and predictions:
            try:
                from engine.strategy.reference_plan import build_reference_plan
                ref_singles = build_reference_plan(
                    predictions, calibration=ticket.get("parlay_calibration")
                ).get("singles", [])
            except Exception:
                ref_singles = []
        ref_html = ""
        if ref_singles:
            _sel_zh = {"home": "主胜", "draw": "平局", "away": "客胜"}
            _pred_by_mid = {p.get("match_id"): p for p in (predictions or [])}
            _rows = ""
            for rs in ref_singles:
                _mid = rs.get("match_id", "")
                _tm = _esc(f"{rs.get('home_team', '')} vs {rs.get('away_team', '')}")
                _sl = _sel_zh.get(rs.get("selection", ""), rs.get("selection", ""))
                _od = float(rs.get("odds") or 0)
                _pr = float(rs.get("prob") or 0)
                _cev = float(rs.get("cal_ev") or 0)
                _fe = float(rs.get("fair_edge") or 0)
                _had_s = rs.get("had_single")
                if _had_s is None and _mid in _pred_by_mid:
                    _had_s = bool(_pred_by_mid[_mid].get("had_single", False))
                _mode_lbl = "可单关" if _had_s else "需2场起串"
                _rows += (
                    f'<div class="ticket-item">'
                    f'<span class="ti-match"><span class="jc-no" style="font-size:.62rem;padding:1px 5px;margin-right:4px">{_jc_no(_mid)}</span>'
                    f'{_tm} [{_sl}] <span class="tag-warn" style="background:var(--surface2);color:var(--text-secondary)">参考·¥0 · {_mode_lbl}</span></span>'
                    f'<span class="ti-odds">@{_od:.2f} · 模型{_pr*100:.0f}% · 去水{_fe*100:+.1f}pp · 校准EV {_cev*100:+.1f}%</span>'
                    f'</div>'
                )
            ref_html = f"""
  <div class="ticket-card" style="margin-top:8px;border-left:3px solid var(--blue);opacity:.94">
    <h4 style="color:var(--blue)">📌 今日低损方向参考 <span style="font-size:.72rem;font-weight:500;color:var(--dim)">含水负EV · 建议注额 &yen;0 · 不计入实盘与熔断</span></h4>
    {_rows}
  </div>"""
        return f"""
  <div class="section-title">投注方案（三票制 60/30/10）<span class="st-note">单注投入 &yen;{total_stake:.0f} &middot; 资金池 &yen;{bankroll:.0f} &middot; 熔断 x{breaker_mult:.2f}</span></div>
  <div class="card" style="display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;padding:12px 16px;font-size:0.78rem;color:var(--text-secondary)">
    <span><b>今日单注空仓</b> — 当前无同时通过正 EV 与纪律门槛的实盘推荐注单</span>
    <span style="font-size:0.72rem;color:var(--dim)">稳胆 0 · 搏冷 0 · 彩票 0</span>
  </div>{ref_html}"""

    return f"""
  <div class="section-title">投注方案（三票制 60/30/10）<span class="st-note">单注投入 &yen;{total_stake:.0f} &middot; 资金池 &yen;{bankroll:.0f} &middot; 熔断 x{breaker_mult:.2f}</span></div>
  <div class="ticket-grid">
    <div class="ticket-card"><h4 class="stable">稳胆（60%）</h4>{_items(stable)}</div>
    <div class="ticket-card"><h4 class="value">搏冷（30%）</h4>{_items(value)}</div>
    <div class="ticket-card"><h4 class="lottery">彩票（10%）</h4>{_items(lottery)}</div>
  </div>"""


def _news_section(today):
    """赛前情报：第三方新闻标题（store-only，不进模型/账本）。

    issue #1 与新闻源同一原则：外链内容只做展示，不做投注依据；
    标题来自外部，必须转义后再进 HTML。伤病/首发类排在最前。
    """
    f = _root() / "data" / "daily" / today / "news.json"
    try:
        d = json.loads(f.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return ""
    _order = {"injury": 0, "other": 1, "transfer": 2}
    _kind = {"injury": ("伤病/首发", "#e6a23c"), "transfer": ("转会", "#909399")}
    items = sorted(d.get("items") or [],
                   key=lambda x: _order.get(x.get("kind") or "other", 1))
    rows = []
    for it in items[:12]:
        url = str(it.get("url") or "")
        if not url.startswith("https://news.zhibo8.com/"):
            continue
        title = _esc(str(it.get("title") or ""))
        teams = _esc("、".join((it.get("teams") or [])[:3]))
        _label, _color = _kind.get(it.get("kind") or "other", ("", ""))
        badge = (f'<span style="font-size:.68em;color:{_color};border:1px solid {_color};'
                 f'border-radius:3px;padding:0 4px;margin-right:4px">{_label}</span>'
                 if _label else "")
        rows.append(
            f'<li style="margin:3px 0">{badge}<a href="{_esc(url)}" target="_blank" '
            f'rel="noopener noreferrer">{title}</a>'
            f'<span style="opacity:.55;font-size:.72em;margin-left:6px">{teams}</span></li>'
        )
    if not rows:
        return ""
    counts = d.get("counts") or {}
    _count_txt = (" · ".join(f"{k} {counts[k]}" for k in ("injury", "transfer", "other")
                             if counts.get(k)))
    return f"""
  <div class="section-title">赛前情报（第三方新闻）</div>
  <div class="ticket-card" style="opacity:.95">
    <div style="font-size:.72rem;opacity:.65;margin-bottom:4px">
      来源：{_esc(str(d.get('source') or ''))} · 抓取于 {_esc(str(d.get('generated_at') or ''))}
      {(' · ' + _esc(_count_txt)) if _count_txt else ''} ·
      按预测队名关键词自动匹配，未经核实，不构成投注建议。
    </div>
    <ul style="margin:4px 0 0 16px;padding:0;font-size:.82rem">{''.join(rows)}</ul>
  </div>"""


def _results_section(results, predictions, review_ledger=None, target_date=""):
    """赛果复盘: 预测 vs 实际结果对比（优先 results.json，fallback review_ledger）"""
    if not results and not review_ledger:
        return ""

    # 建立 match_id → prediction 多层索引（精确 + 场次号 + 队名）
    pred_map = {p.get("match_id", ""): p for p in predictions}
    pred_fixture_map = {}
    for p in predictions:
        mid = p.get("match_id", "")
        fixture = _extract_fixture(mid)
        if fixture:
            pred_fixture_map[fixture] = p
        # 队名索引（最可靠，跨数据源通用）
        hm = p.get("home_team", "")
        aw = p.get("away_team", "")
        if hm and aw:
            pred_map[f"{hm}_vs_{aw}"] = p

    # 如果没有 results.json，从 review_ledger 构建结果
    if not results and review_ledger:
        results = []
        for rl in review_ledger:
            goals = rl.get("total_goals_actual", 0)
            idx = rl.get("actual_idx", -1)
            if idx == 0:
                hs, as_ = (goals, 0) if goals > 0 else (1, 0)
            elif idx == 1:
                half = max(1, goals // 2)
                hs, as_ = (half, goals - half)
            elif idx == 2:
                hs, as_ = (0, goals) if goals > 0 else (0, 1)
            else:
                hs, as_ = (0, 0)
            results.append({
                "match_id": rl.get("match_id", ""),
                "home_score": hs,
                "away_score": as_,
                "pnl": rl.get("pnl", 0),
            })

    # 账本盈亏索引（results.json 不含 pnl 字段，盈亏以账本为准——
    # 2026-08-13 修复：此前页面盈亏列永远 0，总盈亏与 review.json 对不上）
    _ledger_pnl: dict = {}
    for _rl in review_ledger or []:
        _mid = _rl.get("match_id", "")
        if _mid:
            _ledger_pnl[_mid] = _rl.get("pnl", 0)
            _fx = _extract_fixture(_mid)
            if _fx:
                _ledger_pnl.setdefault(_fx, _rl.get("pnl", 0))

    rows = ""
    hits = 0
    total_brier = 0.0
    total_pnl = 0.0
    matched = 0
    # 同一场比赛可能以多种 ID 存在于 results（如编号 ID 与数据源 ID），按预测场次去重（与账本结算口径一致）
    _seen_preds: set = set()

    for r in results:
        mid = r.get("match_id", "")
        home_score = r.get("home_score")
        away_score = r.get("away_score")
        if home_score is None or away_score is None:
            continue

        pred = pred_map.get(mid)
        if not pred:
            # 队名匹配（最可靠；绝不用裸场次号跨日期匹配，避免伪造赛果）
            hm = r.get("home_team", "")
            aw = r.get("away_team", "")
            if hm and aw:
                pred = pred_map.get(f"{hm}_vs_{aw}")
        if not pred:
            continue

        _key = pred.get("match_id") or id(pred)
        if _key in _seen_preds:
            continue
        _seen_preds.add(_key)

        matched += 1
        # 实际结果
        if home_score > away_score:
            actual = "home"
            actual_label = "主胜"
        elif home_score == away_score:
            actual = "draw"
            actual_label = "平局"
        else:
            actual = "away"
            actual_label = "客胜"

        # 预测结果：必须与 engine/main.py 的 _pick_direction / 结算口径完全一致
        # （2026-08-13 修复：此前页面用纯 argmax，未同步 draw_alert 平局改判，
        #  如 8/7 横滨水手——账本/预测 direction=draw 记 ✗，页面却按 argmax 显示 ✓，自相矛盾）
        ph = pred.get("home_win_prob", 0)
        pd = pred.get("draw_prob", 0)
        pa = pred.get("away_win_prob", 0)
        _alert = pred.get("draw_alert")
        if ph >= pd and ph >= pa:
            predicted = "home"
        elif pd >= ph and pd >= pa:
            predicted = "draw"
        else:
            predicted = "away"
        # draw_alert 平局改判已全部停用（2026-08-17，实盘证伪：
        # balanced/cold 8/13 停用、R1 league_draw 8/17 停用——8/13 起 8 场
        # 0 中，5 场把正确 argmax 改错）。统一纯 argmax 展示。
        pred_label = {"home": "主胜", "draw": "平局", "away": "客胜"}[predicted]

        hit = predicted == actual
        if hit:
            hits += 1

        # Brier score: sum of (prob - indicator)^2
        ind_h = 1.0 if actual == "home" else 0.0
        ind_d = 1.0 if actual == "draw" else 0.0
        ind_a = 1.0 if actual == "away" else 0.0
        brier = (ph - ind_h)**2 + (pd - ind_d)**2 + (pa - ind_a)**2
        total_brier += brier

        # 投注盈亏：results.json 无 pnl 字段 → 优先账本 pnl（含让球单票结算），
        # 其次 results 自带（fallback 路径构造时已从账本带入）
        pnl = _ledger_pnl.get(mid)
        if pnl is None:
            _fx = _extract_fixture(mid)
            pnl = _ledger_pnl.get(_fx) if _fx else None
        if pnl is None:
            pnl = r.get("pnl", 0) or 0
        total_pnl += pnl

        hit_cls = "hit" if hit else "miss"
        hit_icon = "✓" if hit else "✗"
        pnl_color = "var(--green)" if pnl > 0 else "var(--red)" if pnl < 0 else "var(--dim)"
        pred_prob = {"home": ph, "draw": pd, "away": pa}[predicted]

        # 让球胜负平（竞彩玩法口径）：handicap 为让球数，负=主队让球
        # 如 -1 表示主让1球 → 让球后主队进球 = home_score + handicap（-1 → 减1球）
        hcap = pred.get("handicap")
        hcap_label = ""
        hcap_result = ""
        if hcap is not None:
            try:
                _h = float(hcap)
                _hh = home_score + _h  # handicap 负=主让，让球后主队净胜减去让球数
                if _hh > away_score:
                    hcap_result = "让球主胜"
                elif _hh == away_score:
                    hcap_result = "让球平"
                else:
                    hcap_result = "让球客胜"
                hcap_label = _format_handicap_label(_h)
                # 颜色：让球结果
                if "主胜" in hcap_result:
                    hcap_color = "var(--green)"
                elif "客胜" in hcap_result:
                    hcap_color = "var(--red)"
                else:
                    hcap_color = "var(--amber)"
                hcap_result = f'<span style="color:{hcap_color};font-size:0.72rem;">{hcap_result}</span>'
            except (TypeError, ValueError):
                hcap_label = hcap_result = ""

        rows += f"""
        <tr class="{hit_cls}">
          <td><span class="jc-no" style="font-size:.62rem;padding:1px 5px;margin-right:4px">{_jc_no(mid)}</span>{pred.get('home_team', '')} vs {pred.get('away_team', '')}</td>
          <td style="font-weight:800;text-align:center;">{home_score}-{away_score}<div style="font-size:0.62rem;font-weight:500;color:var(--dim);">{home_score + away_score}球</div></td>
          <td>{actual_label}</td>
          <td style="font-size:0.75rem;color:var(--dim);">{hcap_label} {hcap_result}</td>
          <td>{pred_label} ({pred_prob:.0%})</td>
          <td style="text-align:center;"><span class="result-icon {hit_cls}">{hit_icon}</span></td>
          <td style="font-family:monospace;font-size:0.68rem;">{brier:.3f}</td>
          <td style="color:{pnl_color};font-weight:600;">{'+' if pnl > 0 else ''}{pnl:.0f}</td>
        </tr>"""

    if matched == 0:
        return ""

    hit_rate = hits / matched
    avg_brier = total_brier / matched

    # 分层评价（2026-08-06 借鉴 MBS 方法论）：从 review.json 读 LogLoss/进球框架/概率分段
    _layered_html = ""
    # review.json 的日期用页面目标日期，而不是从 results[0].match_id 反推
    # （后者在赛果被跨日期匹配时会把别的日期的 review 数据加载进本页）。
    _rv_date = target_date if target_date else ""
    _rv = _load_json(_root() / "data" / "daily" / _rv_date / "review.json", None) if _rv_date else None
    if _rv and _rv.get("layered"):
        _ly = _rv["layered"]
        _ll = _ly.get("log_loss_final")
        _gf = _ly.get("goal_framework", {})
        _bands = _ly.get("prob_bands", {})
        _fres = _ly.get("freshness_groups", {})
        _chips = ""
        if _ll is not None:
            _chips += f'<div class="ts-chip"><div class="ts-label">LogLoss(final)</div><div class="ts-val" style="color:{"var(--green)" if _ll < 0.9 else "var(--amber)"}">{_ll:.3f}</div></div>'
        if _gf.get("n"):
            _gf_rate = _gf["hits"] / _gf["n"]
            _chips += f'<div class="ts-chip"><div class="ts-label">进球框架</div><div class="ts-val" style="color:{"var(--green)" if _gf_rate >= 0.5 else "var(--amber)"}">{_gf_rate:.0%} ({_gf["hits"]}/{_gf["n"]})</div></div>'
        if _bands:
            _band_str = " · ".join(f"{k}:{v['hit_rate']:.0%}" for k, v in _bands.items())
            _chips += f'<div class="ts-chip"><div class="ts-label">概率分段</div><div class="ts-val" style="font-size:0.68rem;">{_band_str}</div></div>'
        if _fres:
            _fres_str = " · ".join(f"{k}:{v['hit_rate']:.0%}" for k, v in _fres.items())
            _chips += f'<div class="ts-chip"><div class="ts-label">新鲜度分层</div><div class="ts-val" style="font-size:0.68rem;">{_fres_str}</div></div>'
        if _chips:
            _layered_html = f'<div class="results-summary" style="margin-top:6px;">{_chips}</div>'

    _total_pnl_zero = abs(float(total_pnl or 0)) < 0.5
    _total_pnl_str = "&yen;0" if _total_pnl_zero else f"&yen;{total_pnl:+.0f}"
    _total_pnl_color = "var(--dim)" if _total_pnl_zero else ("var(--green)" if total_pnl > 0 else "var(--red)")

    return f"""
  <div class="section-title">赛果复盘</div>
  <div class="results-summary">
    <div class="ts-chip"><div class="ts-label">命中率</div><div class="ts-val" style="color:{'var(--green)' if hit_rate >= 0.5 else 'var(--red)'}">{hit_rate:.0%} ({hits}/{matched})</div></div>
    <div class="ts-chip"><div class="ts-label">平均Brier</div><div class="ts-val" style="color:{'var(--green)' if avg_brier < 0.5 else 'var(--amber)'}">{avg_brier:.3f}</div></div>
    <div class="ts-chip"><div class="ts-label">总盈亏</div><div class="ts-val" style="color:{_total_pnl_color}">{_total_pnl_str}</div></div>
  </div>
  {_layered_html}
  <div class="results-table-wrap">
    <table class="results-table">
      <tr><th>比赛</th><th>比分</th><th>实际</th><th>让球</th><th>预测</th><th>命中</th><th>Brier</th><th>盈亏</th></tr>
      {rows}
    </table>
  </div>"""


def _system_panel(breaker, bundle, tier, mult, tier_reason=""):
    streak = breaker.get("current_streak", 0)
    wins = breaker.get("total_wins", 0)
    losses = breaker.get("total_losses", 0)
    wr = wins / max(1, wins + losses)
    daily_pnl = breaker.get("daily_pnl", 0)
    weekly_pnl = breaker.get("weekly_pnl", 0)
    sha = bundle.get("bundle_sha256", "暂无")
    created = bundle.get("created_at", "")

    # 融合权重从实际状态文件读取，避免页面写死过期权重（曾显示"模型60/市场25"，
    # 生产实际是"模型10/市场75"）。
    fusion_display = "模型? / 市场? / DJYY?"
    try:
        _fw_path = _root() / "data" / "state" / "fusion_weights.json"
        _fw = json.loads(_fw_path.read_text(encoding="utf-8")) if _fw_path.exists() else {}
        _ch = _fw.get("champion", {})
        if _ch:
            fusion_display = (
                f"模型{_ch.get('model', 0) * 100:.0f} / "
                f"市场{_ch.get('market', 0) * 100:.0f} / "
                f"DJYY{_ch.get('djyy', 0) * 100:.0f}"
            )
    except Exception:
        pass

    # 模型配置实时值（2026-08-30：旧版此处全部写死，与生产漂移）
    _dc_w, _mc_w, _sims, _lgbm_blend, _cal_desc = 0.6, 0.4, 50000, "关闭", "关闭"
    try:
        _pc = json.loads((_root() / "config" / "prediction.json").read_text(encoding="utf-8"))
        _dc_w = _pc.get("ensemble", {}).get("dixon_coles_weight", 0.6)
        _mc_w = _pc.get("ensemble", {}).get("monte_carlo_weight", 0.4)
        _sims = _pc.get("prediction", {}).get("simulations", 50000)
        _pf = _pc.get("fusion", {}).get("post_fusion", {})
        _lw = _pc.get("fusion", {}).get("lgbm_weight", 0)
        if _pf.get("lgbm_blend"):
            _lgbm_blend = f"启用 ({_lw*100:.0f}%)"
        if _pf.get("isotonic"):
            _cal_desc = "Isotonic"
        elif _pf.get("temperature"):
            _cal_desc = "Temperature"
    except Exception:
        pass

    tier_cls = "safe" if tier <= 1 else "caution" if tier <= 2 else "danger"
    tier_label = f"T{tier}" + (" · " + tier_reason if tier_reason else "")

    # Shadow 模式：熔断器只展示不实际扣减注额，明确标注避免误解
    _activation = "shadow"
    try:
        _strat = json.loads((_root() / "config" / "strategy.json").read_text(encoding="utf-8"))
        _activation = _strat.get("activation_mode", "shadow")
    except Exception:
        pass
    if _activation != "real":
        tier_label = f"T{tier} · Shadow" + (" · " + tier_reason if tier_reason else "")

    def _fmt_cny_panel(v):
        if abs(float(v or 0)) < 0.5:
            return "&yen;0", "var(--dim)"
        return f"&yen;{v:+.0f}", ("var(--green)" if v > 0 else "var(--red)")

    _daily_str, _daily_clr = _fmt_cny_panel(daily_pnl)
    _weekly_str, _weekly_clr = _fmt_cny_panel(weekly_pnl)
    if streak > 0:
        _streak_str, _streak_clr = f"{streak}连胜", "var(--green)"
    elif streak < 0:
        _streak_str, _streak_clr = f"{abs(streak)}连负", "var(--red)"
    else:
        _streak_str, _streak_clr = "0", "var(--dim)"

    return f"""
  <div id="system-panel">
    <div class="section-title">系统状态</div>
    <div class="sys-grid">
      <div class="sys-card">
        <h4>熔断器</h4>
        <div class="sys-row"><span class="k">状态</span><span class="tier-indicator {tier_cls}">{tier_label} &middot; x{mult:.2f}</span></div>
        <div class="sys-row"><span class="k">连续</span><span class="v" style="color:{_streak_clr}">{_streak_str}</span></div>
        <div class="sys-row"><span class="k">胜率</span><span class="v">{wr:.1%} ({wins}胜 / {losses}负)</span></div>
        <div class="sys-row"><span class="k">日盈亏</span><span class="v" style="color:{_daily_clr}">{_daily_str}</span></div>
        <div class="sys-row"><span class="k">周盈亏</span><span class="v" style="color:{_weekly_clr}">{_weekly_str}</span></div>
      </div>
      <div class="sys-card">
        <h4>决策完整性</h4>
        <div class="sys-row"><span class="k">创建时间</span><span class="v">{created[:19] if created else '暂无'}</span></div>
        <div class="sys-row"><span class="k">版本</span><span class="v">{bundle.get('version', 'v1')}</span></div>
        <div class="sys-row"><span class="k">算法</span><span class="v">SHA-256</span></div>
        <div class="hash">{sha}</div>
      </div>
      <div class="sys-card">
        <h4>模型配置</h4>
        <div class="sys-row"><span class="k">集成</span><span class="v">DC {_dc_w*100:.0f} + MC {_mc_w*100:.0f}</span></div>
        <div class="sys-row"><span class="k">融合</span><span class="v">{fusion_display}</span></div>
        <div class="sys-row"><span class="k">LGBM掺混</span><span class="v">{_lgbm_blend}</span></div>
        <div class="sys-row"><span class="k">校准</span><span class="v">{_cal_desc}</span></div>
        <div class="sys-row"><span class="k">MC模拟</span><span class="v">{_sims:,}次</span></div>
        <div class="sys-row"><span class="k">信任区间</span><span class="v">Wilson</span></div>
      </div>
    </div>
  </div>"""


def _battle_board(ticket, predictions, parlay, breaker_tier=0, breaker_mult=1.0):
    """🎯 统一决策摘要栏（2026-11-27 重构）：合并原6KPI与作战板，消弭0单红字与敞口错漏。"""
    stable = ticket.get("stable", []) if ticket else []
    value = ticket.get("value", []) if ticket else []
    lottery = ticket.get("lottery", []) if ticket else []
    total_stake = float(ticket.get("total_stake") or 0) if ticket else 0.0
    parlay_stake = float(ticket.get("parlay_stake") or 0) if ticket else 0.0
    if ticket and ticket.get("total_exposure") is not None:
        actual_exposure = float(ticket.get("total_exposure") or 0)
    else:
        actual_exposure = total_stake + parlay_stake
    exp_roi = float(ticket.get("expected_roi") or 0) if ticket else 0.0
    bankroll = float(ticket.get("bankroll") or 0) if ticket else 0.0
    n_bets = len(stable) + len(value) + len(lottery)
    n_parlay = len(parlay) if isinstance(parlay, list) else 0
    val_matches = {it.get("match", "") for it in (stable + value)}
    n_val = sum(1 for p in (predictions or []) if _is_value(p, val_matches))

    if n_bets > 0:
        roi_text = f"{exp_roi * 100:+.1f}%"
        roi_color = "var(--green)" if exp_roi > 1e-6 else ("var(--red)" if exp_roi < -1e-6 else "var(--dim)")
    else:
        roi_text = "—"
        roi_color = "var(--dim)"

    if n_bets > 0 or n_parlay > 0:
        action_val = f"{n_bets} 单" + (f" + {n_parlay} 串" if n_parlay else "")
        action_color = "var(--green)"
    else:
        action_val = "空仓观望"
        action_color = "var(--dim)"

    def _mini(name, items, cls):
        return f'<div class="bb-ticket"><span class="bb-tag {cls}">{name}</span><span class="bb-n">{len(items)} 注</span></div>'

    if n_bets == 0:
        reasons = []
        if predictions:
            reasons.append(("联赛禁投", sum(1 for p in predictions if p.get("league_forbidden"))))
            reasons.append(("方向置信不足", sum(1 for p in predictions if p.get("direction_low_confidence"))))
            reasons.append(("合成赔率", sum(1 for p in predictions if p.get("odds_synthetic"))))
            reasons.append(("无正EV", sum(1 for p in predictions if not p.get("kelly_edge"))))
        _rs = " · ".join(f"{k} {v}" for k, v in reasons if v) or "赔率/概率未达门槛"
        foot_html = (
            f'<div class="bb-empty">今日无单注价值推荐 '
            f'<span style="color:var(--dim);font-size:.72rem">（{len(predictions or [])} 场已扫描 · 拦截: {_rs}）</span>'
            f'<span style="font-size:.68rem;color:var(--dim);margin-left:8px">空仓也是决策</span></div>'
        )
    else:
        foot_html = (
            f'<div class="bb-tickets">'
            f'{_mini("稳胆60%", stable, "stable")}{_mini("搏冷30%", value, "value")}{_mini("彩票10%", lottery, "lottery")}'
            f'</div>'
        )

    provenance_summary = _market_follow_summary(predictions)
    provenance_html = (
        f'<span class="provenance-inline" title="方向是否与去水市场一致，以及本场实际用于融合的市场权重">{provenance_summary}</span>'
        if provenance_summary else ""
    )

    try:
        _hero_html = render_hero(predictions or [], load_tier_ctx(_root() / "data" / "state" / "review_ledger.jsonl"),
                                 provenance_html)
    except Exception as _e:
        print(f"[build_site] ⚠ 首屏预测质量区跳过: {_e}")
        _hero_html = ""
    _money_open = "open" if (n_bets or n_parlay) else ""
    return f"""
  {_hero_html}
  <details class="deep-fold money-fold" {_money_open}>
    <summary><span class="deep-fold-title">💰 资金与风控</span>
      <span class="deep-fold-meta">系统处于 shadow 模式 · 敞口 ¥{actual_exposure:.0f} · T{breaker_tier}</span></summary>
  <div class="summary-wrap">
    <div class="summary-strip">
      <div class="sum-cell">
        <div class="sum-label">今日场次</div>
        <div class="sum-val">{len(predictions or [])}</div>
        <div class="sum-sub">{n_val} 场价值候选</div>
      </div>
      <div class="sum-cell">
        <div class="sum-label">今日出手</div>
        <div class="sum-val" style="color:{action_color}">{action_val}</div>
        <div class="sum-sub">{'单注+串关建议' if (n_bets or n_parlay) else '负 EV 不出手'}</div>
      </div>
      <div class="sum-cell">
        <div class="sum-label">实际总敞口</div>
        <div class="sum-val" style="color:var(--amber)">&yen;{actual_exposure:.0f}</div>
        <div class="sum-sub">单注 &yen;{total_stake:.0f} &middot; 串关 &yen;{parlay_stake:.0f}</div>
      </div>
      <div class="sum-cell">
        <div class="sum-label">预期回报</div>
        <div class="sum-val" style="color:{roi_color}">{roi_text}</div>
        <div class="sum-sub">{'三票组合预期 ROI' if n_bets else '无单注不出手'}</div>
      </div>
      <div class="sum-cell">
        <div class="sum-label">资金池 · 熔断</div>
        <div class="sum-val">&yen;{bankroll:.0f}</div>
        <div class="sum-sub" style="color:{'var(--green)' if breaker_tier == 0 else 'var(--red)'}">T{breaker_tier} &middot; x{breaker_mult:.2f}</div>
      </div>
    </div>
    <div class="summary-foot">
      {foot_html}{provenance_html}
      <span style="font-size:0.68rem;color:var(--dim)">资金与敞口统一口径（含串关）</span>
    </div>
  </div>
  </details>"""
