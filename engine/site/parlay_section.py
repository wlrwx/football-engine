"""串关相关分区：串关建议、比分串、串关结算复盘。"""
from __future__ import annotations

import json
from html import escape as _esc
from engine.site.common import _jc_no, _root, _settle_badge, _tk_key


def _site_spf_status(predictions):
    """竞彩胜平负在售状态：({match_id: "ok"|"no_spf"}, 有快照的日期集合)。

    数据源是 duty 入库的站点板快照（odds 三位齐全才算在售）。匹配复用挑战侧的
    match_prediction——「同场」的定义必须和提交/结算侧一致，不能另造一套。
    只用于页面标注（issue #1），不参与选腿/EV/账本。
    """
    status, dates = {}, set()
    try:
        from scripts.challenge_hourly import match_prediction
    except Exception:
        return status, dates
    by_date = {}
    for p in predictions or []:
        mid = str(p.get("match_id") or "")
        if len(mid) >= 10:
            by_date.setdefault(mid[:10], []).append(p)
    for d, preds in by_date.items():
        f = _root() / "data" / "state" / "njstats" / "site_odds" / f"{d}.json"
        if not f.exists():
            continue
        try:
            snap = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        dates.add(d)
        index = {(p.get("home_team", ""), p.get("away_team", "")): p for p in preds}
        for m in snap.get("matches") or []:
            p = match_prediction(index, m.get("home", ""), m.get("away", ""))
            if not p:
                continue
            odds = m.get("odds") or []
            ok = (len(odds) >= 3
                  and all(isinstance(o, (int, float)) and o > 1.0 for o in odds[:3]))
            mid = p.get("match_id")
            status[mid] = "ok" if ok or status.get(mid) == "ok" else "no_spf"
    return status, dates


def _parlay_section(ticket, predictions, st_index=None):
    """串关方案（2026-08-08 新增；2026-08-13 用户确认保留——竞彩主流玩法）。

    数学纪律：串关吃双重抽水，模型概率高估（账本校准 0.55-0.60 段命中率仅 31.6%）。
    串票 EV 用账本校准命中率计算，只推荐 cal_ev>0 的；负 EV 串票 ⚠ 展示不出注；
    无腿/全负 → 空仓并展示校准表（为什么不该串）。
    """
    if not ticket:
        return ""
    # 旧格式 ticket（无 parlay key，2026-08-08 之前生成）不显示串关区，
    # 避免把"未计算过串关"误显示成"空仓"
    if "parlay" not in ticket:
        return ""
    parlay = ticket.get("parlay", [])
    cal = ticket.get("parlay_calibration", {})
    if not parlay and not cal and not ticket.get("reference_parlays"):
        return ""

    sel_map = {"home": "主胜", "draw": "平局", "away": "客胜"}
    spf_status, snap_dates = _site_spf_status(predictions)

    def _ticket_state(t):
        legs = t.get("legs") or []
        dates = {str(lg.get("match_id", ""))[:10] for lg in legs}
        if not (dates & snap_dates):
            return "unverified"          # 没有当日快照：无法验证，保持原标注
        ok = bool(legs) and all(spf_status.get(lg.get("match_id")) == "ok" for lg in legs)
        return "ok" if ok else "reference"

    def _legs_html(t):
        html = ""
        for lg in t.get("legs", []):
            sel = lg.get("sel", "")
            _hp = lg.get("hit_prob")
            _cp = lg.get("cal_prob")
            _mp = lg.get("market_prob")
            _src = lg.get("source", "fusion")
            # 概率标注：融合腿显示 模型→校准；市场腿显示 市场公平→市场段实测
            if _src == "market":
                _prob_label = f"市场{(_mp or 0)*100:.0f}%→实际{(_hp or 0)*100:.0f}%"
                _src_badge = '<span class="pick-val away" style="font-size:.7em;margin-right:4px">市场</span>'
            else:
                _prob_label = (f"{lg.get('prob', 0)*100:.0f}%→{(_hp or _cp or 0)*100:.0f}%"
                               if _hp or _cp else f"{lg.get('prob', 0)*100:.0f}%")
                _src_badge = '<span class="pick-val home" style="font-size:.7em;margin-right:4px">模型</span>'
            _st = spf_status.get(lg.get("match_id"))
            _leg_date = str(lg.get("match_id", ""))[:10]
            if _st == "no_spf":
                _st_badge = ('<span class="pick-val draw" style="font-size:.68em;margin-left:4px" '
                             'title="站点快照显示该场胜平负未开售；此处是参考盘口赔率，不可按此投注">'
                             '竞彩未开售</span>')
            elif _st is None and _leg_date in snap_dates:
                _st_badge = ('<span class="pick-val draw" style="font-size:.68em;margin-left:4px" '
                             'title="站点快照中找不到该场，无法确认竞彩在售；按参考盘口展示">'
                             '未确认在售</span>')
            else:
                _st_badge = ""
            html += (f'<div class="ticket-item"><span class="ti-match"><span class="jc-no" '
                     f'style="font-size:.62rem;padding:1px 5px;margin-right:4px">{_jc_no(lg.get("match", ""))}</span>'
                     f'{_src_badge}{lg.get("home", "")} vs '
                     f'{lg.get("away", "")} <span style="opacity:.6">[{lg.get("league", "")}]</span> '
                     f'<span class="pick-val {"home" if sel=="home" else ("draw" if sel=="draw" else "away")}" '
                     f'style="font-size:.8em">{sel_map.get(sel, sel)} {_prob_label}</span></span>'
                     f'<span class="ti-odds">@{lg.get("odds", 0):.2f}</span>{_st_badge}</div>')
        return html

    def _ticket_html(t):
        state = _ticket_state(t)
        rec = t.get("recommended", False) and state != "reference"
        src = t.get("source", "calibrated")
        ptype = t.get("type", "")
        if t.get("recommended") and state == "reference":
            badge = ('<span class="pick-val draw" style="font-size:.75em" '
                     'title="含竞彩未开售/未确认在售的腿；EV 按参考盘口计算，系统不据此出注">'
                     '⚠ 仅参考·竞彩未确认在售</span>')
        elif rec:
            badge = '<span class="pick-val home" style="font-size:.75em">⭐ 正EV 推荐</span>'
        elif t.get("cal_ev", 0) > 0 and "未验证" in (t.get("note") or ""):
            badge = ('<span class="pick-val draw" style="font-size:.75em" '
                     'title="校准EV来自账本分段命中率（样本内估计），走查回放显示入选腿无样本外优势，小注娱乐">'
                     '🎯 娱乐串·样本外未验证</span>')
        elif src == "market":
            badge = ('<span class="pick-val draw" style="font-size:.75em" '
                     'title="市场热门腿串关，期望为负（水钱），小注娱乐，勿重注">🎯 娱乐串</span>')
        else:
            badge = ('<span class="pick-val draw" style="font-size:.75em" '
                     'title="校准后负EV，系统不据此出注">⚠ 负EV</span>')
        _card_style = ("border-left:3px solid var(--green)" if rec
                       else "border-left:3px solid var(--amber)" if state == "reference"
                       else "border-left:3px solid var(--border-light)")
        # 市场腿串票用市场口径 ROI 标注（诚实），推荐串用校准口径
        ev = t.get("cal_ev", 0)
        if src == "market" and not rec:
            roi = t.get("market_roi", t.get("cal_roi", 0))
            ev = t.get("market_ev", ev)
            roi_label = "市场ROI"
        else:
            roi = t.get("cal_roi", 0)
            roi_label = "校准ROI"
        ev_html = (f'<span class="ts-chip"><div class="ts-label">{roi_label}</div>'
                   f'<div class="ts-val" style="color:{("var(--green)" if ev > 0 else "var(--red)")}">'
                   f'{"+" if ev > 0 else ""}{ev:.1f}元 ({roi:+.0%})</div></span>')
        return f"""
    <div class="ticket-card" style="{_card_style}">
      <h4 class="{'stable' if rec else 'lottery'}" style="display:flex;justify-content:space-between;align-items:center">
        <span>{ptype} {badge}{_settle_badge((st_index or {}).get(_tk_key(t)), t.get('stake', 0))}</span>
        <span style="font-size:.7rem;opacity:.7">全中@{t.get('total_odds', 0):.2f} · 实际命中率 {t.get('hit_prob_cal', 0)*100:.0f}%</span>
      </h4>
      {_legs_html(t)}
      <div class="ticket-summary" style="margin-top:6px">
        <div class="ts-chip"><div class="ts-label">投入</div><div class="ts-val">&yen;{t.get('stake', 0):.0f}</div></div>
        {ev_html}
        <div class="ts-chip"><div class="ts-label">最高奖金</div><div class="ts-val" style="color:var(--amber)">&yen;{t.get('potential', 0):.0f}</div></div>
        {f'<div class="ts-chip"><div class="ts-label">容错</div><div class="ts-val" style="color:var(--purple);font-size:.72rem">{t.get("worst_win", 0):.0f}元</div></div>' if t.get("worst_win") else ''}
      </div>
      <div style="font-size:.7rem;opacity:.65;margin-top:4px">{t.get('note', '')}</div>
    </div>"""

    cal_html = ""
    if cal:
        table = cal.get("table", {})
        overall = cal.get("overall", 0.433)
        n = cal.get("n", 0)
        rows = "".join(
            f"<tr><td>≥{float(k):.2f}</td><td>{v*100:.0f}%</td></tr>"
            for k, v in sorted(table.items(), key=lambda kv: float(kv[0]))
        )
        try:
            _ks = sorted(table.items(), key=lambda kv: float(kv[0]))
            _tk, _tv = _ks[-1]
            _cal_top_note = (
                f"账本实测：模型概率 ≥{float(_tk):.2f} 的腿实际命中 {_tv*100:.0f}%"
                f"（数据驱动，随账本自动更新）。"
            )
        except Exception:
            _cal_top_note = ""
        cal_html = f"""
  <details style="margin-top:8px;font-size:.75rem;color:var(--text-secondary)">
    <summary>串关为什么难赚钱？账本校准表（{n} 场，整体命中 {overall*100:.0f}%）</summary>
    <table style="margin-top:6px;border-collapse:collapse">
      <tr><th style="padding:2px 8px;text-align:left">模型概率段</th><th style="padding:2px 8px">实际命中率</th></tr>
      {rows}
      <tr><td style="padding:2px 8px">整体</td><td style="padding:2px 8px;text-align:center">{overall*100:.0f}%</td></tr>
    </table>
    <div style="margin-top:4px">串关 = 各腿命中率连乘 × 赔率连乘，天然吃双重抽水。{_cal_top_note}
    绝大多数串票期望为负，标 🎯 娱乐串的小注参与即可；价值选腿尚未通过样本外验证（E17），当前不授予 ⭐。</div>
  </details>"""

    if not parlay:
        _pool_n = ticket.get("parlay_pool_n")
        if isinstance(_pool_n, int) and _pool_n > 0:
            _why = f"可串池只有 {_pool_n} 条腿（2串1 需要 ≥2 条）"
        elif _pool_n == 0:
            _why = "可串池为空：没有腿同时过赔率区间与价值门槛（校准命中率×赔率）"
        else:
            _why = "无可串腿：未过价值门槛或不足 2 条"
        ref_parlays = ticket.get("reference_parlays")
        if ref_parlays is None and predictions:
            try:
                from engine.strategy.reference_plan import build_reference_plan
                ref_parlays = build_reference_plan(
                    predictions, calibration=ticket.get("parlay_calibration")
                ).get("parlays", [])
            except Exception:
                ref_parlays = []
        ref_p_html = ""
        if ref_parlays:
            _sel_zh = {"home": "主胜", "draw": "平局", "away": "客胜"}
            _prows = ""
            for rp in ref_parlays:
                _legs_txt = " + ".join(
                    f"{_jc_no(lg.get('match_id', ''))} {_esc(lg.get('home_team', ''))}vs{_esc(lg.get('away_team', ''))}[{_sel_zh.get(lg.get('selection', ''), lg.get('selection', ''))}@{float(lg.get('odds') or 0):.2f}]"
                    for lg in (rp.get("legs") or [])
                )
                _co = float(rp.get("combined_odds") or 0)
                _cp = float(rp.get("cal_prob") or 0)
                _cr = float(rp.get("cal_roi") or 0)
                _prows += (
                    f'<div class="ticket-item">'
                    f'<span class="ti-match"><b>{_esc(rp.get("parlay_type", "2串1"))}</b> · {_legs_txt} '
                    f'<span class="tag-warn" style="background:var(--surface2);color:var(--text-secondary)">参考·¥0</span></span>'
                    f'<span class="ti-odds">合赔@{_co:.2f} · 校准命中{_cp*100:.0f}% · 校准EV {_cr*100:+.1f}%</span>'
                    f'</div>'
                )
            ref_p_html = f"""
  <div class="ticket-card" style="margin-top:8px;border-left:3px solid var(--blue);opacity:.94">
    <h4 style="color:var(--blue)">📌 今日低损 2 串 1 参考 <span style="font-size:.72rem;font-weight:500;color:var(--dim)">含水负EV · 2串1抽水会叠乘 · 建议注额 &yen;0 · 不计入实盘与熔断</span></h4>
    {_prows}
  </div>"""
        return f"""
  <div class="section-title">串关方案（过关玩法）</div>
  <div class="ticket-card" style="border-left:3px solid var(--amber)">
    <h4 class="lottery">🎯 今日无实盘正 EV 串关 <span class="pick-val draw" style="font-size:.75em">实盘空仓</span></h4>
    <div style="font-size:.8rem;opacity:.8;padding:4px 0">
      {_why}—— 竞彩串关吃双重抽水，实盘宁可空仓，不硬凑单。
    </div>
    {cal_html}
  </div>{ref_p_html}"""

    cards = "".join(_ticket_html(t) for t in parlay)
    states = [_ticket_state(t) for t in parlay]
    n_rec = sum(1 for t, s in zip(parlay, states)
                if t.get("recommended") and s != "reference")
    n_ref = sum(1 for t, s in zip(parlay, states)
                if t.get("recommended") and s == "reference")
    _parlay_total = sum(t.get("stake", 0) for t in parlay)
    _parts = []
    if n_rec:
        _parts.append(f"{n_rec} 张推荐")
    if n_ref:
        _parts.append(f"{n_ref} 张仅参考")
    _parlay_label = ("· " + " · ".join(_parts)) if _parts else ""
    _parlay_label += f" · 投入¥{_parlay_total:.2f}"
    # 2026-08-30: 已结算时标题直接给战绩汇总
    _pw = _pl = 0
    _pnet = 0.0
    for _t in parlay:
        _st = (st_index or {}).get(_tk_key(_t))
        if _st and not _st.get("pending"):
            if _st.get("won"):
                _pw += 1
                _pnet += float(_st.get("return") or 0) - float(_t.get("stake") or 0)
            else:
                _pl += 1
                _pnet -= float(_t.get("stake") or 0)
    if _pw + _pl:
        _pnet_str = f"{_pnet:+.0f}".replace("+", "+")
        _parlay_label += (f' · 已结算 <span style="color:{("var(--green)" if _pnet >= 0 else "var(--red)")}'
                          f'">中{_pw} 亏{_pl} 净{_pnet_str}元</span>')
    _spf_note = ("在售状态以站点赔率快照为准；标「仅参考」的串票含竞彩未开售/未确认在售的腿"
                 if snap_dates else
                 "⚠ 今日未找到站点赔率快照，「竞彩在售」未验证；串票按参考盘口展示")
    return f"""
  <div class="section-title">串关方案（过关玩法）{_parlay_label}</div>
  <div style="font-size:.7rem;opacity:.6;margin:2px 0 8px">{_spf_note}</div>
  <div class="ticket-grid">{cards}</div>
  {cal_html}"""


def _score_parlay_section(ticket, st_index=None):
    """比分串（波胆过关）— 2026-08-13 科学性改造后恢复。

    84 张 0 中（ROI -100%）教训：DJYY top_scores 概率未校准（0-0 系统性
    高估 2-3 倍）+ 模拟赔率表算 EV 自欺欺人。改造后只出官方真实波胆赔率
    （crs_odds）且校准概率×赔率>1 的正 EV 组合；无官方赔率/全负 EV →
    空仓不展示（说明原因）。
    """
    if not ticket:
        return ""
    sp = ticket.get("score_parlay", [])
    if not sp:
        return ""
    sel_odds_src = {"official": "官方", "simulated": "模拟"}

    def _leg_short(lg):
        return (f'<span class="sp-leg"><span class="jc-no" '
                f'style="font-size:.6rem;padding:1px 4px;margin-right:3px">{_jc_no(lg.get("match", ""))}</span>'
                f'{lg.get("home", "")[:6]}'
                f'<b>{lg.get("score", "")}</b>@{lg.get("odds", 0):.1f}</span>')

    rows = []
    for t in sp:
        ptype = t.get("type", "")
        legs = " + ".join(_leg_short(lg) for lg in t.get("legs", []))
        hit = t.get("hit_prob", 0)
        n_bets = t.get("n_bets", 1)
        worst = t.get("worst_win", 0)
        src = sel_odds_src.get(t.get("odds_source", "simulated"), "模拟")
        worst_cell = (f'<span style="color:var(--amber);font-weight:700">错1场¥{worst:.0f}</span>'
                      if worst > 0 else '<span style="color:var(--dim)">—</span>')
        rows.append(
            f'<tr>'
            f'<td><b>{ptype}</b>{_settle_badge((st_index or {}).get(_tk_key(t)), t.get("stake", 0))}<br><span style="font-size:.62rem;color:var(--dim)">{n_bets}注 · {src}赔率</span></td>'
            f'<td>{legs}</td>'
            f'<td style="text-align:right;color:var(--dim)">{hit*100:.2f}%</td>'
            f'<td style="text-align:right">¥{t.get("stake", 0):.0f}</td>'
            f'<td style="text-align:right;color:var(--green);font-weight:700">¥{t.get("potential", 0):.0f}</td>'
            f'<td>{worst_cell}</td>'
            f'</tr>'
        )

    details = []
    for t in sp:
        ptype = t.get("type", "")
        note = t.get("note", "")
        leg_lines = "".join(
            f'<div class="ts-row"><span>{lg.get("home","")} vs {lg.get("away","")} '
            f'<span style="opacity:.6">[{lg.get("league","")}]</span></span>'
            f'<span>比分 {lg.get("score","")} · 校准 {lg.get("cal_prob", lg.get("prob",0))*100:.1f}% · @{lg.get("odds",0):.1f}</span></div>'
            for lg in t.get("legs", [])
        )
        details.append(
            f'<details class="sp-detail"><summary>{ptype} · {note[:40]}</summary>{leg_lines}</details>'
        )

    n = len(sp)
    total_stake = sum(t.get("stake", 0) for t in sp)
    max_pot = max((t.get("potential", 0) for t in sp), default=0)
    _sw = _sl = 0
    _snet = 0.0
    for _t in sp:
        _st = (st_index or {}).get(_tk_key(_t))
        if _st and not _st.get("pending"):
            if _st.get("won"):
                _sw += 1
                _snet += float(_st.get("return") or 0) - float(_t.get("stake") or 0)
            else:
                _sl += 1
                _snet -= float(_t.get("stake") or 0)
    _settled_label = (f' · <span style="color:{("var(--green)" if _snet >= 0 else "var(--red)")}'
                      f'">中{_sw} 亏{_sl} 净{_snet:+.0f}元</span>') if _sw + _sl else ""

    return f"""
  <div class="section-title">🎯 比分串（波胆过关）
    <span style="float:right;font-weight:500;text-transform:none;letter-spacing:0;color:var(--dim)">{n}张 · 投入¥{total_stake:.0f} · 最高¥{max_pot:.0f}{_settled_label}</span>
  </div>
  <div style="overflow-x:auto">
  <table class="edge-table">
    <tr><th>玩法</th><th>比分组合（单腿 @官方赔率）</th><th style="text-align:right">校准概率</th><th style="text-align:right">投入</th><th style="text-align:right">最高奖金</th><th>容错</th></tr>
    {''.join(rows)}
  </table>
  </div>
  <div style="font-size:.68rem;color:var(--dim);padding:4px 2px">
    2026-08-13 科学性改造：仅出<b>官方真实波胆赔率</b>且<b>校准概率×赔率&gt;1 的正 EV</b>组合
    （DJYY 概率系统性高估已压校准，模拟赔率不再使用——84 张 0 中的教训）。
    <details style="display:inline"><summary style="cursor:pointer;display:inline;color:var(--blue)"> 腿明细</summary>{''.join(details)}</details>
  </div>"""


def _parlay_settle_section(settle: dict | None, target_date: str = "") -> str:
    """串关/波胆真实复盘（2026-08-10 新增）：真实出票的结算结果。

    与 parlay_report（历史回测模拟）不同，这里是 ticket_plan 里真实
    出过的串票用当日赛果逐腿结算的命中率/ROI。诚实展示：
    - 胜平负串：整票命中率 + ROI
    - 波胆串：整票命中率 + 单腿命中率（精确比分极难，腿级信息量更大）

    2026-08-10 改：按出票日渲染——复盘归属当天页面，当天无票不显示
    区块（不再把全部历史串票堆在每个页面）。
    """
    if not settle:
        return ""
    day = (settle.get("by_date") or {}).get(target_date or "")
    if not day:
        return ""

    def _fmt_roi(v):
        return "—" if v is None else f"{v:+.1%}"

    def _ticket_rows(kind):
        tickets = (day.get(kind) or {}).get("tickets") or []
        out = []
        for t in tickets:
            mark = "✅" if t["won"] else ("⏳" if t["pending"] else "❌")
            legs = " + ".join(
                f"<span class='jc-no' style='font-size:.6rem;padding:1px 4px;margin-right:3px'>{_jc_no(l.get('match') or '')}</span>"
                f"{l['home'][:6]}({l['sel'] or l['score']})" for l in t["legs"]
            )
            leg_marks = " ".join(
                "✓" if l["hit"] is True else ("·" if l["hit"] is None else "✗")
                for l in t["legs"]
            )
            ret = "—" if t["pending"] else f"¥{t['return']:.2f}"
            out.append(
                f'<tr><td>{t["type"]} {mark}</td>'
                f'<td>{legs} <span style="color:var(--dim);font-size:.7rem">{leg_marks}</span></td>'
                f'<td style="text-align:right">¥{t["stake"]:.0f} → {ret}</td></tr>'
            )
        return "".join(out)

    def _stat_line(title, s, extra=None):
        if not s or not s.get("n_tickets"):
            return ""
        hr = f"{s['hit_rate']:.0%}" if s.get("hit_rate") is not None else "—"
        roi = s.get("roi")
        roi_html = ("—" if roi is None else
                    f'<b style="color:{"var(--green)" if roi > 0 else "var(--red)"}">{roi:+.0%}</b>')
        _stake_committed = s.get("stake_committed", s["stake"])
        _stake_settled = s["stake"]
        if _stake_committed != _stake_settled:
            _stake_text = f"已出票¥{_stake_committed:.2f} / 已结算¥{_stake_settled:.2f}"
        else:
            _stake_text = f"投入¥{_stake_settled:.2f}"
        parts = [f"出票{s['n_tickets']}/{s['n_settled']}结算", f"中{s['n_won']}张({hr})", _stake_text,
                 f"回报¥{s['return']:.2f}", f"ROI {roi_html}"]
        if extra:
            parts.append(extra)
        by_type = ""
        if s.get("by_type"):
            by_type = " · ".join(
                f"{k}: {v['n']}张中{v['won']} ROI {_fmt_roi(v.get('roi'))}"
                for k, v in s["by_type"].items()
            )
        return (f'<div class="ts-statline"><b>{title}</b> · '
                + " · ".join(parts) + (f'<br><span style="color:var(--dim);font-size:.68rem">{by_type}</span>' if by_type else "") + "</div>")

    p = (day.get("parlay") or {}).get("stats")
    sp = (day.get("score_parlay") or {}).get("stats")
    p_tickets = (day.get("parlay") or {}).get("tickets") or []
    sp_tickets = (day.get("score_parlay") or {}).get("tickets") or []
    if not p_tickets and not sp_tickets:
        return ""

    verdict = ""
    if (p and p.get("n_settled")) or (sp and sp.get("n_settled")):
        verdict = "<div class='ts-note'>"
        if p and p.get("roi") is not None:
            if p["roi"] > 0:
                verdict += f"胜平负串实证 ROI 为正（+{p['roi']:.0%}），但样本极少（{p['n_won']}张），不足以下结论。"
            else:
                verdict += f"胜平负串实证 ROI {p['roi']:+.0%}，串关吃双重抽水。"
        if sp and sp.get("n_settled"):
            verdict += f"波胆整票命中率 {sp['hit_rate']:.0%}（{sp['n_won']}/{sp['n_settled']}），单腿 {sp['leg_hit_rate']:.0%}——两腿都中太难，纯彩票定位。"
        verdict += "</div>"

    return f"""
    <div id="parlay-settle">
      <div class="section-title">串关/波胆复盘 <span style="font-weight:500;text-transform:none;letter-spacing:0;color:var(--dim)">当日真实出票结算</span></div>
      {_stat_line("🎰 胜平负串", p)}
      {_stat_line("🎰 比分串（波胆）", sp, (f"单腿命中 {sp['leg_hit_rate']:.0%}（{sp['n_legs_settled']}腿）" if sp and sp.get('leg_hit_rate') is not None else None))}
      <details class="sp-detail" style="margin-top:6px"><summary>📋 逐票明细（{len(p_tickets)+len(sp_tickets)} 张）</summary>
      <table class="edge-table" style="margin-top:6px">
        <tr><th>玩法</th><th>组合（腿 ✓/✗/·）</th><th style="text-align:right">投入 → 回报</th></tr>
        {_ticket_rows('parlay')}
        {_ticket_rows('score_parlay')}
      </table>
      </details>
      {verdict}
    </div>"""
