"""Canonical JSON exporter for the opt-in Sporttery Engine v3.2 dashboard.

Guarantees:
1. Single canonical schema consumed directly by web/index.html via fetch('./data/latest.json').
2. Strategy-consistent gating: applies favorite_band (odds < 1.85), league blacklist,
   min_ev, and real fractional Kelly staking directly from config/strategy.json.
3. Strict 3-way mutually exclusive radars computed solely in Python:
   - top_risk: upcoming match with risk_tags
   - best_ev: upcoming match with strategy_status == "BET" (zero risk_tags, not blocked
     by favorite_band or league blacklist, and id != top_risk)
   - safe_pick: upcoming match with ZERO risk_tags and id not in {top_risk, best_ev}
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import math
from pathlib import Path
from typing import Any

from engine.review.metrics_rps import multiclass_logloss, ranked_probability_score

OUTCOME_LABELS = ("主胜", "平局", "客胜")

STEP_LABELS = {
    "fuse_three_way": "三源融合（模型 + 市场 + DJYY）",
    "fuse_model_market": "双源融合（模型 + 市场去水）",
    "fuse_model_djyy": "双源融合（模型 + DJYY）",
    "fuse_model_only": "裸模型预测（无市场先验）",
    "lgbm_blend": "残差 LightGBM 微调",
    "same_odds_bias": "历史同赔偏差修正",
    "freshness": "赛程新鲜度收缩",
    "temperature_calibration": "温度缩放概率校准",
    "isotonic_calibration": "等渗回归校准",
}


def humanize_trace(trace: list[dict[str, Any]] | None) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    for item in trace or []:
        step = str(item.get("step", ""))
        after = item.get("after", [0.0, 0.0, 0.0])
        if len(after) != 3:
            continue
        out.append({
            "label": STEP_LABELS.get(step, step),
            "probs": f"主 {after[0]*100:.1f}% · 平 {after[1]*100:.1f}% · 客 {after[2]*100:.1f}%",
        })
    return out


def _kelly_stake(prob: float, odd: float, bankroll: float, strat_cfg: dict[str, Any]) -> int:
    if odd <= 1.0 or prob * odd <= 1.0:
        return 0
    kf = float(strat_cfg.get("kelly_fraction", 0.20))
    unit = max(1, int(strat_cfg.get("stake_unit", 2)))
    max_single = int(strat_cfg.get("limits", {}).get("max_single_stake", 150))
    full_kelly = (prob * odd - 1.0) / (odd - 1.0)
    raw = bankroll * max(0.0, full_kelly) * kf
    rounded = int(round(raw / unit) * unit)
    return min(max_single, max(0, rounded))


def _finite_number(value: Any, default: float = 0.0) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return number if math.isfinite(number) else default


def _probability_triple(values: Any) -> list[float] | None:
    if not isinstance(values, (list, tuple)) or len(values) != 3:
        return None
    numbers = [_finite_number(value, float("nan")) for value in values]
    total = sum(numbers)
    if not math.isfinite(total) or total <= 0.0:
        return None
    return [value / total for value in numbers]


def normalize_match(
    raw: dict[str, Any],
    strat_cfg: dict[str, Any] | None = None,
    bankroll: float = 3664.0,
) -> dict[str, Any]:
    strat = strat_cfg or {}
    probs = _probability_triple([
        raw.get("home_win_prob"), raw.get("draw_prob"), raw.get("away_win_prob"),
    ]) or [1.0 / 3.0, 1.0 / 3.0, 1.0 / 3.0]
    odds = [_finite_number(raw.get(key)) for key in ("home_odds", "draw_odds", "away_odds")]
    if any(odd <= 1.0 for odd in odds):
        raise ValueError(f"match {raw.get('match_id', '<unknown>')} has invalid HAD odds; refusing to fabricate a selection")
    mkt_raw = raw.get("market_fair")
    market = _probability_triple(mkt_raw) or probs[:]

    mr = raw.get("model_raw")
    if isinstance(mr, dict):
        model_raw = _probability_triple([mr.get("home"), mr.get("draw"), mr.get("away")]) or probs[:]
    elif isinstance(mr, list) and len(mr) == 3:
        model_raw = _probability_triple(mr) or probs[:]
    else:
        model_raw = probs[:]

    pick_idx = int(max(range(3), key=lambda i: probs[i]))
    evs = [probs[i] * odds[i] - 1.0 if odds[i] > 1.0 else -1.0 for i in range(3)]
    best_ev = max(evs)
    pick_idx = max(range(3), key=lambda i: evs[i])

    risk_tags = [str(t) for t in (raw.get("risk_tags") or []) if str(t).strip()]
    max_p = max(probs)
    if not risk_tags and 0.50 <= max_p <= 0.60 and best_ev < 0.0:
        risk_tags.append("50-60%盲点 · 建议观望")

    league = str(raw.get("competition") or raw.get("league") or "未知联赛")
    finished = bool(raw.get("finished", False))

    # Align strategy_status & suggested_stake strictly with config/strategy.json
    fav_cfg = strat.get("favorite_band", {})
    fav_enabled = bool(fav_cfg.get("enabled", True))
    fav_cut = float(fav_cfg.get("odds_below", 1.85))
    min_ev = float(strat.get("edge_gates", {}).get("min_ev", 0.03))
    min_probability_edge = float(strat.get("edge_gates", {}).get("min_probability_edge", 0.03))
    suspicious_edge_cap = float(strat.get("edge_gates", {}).get("suspicious_edge_cap", 1.0))
    blacklist = set(strat.get("league_tier_multipliers", {}).get("high_efficiency_or_cup_blacklist", []))

    pick_odd = odds[pick_idx]
    pick_prob = probs[pick_idx]
    suggested_stake = 0

    if finished:
        strategy_status = "FINISHED"
    elif risk_tags:
        strategy_status = "RISK_HOLD"
    elif league in blacklist:
        strategy_status = "BLOCKED_BLACKLIST"
    elif best_ev < 0.0 and 0.50 <= max_p <= 0.60:
        strategy_status = "NEUTRAL"
    elif best_ev >= min_ev and pick_prob - market[pick_idx] >= min_probability_edge:
        if best_ev > suspicious_edge_cap or pick_prob >= 0.85:
            strategy_status = "RISK_HOLD"
            risk_tags.append("异常高 EV · 数据或模型待核验")
        elif fav_enabled and pick_odd < fav_cut:
            strategy_status = "BLOCKED_FAVORITE"
        else:
            strategy_status = "BET"
            suggested_stake = _kelly_stake(pick_prob, pick_odd, bankroll, strat)
    else:
        strategy_status = "NEUTRAL"

    raw_scores = raw.get("top_scores") or []
    top_scores: list[list[Any]] = []
    for s in raw_scores[:3]:
        if isinstance(s, (list, tuple)) and len(s) == 3:
            top_scores.append([f"{int(s[0])}-{int(s[1])}", round(float(s[2]), 4)])
        elif isinstance(s, (list, tuple)) and len(s) == 2:
            top_scores.append([str(s[0]), round(float(s[1]), 4)])

    same_odds_n = int(raw.get("same_odds_matches", 0) or 0)
    same_odds_note = (
        "同赔样本不足（0 场），未启用同赔与组合加成"
        if same_odds_n <= 0
        else str(raw.get("same_odds_note") or f"已参考历史 {same_odds_n} 场同赔样本进行有界微调")
    )
    score = None
    if finished:
        home_score = _finite_number(raw.get("actual_home_score"), float("nan"))
        away_score = _finite_number(raw.get("actual_away_score"), float("nan"))
        if math.isfinite(home_score) and math.isfinite(away_score):
            score = [int(home_score), int(away_score)]
        elif isinstance(raw.get("score"), (list, tuple)) and len(raw.get("score")) == 2:
            score = [int(_finite_number(value)) for value in raw["score"]]

    result_hit = None
    brier = None
    rps = None
    logloss = None
    if score is not None:
        outcome_idx = 0 if score[0] > score[1] else 1 if score[0] == score[1] else 2
        result_hit = outcome_idx == pick_idx
        brier = sum((probs[i] - (1.0 if i == outcome_idx else 0.0)) ** 2 for i in range(3))
        rps = ranked_probability_score(probs, outcome_idx)
        logloss = multiclass_logloss(probs, outcome_idx)

    return {
        "id": str(raw.get("match_id") or raw.get("id") or ""),
        "code": str(raw.get("code") or raw.get("match_id") or ""),
        "league": league,
        "kickoff": "已完赛" if finished else str(raw.get("kickoff") or "待开赛"),
        "finished": finished,
        "home": str(raw.get("home_team") or raw.get("home") or ""),
        "away": str(raw.get("away_team") or raw.get("away") or ""),
        "xg": [round(float(raw.get("home_xg", 0.0)), 2), round(float(raw.get("away_xg", 0.0)), 2)],
        "score": score,
        "odds": [round(x, 2) for x in odds],
        "probs": [round(x, 4) for x in probs],
        "market": [round(x, 4) for x in market],
        "model_raw": [round(x, 4) for x in model_raw],
        "pick": OUTCOME_LABELS[pick_idx],
        "pick_idx": pick_idx,
        "best_ev": round(best_ev, 4),
        "confidence": round(_finite_number(raw.get("confidence"), 0.5), 4),
        "risk_tags": risk_tags,
        "risk_tag": " · ".join(risk_tags) if risk_tags else None,
        "strategy_status": strategy_status,
        "suggested_stake": suggested_stake,
        "result_hit": result_hit,
        "brier": round(brier, 4) if brier is not None else None,
        "rps": round(rps, 4) if rps is not None else None,
        "logloss": round(logloss, 4) if logloss is not None else None,
        "same_odds_matches": same_odds_n,
        "same_odds_note": same_odds_note,
        "top_scores": top_scores,
        "trace": humanize_trace(raw.get("fusion_trace")),
    }


def build_mutually_exclusive_radars(matches: list[dict[str, Any]]) -> dict[str, str | None]:
    """Selects 3 strictly mutually exclusive radar IDs aligned with strategy_status."""
    upcoming = [m for m in matches if not m.get("finished")]
    if not upcoming:
        return {"best_ev_id": None, "safe_pick_id": None, "top_risk_id": None}

    used_ids: set[str] = set()

    # 1. Top Risk
    risk_pool = [m for m in upcoming if m.get("risk_tags")]
    risk_pool.sort(key=lambda m: (len(m["risk_tags"]), -float(m.get("confidence", 0.5))), reverse=True)
    top_risk_id = risk_pool[0]["id"] if risk_pool else None
    if top_risk_id:
        used_ids.add(top_risk_id)

    # 2. Best EV (STRICTLY requires strategy_status == "BET", zero risk_tags, not blocked)
    ev_pool = [
        m for m in upcoming
        if m["id"] not in used_ids and m.get("strategy_status") == "BET" and not m.get("risk_tags")
    ]
    ev_pool.sort(key=lambda m: float(m["best_ev"]), reverse=True)
    best_ev_id = ev_pool[0]["id"] if ev_pool else None
    if best_ev_id:
        used_ids.add(best_ev_id)

    # 3. Safe Pick (STRICTLY excludes risk_tags and already used IDs)
    safe_pool = [
        m for m in upcoming
        if m["id"] not in used_ids
        and not m.get("risk_tags")
        and m.get("strategy_status") not in {"BLOCKED_FAVORITE", "BLOCKED_BLACKLIST", "RISK_HOLD"}
        and max(m["probs"]) >= 0.55
    ]
    safe_pool.sort(key=lambda m: max(m["probs"]), reverse=True)
    safe_pick_id = safe_pool[0]["id"] if safe_pool else None

    return {
        "best_ev_id": best_ev_id,
        "safe_pick_id": safe_pick_id,
        "top_risk_id": top_risk_id,
    }


def export_daily_payload(
    predictions_path: Path,
    prediction_cfg_path: Path,
    strategy_cfg_path: Path,
    out_json_path: Path,
    *,
    report_date: str | None = None,
    bankroll: float | None = None,
    circuit_breaker: str = "T0 正常 · 系数 x1.00",
    daily_review: dict[str, Any] | None = None,
    track_record: dict[str, Any] | None = None,
) -> dict[str, Any]:
    raw_matches = json.loads(predictions_path.read_text(encoding="utf-8"))
    pred_cfg = json.loads(prediction_cfg_path.read_text(encoding="utf-8"))
    strat_cfg = json.loads(strategy_cfg_path.read_text(encoding="utf-8"))
    bankroll = float(strat_cfg.get("reference_bankroll", 5000.0) if bankroll is None else bankroll)
    report_date = report_date or predictions_path.parent.name

    matches = [normalize_match(m, strat_cfg=strat_cfg, bankroll=bankroll) for m in raw_matches]
    radars = build_mutually_exclusive_radars(matches)

    upcoming = [m for m in matches if not m["finished"]]
    finished = [m for m in matches if m["finished"]]
    bet_matches = [m for m in upcoming if m["strategy_status"] == "BET"]
    max_daily = int(strat_cfg.get("limits", {}).get("max_daily_stake", 400))
    total_exposure = min(max_daily, sum(int(m["suggested_stake"]) for m in bet_matches))

    f_cfg = pred_cfg.get("fusion", {})
    payload = {
        "schema_version": "3.2",
        "meta": {
            "date": report_date,
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "system_status": "正常",
            "bankroll": bankroll,
            "circuit_breaker": circuit_breaker,
            "kelly_fraction": float(strat_cfg.get("kelly_fraction", 0.20)),
            "max_single_stake": int(strat_cfg.get("limits", {}).get("max_single_stake", 150)),
            "max_parlay_stake": int(strat_cfg.get("limits", {}).get("max_parlay_stake", 30)),
            "max_daily_stake": max_daily,
            "max_parlay_legs": int(strat_cfg.get("limits", {}).get("max_parlay_legs", 2)),
            "favorite_odds_below": float(strat_cfg.get("favorite_band", {}).get("odds_below", 1.85)),
            "v32_alpha_enabled": bool(pred_cfg.get("v3_2_alpha", {}).get("enabled", False)),
            "mode": "alpha_shadow" if pred_cfg.get("v3_2_alpha", {}).get("enabled", False) else "production_baseline",
            "exact_score_enabled": bool(strat_cfg.get("exact_score_parlay", {}).get("enabled", False)),
            "fusion_weights": {
                "model": float(f_cfg.get("model_weight", 0.05)),
                "market": float(f_cfg.get("market_weight", 0.75)),
                "djyy": float(f_cfg.get("djyy_weight", 0.20)),
                "mode": str(f_cfg.get("fusion_mode", "logit")),
                "calibrator": str(pred_cfg.get("calibration", {}).get("method", "temperature")),
            },
        },
        "summary": {
            "total_matches": len(matches),
            "upcoming_count": len(upcoming),
            "finished_count": len(finished),
            "suggested_picks": len(bet_matches),
            "suggested_exposure": total_exposure,
        },
        "radars": radars,
        "matches": matches,
        "daily_review": daily_review or _build_daily_review(finished),
        "track_record": track_record or _build_track_record(finished),
    }

    out_json_path.parent.mkdir(parents=True, exist_ok=True)
    out_json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return payload


def _build_daily_review(finished: list[dict[str, Any]]) -> dict[str, Any]:
    settled = [match for match in finished if match["score"] is not None]
    return {
        "hit_rate": sum(1 for match in settled if match["result_hit"]) / max(1, len(settled)),
        "hit_count": sum(1 for match in settled if match["result_hit"]),
        "finished_count": len(settled),
        "brier": _mean(match["brier"] for match in settled if match["brier"] is not None),
        "rps": _mean(match["rps"] for match in settled if match["rps"] is not None),
        "logloss": _mean(match["logloss"] for match in settled if match["logloss"] is not None),
        "net_pnl": 0.0,
        "streak_label": "仅展示方向评分；资金盈亏以生产账本为准",
    }


def _build_track_record(finished: list[dict[str, Any]]) -> dict[str, Any]:
    settled = [match for match in finished if match["score"] is not None]
    review = _build_daily_review(settled)
    return {
        "date_range": "当前导出日已完赛场次",
        "v2_clean_count": len(settled),
        "total_count": len(settled),
        "paired_n": len(settled),
        "v2_brier": review["brier"],
        "market_brier": None,
        "raw_model_brier": None,
        "brier_delta": None,
        "brier_t": None,
        "parlay_1x2_roi": None,
        "parlay_2leg_roi": None,
        "parlay_score_roi": None,
        "lgbm_holdout_n": 0,
        "lgbm_shadow_note": "历史全量统计由原站提供；本页不伪造未计算指标",
        "calibration": [],
        "leagues": {"positive": [], "blacklist": []},
    }


def _apply_alpha_predictions(
    matches: list[dict[str, Any]],
    alpha_rows: dict[str, dict[str, Any]],
) -> None:
    for match in matches:
        alpha = alpha_rows.get(match["id"])
        if not alpha or alpha.get("shadow_only") is not True:
            continue
        match["probs"] = [round(float(value), 4) for value in alpha["probs"]]
        match["pick_idx"] = int(alpha["direction"])
        match["pick"] = OUTCOME_LABELS[match["pick_idx"]]
        match["best_ev"] = round(float(alpha["best_ev"]), 4)
        match["strategy_status"] = str(alpha["strategy_status"])
        match["suggested_stake"] = 0
        match["risk_tags"] = list(alpha.get("risk_tags", []))
        match["risk_tag"] = " · ".join(match["risk_tags"]) or None
        match["trace"] = humanize_trace(alpha.get("fusion_trace"))
        match["alpha_shadow"] = alpha
        if match["finished"] and match["score"] is not None:
            outcome_idx = 0 if match["score"][0] > match["score"][1] else 1 if match["score"][0] == match["score"][1] else 2
            match["result_hit"] = outcome_idx == match["pick_idx"]
            match["brier"] = round(sum((match["probs"][i] - (1.0 if i == outcome_idx else 0.0)) ** 2 for i in range(3)), 4)
            match["rps"] = round(ranked_probability_score(match["probs"], outcome_idx), 4)
            match["logloss"] = round(multiclass_logloss(match["probs"], outcome_idx), 4)


def _refresh_payload_summary(payload: dict[str, Any], strat_cfg: dict[str, Any]) -> None:
    upcoming = [match for match in payload["matches"] if not match["finished"]]
    finished = [match for match in payload["matches"] if match["finished"]]
    bets = [match for match in upcoming if match["strategy_status"] == "BET"]
    max_daily = int(strat_cfg.get("limits", {}).get("max_daily_stake", 400))
    payload["summary"] = {
        "total_matches": len(payload["matches"]),
        "upcoming_count": len(upcoming),
        "finished_count": len(finished),
        "suggested_picks": len(bets),
        "suggested_exposure": min(max_daily, sum(match["suggested_stake"] for match in bets)),
    }
    payload["daily_review"] = _build_daily_review(finished)


def _mean(values: Any) -> float | None:
    numbers = [float(value) for value in values]
    return round(sum(numbers) / len(numbers), 4) if numbers else None


def main() -> None:
    root = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser(description="Export the opt-in v3.2 dashboard payload")
    parser.add_argument("predictions", type=Path)
    parser.add_argument("--out", type=Path, default=root / "web" / "v3.2" / "data" / "latest.json")
    parser.add_argument("--date", default=None)
    parser.add_argument("--bankroll", type=float, default=None)
    parser.add_argument("--alpha-predictions", type=Path, default=None)
    args = parser.parse_args()
    payload = export_daily_payload(
        args.predictions,
        root / "config" / "prediction.json",
        root / "config" / "strategy_v3.2.json",
        args.out,
        report_date=args.date,
        bankroll=args.bankroll,
    )
    if args.alpha_predictions:
        from engine.prediction.alpha_v32 import run_alpha_shadow

        alpha_cfg = json.loads((root / "config" / "prediction.json").read_text(encoding="utf-8"))
        strategy_cfg = json.loads((root / "config" / "strategy_v3.2.json").read_text(encoding="utf-8"))
        source_rows = json.loads(args.predictions.read_text(encoding="utf-8"))
        alpha_rows = {
            row["match_id"]: run_alpha_shadow(row, alpha_cfg, strategy_cfg)
            for row in source_rows
        }
        _apply_alpha_predictions(payload["matches"], alpha_rows)
        payload["radars"] = build_mutually_exclusive_radars(payload["matches"])
        _refresh_payload_summary(payload, strategy_cfg)
    print(f"Exported {len(payload['matches'])} matches to {args.out}")


if __name__ == "__main__":
    main()
