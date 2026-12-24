"""命中率分层 / 双选覆盖 / 平局高发区（只读账本，不影响预测、选注与阈值）。

动机（2026-12-14 复盘）：
- 全量方向命中率 ~54% 混合了"可预测场次"和"接近抛硬币场次"，单一数字掩盖结构。
- 平局占 ~24%，但几乎永远不是 argmax；平局的可用信号只有"两队实力接近"（|主-客|小）。
- 所有成绩必须带不确定性（Wilson 区间），小样本不得被当作结论。
"""
from __future__ import annotations

import json
import math
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterable

# 平局高发区阈值：|主胜概率-客胜概率| 小于该值（账本实测 <0.05 时平局率 ~34% vs 基线 24%）
DRAW_ZONE_GAP = 0.05
CONF_EDGES = (0.0, 0.45, 0.55, 0.65, 0.75, 1.01)
CUM_THRESHOLDS = (0.50, 0.60, 0.70)


def wilson_ci(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    if n <= 0:
        return (0.0, 0.0)
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return (max(0.0, c - h), min(1.0, c + h))


def _valid(ledger: Iterable[dict], chain: str | None = "v2") -> list[dict]:
    from engine.integrity.quarantine import clean_records

    out = []
    for r in clean_records(list(ledger)):          # 与进化仪表盘同口径：剔除已隔离的污染样本
        fp = r.get("final_prob")
        if not fp or len(fp) != 3 or r.get("actual_idx") not in (0, 1, 2):
            continue
        if chain and r.get("chain") != chain:
            continue
        out.append(r)
    return out


def _argmax(p) -> int:
    return max(range(3), key=lambda i: p[i])


def confidence_layers(ledger: list[dict], chain: str | None = "v2") -> dict[str, Any]:
    rows = _valid(ledger, chain)
    n = len(rows)
    bands = []
    for lo, hi in zip(CONF_EDGES[:-1], CONF_EDGES[1:]):
        sel = [r for r in rows if lo <= max(r["final_prob"]) < hi]
        k = sum(1 for r in sel if _argmax(r["final_prob"]) == r["actual_idx"])
        bands.append({
            "lo": lo, "hi": min(hi, 1.0), "n": len(sel), "hits": k,
            "rate": (k / len(sel)) if sel else None,
            "ci": wilson_ci(k, len(sel)),
            "avg_pred": (sum(max(r["final_prob"]) for r in sel) / len(sel)) if sel else None,
            "share": (len(sel) / n) if n else 0.0,
        })
    cum = []
    for t in CUM_THRESHOLDS:
        sel = [r for r in rows if max(r["final_prob"]) >= t]
        k = sum(1 for r in sel if _argmax(r["final_prob"]) == r["actual_idx"])
        cum.append({"threshold": t, "n": len(sel), "hits": k,
                    "rate": (k / len(sel)) if sel else None,
                    "ci": wilson_ci(k, len(sel)),
                    "share": (len(sel) / n) if n else 0.0})
    k2 = sum(1 for r in rows if r["actual_idx"] in sorted(range(3), key=lambda i: -r["final_prob"][i])[:2])
    k1 = sum(1 for r in rows if _argmax(r["final_prob"]) == r["actual_idx"])
    return {
        "n": n, "bands": bands, "cumulative": cum,
        "top1": {"hits": k1, "rate": (k1 / n) if n else None, "ci": wilson_ci(k1, n)},
        "top2": {"hits": k2, "rate": (k2 / n) if n else None, "ci": wilson_ci(k2, n)},
    }


def period_vs_market(ledger: list[dict], since: str, chain: str | None = "v2") -> dict[str, Any]:
    """某日期之后，最终方向 vs 市场方向的命中率（用于解释"近期下滑是否市场整体下滑"）。"""
    rows = [r for r in _valid(ledger, chain) if r.get("market_fair") and r.get("date", "") >= since]
    n = len(rows)
    if not n:
        return {"n": 0}
    kf = sum(1 for r in rows if _argmax(r["final_prob"]) == r["actual_idx"])
    km = sum(1 for r in rows if _argmax(r["market_fair"]) == r["actual_idx"])
    kd = sum(1 for r in rows if r["actual_idx"] == 1)
    return {"n": n, "final_rate": kf / n, "market_rate": km / n, "draw_share": kd / n,
            "final_ci": wilson_ci(kf, n)}


def draw_zone_stats(ledger: list[dict], chain: str | None = "v2") -> dict[str, Any]:
    rows = _valid(ledger, chain)
    n = len(rows)
    base_k = sum(1 for r in rows if r["actual_idx"] == 1)
    edges = (0.0, DRAW_ZONE_GAP, 0.10, 0.15, 1.01)
    bands = []
    for lo, hi in zip(edges[:-1], edges[1:]):
        sel = [r for r in rows if lo <= abs(r["final_prob"][0] - r["final_prob"][2]) < hi]
        k = sum(1 for r in sel if r["actual_idx"] == 1)
        bands.append({"lo": lo, "hi": min(hi, 1.0), "n": len(sel), "draws": k,
                      "rate": (k / len(sel)) if sel else None, "ci": wilson_ci(k, len(sel))})
    zone = bands[0] if bands else {"n": 0, "draws": 0, "rate": None, "ci": (0.0, 0.0)}
    return {"n": n, "base_rate": (base_k / n) if n else None, "bands": bands, "zone": zone,
            "gap": DRAW_ZONE_GAP}


@lru_cache(maxsize=4)
def _ctx_cached(path_str: str, mtime: float) -> dict[str, Any]:
    rows = []
    try:
        for ln in Path(path_str).read_text(encoding="utf-8").splitlines():
            if ln.strip():
                rows.append(json.loads(ln))
    except Exception:
        return {}
    return draw_zone_stats(rows)


def load_draw_zone_ctx(ledger_path: Path) -> dict[str, Any]:
    try:
        return _ctx_cached(str(ledger_path), ledger_path.stat().st_mtime)
    except Exception:
        return {}


_DIR_CN = ("主", "平", "客")


def draw_zone_enabled(config_path: Path | None = None) -> bool:
    """config/strategy.json[draw_zone_hint][enabled]；读不到按启用（仅展示，无副作用）。"""
    try:
        path = config_path or (Path(__file__).resolve().parents[2] / "config" / "strategy.json")
        return bool(json.loads(path.read_text(encoding="utf-8")).get("draw_zone_hint", {}).get("enabled", True))
    except Exception:
        return True


def draw_zone_hint(p: dict, ctx: dict[str, Any]) -> dict[str, Any] | None:
    """单场提示：返回 {zone: bool, double: 'X/Y', text: str}；无概率则 None。

    * 双选 = 最终概率 top2（历史覆盖率 ~80%），始终可给；
    * 平局高发区 = |主-客| < DRAW_ZONE_GAP（只是提示位，不改变预测方向）。
    """
    h, d, a = p.get("home_win_prob"), p.get("draw_prob"), p.get("away_win_prob")
    if h is None or d is None or a is None:
        return None
    probs = (float(h), float(d), float(a))
    order = sorted(range(3), key=lambda i: -probs[i])
    double = f"{_DIR_CN[order[0]]}/{_DIR_CN[order[1]]}"
    zone = abs(probs[0] - probs[2]) < DRAW_ZONE_GAP
    text = ""
    if zone:
        z = (ctx or {}).get("zone") or {}
        if z.get("n"):
            text = (f"两队实力接近：历史同类 {z['n']} 场平局率 {z['rate']:.0%}"
                    f"（区间 {z['ci'][0]:.0%}–{z['ci'][1]:.0%}，基线 {(ctx.get('base_rate') or 0):.0%}）。"
                    f"仅为提示，不改变预测方向；可考虑双选 {double}。")
        else:
            text = f"两队实力接近，平局风险偏高；可考虑双选 {double}。"
    return {"zone": zone, "double": double, "text": text}


def _pct(x: float | None) -> str:
    return "—" if x is None else f"{x*100:.1f}%"


def render_hit_layers_html(ledger: list[dict], ref_date: str = "", extra_html: str = "") -> str:
    lay = confidence_layers(ledger)
    if not lay["n"]:
        return ""
    rows = ""
    for b in lay["bands"]:
        if not b["n"]:
            continue
        lo, hi = b["lo"], b["hi"]
        rows += (
            f"<tr><td>{lo:.2f}–{hi:.2f}</td><td>{b['n']}（{b['share']:.0%}）</td>"
            f"<td style='font-weight:700'>{_pct(b['rate'])}</td>"
            f"<td style='color:var(--dim)'>{b['ci'][0]*100:.0f}–{b['ci'][1]*100:.0f}%</td>"
            f"<td style='color:var(--dim)'>{_pct(b['avg_pred'])}</td></tr>"
        )
    cum = ""
    for c in lay["cumulative"]:
        cum += (
            f"<tr><td>最终概率 ≥ {c['threshold']:.2f}</td><td>{c['n']}（覆盖 {c['share']:.0%}）</td>"
            f"<td style='font-weight:700;color:var(--green)'>{_pct(c['rate'])}</td>"
            f"<td style='color:var(--dim)'>{c['ci'][0]*100:.0f}–{c['ci'][1]*100:.0f}%</td></tr>"
        )
    t1, t2 = lay["top1"], lay["top2"]

    since = ""
    try:
        from datetime import datetime, timedelta
        if ref_date:
            since = (datetime.strptime(ref_date[:10], "%Y-%m-%d") - timedelta(days=14)).strftime("%Y-%m-%d")
    except Exception:
        since = ""
    pm = period_vs_market(ledger, since) if since else {"n": 0}
    pm_html = ""
    if pm.get("n"):
        pm_html = (
            f"<div class='note' style='margin-top:6px'>近 14 天（n={pm['n']}）：最终方向命中 {_pct(pm['final_rate'])}，"
            f"<b>同期市场方向命中 {_pct(pm['market_rate'])}</b>，平局占比 {_pct(pm['draw_share'])}。"
            f"两者同步波动说明主要是赛果方差而非模型失效，请勿据此调参。</div>"
        )

    dz = draw_zone_stats(ledger)
    dz_rows = ""
    for b in dz["bands"]:
        if not b["n"]:
            continue
        lab = f"|主−客| &lt; {b['hi']:.2f}" if b["lo"] == 0 else (
            f"{b['lo']:.2f} ≤ |主−客| &lt; {b['hi']:.2f}" if b["hi"] < 1 else f"|主−客| ≥ {b['lo']:.2f}")
        dz_rows += (
            f"<tr><td>{lab}</td><td>{b['n']}</td><td style='font-weight:700'>{_pct(b['rate'])}</td>"
            f"<td style='color:var(--dim)'>{b['ci'][0]*100:.0f}–{b['ci'][1]*100:.0f}%</td></tr>"
        )
    try:
        from engine.review.experiments_prospective import e15_status, render_e15_line
        e15_html = render_e15_line(e15_status(ledger, ref_date[:10] if ref_date else ""))
    except Exception:
        e15_html = ""
    return f"""
  <div class="section-title">🎯 命中率分层 · 双选覆盖 <span class="st-note">v2 洁净账本 n={lay['n']} · 区间为 95% Wilson</span></div>
  <div class="two-col">
    <div class="card"><table>
      <tr><th>最终最大概率段</th><th>场次</th><th>方向命中</th><th>95%区间</th><th>平均预测</th></tr>
      {rows}
    </table></div>
    <div class="card"><table>
      <tr><th>只出手高置信</th><th>场次</th><th>方向命中</th><th>95%区间</th></tr>
      {cum}
      <tr><td>全部·首选方向</td><td>{lay['n']}</td><td style="font-weight:700">{_pct(t1['rate'])}</td><td style="color:var(--dim)">{t1['ci'][0]*100:.0f}–{t1['ci'][1]*100:.0f}%</td></tr>
      <tr><td>全部·双选覆盖（前二选项）</td><td>{lay['n']}</td><td style="font-weight:700;color:var(--green)">{_pct(t2['rate'])}</td><td style="color:var(--dim)">{t2['ci'][0]*100:.0f}–{t2['ci'][1]*100:.0f}%</td></tr>
    </table></div>
  </div>
  {pm_html}
  <div class="section-title" style="margin-top:12px">平局：只能当"提示位"，不能当预测方向 <span class="st-note">基线平局率 {_pct(dz['base_rate'])}</span></div>
  <div class="card"><table>
    <tr><th>两队实力差</th><th>场次</th><th>实际平局率</th><th>95%区间</th></tr>
    {dz_rows}
  </table>
  <div class="note" style="margin-top:6px">平局几乎永远不是第一选项（系统首选平局仅约 2% 场次），因此"平局命中率"天然很低；
  唯一稳定信号是两队实力接近。该提示不改变预测方向，也不进入选注与 EV。</div>{e15_html}{extra_html}</div>"""
