"""比赛卡片与展开抽屉的三个标签页（模型归因 / 赔率边际 / 体彩全玩法）。"""
from __future__ import annotations

from html import escape as _esc
from engine.site.home_hero import load_tier_ctx, tier_chip
from engine.review.hit_layers import draw_zone_enabled, draw_zone_hint, load_draw_zone_ctx
from engine.site import render_fusion_waterfall_html, render_odds_sparkline_svg, render_score_heatmap_html
from engine.site.common import _is_value, _jc_no, _root
from engine.site.match_view import _brief_handicap, _collect_match_risks, _context_chip, _divergence_chip, _format_direction_view, _format_handicap_label, _format_handicap_tip, _fusion_trace_row, _handicap_pick, _model_row, _model_row_empty, _odds_movement_chip, _odds_series_chip, _pred_pick, _prediction_provenance, _prediction_provenance_html


_NJ_COMPANY_LABELS = {
    "平*": "Pinnacle(平*)",
    "36*": "Bet365(36*)",
    "皇*": "皇冠(皇*)",
    "澳*": "澳彩(澳*)",
    "威廉*": "威廉(威廉*)",
    "竟彩官*": "竞彩官方",
    "Inter*": "Interwetten",
    "明*": "明陞(明*)",
}
_NJ_MARKET_LABELS = {
    "europeOdds": "欧赔",
    "handicap": "亚盘",
}


def _njstats_pill_html(nj_intel) -> str:
    """折叠行紧凑胶囊：结构化伤停人数或情报条数（只读参考，不影响预测/EV）。"""
    if not isinstance(nj_intel, dict):
        return ""
    inj = nj_intel.get("injuries")
    if isinstance(inj, dict):
        hc = int(inj.get("home_count") or 0)
        ac = int(inj.get("away_count") or 0)
        if hc + ac > 0:
            hr = int(inj.get("home_played_rate") or 0)
            ar = int(inj.get("away_played_rate") or 0)
            tip = f"鸟叫伤停参考：主队 {hc} 人（累计出场占比 {hr}%）/ 客队 {ac} 人（累计出场占比 {ar}%），不入模"
            return f'<span class="info-chip" title="{_esc(tip, quote=True)}">伤停 主{hc}/客{ac}</span>'
    intel = nj_intel.get("intel")
    if isinstance(intel, list) and intel:
        tip = f"鸟叫赛前情报 {len(intel)} 条（点击展开「模型与归因」查看，只读参考）"
        return f'<span class="info-chip" title="{_esc(tip, quote=True)}">情报 {len(intel)}条</span>'
    return ""


def _njstats_model_extras_html(nj_intel) -> str:
    """「模型与归因」Tab 鸟叫只读参考卡片：伤停 / 赛季 xG·xGA / 赛前情报。"""
    if not isinstance(nj_intel, dict):
        return ""
    blocks = []

    inj = nj_intel.get("injuries")
    if isinstance(inj, dict) and (inj.get("home_count") is not None or inj.get("away_count") is not None):
        hc = int(inj.get("home_count") or 0)
        hr = int(inj.get("home_played_rate") or 0)
        ac = int(inj.get("away_count") or 0)
        ar = int(inj.get("away_played_rate") or 0)
        blocks.append(
            f'<div class="reverse-box">'
            f'<h5>鸟叫伤停（只读参考）</h5>'
            f'<div class="reverse-row"><span class="rk">主队</span><span>{hc}人（累计出场占比 {hr}%）</span></div>'
            f'<div class="reverse-row"><span class="rk">客队</span><span>{ac}人（累计出场占比 {ar}%）</span></div>'
            f'</div>'
        )

    xg = nj_intel.get("xg")
    if isinstance(xg, dict) and any(xg.get(k) is not None for k in ("home", "home_xga", "away", "away_xga")):
        def _fx(v):
            return f"{float(v):.2f}" if isinstance(v, (int, float)) else "—"
        blocks.append(
            f'<div class="reverse-box">'
            f'<h5>鸟叫赛季场均 xG/xGA（不入模）</h5>'
            f'<div class="reverse-row"><span class="rk">主队</span><span>xG {_fx(xg.get("home"))} / xGA {_fx(xg.get("home_xga"))}</span></div>'
            f'<div class="reverse-row"><span class="rk">客队</span><span>xG {_fx(xg.get("away"))} / xGA {_fx(xg.get("away_xga"))}</span></div>'
            f'</div>'
        )

    intel = nj_intel.get("intel")
    if isinstance(intel, list) and intel:
        items_html = ""
        for it in intel[:2]:
            if not isinstance(it, dict):
                continue
            side = str(it.get("side") or "").lower()
            side_tag = "[主]" if side == "home" else ("[客]" if side == "away" else "[讯]")
            title = _esc(str(it.get("title") or ""))
            summary = _esc(str(it.get("summary") or ""))
            items_html += (
                f'<div style="margin-top:6px;font-size:.78rem;line-height:1.45">'
                f'<b>{side_tag} {title}</b>'
                f'{(f"<div style=\"opacity:.78;margin-top:2px\">{summary}</div>") if summary else ""}'
                f'</div>'
            )
        if items_html:
            blocks.append(
                f'<div class="reverse-box">'
                f'<h5>鸟叫赛前情报（只读）</h5>'
                f'{items_html}'
                f'</div>'
            )

    return "".join(blocks)


def _njstats_odds_table_html(nj_intel) -> str:
    """「赔率与边际」Tab 鸟叫多机构初/即盘只读参考表（不参与模型/EV计算）。"""
    if not isinstance(nj_intel, dict):
        return ""
    odds = nj_intel.get("odds")
    if not isinstance(odds, list) or not odds:
        return ""
    rows = ""
    for o in odds:
        if not isinstance(o, dict):
            continue
        init_v = o.get("init") or []
        curr_v = o.get("curr") or []
        if len(init_v) < 3 or len(curr_v) < 3:
            continue
        comp_raw = str(o.get("company") or "")
        mkt_raw = str(o.get("market") or "")
        comp_label = _esc(_NJ_COMPANY_LABELS.get(comp_raw, comp_raw))
        mkt_label = _esc(_NJ_MARKET_LABELS.get(mkt_raw, mkt_raw))
        init_str = _esc(" / ".join(str(x) for x in init_v[:3]))
        curr_str = _esc(" / ".join(str(x) for x in curr_v[:3]))
        rows += (
            f'<tr>'
            f'<td class="src-label">{comp_label}</td>'
            f'<td>{mkt_label}</td>'
            f'<td>{init_str}</td>'
            f'<td>{curr_str}</td>'
            f'</tr>'
        )
    if not rows:
        return ""
    return (
        f'<h5 style="margin: 14px 0 4px 0; color: var(--text-secondary); font-size: 0.7rem; letter-spacing: 0.5px;">'
        f'鸟叫多机构初/即盘参考 <span style="font-weight:500;color:var(--dim)">（只读 · 不参与模型/EV计算）</span></h5>'
        f'<table class="edge-table" style="margin-top: 6px;">'
        f'<tr><th>机构</th><th>盘口</th><th>初盘</th><th>即时盘</th></tr>'
        f'{rows}'
        f'</table>'
    )


def _match_card(p, value_matches, idx, results_map=None, nj_intel=None):
    """Render a compact FotMob-style horizontal match row with expandable detail drawer."""
    hp = (p.get("home_win_prob") or 0) * 100
    dp = (p.get("draw_prob") or 0) * 100
    ap = (p.get("away_win_prob") or 0) * 100
    is_val = _is_value(p, value_matches)
    match_id = p.get("match_id", "")
    jc_no = _jc_no(match_id)
    uid = f"m{idx}"

    odds_h = p.get("home_odds") or 0
    odds_d = p.get("draw_odds") or 0
    odds_a = p.get("away_odds") or 0
    xg_h = p.get("home_xg") or 0
    xg_a = p.get("away_xg") or 0

    kickoff_str = str(p.get("kickoff") or "")
    kickoff_short = kickoff_str[11:16] if len(kickoff_str) >= 16 else (kickoff_str or "—")

    # 确定主推方向用于表格视觉强调
    d_field = p.get("direction") or ""
    if d_field in ("home", "draw", "away"):
        pred_dir = d_field
    elif hp >= dp and hp >= ap:
        pred_dir = "home"
    elif dp >= hp and dp >= ap:
        pred_dir = "draw"
    else:
        pred_dir = "away"

    # 赛果解析（若已完赛则右列显示实际比分，否则显示模型 xG）
    settled_hs = settled_as = None
    settled_badge = ""
    if results_map:
        r = results_map.get(match_id)
        if not r:
            home_team = p.get("home_team", "")
            away_team = p.get("away_team", "")
            if home_team and away_team:
                r = results_map.get(f"{home_team}_vs_{away_team}")
        if r and r.get("home_score") is not None:
            settled_hs, settled_as = int(r["home_score"]), int(r["away_score"])
            ph = p.get("home_win_prob") or 0
            pd_ = p.get("draw_prob") or 0
            pa = p.get("away_win_prob") or 0
            pred_outcome = "home" if (ph >= pd_ and ph >= pa) else ("draw" if (pd_ >= ph and pd_ >= pa) else "away")
            hit = pred_outcome == ("home" if settled_hs > settled_as else "draw" if settled_hs == settled_as else "away")
            hit_icon = "✓" if hit else "✗"
            hit_cls = "hit" if hit else "miss"
            score_rank_html = ""
            top_scores = p.get("top_scores") or []
            _rank = 0
            for _i, item in enumerate(top_scores):
                if isinstance(item, (list, tuple)) and len(item) >= 2 and int(item[0]) == settled_hs and int(item[1]) == settled_as:
                    _rank = _i + 1
                    break
            if _rank > 0:
                _badge_cls = "hit" if _rank <= 5 else ""
                score_rank_html = f' <span class="ar-hit {_badge_cls}" title="比分命中候选第{_rank}位">🎯{_rank}</span>'
            settled_badge = f'<span class="ar-hit {hit_cls}" title="赛果 {settled_hs}-{settled_as}">{hit_icon}</span>{score_rank_html}'

    # 2026-12-28：完赛后比分左移到队名前，xG 保持原位——赛前赛后同列对齐，
    # 避免复盘后 xG 被比分顶掉、看起来像"没了"（命中 ✓/✗ 徽章仍在主推区）。
    home_stat_html = f'<span class="m-team-stat" title="本场模型预期进球 xG">xG {xg_h:.2f}</span>'
    away_stat_html = f'<span class="m-team-stat" title="本场模型预期进球 xG">xG {xg_a:.2f}</span>'
    home_score_html = f'<span class="m-score-left" title="终场比分">{settled_hs}</span>' if settled_hs is not None else ""
    away_score_html = f'<span class="m-score-left" title="终场比分">{settled_as}</span>' if settled_as is not None else ""

    cutoff_early = False
    if settled_hs is None and len(kickoff_short) >= 5 and ":" in kickoff_short:
        try:
            cutoff_early = int(kickoff_short.split(":", 1)[0]) < 9
        except ValueError:
            cutoff_early = False

    had_single = bool(p.get("had_single"))
    hhad_single = bool(p.get("hhad_single"))
    single_html = '<span class="single-tag" title="体彩胜平负/让球支持单关固定投注">单</span>' if (had_single or hhad_single) else ""
    cutoff_html = '<span class="cutoff-tag" title="凌晨开赛场次通常22:00-23:50提前停售，注意提前打票">早截单</span>' if cutoff_early else ""

    # 至多 1 个主状态徽章 + 1 个紧凑风险胶囊 + 全玩法EV提示
    status_badge_html = ""
    if is_val:
        status_badge_html = '<span class="value-badge">价值精选</span>'
    elif p.get("league_forbidden"):
        status_badge_html = '<span class="status-pill forbid" title="送钱区联赛（累计ROI<-5%），此场不出注">禁投联赛</span>'
    elif p.get("league_recovered"):
        status_badge_html = '<span class="status-pill recover" title="该联赛累计送钱但最近5场命中≥60%，已自动解禁">回暖解禁</span>'

    play_ev_html = ""
    _pev = p.get("play_ev")
    if isinstance(_pev, dict) and _pev:
        _play_names = {"ttg": "总进球", "crs": "比分", "hafu": "半全场"}
        _best_play = max(
            ((k, float(v)) for k, v in _pev.items() if isinstance(v, (int, float)) and v > 0),
            key=lambda kv: kv[1],
            default=None,
        )
        if _best_play:
            _pk, _pv = _best_play
            play_ev_html = f'<span class="play-ev-pill" title="体彩全玩法检测到正EV">{_play_names.get(_pk, _pk)} {_pv:+.0%}</span>'

    risks = _collect_match_risks(p)
    risk_pill_html = ""
    if len(risks) == 1:
        _rname, _rdesc = risks[0]
        risk_pill_html = f'<span class="risk-pill" title="{_esc(_rdesc, quote=True)}">⚠ {_rname}</span>'
    elif len(risks) > 1:
        _rtips = " | ".join(f"{n}: {d}" for n, d in risks)
        risk_pill_html = f'<span class="risk-pill" title="{_esc(_rtips, quote=True)}">⚠ {len(risks)}项提醒</span>'

    # 紧凑主推副行：前3最可能比分 + 简明让球 + 风险胶囊
    _top3_scores = []
    for item in (p.get("top_scores") or [])[:3]:
        if isinstance(item, (list, tuple)) and len(item) >= 2:
            _top3_scores.append(f"{item[0]}-{item[1]}")
    brief_scores_html = f'<span class="pred-score">{" / ".join(_top3_scores)}</span>' if _top3_scores else ""
    brief_hcap_html = _brief_handicap(p)
    tier_chip_html = ""
    try:
        tier_chip_html = tier_chip(p, load_tier_ctx(_root() / "data" / "state" / "review_ledger.jsonl"))
    except Exception:
        tier_chip_html = ""
    dz_pill_html = ""
    try:
        _dz = draw_zone_hint(p, load_draw_zone_ctx(_root() / "data" / "state" / "review_ledger.jsonl")) if draw_zone_enabled() else None
        if _dz and _dz["zone"]:
            dz_pill_html = (
                f'<span class="risk-pill" style="opacity:.85" title="{_esc(_dz["text"], quote=True)}">'
                f'平局高发区 · 双选 {_dz["double"]}</span>'
            )
    except Exception:
        dz_pill_html = ""

    nj_pill_html = _njstats_pill_html(nj_intel)
    model_tab = _tab_model(p, uid, nj_intel=nj_intel)
    odds_tab = _tab_odds(p, uid, nj_intel=nj_intel)
    dist_tab = _tab_distribution(p, uid, is_settled=(settled_hs is not None))
    provenance = _prediction_provenance(p)
    provenance_inline = (
        f'模型 {_format_direction_view(provenance["model"])} · '
        f'市场 {_format_direction_view(provenance["market"])} · '
        f'最终 {_format_direction_view(provenance["final"])}'
    )

    def _fmt_odd(v):
        return f"{v:.2f}" if v and v > 0 else "—"

    match_title = f"{p.get('home_team', '')} vs {p.get('away_team', '')}"

    def _render_odd_row(mkt, tag, tag_cls, mkt_label, items, row_single, tag_tip="", hcap_val=None):
        cells_html = ""
        is_settled = settled_hs is not None
        hcap_attr = f' data-hcap="{float(hcap_val):g}"' if hcap_val is not None else ""
        tag_title_attr = f' title="{_esc(tag_tip, quote=True)}"' if tag_tip else ""
        for sel_code, sel_label, dir_cls, prob, odd, is_best, is_ev in items:
            cls_parts = ["odd-cell"]
            if is_best:
                cls_parts.extend(["best", dir_cls])
            if is_ev and not is_settled:
                cls_parts.append("pos-ev")
            dis = " disabled" if (is_settled or not (odd and odd > 1.0)) else ""
            odd_num = f"{odd:.2f}" if (odd and odd > 1.0) else "0"
            if is_settled:
                ev_tip = ' title="已完赛不可选号"'
            elif is_ev and odd and odd > 1.0:
                ev_tip = f' title="模型估值正EV ({(prob * odd - 1):+.1%})"'
            else:
                ev_tip = ""
            cells_html += (
                f'<button type="button" class="{" ".join(cls_parts)}"{dis}{ev_tip}'
                f' data-mid="{_esc(match_id, quote=True)}"'
                f' data-jc="{_esc(jc_no, quote=True)}"'
                f' data-match="{_esc(match_title, quote=True)}"'
                f' data-mkt="{mkt}"'
                f' data-mkt-label="{_esc(mkt_label, quote=True)}"'
                f'{hcap_attr}'
                f' data-sel="{sel_code}"'
                f' data-sel-label="{_esc(sel_label, quote=True)}"'
                f' data-odd="{odd_num}"'
                f' data-prob="{prob:.4f}"'
                f' data-is-top="{"1" if is_best else "0"}"'
                f' data-single="{"1" if row_single else "0"}">'
                f'<span class="oc-p">{prob * 100:.0f}%</span>'
                f'<span class="oc-o">{_fmt_odd(odd)}</span>'
                f'</button>'
            )
        return (
            f'<div class="odd-row">'
            f'<span class="mkt-tag {tag_cls}"{tag_title_attr}>{tag}</span>'
            f'{cells_html}'
            f'</div>'
        )

    _hp_raw = p.get("home_win_prob") or 0
    _dp_raw = p.get("draw_prob") or 0
    _ap_raw = p.get("away_win_prob") or 0
    had_items = [
        ("h", "主胜", "home", _hp_raw, odds_h, pred_dir == "home", bool(odds_h and odds_h > 1.0 and 0.01 < (_hp_raw * odds_h - 1) <= 0.30)),
        ("d", "平局", "draw", _dp_raw, odds_d, pred_dir == "draw", bool(odds_d and odds_d > 1.0 and 0.01 < (_dp_raw * odds_d - 1) <= 0.30)),
        ("a", "客胜", "away", _ap_raw, odds_a, pred_dir == "away", bool(odds_a and odds_a > 1.0 and 0.01 < (_ap_raw * odds_a - 1) <= 0.30)),
    ]
    odds_rows_html = _render_odd_row("had", "不让", "", "胜平负", had_items, had_single, tag_tip="胜平负（不让球）")

    hev = p.get("handicap_ev") or {}
    hcap = p.get("handicap", hev.get("handicap"))
    h_probs = hev.get("probs") or p.get("posterior_handicap_probs") or {}
    h_odds = hev.get("odds") or {}
    h_edges = hev.get("edges") or {}
    hhp = float(h_probs.get("home") or p.get("handicap_home_prob") or 0)
    hdp = float(h_probs.get("draw") or p.get("handicap_draw_prob") or 0)
    hap = float(h_probs.get("away") or p.get("handicap_away_prob") or 0)
    hoh = float(h_odds.get("home") or p.get("handicap_home_odds") or 0)
    hod = float(h_odds.get("draw") or p.get("handicap_draw_odds") or 0)
    hoa = float(h_odds.get("away") or p.get("handicap_away_odds") or 0)
    if hcap is not None and (any(o > 1.0 for o in (hoh, hod, hoa)) or any(pr > 0 for pr in (hhp, hdp, hap))):
        h_cn = _format_handicap_label(hcap)
        h_tip = _format_handicap_tip(hcap)
        h_best = "home" if (hhp >= hdp and hhp >= hap) else ("draw" if (hdp >= hhp and hdp >= hap) else "away")
        def _h_ev_flag(k, prob, odd):
            ev = h_edges.get(k)
            if isinstance(ev, (int, float)):
                return 0.01 < ev <= 0.30
            return bool(odd and odd > 1.0 and 0.01 < (prob * odd - 1) <= 0.30)
        hhad_items = [
            ("hh", "让胜", "home", hhp, hoh, h_best == "home" and hhp > 0, _h_ev_flag("home", hhp, hoh)),
            ("hd", "让平", "draw", hdp, hod, h_best == "draw" and hdp > 0, _h_ev_flag("draw", hdp, hod)),
            ("ha", "让客", "away", hap, hoa, h_best == "away" and hap > 0, _h_ev_flag("away", hap, hoa)),
        ]
        odds_rows_html += _render_odd_row("hhad", h_cn, "hhad", h_cn, hhad_items, hhad_single, tag_tip=h_tip, hcap_val=hcap)

    return f"""
  <div class="match {'value-pick' if is_val else ''}">
    <div class="match-header">
      <div class="m-meta" title="{_esc(kickoff_str, quote=True)}">
        <div class="m-meta-top">
          <button type="button" class="star-btn" data-star-mid="{_esc(match_id, quote=True)}" title="收藏关注本场">☆</button>
          <span class="m-kickoff">{kickoff_short}</span>
          <span class="jc-no" title="竞彩编号">{jc_no}</span>
          {single_html}{cutoff_html}
        </div>
        <span class="league-tag">{p.get('competition', '')}</span>
      </div>

      <div class="m-teams">
        <div class="m-team-row">
          {home_score_html}
          <span class="m-team-name {'fav' if pred_dir == 'home' else ''}">{p.get('home_team', '')}</span>
          {home_stat_html}
        </div>
        <div class="m-team-row">
          {away_score_html}
          <span class="m-team-name {'fav' if pred_dir == 'away' else ''}">{p.get('away_team', '')}</span>
          {away_stat_html}
        </div>
      </div>

      <div class="m-probs">
        {odds_rows_html}
        <div class="prob-bar">
          <div class="prob-seg h" style="width:{hp:.1f}%"></div>
          <div class="prob-seg d" style="width:{dp:.1f}%"></div>
          <div class="prob-seg a" style="width:{ap:.1f}%"></div>
        </div>
      </div>

      <div class="m-pick">
        <div class="m-pick-top">{_pred_pick(p)}{settled_badge or status_badge_html}{play_ev_html}</div>
        <div class="m-pick-sub">{tier_chip_html}{brief_scores_html}{brief_hcap_html}{risk_pill_html}{dz_pill_html}{nj_pill_html}</div>
        <div class="m-pick-sub provenance-inline" title="原始模型是独立统计判断；市场由赔率去水得到；最终是两者按实际权重融合">{provenance_inline}</div>
      </div>

      <div class="m-chevron">&#9662;</div>
    </div>
    <div class="match-detail"><template class="detail-tpl">
      <div class="tab-bar">
        <button class="tab-btn active" data-tab="{uid}-model">模型与归因</button>
        <button class="tab-btn" data-tab="{uid}-odds">赔率与边际</button>
        <button class="tab-btn" data-tab="{uid}-dist">体彩全玩法</button>
      </div>
      <div class="tab-content active" id="{uid}-model">{_fusion_trace_row(p)}{model_tab}</div>
      <div class="tab-content" id="{uid}-odds">{odds_tab}</div>
      <div class="tab-content" id="{uid}-dist">{dist_tab}</div>
    </template></div>
  </div>"""


def _tab_model(p, uid, nj_intel=None):
    """模型 tab: signal strip, model_raw vs market_fair vs djyy vs final, Elo, Wilson, + DJYY xG/ injuries."""
    model_raw = p.get("model_raw") or {}
    market_fair = p.get("market_fair")
    djyy = p.get("djyy_model_prob")
    final_h = p.get("home_win_prob") or 0
    final_d = p.get("draw_prob") or 0
    final_a = p.get("away_win_prob") or 0
    elo_home = p.get("elo_home")
    elo_away = p.get("elo_away")
    wilson = p.get("wilson_trust") or 0
    conf = p.get("confidence") or 0

    risks = _collect_match_risks(p)
    risk_banner = ""
    if risks:
        _r_lines = "<br>".join(f"<b>⚠ {n}</b>：{d}" for n, d in risks)
        risk_banner = f'<div class="risk-banner">{_r_lines}</div>'

    _hcap_full = _handicap_pick(p)
    _chips = [f'<span class="info-chip">置信度 <b>{conf:.0%}</b></span>']
    for _ch in (
        _odds_movement_chip(p),
        _odds_series_chip(p),
        _divergence_chip(p),
        _context_chip(p),
    ):
        if _ch:
            _chips.append(_ch)
    if _hcap_full:
        _chips.append(f'<span class="info-chip">{_hcap_full}</span>')
    signal_strip = f'<div class="signal-strip">{"".join(_chips)}</div>'

    # ===== DJYY 增强数据 =====
    xg_html = ""
    djyy_xg = p.get("djyy_xg") or {}
    if djyy_xg:
        xg_home = float(djyy_xg.get("home_avg") or 0)
        xg_away = float(djyy_xg.get("away_avg") or 0)
        max_xg = max(2.0, xg_home, xg_away)
        h_pct = (xg_home / max_xg) * 100 if max_xg > 0 else 0
        a_pct = (xg_away / max_xg) * 100 if max_xg > 0 else 0
        xg_html = f"""
      <div class="xg-compare">
        <h5>DJYY 历史场均 xG (近5场平均，非本场模型xG)</h5>
        <div class="xg-bar-row">
          <span class="xg-bar-label">主队</span>
          <div class="xg-bar-track"><div class="xg-bar-fill home" style="width:{h_pct}%">{xg_home:.2f}</div></div>
        </div>
        <div class="xg-bar-row">
          <span class="xg-bar-label">客队</span>
          <div class="xg-bar-track"><div class="xg-bar-fill away" style="width:{a_pct}%">{xg_away:.2f}</div></div>
        </div>
      </div>"""

    rest_html = ""
    rest_days = p.get("rest_days") or {}
    if rest_days:
        rh = rest_days.get("home") or 7
        ra = rest_days.get("away") or 7
        h_color = "var(--red)" if rh <= 2 else "var(--amber)" if rh <= 4 else "var(--green)"
        a_color = "var(--red)" if ra <= 2 else "var(--amber)" if ra <= 4 else "var(--green)"
        rest_html = f"""
      <div class="xg-compare">
        <h5>赛程密度 (距上场天数)</h5>
        <div class="xg-bar-row">
          <span class="xg-bar-label">主队</span>
          <div class="xg-bar-track"><div class="xg-bar-fill" style="width:{min(rh/7*100, 100)}%; background:{h_color}">{rh}天</div></div>
        </div>
        <div class="xg-bar-row">
          <span class="xg-bar-label">客队</span>
          <div class="xg-bar-track"><div class="xg-bar-fill" style="width:{min(ra/7*100, 100)}%; background:{a_color}">{ra}天</div></div>
        </div>
      </div>"""

    inj_html = ""
    injuries = p.get("injuries") or {}
    if injuries:
        h_cnt = injuries.get("home_count", 0)
        h_att = injuries.get("home_attackers", 0)
        a_cnt = injuries.get("away_count", 0)
        a_att = injuries.get("away_attackers", 0)
        h_warn = "⚠️" if h_att >= 1 else ""
        a_warn = "⚠️" if a_att >= 1 else ""
        inj_html = f"""
      <div class="reverse-box">
        <h5>伤停预警</h5>
        <div class="reverse-row"><span class="rk">主队</span><span>伤停{h_cnt}人{h_warn} (含攻击线{h_att}人)</span></div>
        <div class="reverse-row"><span class="rk">客队</span><span>伤停{a_cnt}人{a_warn} (含攻击线{a_att}人)</span></div>
      </div>"""

    rows = ""
    mr_h = model_raw.get("home", 0) * 100 if model_raw else 0
    mr_d = model_raw.get("draw", 0) * 100 if model_raw else 0
    mr_a = model_raw.get("away", 0) * 100 if model_raw else 0
    rows += _model_row("DC+MC 原始", mr_h, mr_d, mr_a)

    if market_fair and len(market_fair) >= 3:
        mf_h = market_fair[0] * 100
        mf_d = market_fair[1] * 100
        mf_a = market_fair[2] * 100
        rows += _model_row("Shin公平", mf_h, mf_d, mf_a)
    else:
        rows += _model_row_empty("Shin公平")

    if djyy and djyy.get("home"):
        dj_h = djyy.get("home", 0) * 100
        dj_d = djyy.get("draw", 0) * 100
        dj_a = djyy.get("away", 0) * 100
        rows += _model_row("DJYY模型", dj_h, dj_d, dj_a)
    else:
        rows += _model_row_empty("DJYY模型")

    rows += _model_row("最终融合", final_h * 100, final_d * 100, final_a * 100)

    elo_html = ""
    if elo_home is not None and elo_away is not None:
        elo_diff = (elo_home or 0) - (elo_away or 0)
        elo_html = f"""
      <div class="elo-row">
        <div class="elo-chip"><div class="elo-label">主队Elo</div><div class="elo-val" style="color:var(--blue)">{elo_home:.0f}</div></div>
        <div class="elo-chip"><div class="elo-label">客队Elo</div><div class="elo-val" style="color:var(--red)">{elo_away:.0f}</div></div>
        <div class="elo-chip"><div class="elo-label">Elo差值</div><div class="elo-val" style="color:{'var(--green)' if elo_diff > 0 else 'var(--red)'}">{elo_diff:+.0f}</div></div>
      </div>"""

    wilson_pct = (wilson or 0) * 100
    wilson_html = f"""
      <div class="wilson-meter">
        <div class="wilson-label">Wilson信任分</div>
        <div class="wilson-track"><div class="wilson-fill" style="width:{wilson_pct:.0f}%"></div></div>
        <div class="wilson-val">{wilson_pct:.1f}% 置信权重</div>
      </div>"""

    nj_extras_html = _njstats_model_extras_html(nj_intel)
    extras = "".join(x for x in (xg_html, rest_html, inj_html, nj_extras_html) if x)
    extras_grid = f'<div class="detail-grid">{extras}</div>' if extras else ""

    waterfall_html = render_fusion_waterfall_html(p)
    return f"""
      {risk_banner}
      {signal_strip}
      {_prediction_provenance_html(p)}
      {waterfall_html}
      <table class="model-table">
        <tr><th>信号源</th><th class="prob-bar-cell">主 / 平 / 客 概率分布</th></tr>
        {rows}
      </table>
      {extras_grid}
      {elo_html}
      {wilson_html}"""


def _tab_odds(p, uid, nj_intel=None):
    """赔率 tab: honest multi-bookie comparison (no fake Sporttery fallback) + split Fair Edge vs raw EV."""
    odds_h = p.get("home_odds") or 0
    odds_d = p.get("draw_odds") or 0
    odds_a = p.get("away_odds") or 0
    handicap = p.get("handicap", "")
    market_fair = p.get("market_fair")
    final_h = p.get("home_win_prob", 0)
    final_d = p.get("draw_prob", 0)
    final_a = p.get("away_win_prob", 0)

    is_synthetic = bool(p.get("odds_synthetic", False))
    src_label = "模型合成" if is_synthetic else "体彩官方"
    sporttery_odds = p.get("sporttery_odds") or {}
    st_h = sporttery_odds.get("home") or odds_h
    st_d = sporttery_odds.get("draw") or odds_d
    st_a = sporttery_odds.get("away") or odds_a

    # 2. Bet365（绝不回退到体彩赔率）
    bet365_odds = p.get("bet365_odds") or {}
    b365_h = bet365_odds.get("home")
    b365_d = bet365_odds.get("draw")
    b365_a = bet365_odds.get("away")

    # 3. Pinnacle（若缺原始赔率，优先用 cross_market 去水隐含反推公平赔率，绝不回退体彩）
    pinn_odds = p.get("pinnacle_odds") or {}
    pinn_h = pinn_odds.get("home")
    pinn_d = pinn_odds.get("draw")
    pinn_a = pinn_odds.get("away")
    pinn_label = "Pinnacle"
    if not any(v and v > 0 for v in (pinn_h, pinn_d, pinn_a)):
        cm = (p.get("lgbm_inputs") or {}).get("cross_market") or {}
        ph_imp = cm.get("pin_implied_home") or 0
        pd_imp = cm.get("pin_implied_draw") or 0
        pa_imp = cm.get("pin_implied_away") or 0
        if ph_imp > 0 and pd_imp > 0 and pa_imp > 0:
            pinn_label = "Pinnacle(隐含公平)"
            pinn_h = 1.0 / ph_imp
            pinn_d = 1.0 / pd_imp
            pinn_a = 1.0 / pa_imp

    # 4. DJYY 模型赔率（反向计算）
    djyy_odds = p.get("djyy_model_prob") or {}
    djyy_h = 1 / djyy_odds.get("home") if djyy_odds.get("home") and djyy_odds.get("home") > 0 else None
    djyy_d = 1 / djyy_odds.get("draw") if djyy_odds.get("draw") and djyy_odds.get("draw") > 0 else None
    djyy_a = 1 / djyy_odds.get("away") if djyy_odds.get("away") and djyy_odds.get("away") > 0 else None

    def _o(v):
        return f"{v:.2f}" if v and v > 0 else "-"

    bookies_html = f"""
      <table class="edge-table" style="margin-top: 8px;">
        <tr><th>来源</th><th>主胜</th><th>平局</th><th>客胜</th></tr>
        <tr><td class="src-label">{src_label}</td><td>{_o(st_h)}</td><td>{_o(st_d)}</td><td>{_o(st_a)}</td></tr>
        <tr><td class="src-label">Bet365</td><td>{_o(b365_h)}</td><td>{_o(b365_d)}</td><td>{_o(b365_a)}</td></tr>
        <tr><td class="src-label">{pinn_label}</td><td>{_o(pinn_h)}</td><td>{_o(pinn_d)}</td><td>{_o(pinn_a)}</td></tr>
        <tr><td class="src-label" style="color:var(--purple);">DJYY模型</td><td>{_o(djyy_h)}</td><td>{_o(djyy_d)}</td><td>{_o(djyy_a)}</td></tr>
      </table>"""

    # Implied probs from raw odds
    imp_h = (1 / odds_h * 100) if odds_h else 0
    imp_d = (1 / odds_d * 100) if odds_d else 0
    imp_a = (1 / odds_a * 100) if odds_a else 0

    has_mf = bool(market_fair and len(market_fair) >= 3)
    sf_h = market_fair[0] * 100 if has_mf else 0
    sf_d = market_fair[1] * 100 if has_mf else 0
    sf_a = market_fair[2] * 100 if has_mf else 0

    # 去水边际 (Fair Edge = 模型概率 - Shin公平概率) 与 含水 EV (模型概率 * 赔率 - 1)
    fair_h = (final_h * 100 - sf_h) if has_mf else None
    fair_d = (final_d * 100 - sf_d) if has_mf else None
    fair_a = (final_a * 100 - sf_a) if has_mf else None

    ev_h = ((final_h * odds_h - 1.0) * 100) if (odds_h and odds_h > 0 and not is_synthetic) else None
    ev_d = ((final_d * odds_d - 1.0) * 100) if (odds_d and odds_d > 0 and not is_synthetic) else None
    ev_a = ((final_a * odds_a - 1.0) * 100) if (odds_a and odds_a > 0 and not is_synthetic) else None

    def _fair_cls(v):
        if v is None:
            return ""
        return "edge-pos" if v > 1.5 else "edge-neg" if v < -1.5 else ""

    def _ev_cls(v):
        if v is None:
            return ""
        return "edge-pos" if v > 0 else "edge-neg" if v < 0 else ""

    def _fmt_pp(v):
        return f"{v:+.1f}pp" if v is not None else "—"

    def _fmt_ev(v):
        return f"{v:+.1f}%" if v is not None else "—"

    # Reverse odds analysis
    upset = p.get("reverse_upset_risk") or 0
    direction = p.get("reverse_direction") or ""
    compression = p.get("reverse_compression") or 0

    # Same odds
    same_matched = p.get("same_odds_matched") or 0
    same_conf = p.get("same_odds_confidence") or 0
    same_bias = p.get("same_odds_bias") or ""
    combo_boost = float(p.get("combo_boost") or 0)
    if not same_matched:
        same_bias_str = "样本不足（未启用）"
    elif isinstance(same_bias, (list, tuple)) and len(same_bias) == 3:
        try:
            _sb = [float(x) for x in same_bias]
            if all(abs(x) < 1e-4 for x in _sb):
                same_bias_str = "中性（无显著偏差）"
            else:
                same_bias_str = f"主{_sb[0]*100:+.1f}% / 平{_sb[1]*100:+.1f}% / 客{_sb[2]*100:+.1f}%"
        except (TypeError, ValueError):
            same_bias_str = "中性"
    else:
        same_bias_str = str(same_bias) if same_bias else "中性"
    combo_boost_str = "—" if abs(combo_boost) < 1e-4 else f"{combo_boost:+.2f}"

    spark_html = render_odds_sparkline_svg(p)
    return f"""
      <div class="odds-grid">
        <div class="odds-box"><div class="ob-label">主胜</div><div class="ob-val">{_o(odds_h)}</div></div>
        <div class="odds-box"><div class="ob-label">平局</div><div class="ob-val">{_o(odds_d)}</div></div>
        <div class="odds-box"><div class="ob-label">客胜</div><div class="ob-val">{_o(odds_a)}</div></div>
        <div class="odds-box"><div class="ob-label">让球</div><div class="ob-val">{_format_handicap_label(handicap) if handicap not in ("", None) else '暂无'}</div></div>
      </div>
      {spark_html}
      <h5 style="margin: 14px 0 4px 0; color: var(--text-secondary); font-size: 0.7rem; text-transform: uppercase; letter-spacing: 0.5px;">多源赔率对比 <span style="font-weight:500;color:var(--dim);text-transform:none">（无真实数据时显示 -，不回退体彩赔率）</span></h5>
      {bookies_html}
      {_njstats_odds_table_html(nj_intel)}
      <table class="edge-table">
        <tr><th>结果</th><th>赔率</th><th>含水隐含</th><th>Shin公平</th><th>模型</th><th>去水边际</th><th>含水 EV</th></tr>
        <tr>
          <td>主胜</td><td>{_o(odds_h)}</td><td>{imp_h:.1f}%</td><td>{f'{sf_h:.1f}%' if has_mf else '—'}</td><td>{final_h*100:.1f}%</td>
          <td class="{_fair_cls(fair_h)}">{_fmt_pp(fair_h)}</td>
          <td class="{_ev_cls(ev_h)}">{_fmt_ev(ev_h)}</td>
        </tr>
        <tr>
          <td>平局</td><td>{_o(odds_d)}</td><td>{imp_d:.1f}%</td><td>{f'{sf_d:.1f}%' if has_mf else '—'}</td><td>{final_d*100:.1f}%</td>
          <td class="{_fair_cls(fair_d)}">{_fmt_pp(fair_d)}</td>
          <td class="{_ev_cls(ev_d)}">{_fmt_ev(ev_d)}</td>
        </tr>
        <tr>
          <td>客胜</td><td>{_o(odds_a)}</td><td>{imp_a:.1f}%</td><td>{f'{sf_a:.1f}%' if has_mf else '—'}</td><td>{final_a*100:.1f}%</td>
          <td class="{_fair_cls(fair_a)}">{_fmt_pp(fair_a)}</td>
          <td class="{_ev_cls(ev_a)}">{_fmt_ev(ev_a)}</td>
        </tr>
      </table>
      <div class="odds-meta-grid">
        <div class="reverse-box">
          <h5>逆向赔率分析</h5>
          <div class="reverse-row"><span class="rk">冷门风险</span><span style="color:{'var(--red)' if upset > 40 else 'var(--text)'}; font-weight:700;">{upset:.0f}%</span></div>
          <div class="reverse-row"><span class="rk">方向</span><span>{direction if direction else '暂无'}</span></div>
          <div class="reverse-row"><span class="rk">压缩比</span><span>{compression:.2f}</span></div>
        </div>
        <div class="same-odds-box">
          <h5>同赔历史</h5>
          <div class="reverse-row"><span class="rk">匹配场次</span><span style="font-weight:700;">{same_matched}</span></div>
          <div class="reverse-row"><span class="rk">历史置信</span><span>{same_conf:.0%}</span></div>
          <div class="reverse-row"><span class="rk">偏差</span><span>{same_bias_str}</span></div>
          <div class="reverse-row"><span class="rk">组合加成</span><span style="color:{'var(--green)' if combo_boost > 0 else 'var(--dim)'}">{combo_boost_str}</span></div>
        </div>
      </div>"""


def _tab_distribution(p, uid, is_settled: bool = False):
    """体彩全玩法与分布 tab: 5×5热力图, 波胆(crs_odds), 总进球(ttg_odds), 半全场(hafu_odds), xG."""
    top_scores = p.get("top_scores")
    total_goals = p.get("posterior_total_goals") or p.get("total_goals")
    xg_h = p.get("home_xg", 0)
    xg_a = p.get("away_xg", 0)
    match_id = p.get("match_id", "")
    jc_no = _jc_no(match_id)
    match_title = f"{p.get('home_team', '')} vs {p.get('away_team', '')}"

    try:
        from engine.strategy.multi_play_ev import parse_crs_odds, parse_ttg_odds, parse_hafu_odds
        crs_map = parse_crs_odds(p.get("crs_odds") or {})
        ttg_map = parse_ttg_odds(p.get("ttg_odds") or {})
        hafu_map = parse_hafu_odds(p.get("hafu_odds") or {})
    except Exception:
        crs_map, ttg_map, hafu_map = {}, {}, {}

    heatmap_html = render_score_heatmap_html(p, crs_map, match_id, jc_no, match_title, is_settled)

    # 1) 波胆矩阵 (含官方 crs_odds 与正EV标记)
    scores_html = ""
    if top_scores and isinstance(top_scores, list) and len(top_scores) > 0:
        cells = ""
        for item in top_scores[:12]:
            score_label = ""
            prob = 0.0
            pair = None
            if isinstance(item, dict):
                score_label = str(item.get("score", ""))
                prob = float(item.get("prob", 0) or 0)
            elif isinstance(item, (list, tuple)) and len(item) >= 3:
                score_label = f"{item[0]}-{item[1]}"
                prob = float(item[2] or 0)
                try:
                    pair = (int(item[0]), int(item[1]))
                except (TypeError, ValueError):
                    pair = None
            elif isinstance(item, (list, tuple)) and len(item) == 2:
                score_label = str(item[0])
                prob = float(item[1] or 0)
            if pair is None and "-" in score_label:
                _sp = score_label.split("-", 1)
                try:
                    pair = (int(_sp[0]), int(_sp[1]))
                except ValueError:
                    pair = None
            odd = crs_map.get(pair, 0.0) if pair else 0.0
            ev = (prob * odd - 1.0) if (odd > 1.0 and prob > 0) else 0.0
            is_pos = 0.01 < ev <= 0.30
            odd_html = f'<div class="sc-odd">@{odd:.1f}</div>' if odd > 1.0 else ""
            ev_html = f'<div class="sc-ev-badge">+EV {ev*100:.0f}%</div>' if is_pos else ""
            if odd > 1.0 and pair and not is_settled:
                cells += (
                    f'<button type="button" class="score-cell odd-cell{" pos-ev" if is_pos else ""}"'
                    f' data-mid="{_esc(match_id, quote=True)}" data-jc="{_esc(jc_no, quote=True)}"'
                    f' data-match="{_esc(match_title, quote=True)}" data-mkt="crs" data-mkt-label="波胆"'
                    f' data-sel="{pair[0]}:{pair[1]}" data-sel-label="波胆{pair[0]}-{pair[1]}"'
                    f' data-odd="{odd:.2f}" data-prob="{prob:.4f}" data-is-top="0" data-single="1">'
                    f'<div class="sc-score">{_esc(score_label)}</div>'
                    f'<div class="sc-prob">{prob*100:.1f}%</div>'
                    f'{odd_html}{ev_html}</button>'
                )
            else:
                cells += (
                    f'<div class="score-cell{" pos-ev" if is_pos else ""}">'
                    f'<div class="sc-score">{_esc(score_label)}</div>'
                    f'<div class="sc-prob">{prob*100:.1f}%</div>'
                    f'{odd_html}{ev_html}</div>'
                )
        if cells:
            _crs_note = " · 含体彩官方波胆赔率（点击可加串关单）" if crs_map else ""
            scores_html = f'<div style="margin-bottom:6px;font-size:0.68rem;color:var(--dim);letter-spacing:0.4px;">波胆预测{_crs_note}</div><div class="scores-grid">{cells}</div>'
    else:
        scores_html = '<div style="font-size:0.72rem;color:var(--dim);font-style:italic;margin-bottom:12px;">比分分布暂无数据</div>'

    # 2) 总进球分布 (含官方 ttg_odds 与正EV标记，支持一键入串关单)
    goals_html = ""
    if isinstance(total_goals, dict):
        total_goals = [[int(float(k)), v[1] if isinstance(v, (list, tuple)) and len(v) > 1 else (v if isinstance(v, (int, float)) else 0)]
                       for k, v in total_goals.items()]
    if total_goals and isinstance(total_goals, list) and len(total_goals) > 0:
        max_prob = max((item.get("prob", 0) if isinstance(item, dict) else (item[1] if isinstance(item, (list, tuple)) and len(item) > 1 else 0) for item in total_goals), default=1) or 1
        bars = ""
        for item in total_goals:
            if isinstance(item, dict):
                label = item.get("goals", item.get("label", ""))
                prob = float(item.get("prob", 0) or 0)
            elif isinstance(item, (list, tuple)) and len(item) >= 2:
                label = item[0]
                prob = float(item[1] or 0)
            else:
                continue
            try:
                g_int = 7 if str(label).strip().startswith("7") else int(float(label))
            except (TypeError, ValueError):
                g_int = None
            disp_lbl = "7+球" if g_int == 7 else (f"{g_int}球" if g_int is not None else str(label))
            odd = ttg_map.get(g_int, 0.0) if g_int is not None else 0.0
            ev = (prob * odd - 1.0) if (odd > 1.0 and prob > 0) else 0.0
            pct = (prob / max_prob) * 100
            if odd > 1.0 and g_int is not None and not is_settled:
                odd_tag = (
                    f'<button type="button" class="ttg-pick-btn odd-cell"'
                    f' data-mid="{_esc(match_id, quote=True)}" data-jc="{_esc(jc_no, quote=True)}"'
                    f' data-match="{_esc(match_title, quote=True)}" data-mkt="ttg" data-mkt-label="总进球"'
                    f' data-sel="{g_int}" data-sel-label="{_esc(disp_lbl, quote=True)}"'
                    f' data-odd="{odd:.2f}" data-prob="{prob:.4f}" data-is-top="0" data-single="1"'
                    f' title="点击将总进球 {disp_lbl} 加入模拟串关">@{odd:.1f}</button>'
                )
            elif odd > 1.0:
                odd_tag = f'<span style="font-size:0.66rem;color:var(--blue);font-weight:700;width:44px;text-align:right;flex-shrink:0;">@{odd:.1f}</span>'
            else:
                odd_tag = ""
            ev_tag = f'<span class="tag-ev">+EV {ev*100:.0f}%</span>' if (0.01 < ev <= 0.30) else ""
            bars += f"""
          <div class="goal-bar-row">
            <span class="goal-bar-label">{_esc(disp_lbl)}</span>
            <div class="goal-bar-track"><div class="goal-bar-fill" style="width:{pct:.0f}%">{prob*100:.1f}%</div></div>
            {odd_tag}{ev_tag}
          </div>"""
        _ttg_note = " · 含体彩官方总进球赔率" if ttg_map else ""
        goals_html = f'<div style="margin:14px 0 6px;font-size:0.68rem;color:var(--dim);letter-spacing:0.4px;">总进球分布{_ttg_note}</div><div class="goals-bars">{bars}</div>'
    else:
        goals_html = '<div style="font-size:0.72rem;color:var(--dim);font-style:italic;margin:12px 0;">总进球分布暂无数据</div>'

    # 3) 半全场矩阵 (htft + 官方 hafu_odds，支持点击入串关单)
    hafu_html = ""
    htft = p.get("htft") or {}
    _hafu_names = {"HH": "胜胜", "HD": "胜平", "HA": "胜负", "DH": "平胜", "DD": "平平", "DA": "平负", "AH": "负胜", "AD": "负平", "AA": "负负"}
    _hafu_codes = [c for c in _hafu_names if (c in htft or c in hafu_map)]
    if _hafu_codes:
        if htft:
            _hafu_codes.sort(key=lambda c: -float(htft.get(c, 0) or 0))
        else:
            _hafu_codes.sort(key=lambda c: float(hafu_map.get(c, 999) or 999))
        h_cells = ""
        for code in _hafu_codes[:6]:
            prob = float(htft.get(code, 0) or 0)
            odd = float(hafu_map.get(code, 0) or 0)
            ev = (prob * odd - 1.0) if (odd > 1.0 and prob > 0) else 0.0
            is_pos = 0.01 < ev <= 0.30
            prob_txt = f"{prob*100:.1f}%" if prob > 0 else "—"
            odd_txt = f"@{odd:.2f}" if odd > 1.0 else "—"
            ev_txt = f'<span class="tag-ev" style="margin-left:0">+{ev*100:.0f}%</span>' if is_pos else ""
            if odd > 1.0 and not is_settled:
                h_cells += (
                    f'<button type="button" class="hafu-cell odd-cell{" pos-ev" if is_pos else ""}"'
                    f' data-mid="{_esc(match_id, quote=True)}" data-jc="{_esc(jc_no, quote=True)}"'
                    f' data-match="{_esc(match_title, quote=True)}" data-mkt="hafu" data-mkt-label="半全场"'
                    f' data-sel="{code}" data-sel-label="{_hafu_names[code]}"'
                    f' data-odd="{odd:.2f}" data-prob="{prob:.4f}" data-is-top="0" data-single="1">'
                    f'<div class="hafu-top"><span>{_hafu_names[code]}</span><span style="color:var(--blue)">{odd_txt}</span></div>'
                    f'<div class="hafu-sub"><span>{prob_txt}</span>{ev_txt}</div>'
                    f'</button>'
                )
            else:
                h_cells += (
                    f'<div class="hafu-cell{" pos-ev" if is_pos else ""}">'
                    f'<div class="hafu-top"><span>{_hafu_names[code]}</span><span style="color:var(--blue)">{odd_txt}</span></div>'
                    f'<div class="hafu-sub"><span>{prob_txt}</span>{ev_txt}</div>'
                    f'</div>'
                )
        hafu_html = f'<div style="margin:14px 0 6px;font-size:0.68rem;color:var(--dim);letter-spacing:0.4px;">半全场预测 TOP6</div><div class="hafu-grid">{h_cells}</div>'

    # 4) xG comparison
    max_xg = max(xg_h, xg_a, 0.1)
    xg_h_pct = (xg_h / (max_xg * 1.3)) * 100
    xg_a_pct = (xg_a / (max_xg * 1.3)) * 100
    xg_html = f"""
      <div class="xg-compare">
        <h5>本场模型预期进球 (Poisson/DC xG)</h5>
        <div class="xg-bar-row">
          <span class="xg-bar-label">{p.get('home_team', 'Home')[:8]}</span>
          <div class="xg-bar-track"><div class="xg-bar-fill home" style="width:{xg_h_pct:.0f}%">{xg_h:.2f}</div></div>
        </div>
        <div class="xg-bar-row">
          <span class="xg-bar-label">{p.get('away_team', 'Away')[:8]}</span>
          <div class="xg-bar-track"><div class="xg-bar-fill away" style="width:{xg_a_pct:.0f}%">{xg_a:.2f}</div></div>
        </div>
      </div>"""

    return f"{heatmap_html}{scores_html}{goals_html}{hafu_html}{xg_html}"
