"""单场比赛的展示片段：方向/来源/让球/风险/最佳 EV 等（纯函数，输入 prediction dict，输出 HTML 片段）。"""
from __future__ import annotations

from engine.site.common import _prob3


def _odds_movement_chip(p):
    """赔率变动信号标签（初盘→即时盘变化对比）"""
    sina = p.get("sina_odds")
    if not sina:
        return ""
    ini = sina.get("initial_odds") or {}
    cur = sina.get("current_odds") or {}
    mv = sina.get("movement") or {}
    # 生成 初盘→即时盘 对比（变化超过 3% 才显示）
    arrows = []
    colors = {"down": "↓", "up": "↑", "flat": "→"}
    _names = {"home": "主", "draw": "平", "away": "客"}
    for sel in ["home", "draw", "away"]:
        a, b = ini.get(sel), cur.get(sel)
        if not a or not b or a <= 0 or b <= 0:
            continue
        chg = (b - a) / a
        if abs(chg) >= 0.03:
            direction = mv.get(sel, "up" if chg > 0 else "down")
            arrows.append(f"{_names[sel]}{a:.2f}→{b:.2f}{colors.get(direction,'→')}")
    if not arrows:
        return ""
    return f'<span class="info-chip" style="color:var(--purple)">赔率变动 {" ".join(arrows)}</span>'


def _odds_series_chip(p):
    """水位时间序列标签（2026-08-05 盘口系统修复）：展示累积快照与近期资金流"""
    sina = p.get("sina_odds")
    if not sina:
        return ""
    ser = sina.get("series") or {}
    pts = ser.get("points", 0)
    if pts < 2:
        return ""
    parts = [f"水位监控 {pts}次"]
    for side, key in (("主", "recent_home"), ("客", "recent_away")):
        v = ser.get(key)
        if v is not None and abs(v) >= 0.5:
            arrow = "↓" if v < 0 else "↑"
            parts.append(f"{side}{arrow}{abs(v):.1f}%")
    span = ser.get("span_min")
    if span:
        parts.append(f"跨{span:.0f}min")
    return f'<span class="info-chip" style="color:var(--teal, #14b8a6)">{" · ".join(parts)}</span>'


def _direction_view(value):
    probs = _prob3(value)
    if probs is None:
        return None
    idx = max(range(3), key=lambda i: probs[i])
    return idx, probs[idx]


def _format_direction_view(view):
    if view is None:
        return "—"
    return f"{('主胜', '平局', '客胜')[view[0]]} {view[1]:.0%}"


def _prediction_provenance(p):
    probs = _prob3([
        p.get("home_win_prob"), p.get("draw_prob"), p.get("away_win_prob"),
    ])
    final = _direction_view(probs)
    direction = p.get("direction")
    if probs is not None and direction in ("home", "draw", "away"):
        idx = ("home", "draw", "away").index(direction)
        final = (idx, probs[idx])
    return {
        "model": _direction_view(p.get("model_raw")),
        "market": _direction_view(p.get("market_fair")),
        "final": final,
    }


def _market_reading(p):
    views = _prediction_provenance(p)
    market, final = views["market"], views["final"]
    if market is None or final is None:
        return ""
    labels = ("主胜", "平局", "客胜")
    if final[0] != market[0]:
        return f"市场比最终倾向更看好{labels[market[0]]}；最终融合更看好{labels[final[0]]}"
    gap = (final[1] - market[1]) * 100
    if gap > 3:
        return f"最终融合比市场更看好{labels[final[0]]}，高 {gap:.0f} 个百分点"
    if gap < -3:
        return f"市场比最终融合更看好{labels[final[0]]}，高 {-gap:.0f} 个百分点"
    return "最终倾向与市场基本一致"


def _effective_weight_text(p):
    weights = p.get("fusion_effective_weights")
    if not isinstance(weights, dict):
        return ""
    vals = [float(weights.get(k) or 0) for k in ("model", "market", "djyy")]
    return f"实际权重：模型 {vals[0]:.0%} · 市场 {vals[1]:.0%} · DJYY {vals[2]:.0%}"


def _prediction_provenance_html(p):
    views = _prediction_provenance(p)
    labels = (("原始模型", "model"), ("市场", "market"), ("最终", "final"))
    cells = "".join(
        f'<div><span>{label}</span><strong>{_format_direction_view(views[key])}</strong></div>'
        for label, key in labels
    )
    reading = _market_reading(p)
    weights = _effective_weight_text(p)
    details = "".join(f'<p>{text}</p>' for text in (reading, weights) if text)
    return f'<div class="provenance-box"><div class="provenance-grid">{cells}</div>{details}</div>'


def _market_follow_summary(predictions):
    views = [_prediction_provenance(p) for p in (predictions or [])]
    paired = [v for v in views if v["market"] is not None and v["final"] is not None]
    agreements = sum(v["market"][0] == v["final"][0] for v in paired)
    # 只在有市场数据的场次上求平均，与左侧"跟随市场 x/y 场"同分母
    weight_rows = [
        p.get("fusion_effective_weights") for p, v in zip(predictions or [], views)
        if v["market"] is not None and isinstance(p.get("fusion_effective_weights"), dict)
    ]
    parts = []
    if paired:
        parts.append(f"最终跟随市场 {agreements}/{len(paired)} 场")
    if weight_rows:
        avg_market = sum(float(w.get("market") or 0) for w in weight_rows) / len(weight_rows)
        parts.append(f"平均市场权重 {avg_market:.0%}")
    return " · ".join(parts)


def _divergence_chip(p):
    """模型 vs 市场分歧信号：分歧大 = 模型独立判断（高信息量），分歧小 = 跟随市场"""
    model = p.get("model_raw") or {}
    market = p.get("market_fair")
    # 市场分歧候选（2026-08-05）：非模型方向但有显著正 EV 的赔率，被方向纪律拦下
    md = p.get("market_disagreement") or {}
    md_chips = []
    for sel, info in md.items():
        md_chips.append(f'{sel[0].upper()}+EV <b>{info["ev"]:.0%}</b>')
    md_html = ""
    if md_chips:
        _chips = " ".join(md_chips)
        md_html = f'<span class="info-chip" style="color:var(--amber)">市场分歧 {_chips}（纪律拦下）</span>'
    if not model or not market or len(market) < 3:
        return md_html
    _probs = [model.get("home", 0), model.get("draw", 0), model.get("away", 0)]
    div = max(abs(_probs[i] - market[i]) for i in range(3))
    if div > 0.15:
        return md_html + f'<span class="info-chip" style="color:var(--red)">模型vs市场分歧 <b>{div:.0%}</b></span>'
    if div > 0.08:
        return md_html + f'<span class="info-chip" style="color:var(--amber)">分歧 <b>{div:.0%}</b></span>'
    return md_html


def _context_chip(p):
    """比赛情境 chips（2026-08-30）：动机/裁判/伤停——有数据才显示，无数据零噪音。"""
    ctx = p.get("context") or {}
    parts = []
    st = ctx.get("stakes")
    if st:
        if isinstance(st, dict):
            a = str(st.get("home") or st.get("主") or "")[:6]
            b = str(st.get("away") or st.get("客") or "")[:6]
            if a or b:
                parts.append(f"动机 {a}|{b}")
        else:
            parts.append("动机 " + str(st)[:12])
    if ctx.get("referee"):
        parts.append("裁判 " + str(ctx["referee"])[:8])
    inj = ctx.get("injuries") or {}
    if inj.get("home_attackers") or inj.get("away_attackers"):
        parts.append(f"伤停 {inj.get('home_attackers', 0)}+{inj.get('away_attackers', 0)}")
    if not parts:
        return ""
    return f'<span class="info-chip" style="color:var(--dim)">{" · ".join(parts)}</span>'


def _fusion_trace_row(p):
    """融合归因链（2026-08-30）：本步 fusion_trace 落盘的可视化——哪几步动了概率。"""
    tr = p.get("fusion_trace") or []
    if not tr:
        return ""
    steps = " &rarr; ".join(str(t.get("step", "")) for t in tr)
    last = tr[-1].get("after") if tr else None
    _tail = ""
    if isinstance(last, (list, tuple)) and len(last) == 3:
        _tail = f'<span style="margin-left:8px">末态 H{last[0]:.3f} D{last[1]:.3f} A{last[2]:.3f}</span>'
    return (f'<div style="font-size:0.68rem;color:var(--dim);margin:0 0 6px;padding:6px 8px;'
            f'background:var(--surface2);border-radius:6px">'
            f'<b style="color:var(--text-secondary)">融合归因链</b> {steps}{_tail}</div>')


def _pred_pick(p):
    """生成明确的预测结论。

    优先用 direction 字段（含 R1 平局改判），与结算/串关口径一致；
    否则回退 argmax。避免卡片显示"主胜"而数据里 direction=draw 的矛盾。

    2026-10-13（issue #1）：合成赔率场次加「不可投注」标记。
    外部用户报"竞彩未开盘但生成胜平负推荐"——下注层其实早就拦住合成赔率
    （engine/main.py:1016，曾因此对 8 笔共 ¥67,353 押在模拟赔率上），
    selfcheck 也有告警，但**卡片上看不出差别**：读者只看到"预测 主胜 75%"，
    以为能照着买。合成赔率是 1/(final*1.05) 反推的，去水后≈模型自己的输出，
    把它佯装成市场结论才是问题所在。
    """
    d = p.get("direction") or ""
    if d in ("home", "draw", "away"):
        prob = p.get(f"{'home_win_prob' if d == 'home' else ('draw_prob' if d == 'draw' else 'away_win_prob')}") or 0
        cls = "home" if d == "home" else ("draw" if d == "draw" else "away")
        label = {"home": "主胜", "draw": "平局", "away": "客胜"}[d]
        base = f'<span class="pick-label">预测</span> <span class="pick-val {cls}">{label} {prob:.0%}</span>'
    else:
        ph = p.get("home_win_prob") or 0
        pd = p.get("draw_prob") or 0
        pa = p.get("away_win_prob") or 0
        if ph >= pd and ph >= pa:
            base = f'<span class="pick-label">预测</span> <span class="pick-val home">主胜 {ph:.0%}</span>'
        elif pd >= ph and pd >= pa:
            base = f'<span class="pick-label">预测</span> <span class="pick-val draw">平局 {pd:.0%}</span>'
        else:
            base = f'<span class="pick-label">预测</span> <span class="pick-val away">客胜 {pa:.0%}</span>'

    # 合成赔率（无真实盘口）：明确标注不可投注，避免被当成可执行建议
    if p.get("odds_synthetic"):
        base += (' <span class="pick-val" style="font-size:.75em;border-color:#e6a23c;color:#e6a23c"'
                 ' title="该场无真实盘口，赔率由模型概率反推（1/(p×1.05)）。'
                 '数学上必然负 EV，系统不会对其下注；此概率仅供算法参考，不构成投注建议">'
                 '⚠ 无盘口·不可投注</span>')
    return base


def _format_handicap_label(hcap) -> str:
    """将竞彩让球数值转成一眼分清主客的中文标签（主让N / 主受N / 平手）。"""
    try:
        v = float(hcap)
    except (TypeError, ValueError):
        return str(hcap)
    mag = f"{abs(v):g}"
    if v < 0:
        return f"主让{mag}"
    if v > 0:
        return f"主受{mag}"
    return "平手"


def _format_handicap_tip(hcap) -> str:
    """让球方向一句话悬停说明（永远以主队为基准）。"""
    try:
        v = float(hcap)
    except (TypeError, ValueError):
        return "主队先让/受让后的胜平负"
    mag = f"{abs(v):g}"
    if v < 0:
        return f"主队让{mag}球（主队开场先减{mag}球再算胜平负）"
    if v > 0:
        return f"主队受让{mag}球（客队让{mag}球，主队开场先加{mag}球再算胜平负）"
    return "平手盘（不让球）"


def _handicap_probs(p):
    """让球盘三方向概率（主/平/客）：与赔率格、展开抽屉同源。

    优先级：handicap_ev.probs（最终）→ posterior_handicap_probs（后验）→ handicap_*_prob（纯模型原始）。
    2026-12 修复：列表里的"让-1 客83%"曾直接取纯模型原始概率，与旁边赔率格的最终概率(43%)
    以及"最终跟随市场"的主结论互相矛盾。
    """
    hev = p.get("handicap_ev") or {}
    probs = hev.get("probs") or p.get("posterior_handicap_probs") or {}
    h, d, a = probs.get("home"), probs.get("draw"), probs.get("away")
    if h is None or d is None or a is None:
        h, d, a = p.get("handicap_home_prob"), p.get("handicap_draw_prob"), p.get("handicap_away_prob")
    return float(h or 0), float(d or 0), float(a or 0)


def _handicap_pick(p):
    """让球玩法预测结论（竞彩 hhad）"""
    hcap = p.get("handicap")
    if hcap is None:
        return ""
    hhp, hdp, hap = _handicap_probs(p)
    if not (hhp or hdp or hap):
        return ""
    label = "主胜" if hhp >= hdp and hhp >= hap else ("平局" if hdp >= hhp and hdp >= hap else "客胜")
    prob = max(hhp, hdp, hap)
    edge = p.get("handicap_kelly_edge")
    cls = "home" if hhp >= hdp and hhp >= hap else ("draw" if hdp >= hhp and hdp >= hap else "away")
    edge_html = f' <span class="pick-val {cls}" style="font-size:.85em">让球EV {edge:+.0%}</span>' if edge is not None else ""
    h_cn = _format_handicap_label(hcap)
    h_tip = _format_handicap_tip(hcap)
    # 2026-08-06 UI 修复：让球盘明显化——独立标签+背景色+tooltip，与"预测（模型观点）"区分
    # 2026-08-06 v2：三方向 EV 全量展示——argmax 只显示概率最高方向，
    # 但让球平/让球主常有正 EV 藏在窄区间+高赔率里，逐个方向标出正 EV
    ev_html = ""
    _hev = p.get("handicap_ev") or {}
    _edges = _hev.get("edges") or {}
    if _edges:
        _ev_labels = {"home": "让球主", "draw": "让球平", "away": "让球客"}
        for _dir in ("home", "draw", "away"):
            _e = _edges.get(_dir)
            if _e is not None and _e > 0.005:  # 正 EV 才展示
                _ev_cls = "draw" if _dir == "draw" else _dir
                _star = " ⭐" if _dir == "draw" else ""  # 让球平正EV是隐藏价值，高亮
                # 2026-08-07：>30% edge 多为脏数据/赔率错位，sanity check 已设
                # recommended=False 不出注——页面需标注"超限"避免误读为强信号
                _over = " ⚠超限" if _e > 0.30 else ""
                ev_html += (f' <span class="pick-val {_ev_cls}" style="font-size:.78em;'
                            f'border-color:{"var(--purple)" if _dir=="draw" else {"home":"var(--green)","away":"var(--red)"}[_dir]};'
                            f'background:rgba(147,51,234,0.08)" '
                            f'title="模型概率×市场赔率-1。edge>30% 超出可信区间，系统不据此出注">'
                            f'{_ev_labels[_dir]} +EV {_e:+.0%}{_star}{_over}</span>')
    return (f'<span class="pick-label hcap-label" title="让球玩法（市场盘口观点）：{h_tip}，与上方模型预测不同源">'
            f'让球盘 {h_cn}</span> '
            f'<span class="pick-val {cls}" style="border-color:{ {"home":"var(--green)","draw":"var(--purple)","away":"var(--red)"}[cls] }">'
            f'{label} {prob:.0%}</span>{edge_html}{ev_html}')


def _pred_score(p):
    """预测比分（前5个最可能比分）"""
    # 2026-08-05: 3→5。账本 113 场实证：top3 命中 38% vs top5 52%，
    # 高进球场次(≥3球,占一半) top3 仅 16%——前3个被 1-0/1-1 占满，
    # DJYY 实际给了 8-10 个比分，主推 3 个浪费了能中的第4/5个。
    top_scores = p.get("top_scores")
    if not top_scores or not isinstance(top_scores, list) or len(top_scores) == 0:
        return ""
    scores = []
    for item in top_scores[:5]:
        if isinstance(item, (list, tuple)) and len(item) >= 3:
            scores.append(f"{item[0]}-{item[1]}")
    if scores:
        # 2026-08-06 UI 修复：明确"预测比分"（模型观点），避免与赛果混淆
        return f' <span class="pick-label" title="模型预测的最可能比分（非赛果）">预测比分</span> <span class="pred-score">{" / ".join(scores)}</span>'
    return ""


def _collect_match_risks(p):
    """汇总单场风险提醒，避免卡片头部徽章堆叠，详情进模型 tab 展示"""
    risks = []
    if p.get("draw_alert"):
        _dmsg = {
            "cold_draw": "冷门平局：一方被看好但平局风险偏高",
            "league_draw": "联赛平局：高平联赛 + 市场平局被低估（R1 改判）",
            "balanced_draw": "均势平局：双方接近，平局被低估",
        }.get(p.get("draw_alert"), "均势平局：双方接近，平局被低估")
        risks.append(("平局预警", _dmsg))
    if p.get("prob_band_60_risk"):
        risks.append(("60%+反向风险", "该联赛高置信反向样本≥2场，60%+段已降档"))
    if p.get("prob_band_5060"):
        risks.append(("50-60%盲点", "50-60%概率段=平局盲点区，已降档"))
    if (p.get("freshness") or {}).get("risk") in ("watch", "alert"):
        risks.append(("数据新鲜度", "数据新鲜度风险（watch/alert）"))
    return risks


def _brief_handicap(p):
    """主列表紧凑让球结论（完整多方向 EV 保留在展开抽屉）"""
    hcap = p.get("handicap")
    if hcap is None:
        return ""
    hhp, hdp, hap = _handicap_probs(p)
    if not (hhp or hdp or hap):
        return ""
    label = "主" if hhp >= hdp and hhp >= hap else ("平" if hdp >= hhp and hdp >= hap else "客")
    prob = max(hhp, hdp, hap)
    h_cn = _format_handicap_label(hcap)
    h_tip = _format_handicap_tip(hcap)
    return (f'<span class="hcap-label" title="让球盘最终概率（与右侧赔率格、展开抽屉同源）；{h_tip}">'
            f'{h_cn} {label}{prob:.0%}</span>')


def _format_play_outcome(play, sel):
    """将全玩法选项转成一眼能看懂的中文标签（如 0球 / 1-0 / 胜胜）。"""
    if sel is None:
        return ""
    if play == "ttg":
        try:
            g = int(sel)
            return "7+球" if g >= 7 else f"{g}球"
        except (TypeError, ValueError):
            return str(sel)
    if play == "crs":
        if isinstance(sel, (tuple, list)) and len(sel) >= 2:
            return f"{sel[0]}-{sel[1]}"
        return str(sel)
    if play == "hafu":
        _hafu_cn = {
            "HH": "胜胜", "HD": "胜平", "HA": "胜负",
            "DH": "平胜", "DD": "平平", "DA": "平负",
            "AH": "负胜", "AD": "负平", "AA": "负负",
        }
        return _hafu_cn.get(str(sel).upper(), str(sel))
    return str(sel)


def _best_match_ev(p):
    """提取单场跨玩法（胜平负 / 让球 / 全玩法）最佳正EV信息: (edge, label, odd_str)"""
    candidates = []
    # 2026-12-29 补齐（自检页探测「合成赔率不进首页 EV 卡片」）：合成赔率由模型概率自生成，
    # 胜平负/凯利 EV 属自指（prob×odds(prob)），不得入选；让球/全玩法 EV 走各自市场字段，不受影响。
    _odds_synth = bool(p.get("odds_synthetic"))
    _dir_names = (("home", "主胜"), ("draw", "平局"), ("away", "客胜"))
    for k, lbl in _dir_names:
        prob = p.get(f"{'home_win' if k == 'home' else ('away_win' if k == 'away' else 'draw')}_prob") or 0
        odd = p.get(f"{k}_odds") or 0
        if not _odds_synth and odd and odd > 1.0 and prob > 0:
            ev = prob * odd - 1.0
            if 0.01 < ev <= 0.35:
                candidates.append((ev, f"胜平负·{lbl}", f"@{odd:.2f}"))
    _ke = p.get("kelly_edge")
    if not _odds_synth and isinstance(_ke, (int, float)) and _ke > 0.01:
        _kd = p.get("direction") or "home"
        _kl = {"home": "主胜", "draw": "平局", "away": "客胜"}.get(_kd, _kd)
        _ko = p.get(f"{_kd}_odds") or 0
        candidates.append((float(_ke), f"胜平负·{_kl}", f"@{_ko:.2f}" if _ko and _ko > 1.0 else ""))

    hev = p.get("handicap_ev") or {}
    hcap = hev.get("handicap", p.get("handicap"))
    h_edges = hev.get("edges") or {}
    h_odds = hev.get("odds") or {}
    if hcap is not None and isinstance(h_edges, dict):
        h_cn = _format_handicap_label(hcap)
        for k, lbl in (("home", "让胜"), ("draw", "让平"), ("away", "让客")):
            ev = h_edges.get(k)
            odd = h_odds.get(k) or 0
            if isinstance(ev, (int, float)) and 0.01 < ev <= 0.35:
                candidates.append((float(ev), f"{h_cn}·{lbl}", f"@{odd:.2f}" if odd and odd > 1.0 else ""))

    _pev = p.get("play_ev") or {}
    if isinstance(_pev, dict) and _pev:
        _pnames = {"ttg": "总进球", "crs": "比分", "hafu": "半全场"}
        _play_detail = {}
        try:
            from engine.strategy.multi_play_ev import evaluate_all_plays
            for _pr in evaluate_all_plays(p):
                if _pr.best_sel is not None:
                    _sel_txt = _format_play_outcome(_pr.play, _pr.best_sel)
                    _sel_odd = (_pr.odds or {}).get(_pr.best_sel)
                    _sel_prob = (_pr.probs or {}).get(_pr.best_sel)
                    _play_detail[_pr.play] = (_sel_txt, _sel_odd, _sel_prob)
        except Exception:
            _play_detail = {}
        for k, ev in _pev.items():
            if isinstance(ev, (int, float)) and 0.01 < ev <= 0.35:
                pname = _pnames.get(k, str(k))
                det = _play_detail.get(k)
                if det and det[0]:
                    _sel_txt, _sel_odd, _sel_prob = det
                    _lbl_full = f"{pname}·{_sel_txt}"
                    _parts = []
                    if _sel_odd and _sel_odd > 1.0:
                        _parts.append(f"@{float(_sel_odd):.2f}")
                    if _sel_prob and _sel_prob > 0:
                        _p_tag = f"概率{float(_sel_prob):.1%}" if float(_sel_prob) < 0.1 else f"概率{float(_sel_prob):.0%}"
                        if float(_sel_prob) < 0.15:
                            _p_tag += "·博冷高赔"
                        _parts.append(f"({_p_tag})")
                    candidates.append((float(ev), _lbl_full, " ".join(_parts)))
                else:
                    candidates.append((float(ev), pname, ""))

    if not candidates:
        return (0.0, "", "")
    return max(candidates, key=lambda x: x[0])


def _model_row(label, h, d, a):
    return f"""
        <tr>
          <td class="src-label">{label}</td>
          <td class="prob-bar-cell">
            <div class="mini-bar">
              <div class="mb-h" style="width:{h:.1f}%">{h:.0f}</div>
              <div class="mb-d" style="width:{d:.1f}%">{d:.0f}</div>
              <div class="mb-a" style="width:{a:.1f}%">{a:.0f}</div>
            </div>
          </td>
        </tr>"""


def _model_row_empty(label):
    return f"""
        <tr>
          <td class="src-label">{label}</td>
          <td class="prob-bar-cell"><span style="font-size:0.65rem;color:var(--dim);">暂无</span></td>
        </tr>"""
