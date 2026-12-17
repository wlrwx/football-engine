"""每日简报（Markdown）。"""
from __future__ import annotations

import json
from pathlib import Path
from engine.beijing_time import beijing_now
from engine.site.match_view import _format_direction_view, _prediction_provenance


def _build_daily_brief(
    web_dir: Path,
    target_date: str,
    predictions: list,
    ticket: dict,
    review: dict | None,
    league_report: dict | None,
    parlay_report: dict | None,
    trend_report: dict | None = None,
) -> Path:
    """生成每日简报 markdown（投注决策一目了然）"""
    lines = [
        f"# 竞彩投注简报 {target_date}\n",
        f"> 生成时间：{beijing_now().strftime('%Y-%m-%d %H:%M')}（北京时间）\n",
    ]

    # 投注方案
    bets = ticket.get("stable", []) + ticket.get("value", []) + ticket.get("lottery", [])
    total = ticket.get("total_stake", 0)
    if bets:
        lines.append("## 💰 今日投注方案\n")
        lines.append(f"总投入 **¥{total:.0f}**（资金池 ¥{ticket.get('bankroll', 0):.0f}）\n")
        _hafu_name = {"HH": "胜胜", "HD": "胜平", "HA": "胜负", "DH": "平胜", "DD": "平平", "DA": "平负", "AH": "负胜", "AD": "负平", "AA": "负负"}
        for it in bets:
            mid = it.get("match", "")
            if "#" in mid:
                mid = mid.split("#", 1)[0]
            sel = it.get("sel", "")
            if sel.startswith("hcap_"):
                label = {"home": "主让胜", "draw": "让平", "away": "让负"}.get(sel[5:], sel[5:])
            elif sel.startswith("ttg_"):
                label = f"总进球{sel[4:]}+球" if int(sel[4:]) >= 7 else f"总进球{sel[4:]}球"
            elif sel.startswith("crs_"):
                p = sel[4:].split("_")
                label = f"比分{p[0]}:{p[1]}" if len(p) == 2 else sel
            elif sel.startswith("hafu_"):
                label = "半全场·" + _hafu_name.get(sel[5:], sel[5:])
            else:
                label = {"home": "主胜", "draw": "平局", "away": "客胜"}.get(sel, sel)
            lines.append(f"- {mid} [{label}] @{it.get('odds', 0):.2f} × ¥{it.get('stake', 0):.0f}\n")
    else:
        parlay_plans = list(ticket.get("parlay") or []) + list(ticket.get("score_parlay") or [])
        if parlay_plans:
            exposure = float(ticket.get("total_exposure") or ticket.get("parlay_stake") or 0)
            lines.append("## 💰 今日投注\n")
            lines.append(f"**无单场方案**，仅有 {len(parlay_plans)} 张高风险串关，合计 **¥{exposure:.0f}**。\n")
            for plan in parlay_plans:
                legs = " / ".join(
                    f"{leg.get('home', '')} vs {leg.get('away', '')} "
                    f"{('比分 ' + str(leg.get('score'))) if leg.get('score') else leg.get('sel', '')}"
                    for leg in (plan.get("legs") or [])
                )
                lines.append(
                    f"- {plan.get('type', '串关')}：{legs or '组合待更新'} "
                    f"@{float(plan.get('total_odds') or 0):.2f} × ¥{float(plan.get('stake') or 0):.0f}\n"
                )
        else:
            lines.append("## 💰 今日投注\n")
            lines.append("**空仓不出手**（无正 EV 价值注，避免送钱）\n")

    # 预测清单
    if predictions:
        lines.append("\n## 🔮 今日预测\n")
        lines.append("原始模型 = 独立统计判断；市场 = 赔率去水后的价格观点；最终 = 按实际权重融合后的倾向。\n")
        lines.append("| 场次 | 联赛 | 原始模型 | 市场 | 最终 | 最终概率 | 实际权重(模/市/D) |\n")
        lines.append("|---|---|---|---|---|---|---|\n")
        for p in predictions:
            views = _prediction_provenance(p)
            final_prob = views["final"][1] if views["final"] else 0
            weights = p.get("fusion_effective_weights") or {}
            weight_text = "—"
            if isinstance(weights, dict):
                weight_text = "/".join(
                    f"{float(weights.get(k) or 0):.0%}" for k in ("model", "market", "djyy")
                )
            lines.append(
                f"| {p.get('match_id', '')} | {p.get('competition', '')} "
                f"| {_format_direction_view(views['model'])} | {_format_direction_view(views['market'])} "
                f"| {_format_direction_view(views['final'])} | {final_prob:.0%} | {weight_text} |\n"
            )

    # 联赛状态
    if league_report and league_report.get("leagues"):
        lines.append("\n## 🏆 联赛分层（哪个联赛值得投）\n")
        for row in league_report["leagues"]:
            if row["n"] < 5:
                continue
            icon = {"价值区": "✅", "送钱区": "🚫", "谨慎": "⚠️", "观望": "👀", "回暖解禁": "🔥"}.get(row["verdict"], "·")
            _r5 = f"{row['recent_hit_rate']*100:.0f}%" if row.get("recent_n") else "—"
            _r10 = f"{row['recent10_hit_rate']*100:.0f}%" if row.get("recent10_n") else "—"
            lines.append(f"- {icon} **{row['league']}**：{row['n']}场 命中{row['hit_rate']*100:.0f}% "
                         f"均赔{row['avg_odds']:.2f} ROI {row['roi']*100:+.1f}% "
                         f"（近5 {_r5} / 近10 {_r10}）\n")

    # 串关结论
    if parlay_report and parlay_report.get("verdict"):
        lines.append(f"\n## 🎰 串关评估\n{parlay_report['verdict']}\n")

    # 上期战绩（上一日期目录的 review）
    if review and review.get("n_matches"):
        lines.append(
            f"\n## 📊 上期战绩\n"
            f"命中 {review.get('hits', 0)}/{review.get('n_matches', 0)} "
            f"({review.get('hit_rate', 0)*100:.0f}%)，盈亏 **¥{review.get('total_pnl', 0):+.0f}**\n"
        )

    # 准确率趋势（诚实回答"是否每天在提升"）
    if trend_report and trend_report.get("daily"):
        v = trend_report.get("verdict", "")
        r7 = trend_report.get("rolling7") or {}
        p7 = trend_report.get("prev7") or {}
        lines.append("\n## 📈 准确率趋势\n")
        if v:
            lines.append(f"**判定：{v}**\n")
        if r7 and p7:
            lines.append(
                f"- 最近7天：{r7.get('n', 0)}场 命中率 {r7.get('hit_rate', 0)*100:.0f}% "
                f"Brier {r7.get('brier_final', 0):.2f}\n"
                f"- 前7天：{p7.get('n', 0)}场 命中率 {p7.get('hit_rate', 0)*100:.0f}% "
                f"Brier {p7.get('brier_final', 0):.2f}\n"
            )
        lines.append("\n| 日期 | 场次 | 命中 | 命中率 | 累计命中率 |\n")
        lines.append("|---|---|---|---|---|\n")
        for d in trend_report["daily"][-7:]:
            lines.append(f"| {d['date']} | {d['n']} | {d['hits']}/{d['n']} | {d['hit_rate']*100:.0f}% | {d['cum_hit_rate']*100:.0f}% |\n")

    # 比分命中率（2026-08-05 闭环：主推前三不靠谱→前5，账本可核查）
    _slp = web_dir.parent / "data" / "state" / "review_ledger.jsonl"
    if _slp.exists():
        _recs = []
        for _line in _slp.read_text(encoding="utf-8").strip().split("\n"):
            if _line.strip():
                try:
                    _recs.append(json.loads(_line))
                except Exception:
                    continue
        if _recs:
            _n = len(_recs)
            lines.append("\n## 🎯 比分命中率（历史可核查）\n")
            lines.append("| 推荐档 | 命中 | 命中率 |\n")
            lines.append("|---|---|---|\n")
            for _label, _cond in [
                ("主推 top1", lambda r: r.get("score_rank") == 1),
                ("主推 top3", lambda r: r.get("score_top3_hit")),
                ("主推 top5（当前）", lambda r: r.get("score_top5_hit")),
                ("候选 top8", lambda r: r.get("score_top8_hit")),
            ]:
                _h = sum(1 for r in _recs if _cond(r))
                _hl = "**" if _label.startswith("主推 top5") else ""
                lines.append(f"| {_label} | {_h}/{_n} | {_hl}{_h/_n*100:.0f}%{_hl} |\n")

            # 盘口信号命中率（8/5 起累积验证，数据说话盘口信号是否有效）
            _ms_items = [r for r in _recs if r.get("market_signal_hit") is not None]
            if _ms_items:
                _msh = sum(1 for r in _ms_items if r.get("market_signal_hit"))
                lines.append("\n## 📊 盘口信号命中率（累积验证中）\n")
                lines.append(f"- 欧赔压缩方向信号: **{_msh}/{len(_ms_items)} ({_msh/len(_ms_items)*100:.0f}%)**")
                lines.append(f"- 模型方向基线: {sum(1 for r in _recs if r.get('hit'))}/{_n} ({sum(1 for r in _recs if r.get('hit'))/_n*100:.0f}%)\n")

    out = web_dir / f"daily-brief-{target_date}.md"
    out.write_text("".join(lines), encoding="utf-8")
    return out
