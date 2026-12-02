"""双轨投注/串关辅助模块（硬化版）：
1. Sharp Pinnacle 错价检测（严格真 Pinnacle 溯源 + 时间差防 Stale Quote + 禁投/平局风控；
   默认处于 Shadow 观测模式，待 E13 达标后再放行实盘）
2. 低损参考方案生成（当实盘正 EV 空仓时，输出注额 ¥0、不计实盘的参考单场与 2 串 1，
   并严格区分体彩单关/需串关属性与 2 串 1 抽水叠乘提示）
"""
from __future__ import annotations

from datetime import datetime
from itertools import combinations
from typing import Any


def _parse_iso_dt(raw: Any) -> datetime | None:
    if not raw:
        return None
    s = str(raw).strip()
    if not s:
        return None
    # 兼容 YYYY-MM-DD HH:MM:SS / ISO8601（忽略时区偏移做本地北京时间差值对比）
    s = s.replace("T", " ").replace("Z", "")
    if "+" in s[10:]:
        s = s[:10] + s[10:].split("+", 1)[0]
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
        try:
            return datetime.strptime(s[:19], fmt)
        except ValueError:
            continue
    return None


def _is_true_pinnacle_book(bookmaker: Any) -> bool:
    if bookmaker is None:
        return True
    b = str(bookmaker).strip().lower()
    return ("pinnacle" in b) or ("平博" in b)


def extract_sharp_pinnacle_candidate(
    pred: dict[str, Any],
    cfg: dict[str, Any] | None = None,
    *,
    ignore_enabled: bool = False,
) -> dict[str, Any] | None:
    """当且仅当本场具备真 Pinnacle 低水先验且行情新鲜时，扫描竞彩胜平负三向是否存在滞后错价。

    严格防线：
    - 默认 `enabled=False`（受 E13 实验约束）；`ignore_enabled=True` 仅用于只读 Shadow 留痕；
    - 必须非合成赔率、非禁投联赛、非平局预警（可配置）；
    - 必须同时满足 `sharp_prior_source in ("pinnacle_blend", "pinnacle_only")`
      且 `sharp_ref_bookmaker` 为真 Pinnacle/平博（彻底阻断高水 Bet365 冒充）；
    - 若同时有外盘时间戳与体彩时间戳，间隔超过 `max_quote_age_diff_min` 分钟判为 Stale Quote 拒收。
    """
    cfg = cfg or {}
    if not ignore_enabled and not bool(cfg.get("enabled", False)):
        return None
    if pred.get("odds_synthetic"):
        return None
    if bool(cfg.get("exclude_forbidden_leagues", True)) and pred.get("league_forbidden"):
        return None
    if bool(cfg.get("exclude_draw_alert", True)) and pred.get("draw_alert"):
        return None
    if bool(cfg.get("require_pinnacle", True)):
        src = pred.get("sharp_prior_source")
        if src not in ("pinnacle_blend", "pinnacle_only"):
            return None
        book = pred.get("sharp_ref_bookmaker")
        if book is not None and not _is_true_pinnacle_book(book):
            return None

    # Stale Quote 时间差守卫：若两端时间戳均存在且相差超过阈值，拒收伪错价
    max_diff_min = float(cfg.get("max_quote_age_diff_min", 15.0))
    ref_ts = _parse_iso_dt(pred.get("sharp_ref_ts"))
    sp_ts = _parse_iso_dt(pred.get("as_of"))
    if max_diff_min > 0 and ref_ts is not None and sp_ts is not None:
        if abs((sp_ts - ref_ts).total_seconds()) / 60.0 > max_diff_min:
            return None

    cm = (pred.get("lgbm_inputs") or {}).get("cross_market") or {}
    ph = cm.get("pin_implied_home")
    pd = cm.get("pin_implied_draw")
    pa = cm.get("pin_implied_away")
    try:
        pin_probs = {
            "home": float(ph),
            "draw": float(pd),
            "away": float(pa),
        }
    except (TypeError, ValueError):
        return None
    if not all(0.0 < v < 1.0 for v in pin_probs.values()):
        return None

    min_ev = float(cfg.get("min_ev", 0.03))
    max_ev = float(cfg.get("max_ev", 0.20))
    min_odds = float(cfg.get("min_odds", 1.40))
    max_odds = float(cfg.get("max_odds", 4.50))
    kelly_mult = float(cfg.get("kelly_fraction", 0.15))

    odds_map = {
        "home": pred.get("home_odds"),
        "draw": pred.get("draw_odds"),
        "away": pred.get("away_odds"),
    }
    best: dict[str, Any] | None = None
    for sel in ("home", "draw", "away"):
        try:
            odds = float(odds_map[sel])
        except (TypeError, ValueError):
            continue
        if not (min_odds <= odds <= max_odds):
            continue
        prob = pin_probs[sel]
        ev = prob * odds - 1.0
        if min_ev <= ev <= max_ev:
            kelly_f = min(0.08, max(0.0, ev / (odds - 1.0) * kelly_mult))
            if kelly_f <= 0:
                continue
            cand = {
                "match_id": pred.get("match_id", ""),
                "selection": sel,
                "odds": round(odds, 2),
                "prob": round(prob, 4),
                "kelly_fraction": round(kelly_f, 5),
                "ev": round(ev, 4),
                "source": "sharp_pinnacle",
                "prob_band_5060": pred.get("prob_band_5060", False),
                "prob_band_60_risk": pred.get("prob_band_60_risk", False),
            }
            if best is None or cand["ev"] > best["ev"]:
                best = cand
    return best


def _lookup_cal_prob(prob: float, calibration: dict[str, Any] | None) -> float:
    """用账本校准表映射实际命中率；无表时保守返回原始概率。"""
    if not calibration:
        return prob
    table = calibration.get("table") or {}
    if not table:
        return prob
    best_lo = None
    best_val = None
    for k, v in table.items():
        try:
            lo = float(k)
            val = float(v)
        except (TypeError, ValueError):
            continue
        if prob >= lo and (best_lo is None or lo > best_lo):
            best_lo = lo
            best_val = val
    if best_val is not None and 0.0 < best_val < 1.0:
        return best_val
    return prob


def build_reference_plan(
    predictions: list[dict[str, Any]],
    calibration: dict[str, Any] | None = None,
    league_forbid: set[str] | None = None,
    cfg: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """生成「低损参考方案」（注额恒为 ¥0，不计入实盘盈亏与熔断）。

    用于实盘正 EV 空仓时提供透明、可核查的相对最优看球参考：
    - 单场方向参考：剔除禁投联赛、平局预警、50-60% 塌陷区（若全被筛光则放宽温和预警，仍严禁禁投联赛）；
      按 (cal_ev, fair_edge, prob) 降序取 Top N，并如实保留 `had_single`（区分可单关 vs 需2场起串）。
    - 2 串 1 参考：从候选池取前 4 条不同场次腿两两组合，按校准综合回报降序取 Top M，
      并明确标注抽水叠乘风险与 ¥0 注额。
    """
    cfg = cfg or {}
    if not bool(cfg.get("enabled", True)) or not predictions:
        return {"singles": [], "parlays": [], "note": ""}

    max_singles = int(cfg.get("max_singles", 2))
    max_parlays = int(cfg.get("max_parlays", 2))
    min_odds = float(cfg.get("min_odds", 1.25))
    max_odds = float(cfg.get("max_odds", 3.80))
    excl_forbid = bool(cfg.get("exclude_forbidden_leagues", True))
    excl_draw = bool(cfg.get("exclude_draw_alert", True))
    excl_5060 = bool(cfg.get("exclude_band_5060", True))
    forbid_set = set(league_forbid or set())

    def _collect(strict_risk: bool) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for p in predictions:
            if p.get("odds_synthetic"):
                continue
            comp = str(p.get("competition") or "")
            if excl_forbid and (p.get("league_forbidden") or (comp and comp in forbid_set)):
                continue
            if strict_risk:
                if excl_draw and p.get("draw_alert"):
                    continue
                if excl_5060 and p.get("prob_band_5060"):
                    continue
                if p.get("prob_band_60_risk"):
                    continue

            probs = {
                "home": float(p.get("home_win_prob") or 0),
                "draw": float(p.get("draw_prob") or 0),
                "away": float(p.get("away_win_prob") or 0),
            }
            direction = p.get("direction") or max(probs, key=probs.get)
            if direction not in ("home", "draw", "away"):
                continue
            odds_val = p.get(f"{direction}_odds")
            try:
                odds = float(odds_val)
            except (TypeError, ValueError):
                continue
            if not (min_odds <= odds <= max_odds):
                continue

            prob = probs[direction]
            if prob <= 0:
                continue
            mf = p.get("market_fair")
            mf_idx = {"home": 0, "draw": 1, "away": 2}[direction]
            market_fair_p = (
                float(mf[mf_idx])
                if isinstance(mf, (list, tuple)) and len(mf) == 3 and mf[mf_idx]
                else None
            )
            fair_edge = (prob - market_fair_p) if market_fair_p is not None else 0.0
            cal_prob = _lookup_cal_prob(prob, calibration)
            raw_ev = prob * odds - 1.0
            cal_ev = cal_prob * odds - 1.0
            risk_tags = []
            if p.get("draw_alert"):
                risk_tags.append("平局预警")
            if p.get("prob_band_5060"):
                risk_tags.append("50-60%段")
            if p.get("prob_band_60_risk"):
                risk_tags.append("60%+反向")

            out.append({
                "match_id": p.get("match_id", ""),
                "home_team": p.get("home_team", ""),
                "away_team": p.get("away_team", ""),
                "competition": comp,
                "selection": direction,
                "odds": round(odds, 2),
                "prob": round(prob, 4),
                "cal_prob": round(cal_prob, 4),
                "fair_edge": round(fair_edge, 4),
                "raw_ev": round(raw_ev, 4),
                "cal_ev": round(cal_ev, 4),
                "had_single": bool(p.get("had_single", False)),
                "risk_tags": risk_tags,
                "stake": 0.0,
                "is_reference": True,
            })
        out.sort(key=lambda x: (x["cal_ev"], x["fair_edge"], x["prob"]), reverse=True)
        return out

    pool = _collect(strict_risk=True)
    if len(pool) < 2:
        pool = _collect(strict_risk=False)

    singles = pool[:max_singles]

    parlays: list[dict[str, Any]] = []
    top_legs = pool[:4]
    if len(top_legs) >= 2:
        combos = []
        for a, b in combinations(top_legs, 2):
            if a["match_id"] == b["match_id"]:
                continue
            comb_odds = round(a["odds"] * b["odds"], 2)
            comb_prob = round(a["prob"] * b["prob"], 4)
            cal_prob = round(a["cal_prob"] * b["cal_prob"], 4)
            cal_roi = round(cal_prob * comb_odds - 1.0, 4)
            combos.append({
                "parlay_type": "2串1",
                "legs": [
                    {
                        "match_id": a["match_id"],
                        "home_team": a["home_team"],
                        "away_team": a["away_team"],
                        "competition": a["competition"],
                        "selection": a["selection"],
                        "odds": a["odds"],
                        "prob": a["prob"],
                        "cal_prob": a["cal_prob"],
                    },
                    {
                        "match_id": b["match_id"],
                        "home_team": b["home_team"],
                        "away_team": b["away_team"],
                        "competition": b["competition"],
                        "selection": b["selection"],
                        "odds": b["odds"],
                        "prob": b["prob"],
                        "cal_prob": b["cal_prob"],
                    },
                ],
                "combined_odds": comb_odds,
                "combined_prob": comb_prob,
                "cal_prob": cal_prob,
                "cal_roi": cal_roi,
                "stake": 0.0,
                "recommended": False,
                "is_reference": True,
            })
        combos.sort(key=lambda x: (x["cal_roi"], x["cal_prob"]), reverse=True)
        parlays = combos[:max_parlays]

    return {
        "singles": singles,
        "parlays": parlays,
        "note": "低损参考方案（含水负EV，2串1抽水会叠乘，建议注额 ¥0，不计入实盘盈亏与熔断）",
    }
