#!/usr/bin/env python3
"""E13 前置回放：Pinnacle 收盘价 vs 高水书商（Bet365/均值）收盘价，谁是更好的概率锚。

数据：data/historical/football_data（football-data.co.uk，含 PSCH/PSCD/PSCA 与 B365CH/AvgCH 收盘价）。
方法：同一批比赛上，各自 Shin 去水 → 与赛果比 Brier / LogLoss / 方向命中；按比赛配对做 t 检验。
局限（必须随结果一起读）：
  1. 这是"通用结论"：说明 Pinnacle 是更尖的锚；**不是体彩价与 Pinnacle 的配对**。
     体彩-vs-Pinnacle 的配对只能靠 E13 前瞻采集（n≥200，T-120m 显式 Pinnacle），本脚本不替代它。
  2. 用的是收盘价；线上是 T-120m 临场价，尖锐度略低于收盘。
只读，不写生产状态。输出 data/state/e13_pinnacle_replay.json。
用法: python3 scripts/eval_e13_pinnacle_anchor.py
"""
from __future__ import annotations

import json
import math
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from engine.prediction.calibration import devig_shin  # noqa: E402

SRC = ROOT / "data" / "historical" / "football_data"
OUT = ROOT / "data" / "state" / "e13_pinnacle_replay.json"


def load() -> pd.DataFrame:
    frames = []
    for f in sorted(SRC.glob("*.csv")):
        try:
            df = pd.read_csv(f, encoding="utf-8", encoding_errors="ignore", on_bad_lines="skip")
        except Exception:
            continue
        need = {"FTR", "PSCH", "PSCD", "PSCA", "B365CH", "B365CD", "B365CA"}
        if not need.issubset(df.columns):
            continue
        keep = ["Div", "Date", "FTR", "PSCH", "PSCD", "PSCA", "B365CH", "B365CD", "B365CA"]
        for c in ("AvgCH", "AvgCD", "AvgCA"):
            if c in df.columns:
                keep.append(c)
        sub = df[keep].copy()
        sub["src"] = f.stem
        frames.append(sub)
    df = pd.concat(frames, ignore_index=True)
    df = df[df["FTR"].isin(["H", "D", "A"])].dropna(subset=["PSCH", "PSCD", "PSCA", "B365CH", "B365CD", "B365CA"])
    for c in df.columns:
        if c.startswith(("PS", "B365", "Avg")):
            df[c] = pd.to_numeric(df[c], errors="coerce")
    return df.dropna(subset=["PSCH", "PSCD", "PSCA", "B365CH", "B365CD", "B365CA"])


def fair(df: pd.DataFrame, h: str, d: str, a: str) -> np.ndarray:
    out = np.empty((len(df), 3))
    for i, (x, y, z) in enumerate(zip(df[h].to_numpy(), df[d].to_numpy(), df[a].to_numpy())):
        out[i] = devig_shin([float(x), float(y), float(z)])
    return out


def metrics(P: np.ndarray, y: np.ndarray) -> dict:
    onehot = np.eye(3)[y]
    brier = ((P - onehot) ** 2).sum(1)
    ll = -np.log(np.clip(P[np.arange(len(y)), y], 1e-9, None))
    hit = (P.argmax(1) == y).astype(float)
    return {"brier": brier, "logloss": ll, "hit": hit}


def paired(a: np.ndarray, b: np.ndarray) -> dict:
    d = a - b
    se = d.std(ddof=1) / math.sqrt(len(d))
    return {"delta": float(d.mean()), "t": float(d.mean() / se), "n": int(len(d))}


def main() -> None:
    df = load()
    y = df["FTR"].map({"H": 0, "D": 1, "A": 2}).to_numpy()
    books = {
        "pinnacle_close": fair(df, "PSCH", "PSCD", "PSCA"),
        "bet365_close": fair(df, "B365CH", "B365CD", "B365CA"),
    }
    if {"AvgCH", "AvgCD", "AvgCA"}.issubset(df.columns):
        ok = df[["AvgCH", "AvgCD", "AvgCA"]].notna().all(axis=1).to_numpy()
        if ok.sum() > 1000:
            books["avg_close(sub)"] = None
    m = {k: metrics(v, y) for k, v in books.items() if v is not None}
    res = {"n": int(len(df)), "leagues": int(df["Div"].nunique()), "books": {}, "paired_vs_pinnacle": {}}
    for k, mm in m.items():
        res["books"][k] = {s: float(mm[s].mean()) for s in ("brier", "logloss", "hit")}
    for k in m:
        if k == "pinnacle_close":
            continue
        res["paired_vs_pinnacle"][k] = {
            "brier(pin-minus-book)": paired(m["pinnacle_close"]["brier"], m[k]["brier"]),
            "logloss(pin-minus-book)": paired(m["pinnacle_close"]["logloss"], m[k]["logloss"]),
            "hit(pin-minus-book)": paired(m["pinnacle_close"]["hit"], m[k]["hit"]),
        }
    # 混合：Pinnacle 与 Bet365 不同权重（检验"部分采用 Pinnacle"是否也有收益）
    blend = {}
    for w in (0.0, 0.25, 0.5, 0.75, 1.0):
        P = w * books["pinnacle_close"] + (1 - w) * books["bet365_close"]
        mm = metrics(P, y)
        blend[str(w)] = {"brier": float(mm["brier"].mean()), "logloss": float(mm["logloss"].mean())}
    res["blend_pinnacle_weight"] = blend
    res["caveat"] = ("通用结论，非体彩-vs-Pinnacle 配对；收盘价 ≠ T-120m 临场价；"
                     "体彩配对由 E13 前瞻采集（n≥200）裁决。")
    OUT.write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(res, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
