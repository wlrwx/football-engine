#!/usr/bin/env python3
"""E14 后验进球矩阵参考盘大小球先验锚定配对消融评估脚本（纯只读）。

用法：
    ./.venv/bin/python scripts/eval_e14_posterior_totals.py [--weight 0.03] [--json]
"""
from __future__ import annotations

import argparse
import glob
import json
import math
import sys
from pathlib import Path
from typing import Any

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engine.prediction.cross_market import (  # noqa: E402
    implied_xg_from_ah_totals,
    parse_handicap_line_str,
)
from engine.prediction.posterior_matrix import invert_posterior_distribution  # noqa: E402


def _paired_t(diffs: np.ndarray) -> float:
    if len(diffs) < 2:
        return 0.0
    sd = float(diffs.std(ddof=1))
    if sd <= 1e-12:
        return 0.0
    return float(diffs.mean() / (sd / math.sqrt(len(diffs))))


def evaluate_e14(root: Path = ROOT, weight: float = 0.03) -> dict[str, Any]:
    """对已结算账本执行 E14 参考盘大小球锚定（vs 纯模型 xG 先验）配对评估。"""
    ledger_path = root / "data" / "state" / "review_ledger.jsonl"
    recs = [json.loads(l) for l in ledger_path.open(encoding="utf-8") if l.strip()] if ledger_path.exists() else []

    daily_cache: dict[str, dict[str, dict[str, Any]]] = {}
    for p in sorted(glob.glob(str(root / "data" / "daily" / "*" / "predictions.json"))):
        d = Path(p).parent.name
        try:
            raw = json.loads(Path(p).read_text(encoding="utf-8"))
            lst = raw.get("predictions", raw) if isinstance(raw, dict) else raw
            daily_cache[d] = {x.get("match_id"): x for x in lst if isinstance(x, dict)}
        except Exception:
            continue

    res_cache: dict[str, tuple[int, int]] = {}
    for p in sorted(glob.glob(str(root / "data" / "daily" / "*" / "results.json"))):
        try:
            raw = json.loads(Path(p).read_text(encoding="utf-8"))
            lst = raw.get("results", raw) if isinstance(raw, dict) else raw
            if isinstance(lst, list):
                for x in lst:
                    if isinstance(x, dict) and x.get("match_id") and x.get("home_score") is not None:
                        res_cache[x["match_id"]] = (int(x["home_score"]), int(x["away_score"]))
            elif isinstance(lst, dict):
                for k, x in lst.items():
                    if isinstance(x, dict) and x.get("home_score") is not None:
                        res_cache[k] = (int(x["home_score"]), int(x["away_score"]))
        except Exception:
            continue

    key_to_series: dict[tuple[str, ...], dict[str, Any]] = {}
    for fp in sorted(glob.glob(str(root / "data" / "state" / "odds_series" / "*.jsonl"))):
        date_part = Path(fp).stem.split("_")[0]
        last = None
        with Path(fp).open(encoding="utf-8") as f:
            for line in f:
                try:
                    r = json.loads(line)
                    if r.get("totals") and r.get("asia"):
                        last = r
                except Exception:
                    continue
        if last:
            if last.get("match_no"):
                key_to_series[(date_part, str(last["match_no"]))] = last
            if last.get("home_team") and last.get("away_team"):
                key_to_series[(date_part, str(last["home_team"]), str(last["away_team"]))] = last

    tg_b0, tg_b1, tg_l0, tg_l1 = [], [], [], []
    hdp_b0, hdp_b1 = [], []
    top5_0, top5_1 = [], []
    p0_0, p0_1, y0 = [], [], []
    act_g_list, mod_g_list, ref_g_list = [], [], []

    for r in recs:
        tg_act = r.get("total_goals_actual")
        fp = r.get("final_prob")
        mid = str(r.get("match_id") or "")
        if tg_act is None or not fp or len(fp) != 3:
            continue
        d = str(r.get("date") or "")
        p = daily_cache.get(d, {}).get(mid)
        if not p or not p.get("home_xg") or not p.get("away_xg"):
            continue
        mno = p.get("match_no") or (mid.split("_", 1)[-1] if "_" in mid else "")
        sr = key_to_series.get((d, str(mno))) or key_to_series.get((d, str(p.get("home_team", "")), str(p.get("away_team", ""))))
        if not sr:
            continue
        asia, tots = sr.get("asia") or {}, sr.get("totals") or {}
        ah_l = parse_handicap_line_str(asia.get("handicap"))
        t_l = parse_handicap_line_str(tots.get("line"))
        if ah_l is None or t_l is None:
            continue
        try:
            inv = implied_xg_from_ah_totals(
                ah_l, float(asia["home"]), float(asia["away"]),
                t_l, float(tots["over"]), float(tots["under"]),
            )
        except Exception:
            continue
        if not inv:
            continue

        mod_tot = float(p["home_xg"]) + float(p["away_xg"])
        ref_tot = float(inv["total_xg"])
        pm0 = invert_posterior_distribution(fp, total_goals_prior=mod_tot, rho=-0.0884, total_prior_weight=0.0025)
        pm1 = invert_posterior_distribution(fp, total_goals_prior=ref_tot, rho=-0.0884, total_prior_weight=weight)

        d0 = [x[1] for x in pm0.total_goals_dist()]
        d1 = [x[1] for x in pm1.total_goals_dist()]
        b = min(7, int(tg_act))
        tg_b0.append(sum((d0[i] - (1.0 if i == b else 0.0)) ** 2 for i in range(8)))
        tg_b1.append(sum((d1[i] - (1.0 if i == b else 0.0)) ** 2 for i in range(8)))
        tg_l0.append(-math.log(max(1e-6, min(1.0 - 1e-6, d0[b]))))
        tg_l1.append(-math.log(max(1e-6, min(1.0 - 1e-6, d1[b]))))
        p0_0.append(d0[0])
        p0_1.append(d1[0])
        y0.append(1.0 if int(tg_act) == 0 else 0.0)
        act_g_list.append(float(tg_act))
        mod_g_list.append(mod_tot)
        ref_g_list.append(ref_tot)

        score = res_cache.get(mid)
        if score is not None:
            hs, as_ = score
            top5_0.append(1.0 if (hs, as_) in {(x[0], x[1]) for x in pm0.top_scores(5)} else 0.0)
            top5_1.append(1.0 if (hs, as_) in {(x[0], x[1]) for x in pm1.top_scores(5)} else 0.0)
            hcap = p.get("handicap")
            if hcap is not None and abs(float(hcap)) > 0:
                diff = hs + float(hcap) - as_
                y_h = 0 if diff > 0 else (1 if diff == 0 else 2)
                for pm, acc in ((pm0, hdp_b0), (pm1, hdp_b1)):
                    hp = pm.handicap_probs(float(hcap))
                    pv = (hp["home"], hp["draw"], hp["away"])
                    acc.append(sum((pv[i] - (1.0 if i == y_h else 0.0)) ** 2 for i in range(3)))

    tb0, tb1 = np.array(tg_b0), np.array(tg_b1)
    tl0, tl1 = np.array(tg_l0), np.array(tg_l1)
    hb0, hb1 = np.array(hdp_b0), np.array(hdp_b1)
    return {
        "n": int(len(tb0)),
        "weight": weight,
        "mean_actual_goals": round(float(np.mean(act_g_list)), 3) if act_g_list else None,
        "mean_model_xg": round(float(np.mean(mod_g_list)), 3) if mod_g_list else None,
        "mean_ref_totals_xg": round(float(np.mean(ref_g_list)), 3) if ref_g_list else None,
        "tg_brier_base": round(float(tb0.mean()), 5) if len(tb0) else None,
        "tg_brier_e14": round(float(tb1.mean()), 5) if len(tb1) else None,
        "tg_brier_delta": round(float((tb1 - tb0).mean()), 5) if len(tb0) else None,
        "tg_brier_t": round(_paired_t(tb1 - tb0), 2) if len(tb0) else None,
        "tg_logloss_base": round(float(tl0.mean()), 5) if len(tl0) else None,
        "tg_logloss_e14": round(float(tl1.mean()), 5) if len(tl1) else None,
        "tg_logloss_delta": round(float((tl1 - tl0).mean()), 5) if len(tl0) else None,
        "tg_logloss_t": round(_paired_t(tl1 - tl0), 2) if len(tl0) else None,
        "hdp_n": int(len(hb0)),
        "hdp_brier_base": round(float(hb0.mean()), 5) if len(hb0) else None,
        "hdp_brier_e14": round(float(hb1.mean()), 5) if len(hb1) else None,
        "hdp_brier_delta": round(float((hb1 - hb0).mean()), 5) if len(hb0) else None,
        "hdp_brier_t": round(_paired_t(hb1 - hb0), 2) if len(hb0) else None,
        "top5_base": round(float(np.mean(top5_0)), 4) if top5_0 else None,
        "top5_e14": round(float(np.mean(top5_1)), 4) if top5_1 else None,
        "p0_actual": round(float(np.mean(y0)), 4) if y0 else None,
        "p0_base": round(float(np.mean(p0_0)), 4) if p0_0 else None,
        "p0_e14": round(float(np.mean(p0_1)), 4) if p0_1 else None,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="E14 后验进球矩阵参考盘大小球锚定配对消融评估")
    parser.add_argument("--weight", type=float, default=0.03)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    res = evaluate_e14(ROOT, weight=args.weight)
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return
    print(f"=== E14 后验进球矩阵参考盘大小球先验锚定 (n={res['n']}, w={res['weight']}) ===")
    print(f"均值进球: 实际={res['mean_actual_goals']} | 模型xG={res['mean_model_xg']} | 参考盘大小球xG={res['mean_ref_totals_xg']}")
    print(f"总进球 Brier:  {res['tg_brier_base']} -> {res['tg_brier_e14']} (Δ={res['tg_brier_delta']:+.5f}, t={res['tg_brier_t']:+.2f})")
    print(f"总进球 LogL:   {res['tg_logloss_base']} -> {res['tg_logloss_e14']} (Δ={res['tg_logloss_delta']:+.5f}, t={res['tg_logloss_t']:+.2f})")
    print(f"让球 Brier:    {res['hdp_brier_base']} -> {res['hdp_brier_e14']} (Δ={res['hdp_brier_delta']:+.5f}, t={res['hdp_brier_t']:+.2f}, n={res['hdp_n']})")
    print(f"波胆 Top-5:    {res['top5_base']*100:.2f}% -> {res['top5_e14']*100:.2f}%")
    print(f"0 球校准:      实际={res['p0_actual']:.4f} | 基线={res['p0_base']:.4f} | E14={res['p0_e14']:.4f}")


if __name__ == "__main__":
    main()
