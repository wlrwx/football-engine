"""首页首屏：以"预测质量"而非"资金敞口"为主线（只读账本，不影响预测/选注/EV）。

2026-12 重构动机：
- 旧首屏四个 KPI 里三个是资金类（总敞口 ¥0 / 预期回报 — / 资金池 ¥3664·T1），系统处于 shadow 模式，
  这些数字对读者几乎没有信息量，却占据最显眼位置；
- 读者真正需要的是：今天哪几场可预测（高置信）、历史上同档命中率是多少、哪些场是抛硬币或平局高发。
"""
from __future__ import annotations

import json
from functools import lru_cache
from html import escape as _esc
from pathlib import Path
from typing import Any

from engine.review.hit_layers import DRAW_ZONE_GAP, confidence_layers

HIGH_CONF = 0.60


def _probs(p: dict) -> tuple[float, float, float] | None:
    h, d, a = p.get("home_win_prob"), p.get("draw_prob"), p.get("away_win_prob")
    if h is None or d is None or a is None:
        return None
    return float(h), float(d), float(a)


@lru_cache(maxsize=4)
def _tier_cached(path_str: str, mtime: float) -> dict[str, Any]:
    rows = []
    try:
        for ln in Path(path_str).read_text(encoding="utf-8").splitlines():
            if ln.strip():
                rows.append(json.loads(ln))
    except Exception:
        return {}
    return confidence_layers(rows)


def load_tier_ctx(ledger_path: Path) -> dict[str, Any]:
    try:
        return _tier_cached(str(ledger_path), ledger_path.stat().st_mtime)
    except Exception:
        return {}


def tier_for(maxp: float, ctx: dict[str, Any]) -> dict[str, Any] | None:
    for b in (ctx or {}).get("bands", []):
        if b["lo"] <= maxp < (b["hi"] if b["hi"] < 1.0 else 1.01) and b["n"]:
            return b
    return None


def tier_chip(p: dict, ctx: dict[str, Any]) -> str:
    """单场"同档历史命中率"小标签：把一场比赛放回它所在置信档的历史表现里。"""
    pr = _probs(p)
    if not pr or not ctx:
        return ""
    b = tier_for(max(pr), ctx)
    if not b or b["rate"] is None:
        return ""
    lo, hi = b["ci"]
    cls = "conf-hi" if max(pr) >= HIGH_CONF else ("conf-mid" if max(pr) >= 0.50 else "conf-lo")
    tip = (f"最终概率 {b['lo']:.2f}–{b['hi']:.2f} 档：历史 {b['n']} 场，方向命中 {b['rate']:.1%}"
           f"（95% 区间 {lo:.0%}–{hi:.0%}）。这是历史分层，不是对本场的保证。")
    return f'<span class="conf-chip {cls}" title="{_esc(tip, quote=True)}">同档历史 {b["rate"]:.0%}</span>'


def render_hero(predictions: list[dict], tier_ctx: dict[str, Any], follow_html: str = "") -> str:
    preds = predictions or []
    n = len(preds)
    hi = [p for p in preds if (_probs(p) and max(_probs(p)) >= HIGH_CONF)]
    dz = [p for p in preds if (_probs(p) and abs(_probs(p)[0] - _probs(p)[2]) < DRAW_ZONE_GAP)]
    coin = [p for p in preds if (_probs(p) and max(_probs(p)) < 0.50)]
    cum = next((c for c in (tier_ctx or {}).get("cumulative", []) if abs(c["threshold"] - HIGH_CONF) < 1e-9), None)
    top2 = (tier_ctx or {}).get("top2") or {}
    hi_sub = (f"历史同档命中 {cum['rate']:.1%}（n={cum['n']}）" if cum and cum.get("rate") is not None
              else "历史样本不足")
    t2 = f"双选覆盖 {top2['rate']:.1%}" if top2.get("rate") is not None else ""
    return f"""
  <div class="hero-wrap">
    <div class="hero-grid">
      <div class="hero-cell">
        <div class="sum-label">今日场次</div>
        <div class="sum-val">{n}</div>
        <div class="sum-sub">{t2 or '&nbsp;'}</div>
      </div>
      <div class="hero-cell">
        <div class="sum-label">高置信 ≥{HIGH_CONF:.2f}</div>
        <div class="sum-val" style="color:var(--green)">{len(hi)}</div>
        <div class="sum-sub">{hi_sub}</div>
      </div>
      <div class="hero-cell">
        <div class="sum-label">接近抛硬币 &lt;0.50</div>
        <div class="sum-val" style="color:var(--amber)">{len(coin)}</div>
        <div class="sum-sub">首选方向历史约 45%，建议看双选</div>
      </div>
      <div class="hero-cell">
        <div class="sum-label">平局高发区</div>
        <div class="sum-val">{len(dz)}</div>
        <div class="sum-sub">仅提示 · E15 前瞻验证中</div>
      </div>
    </div>
    <div class="hero-foot">{follow_html}<span class="hero-note">首屏数字均来自 v2 洁净账本分层，区间与细节见「全量战绩」</span></div>
  </div>"""
