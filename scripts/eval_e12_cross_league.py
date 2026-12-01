#!/usr/bin/env python3
"""E12 跨联赛等级偏移与 Shin 参考盘去水配对消融回放脚本（纯只读，不修改任何状态）。

用法：
    ./.venv/bin/python scripts/eval_e12_cross_league.py [--json]
"""
from __future__ import annotations

import argparse
import glob
import json
import math
import sys
from dataclasses import replace
from pathlib import Path
from typing import Any

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engine.learning.elo_updater import EloUpdater  # noqa: E402
from engine.prediction.cross_market import devig_three_way  # noqa: E402
from engine.prediction.dixon_coles import DixonColesConfig, DixonColesModel  # noqa: E402
from engine.prediction.league_strength import (  # noqa: E402
    cross_league_elo_adjustment,
    infer_domestic_leagues,
)


def _brier(probs: tuple[float, float, float], actual_idx: int) -> float:
    return sum((probs[i] - (1.0 if actual_idx == i else 0.0)) ** 2 for i in range(3))


def _logloss(probs: tuple[float, float, float], actual_idx: int) -> float:
    return -math.log(max(1e-6, min(1.0 - 1e-6, probs[actual_idx])))


def _paired_t(diffs: np.ndarray) -> float:
    if len(diffs) < 2:
        return 0.0
    sd = float(diffs.std(ddof=1))
    if sd <= 1e-12:
        return 0.0
    return float(diffs.mean() / (sd / math.sqrt(len(diffs))))


def evaluate_e12(root: Path = ROOT) -> dict[str, Any]:
    """对已结算账本执行 E12 跨联赛 Elo 偏移配对回放。"""
    dom_map = infer_domestic_leagues(
        root / "data" / "state" / "match_history.db",
        root / "data" / "daily",
    )
    updater = EloUpdater(root / "data" / "models" / "team_ratings.json")
    pred_cfg = json.loads((root / "config" / "prediction.json").read_text(encoding="utf-8")).get("prediction", {})
    dc = DixonColesModel(
        config=DixonColesConfig(
            rho=float(pred_cfg.get("rho", -0.0884)),
            base_goals=float(pred_cfg.get("base_goals", 1.35)),
        )
    )

    ledger: dict[str, tuple[dict[str, Any], int]] = {}
    ledger_path = root / "data" / "state" / "review_ledger.jsonl"
    if ledger_path.exists():
        with ledger_path.open(encoding="utf-8") as f:
            for line in f:
                try:
                    rec = json.loads(line)
                except Exception:
                    continue
                y = rec.get("actual_idx")
                if y in (0, 1, 2):
                    ledger[str(rec["match_id"])] = (rec, int(y))

    base_all, cl_all, base_sub, cl_sub = [], [], [], []
    seen: set[str] = set()
    for p in sorted(glob.glob(str(root / "data" / "daily" / "*" / "predictions.json"))):
        try:
            raw = json.loads(Path(p).read_text(encoding="utf-8"))
        except Exception:
            continue
        preds = raw.get("predictions", []) if isinstance(raw, dict) else (raw if isinstance(raw, list) else [])
        for m in preds:
            mid = str(m.get("match_id", ""))
            if not mid or mid in seen or mid not in ledger:
                continue
            seen.add(mid)
            _, y = ledger[mid]
            ht, at = m.get("home_team", ""), m.get("away_team", "")
            comp = m.get("competition", "")
            if not ht or not at:
                continue
            hr = updater.get_rating(ht)
            ar = updater.get_rating(at)
            p0 = dc.predict(hr, ar)
            b0 = _brier((p0.home_win_prob, p0.draw_prob, p0.away_win_prob), y)
            h_dom = hr.domestic_league or dom_map.get(ht)
            a_dom = ar.domestic_league or dom_map.get(at)
            adj = cross_league_elo_adjustment(h_dom, a_dom, comp)
            if abs(adj) > 1e-6:
                p1 = dc.predict(
                    replace(hr, elo=hr.elo + 0.5 * adj),
                    replace(ar, elo=ar.elo - 0.5 * adj),
                )
                b1 = _brier((p1.home_win_prob, p1.draw_prob, p1.away_win_prob), y)
                base_sub.append(b0)
                cl_sub.append(b1)
            else:
                b1 = b0
            base_all.append(b0)
            cl_all.append(b1)

    ba, ca = np.array(base_all, dtype=float), np.array(cl_all, dtype=float)
    bs, cs = np.array(base_sub, dtype=float), np.array(cl_sub, dtype=float)
    return {
        "inferred_teams": len(dom_map),
        "n_all": int(len(ba)),
        "brier_base_all": round(float(ba.mean()), 5) if len(ba) else None,
        "brier_e12_all": round(float(ca.mean()), 5) if len(ca) else None,
        "delta_all": round(float((ca - ba).mean()), 5) if len(ba) else None,
        "t_all": round(_paired_t(ca - ba), 2) if len(ba) else None,
        "n_cross_league": int(len(bs)),
        "brier_base_cross": round(float(bs.mean()), 5) if len(bs) else None,
        "brier_e12_cross": round(float(cs.mean()), 5) if len(cs) else None,
        "delta_cross": round(float((cs - bs).mean()), 5) if len(bs) else None,
        "t_cross": round(_paired_t(cs - bs), 2) if len(bs) else None,
    }


def evaluate_shin_devig(root: Path = ROOT) -> dict[str, Any]:
    """对历史新浪 odds_series 欧赔执行 Shin vs 比例去水配对评估。"""
    key_to_mid: dict[tuple[str, ...], str] = {}
    for p in sorted(glob.glob(str(root / "data" / "daily" / "*" / "predictions.json"))):
        d = Path(p).parent.name
        try:
            raw = json.loads(Path(p).read_text(encoding="utf-8"))
        except Exception:
            continue
        preds = raw.get("predictions", []) if isinstance(raw, dict) else (raw if isinstance(raw, list) else [])
        for m in preds:
            mid = str(m.get("match_id", ""))
            if not mid:
                continue
            mno = m.get("match_no") or m.get("match_num_str") or ""
            if mno:
                key_to_mid[(d, mno)] = mid
            ht, at = m.get("home_team", ""), m.get("away_team", "")
            if ht and at:
                key_to_mid[(d, ht, at)] = mid

    ledger: dict[str, int] = {}
    ledger_path = root / "data" / "state" / "review_ledger.jsonl"
    if ledger_path.exists():
        with ledger_path.open(encoding="utf-8") as f:
            for line in f:
                try:
                    rec = json.loads(line)
                except Exception:
                    continue
                y = rec.get("actual_idx")
                if y in (0, 1, 2):
                    ledger[str(rec["match_id"])] = int(y)

    bp, bs, lp, ls = [], [], [], []
    ls_prop, ls_shin, ls_y = [], [], []
    for p in sorted(glob.glob(str(root / "data" / "state" / "odds_series" / "*.jsonl"))):
        date_part = Path(p).stem.split("_")[0]
        last_row = None
        with Path(p).open(encoding="utf-8") as f:
            for line in f:
                try:
                    r = json.loads(line)
                except Exception:
                    continue
                eo = r.get("euro")
                if isinstance(eo, dict) and eo.get("home") and eo.get("draw") and eo.get("away"):
                    if min(float(eo["home"]), float(eo["draw"]), float(eo["away"])) > 1.0:
                        last_row = r
        if not last_row:
            continue
        mid = (
            key_to_mid.get((date_part, last_row.get("match_no", "")))
            or key_to_mid.get((date_part, last_row.get("home_team", ""), last_row.get("away_team", "")))
        )
        if not mid or mid not in ledger:
            continue
        y = ledger[mid]
        eo = last_row["euro"]
        odds = (float(eo["home"]), float(eo["draw"]), float(eo["away"]))
        pp = devig_three_way(*odds, method="proportional")
        ps = devig_three_way(*odds, method="shin")
        if not pp or not ps:
            continue
        bp.append(_brier(pp, y))
        bs.append(_brier(ps, y))
        lp.append(_logloss(pp, y))
        ls.append(_logloss(ps, y))
        for i in range(3):
            if odds[i] >= 4.0:
                ls_prop.append(pp[i])
                ls_shin.append(ps[i])
                ls_y.append(1.0 if y == i else 0.0)

    bpa, bsa = np.array(bp, dtype=float), np.array(bs, dtype=float)
    lpa, lsa = np.array(lp, dtype=float), np.array(ls, dtype=float)
    return {
        "n_matches": int(len(bpa)),
        "brier_prop": round(float(bpa.mean()), 5) if len(bpa) else None,
        "brier_shin": round(float(bsa.mean()), 5) if len(bsa) else None,
        "delta_brier": round(float((bsa - bpa).mean()), 5) if len(bpa) else None,
        "t_brier": round(_paired_t(bsa - bpa), 2) if len(bpa) else None,
        "logloss_prop": round(float(lpa.mean()), 5) if len(lpa) else None,
        "logloss_shin": round(float(lsa.mean()), 5) if len(lsa) else None,
        "delta_logloss": round(float((lsa - lpa).mean()), 5) if len(lpa) else None,
        "n_longshots_ge4": int(len(ls_y)),
        "longshot_actual": round(float(np.mean(ls_y)), 4) if ls_y else None,
        "longshot_prop": round(float(np.mean(ls_prop)), 4) if ls_prop else None,
        "longshot_shin": round(float(np.mean(ls_shin)), 4) if ls_shin else None,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="E12 跨联赛偏移与 Shin 去水配对消融评估（只读）")
    parser.add_argument("--json", action="store_true", help="输出 JSON 格式")
    args = parser.parse_args()
    res = {
        "e12_cross_league": evaluate_e12(ROOT),
        "shin_devig": evaluate_shin_devig(ROOT),
    }
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return
    e12 = res["e12_cross_league"]
    sh = res["shin_devig"]
    print("=== E12 跨联赛等级偏移配对回放 ===")
    print(f"推断国内联赛球队数: {e12['inferred_teams']}")
    print(f"全量结算 (n={e12['n_all']}): {e12['brier_base_all']} -> {e12['brier_e12_all']} (Δ={e12['delta_all']:+.5f}, t={e12['t_all']:+.2f})")
    print(f"跨联赛场 (n={e12['n_cross_league']}): {e12['brier_base_cross']} -> {e12['brier_e12_cross']} (Δ={e12['delta_cross']:+.5f}, t={e12['t_cross']:+.2f})")
    print("\n=== Shin vs 比例去水（新浪 odds_series） ===")
    print(f"配对场次 (n={sh['n_matches']}): Brier {sh['brier_prop']} -> {sh['brier_shin']} (Δ={sh['delta_brier']:+.5f}, t={sh['t_brier']:+.2f}) | LogLoss {sh['logloss_prop']} -> {sh['logloss_shin']} (Δ={sh['delta_logloss']:+.5f})")
    print(f"高赔冷门 (odds>=4.0, n={sh['n_longshots_ge4']}): actual={sh['longshot_actual']} | prop={sh['longshot_prop']} | shin={sh['longshot_shin']}")


if __name__ == "__main__":
    main()
