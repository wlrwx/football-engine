"""串关战绩稳健性统计：按比赛日聚类的 bootstrap、有效样本、去最大赢家后的 ROI。

动机：同一天的串票共享腿，票数 ≠ 独立样本；少数大赔率票就能决定 ROI 的符号。
只读 parlay_settle.json，不影响出票逻辑。
"""
from __future__ import annotations

import random
from collections import defaultdict
from typing import Any


def _roi(tickets: list[dict]) -> float | None:
    stake = sum(float(t.get("stake") or 0) for t in tickets)
    if stake <= 0:
        return None
    ret = sum(float(t.get("return") or 0) for t in tickets)
    return ret / stake - 1.0


def robust_parlay_stats(tickets: list[dict], n_boot: int = 3000, seed: int = 20261214,
                        drop_top: int = 3) -> dict[str, Any]:
    settled = [t for t in tickets if not t.get("pending") and t.get("won") is not None]
    if not settled:
        return {"n": 0}
    by_day: dict[str, list[dict]] = defaultdict(list)
    for t in settled:
        by_day[str(t.get("date"))].append(t)
    days = list(by_day)
    legs = {(l.get("match"), l.get("sel")) for t in settled for l in (t.get("legs") or [])}
    matches = {m for m, _ in legs}
    rng = random.Random(seed)
    boots = []
    for _ in range(n_boot):
        pick = [days[rng.randrange(len(days))] for _ in days]
        r = _roi([t for d in pick for t in by_day[d]])
        if r is not None:
            boots.append(r)
    boots.sort()
    lo = boots[int(0.025 * (len(boots) - 1))]
    hi = boots[int(0.975 * (len(boots) - 1))]
    p_le0 = sum(1 for x in boots if x <= 0) / len(boots)
    top = sorted(settled, key=lambda t: -float(t.get("return") or 0))
    dropped = top[:drop_top]
    rest = [t for t in settled if all(t is not d for d in dropped)]
    total_ret = sum(float(t.get("return") or 0) for t in settled)
    top5_share = (sum(float(t.get("return") or 0) for t in top[:5]) / total_ret) if total_ret > 0 else None
    return {
        "n": len(settled), "days": len(days), "unique_matches": len(matches),
        "first_date": min(days), "last_date": max(days),
        "roi": _roi(settled), "ci": (lo, hi), "p_roi_le_0": p_le0,
        "roi_ex_top": _roi(rest), "drop_top": drop_top, "top5_return_share": top5_share,
    }


def render_parlay_robustness_html(stats: dict[str, Any], oos: dict[str, Any] | None = None,
                                  latest_date: str = "") -> str:
    if not stats or not stats.get("n"):
        return ""
    ci = stats["ci"]
    ex = stats.get("roi_ex_top")
    share = stats.get("top5_return_share")
    weak = (ci[0] <= 0 <= ci[1]) or (ex is not None and ex <= 0)
    verdict = ("<b style='color:var(--amber)'>统计上不能证明有正期望</b>：区间跨 0 或去掉少数大赢家后转负，"
               "请把账面 ROI 视为运气成分很大的结果。") if weak else "区间整体为正，但仍需更长样本确认。"
    dormant = ""
    if latest_date and stats.get("last_date") and latest_date > stats["last_date"]:
        dormant = (f"<div class='note' style='margin-top:6px'>以上统计区间 {stats['first_date']} ~ {stats['last_date']}；"
                   f"此后至 {latest_date} 价值池基本为空，<b>未再出串票</b>（账本增长后分段命中率回归，规则筛不出腿）。</div>")
    oos_html = ""
    if oos and oos.get("selected", {}).get("n"):
        sel, base = oos["selected"], oos.get("baseline", {})
        d_ci = oos.get("delta_vs_baseline_ci95") or [0, 0]
        oos_html = (f"<div class='note' style='margin-top:6px'>价值选腿样本外走查（校准表只用当日之前数据）："
                    f"入选腿 n={sel['n']}、单腿 ROI {sel['roi']:+.1%}（区间 {sel['roi_ci95'][0]:+.0%}~{sel['roi_ci95'][1]:+.0%}），"
                    f"基线（同赔率区间全部方向腿）{base.get('roi', 0):+.1%}，差值区间 {d_ci[0]:+.0%}~{d_ci[1]:+.0%}，"
                    f"判定 <b>{oos.get('verdict')}</b>。因此串票不授予 ⭐，直至 E17 前瞻验证通过。</div>")
        pro = oos.get("prospective_e17")
        if pro:
            oos_html += (f"<div class='note' style='margin-top:4px'>E17 前瞻累积（{pro['start']} 起）："
                         f"入选腿 {pro['n']}/{pro['min_n']}，状态 <b>{pro['verdict']}</b>。</div>")
    return f"""
  <div class="card" style="margin-top:10px">
    <div class="section-title" style="margin-top:0">📐 胜平负串 · 稳健性检验 <span class="st-note">按比赛日聚类，非票数</span></div>
    <table>
      <tr><th>指标</th><th>值</th></tr>
      <tr><td>票数 / 独立比赛日 / 独立比赛场次</td><td>{stats['n']} / {stats['days']} / {stats['unique_matches']}</td></tr>
      <tr><td>账面 ROI</td><td>{(stats['roi'] or 0):+.1%}</td></tr>
      <tr><td>ROI 95% 区间（bootstrap）</td><td>{ci[0]:+.0%} ~ {ci[1]:+.0%}</td></tr>
      <tr><td>P(ROI ≤ 0)</td><td>{stats['p_roi_le_0']:.0%}</td></tr>
      <tr><td>去掉回报最高 {stats['drop_top']} 张后 ROI</td><td style="font-weight:700;color:{'var(--red)' if (ex is not None and ex<=0) else 'var(--green)'}">{('—' if ex is None else f'{ex:+.1%}')}</td></tr>
      <tr><td>回报最高 5 张占总回报</td><td>{('—' if share is None else f'{share:.0%}')}</td></tr>
    </table>
    <div class="note" style="margin-top:6px">{verdict} 竞彩 2 串 1 理论 ROI 约 −20%（双重抽水）。</div>{dormant}{oos_html}
  </div>"""
