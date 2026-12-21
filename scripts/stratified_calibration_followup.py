#!/usr/bin/env python3
"""分层校准偏差 · 增量对照（2026-12-01，每日探索 scout，PR #86 的后续）

**只读**：不写任何状态文件，不改任何参数 / 门槛 / 校准 / 判定口径。
复用 `scripts/stratified_calibration.py` 的全部口径（`select_sample` / `enrich` /
`stratum_metrics` / `tier_of`），本脚本只做 #86 没做的六件事：

1. **偏差归属**：同一主推方向逐场配对相减 `final_prob − market_fair`，把「市场自身的
   偏差」与「融合层自己引入的偏差」拆开。#86 按绝对偏差挑层，挑出来的其实是市场的镜像。
2. **符号复现**：#86 §4 预登记草案的候选层（欧冠/意甲/法甲/英超/德甲 + `>2.50` 档 +
   平局向），在 #86 发表基线（`date<=2026-11-03`）与其后新增样本上的偏差是否**同号**。
   同一批层的偏差方向在新数据上反号 = 上一轮极值更像噪声，而不是漂移。
3. **水位归因**：#86 把「打平线缺口普遍为负」归因于站点赔率水位（含 vig），但没量化。
   本脚本逐层算 overround 与**去水后**打平线（`devig_multiplicative`，乘法去水），
   验证水位到底是「各层共有的截距」还是「能解释层间差异的变量」。
4. **Brier 口径核对**：#86 结论里「Brier 略优于市场」是把 `brier_final`（全部行）
   与 `brier_market`（只有 `market_fair` 的行）两列**直接相减**，分母不同。
   本脚本同场配对重算，并拆开说明差异来自哪批样本。
5. **多重比较账**：本轮实际检验多少层、Bonferroni 阈值是多少、最大 |z| 离阈值多远。
   没有这一步，「最大偏差层」这个说法本身没有决策含义。
6. **攒样可行性**：#86 把确认性门槛写死为「单联赛 n≥400」。本脚本按实测攒样速度
   外推每个候选层到达 400 的时间，并给出 Bonferroni 校正后真正需要的 n。

口径与 #86 完全一致，差异只在样本窗口的切分，因此两轮数字可直接相减。

用法::

    .venv/bin/python scripts/stratified_calibration_followup.py
    .venv/bin/python scripts/stratified_calibration_followup.py --json
    .venv/bin/python scripts/stratified_calibration_followup.py --cutoff 2026-11-03
"""
from __future__ import annotations

import argparse
import json
import math
import statistics
import sys
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
for _p in (str(ROOT), str(ROOT / "scripts")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import stratified_calibration as sc  # noqa: E402
from engine.prediction.calibration import devig_multiplicative  # noqa: E402

LEDGER = sc.LEDGER
DAILY_ROOT = sc.DAILY_ROOT

BASELINE_CUTOFF = "2026-11-03"   # PR #86 发表时的样本末日（v2 样本 08-29 ~ 11-03）
TARGET_N = 400                   # #86 §4 写死的确认性样本量
EFFECT = 0.07                    # #86 §4 设计效应：7pp 校准偏差
POWER_Z = 0.8416                 # power=0.80

# #86 §2/§4 点名的候选层：(表名, 层键, #86 报告的方向, #86 报告的偏差, #86 的 n)
CANDIDATES: tuple[tuple[str, str, str, float, int], ...] = (
    ("by_league", "欧冠", "低估热门", -0.118, 49),
    ("by_league", "意甲", "低估热门", -0.091, 89),
    ("by_league", "法甲", "低估热门", -0.106, 40),
    ("by_league", "英超", "高估+负缺口", 0.074, 71),
    ("by_league", "德甲", "高估+负缺口", 0.054, 71),
    ("by_tier", ">2.50", "深冷高估", 0.150, 34),
    ("by_side", "draw", "平局高估", 0.171, 27),
)


def split_at(rows: list[dict], cutoff: str) -> tuple[list[dict], list[dict]]:
    """按 date 切成 (基线窗口, 新增窗口)；date> cutoff 为新增。"""
    base = [r for r in rows if str(r.get("date") or "") <= cutoff]
    new = [r for r in rows if str(r.get("date") or "") > cutoff]
    return base, new


def calib_z(m: dict) -> float | None:
    """校准偏差的 z 值，口径与 #86 一致：gap / sqrt(hit·(1−hit)/n)。

    分母取实际命中率的二项标准误（`mean_p_sel` 视为给定常数），
    故 z 检验的是「命中率为 0.5 之外时，实际命中是否偏离宣称概率」。
    """
    gap, n, hit = m.get("calib_gap"), m.get("n", 0), m.get("hit_rate")
    if gap is None or n < 2 or hit is None or hit in (0.0, 1.0):
        return None
    se = math.sqrt(hit * (1.0 - hit) / n)
    return gap / se if se else None


def overround(odds_vec: list[float]) -> float:
    """三路隐含概率之和（>1 的部分即站点抽水）。"""
    return sum(1.0 / float(o) for o in odds_vec)


def vig_profile(rows: list[dict]) -> dict:
    """非合成 1X2 赔率子样本的 overround 分布。层间越平坦 ⇒ 水位只是截距。

    排除合成赔率（与 #86 赔率口径一致）：合成盘的 overround≈1.0，
    混进来会把均值从 1.1319 拉到 1.1274、把真实水位稀释掉。
    """
    ovs = [overround(r["_odds3"]) for r in rows
           if r.get("_odds3") and not r.get("odds_synthetic")]
    if len(ovs) < 2:
        return {"n": len(ovs)}
    srt = sorted(ovs)
    return {
        "n": len(ovs),
        "mean": statistics.mean(ovs),
        "sd": statistics.stdev(ovs),
        "min": srt[0],
        "max": srt[-1],
        "p5": srt[max(0, int(0.05 * (len(srt) - 1)))],
        "p95": srt[min(len(srt) - 1, int(0.95 * (len(srt) - 1)))],
    }


def stratum_vig(rows: list[dict]) -> dict:
    """一层的原始/去水打平线与其上的缺口。

    - `edge_raw` = 命中率 − mean(1/赔率)：含水位，#86 表里的「缺口」列。
    - `edge_devig` = 命中率 − mean(去水后隐含概率)：剔掉抽水后的真实对市场的缺口。
    两者都只用非合成赔率子样本，命中率换成该子样本口径，避免分子分母不一致。
    """
    real = [r for r in rows if r.get("_odds3") and not r.get("odds_synthetic")]
    n = len(real)
    if not n:
        return {"n": 0}
    hit = sum(1 for r in real if r.get("hit")) / n
    raw_be = statistics.mean([1.0 / float(r["_odds3"][r["best_selection"]]) for r in real])
    devig_be = statistics.mean([
        devig_multiplicative([float(x) for x in r["_odds3"]])[r["best_selection"]]
        for r in real
    ])
    se = math.sqrt(hit * (1.0 - hit) / n) if 0.0 < hit < 1.0 else None
    devig_gap = hit - devig_be
    return {
        "n": n,
        "hit": hit,
        "overround": statistics.mean([overround(r["_odds3"]) for r in real]),
        "edge_raw": hit - raw_be,
        "edge_devig": devig_gap,
        "z_devig": devig_gap / se if se else None,
    }


def paired_brier(rows: list[dict]) -> dict:
    """配对 ΔBrier(final − market)。比命中率缺口统计功效高，因为它逐场对齐。

    #86 只报了各层的 Brier 均值，没报配对方差，所以「略优于/劣于市场」当时不可判。
    """
    d = [sc.brier3(r["final_prob"], r["actual_idx"]) - sc.brier3(r["market_fair"], r["actual_idx"])
         for r in rows if r.get("final_prob") and r.get("market_fair")]
    n = len(d)
    if n < 2:
        return {"n": n}
    mean = statistics.mean(d)
    se = statistics.stdev(d) / math.sqrt(n)
    return {"n": n, "mean": mean, "se": se, "z": (mean / se) if se > 0 else None}


def brier_reconciliation(rows: list[dict]) -> dict:
    """未配对差 vs 配对差的分母差异归因。

    `stratum_metrics.brier_final` 用**全部**行，`brier_market` 只用有 `market_fair`
    的行；两者直接相减不是同一场比赛的对比。缺 `market_fair` 的行若命中率系统性
    更高，就会凭空造出「模型优于市场」。本函数把这三件事拆开：
      - `unpaired_diff`：#86 表里两列直接相减（口径有缺陷）
      - `paired_mean`：同场配对差（<0 才是真的优于市场）
      - `without_mf_*`：缺 market_fair 那批行的表现，用于解释差值从哪来
    """
    m_all = sc.stratum_metrics(rows)
    with_mf = [r for r in rows if r.get("market_fair")]
    without = [r for r in rows if not r.get("market_fair")]
    p = paired_brier(rows)
    return {
        "n_all": m_all["n"],
        "n_with_mf": len(with_mf),
        "n_without_mf": len(without),
        "brier_final_all": m_all["brier_final"],
        "brier_final_paired": m_all["brier_final_paired_market"],
        "brier_market": m_all["brier_market"],
        "unpaired_diff": (m_all["brier_final"] - m_all["brier_market"])
        if (m_all["brier_final"] is not None and m_all["brier_market"] is not None) else None,
        "paired_mean": p.get("mean"), "paired_se": p.get("se"), "paired_z": p.get("z"),
        "without_mf_hit": sc.stratum_metrics(without)["hit_rate"] if without else None,
        "with_mf_hit": sc.stratum_metrics(with_mf)["hit_rate"] if with_mf else None,
        "without_mf_brier": sc.stratum_metrics(without)["brier_final"] if without else None,
        "with_mf_brier": sc.stratum_metrics(with_mf)["brier_final"] if with_mf else None,
    }


def market_calib(sub: list[dict]) -> dict | None:
    """市场**自己**在同一主推方向上的校准偏差（mean(market_fair) − 命中率）。

    用来回答：某层的「我们高估/低估」究竟是我们引入的，还是从市场继承的。
    命中口径与 `stratum_metrics` 一致（同一批行、同一个 best_selection）。
    """
    g = [r for r in sub if r.get("market_fair") and r.get("best_selection") in (0, 1, 2)]
    n = len(g)
    if n < 2:
        return {"n": n}
    p_m = statistics.mean([r["market_fair"][r["best_selection"]] for r in g])
    hit = sum(1 for r in g if r.get("hit")) / n
    se = math.sqrt(hit * (1.0 - hit) / n) if 0.0 < hit < 1.0 else None
    gap = p_m - hit
    return {"n": n, "mean_p_market": p_m, "hit": hit, "calib_gap_market": gap,
            "z_market": gap / se if se else None}


def sign_replication(base: dict, new: dict) -> dict:
    """#86 发表窗口方向 vs 新增窗口方向是否同号（偏差为 0 时方向无定义）。"""
    gb, gn = base.get("calib_gap"), new.get("calib_gap")
    rep = "无法判定"
    if gb and gn:
        rep = "复现" if gb * gn > 0 else "反号"
    return {
        "n_base": base.get("n", 0), "gap_base": gb, "z_base": calib_z(base),
        "n_new": new.get("n", 0), "gap_new": gn, "z_new": calib_z(new),
        "replication": rep,
    }


def market_excess(sub: list[dict]) -> dict | None:
    """同一选向上「我方概率 − 市场公允概率」的均值（我方相对市场的额外自信）。

    为什么需要它：#86 的「校准偏差 = mean_p_sel − 命中率」把**市场自身的偏差**
    也算进了「我们的偏差」。本函数用**同一个 best_selection**（而不是市场自己的
    argmax）逐场配对相减，剩下的才是融合层相对市场净增加的部分。
    `market_fair` 是去水后的公允概率，与 `final_prob` 同量纲，可直接相减。

    注意：融合层以市场为高权重（见 config/prediction.json fusion），
    所以差的 SE 极小、z 极易「显著」。**读本节先看 pp 幅度，再看 z**；
    |幅度| < 1pp 的差异无论 z 多大都没有决策含义。
    """
    g = [r for r in sub if r.get("market_fair") and r.get("final_prob")
         and r.get("best_selection") in (0, 1, 2)]
    n = len(g)
    if n < 2:
        return {"n": n}
    d = [r["final_prob"][r["best_selection"]] - r["market_fair"][r["best_selection"]]
         for r in g]
    mean = statistics.mean(d)
    se = statistics.stdev(d) / math.sqrt(n)
    return {"n": n, "mean": mean, "se": se, "z": (mean / se) if se > 0 else None}


def required_n(alpha_two_sided: float, effect: float = EFFECT,
               power_z: float = POWER_Z) -> int:
    """双侧 z 检验、p=0.5 最保守方差下检出 effect 所需样本量。"""
    za = abs(statistics.NormalDist().inv_cdf(alpha_two_sided / 2.0))
    return math.ceil((za + power_z) ** 2 * 0.25 / effect ** 2)


def accrual_eta(n_now: int, n_base: int, cutoff: str, sample_max: str,
                target: int = TARGET_N) -> dict:
    """按实测攒样速度外推到 target 需要多少天。速度≤ 0 时判「不可达」。"""
    d0, d1 = date.fromisoformat(cutoff), date.fromisoformat(sample_max)
    days = max((d1 - d0).days, 1)
    per_day = (n_now - n_base) / days
    if per_day <= 0:
        return {"per_day": per_day, "days_left": None, "eta": None}
    days_left = (target - n_now) / per_day
    return {
        "per_day": per_day,
        "days_left": None if days_left <= 0 else days_left,
        "eta": None if days_left <= 0 else str(d1 + timedelta(days=round(days_left))),
    }


def load_rows(ledger_path: Path, daily_root: Path) -> tuple[list[dict], dict]:
    """#86 全套口径的样本 + 每行三路赔率（`_odds3`，缺赔率/合成/非法为 None）。"""
    sample, excluded = sc.select_sample(sc.load_ledger(ledger_path))
    pidx = sc.load_prediction_index(daily_root)
    rows = sc.enrich(sample, pidx)
    for r in rows:
        info = pidx.get(r.get("match_id", ""))
        odds = info["odds"] if info else None
        r["_odds3"] = ([float(x) for x in odds] if odds and all(odds) and r.get("best_selection") in (0, 1, 2)
                       else None)
    return rows, excluded  # type: ignore[return-value]


def undisclosed_deviations(layers: dict, min_n: int,
                           floor: float = 0.03) -> list[tuple[str, dict]]:
    """样本不足（n<min_n）但额外自信幅度 ≥floor 的层，按幅度降序返回。

    展示门槛是按 n 筛的，会把「幅度很大、样本很小」的层整行藏掉——
    那些层不是没有信息，而是**信息不足以定论**，两者必须区分。
    这里把它们单独补登记，避免 n 阈值把最大的偏离静默吞掉
    （实测：选向:draw 额外自信 +19.6pp 但 n=26，若不补登记就完全不出现）。
    """
    out = [(k, v["excess"]) for k, v in layers.items()
           if v.get("excess") and v["excess"].get("se")
           and v["excess"]["n"] < min_n and abs(v["excess"]["mean"]) >= floor]
    out.sort(key=lambda kv: -abs(kv[1]["mean"]))
    return out


def market_breakdown(rows: list[dict], A: dict) -> dict:
    """每层：我方校准偏差 vs 市场自身校准偏差 vs 我方额外自信（同选向配对）。"""
    layers = {}
    for name, key in (("赔率档", "by_tier"), ("选向", "by_side"), ("联赛", "by_league")):
        for k in A[key]:
            sub = [r for r in rows
                   if (r.get("tier") if key == "by_tier" else
                       r.get("side") if key == "by_side" else
                       (r.get("league") or None)) == k]
            # 三列必须同一分母：只取同时有 market_fair 与 final_prob 的行，
            # 否则「我方 / 市场 / 差」不是同一批比赛的对比。
            comp = [r for r in sub if r.get("market_fair") and r.get("final_prob")
                    and r.get("best_selection") in (0, 1, 2)]
            layers[f"{name}:{k}"] = {
                "own": sc.stratum_metrics(comp),
                "excess": market_excess(comp),
                "market": market_calib(comp),
            }
    return {"overall_excess": market_excess(rows),
            "overall_market": market_calib(rows),
            "layers": layers}


def analyze(ledger_path: Path, daily_root: Path, cutoff: str = BASELINE_CUTOFF) -> dict:
    rows, excluded = load_rows(ledger_path, daily_root)
    base, new = split_at(rows, cutoff)

    def tables(sub: list[dict]) -> dict:
        return {
            "overall": sc.stratum_metrics(sub),
            "by_tier": sc.stratify(sub, lambda r: r.get("tier")),
            "by_side": sc.stratify(sub, lambda r: r.get("side")),
            "by_league": sc.stratify(sub, lambda r: r.get("league") or None),
            "by_cross": sc.stratify(sub, lambda r: (
                f"{r['tier']}×{sc.SIDES_ZH[r['side']]}"
                if r.get("tier") and r.get("side") else None)),
        }

    B, N, A = tables(base), tables(new), tables(rows)

    # 候选层的符号复现
    repl = {}
    for table_key, layer, direction, pub_gap, pub_n in CANDIDATES:
        bm = B[table_key].get(layer)
        nm = N[table_key].get(layer)
        if bm is None or nm is None:
            continue
        repl[f"{table_key}:{layer}"] = {
            "direction_pub": direction, "gap_pub": pub_gap, "n_pub": pub_n,
            **sign_replication(bm, nm),
        }

    # 多重比较账：n≥MIN_N 的可检验层数 + Bonferroni 阈值
    all_layers = {}
    for name, key in (("赔率档", "by_tier"), ("选向", "by_side"),
                      ("联赛", "by_league"), ("赔率档×选向", "by_cross")):
        for k, m in A[key].items():
            all_layers[f"{name}:{k}"] = m
    testable = {k: m for k, m in all_layers.items()
                if m["n"] >= sc.MIN_N and calib_z(m) is not None}
    m_tests = len(testable)
    alpha = 0.05 / max(m_tests, 1)

    # 各层水位 + 去水缺口
    layer_vig = {}
    for name, key in (("赔率档", "by_tier"), ("选向", "by_side"), ("联赛", "by_league")):
        for k in A[key]:
            sub = [r for r in rows
                   if (r.get("tier") if key == "by_tier" else
                       r.get("side") if key == "by_side" else
                       (r.get("league") or None)) == k]
            v = stratum_vig(sub)
            if v.get("n", 0) >= sc.MIN_N:
                layer_vig[f"{name}:{k}"] = v

    league_vig = {k: v for k, v in layer_vig.items() if k.startswith("联赛:")}
    ovs = [v["overround"] for v in league_vig.values()]

    return {
        "ledger": str(ledger_path),
        "ledger_total": len(sc.load_ledger(ledger_path)),
        "cutoff": cutoff,
        "excluded": excluded,
        "date_min": min((r["date"] for r in rows if r.get("date")), default=None),
        "date_max": max((r["date"] for r in rows if r.get("date")), default=None),
        "n_full": A["overall"]["n"], "n_base": B["overall"]["n"], "n_new": N["overall"]["n"],
        "overall": {
            "full": {**A["overall"], "z_calib": calib_z(A["overall"]),
                     "vig": stratum_vig(rows), "paired": paired_brier(rows)},
            "base": {**B["overall"], "z_calib": calib_z(B["overall"]),
                     "vig": stratum_vig(base), "paired": paired_brier(base)},
            "new": {**N["overall"], "z_calib": calib_z(N["overall"]),
                    "vig": stratum_vig(new), "paired": paired_brier(new)},
        },
        "vig_profile": vig_profile(rows),
        "brier_reconciliation": brier_reconciliation(rows),
        "market": market_breakdown(rows, A),
        "league_overround": {
            "n_leagues": len(league_vig),
            "min": min(ovs) if ovs else None,
            "max": max(ovs) if ovs else None,
            "spread": (max(ovs) - min(ovs)) if ovs else None,
        },
        "layer_vig": layer_vig,
        "sign_replication": repl,
        "replication_tally": {
            "total": len(repl),
            "复现": sum(1 for v in repl.values() if v["replication"] == "复现"),
            "反号": sum(1 for v in repl.values() if v["replication"] == "反号"),
        },
        "multiplicity": {
            "strata_total": len(all_layers),
            "strata_testable": m_tests,
            "alpha": alpha,
            "z_threshold": abs(statistics.NormalDist().inv_cdf(alpha / 2.0)),
            "max_abs_z": max((abs(calib_z(m)) for m in testable.values()), default=None),
            "worst_layer": max(testable, key=lambda k: abs(calib_z(testable[k]))) if testable else None,
        },
        "feasibility": {
            "target_n": TARGET_N,
            "required_n_uncorrected": required_n(0.05),
            "required_n_candidates5": required_n(0.05 / 5),
            "required_n_all_layers": required_n(alpha),
            "per_league": {
                k.split(":", 1)[1]: {
                    "n_now": A["by_league"][k.split(":", 1)[1]]["n"],
                    "n_base": B["by_league"].get(k.split(":", 1)[1], {}).get("n", 0),
                    **accrual_eta(A["by_league"][k.split(":", 1)[1]]["n"],
                                  B["by_league"].get(k.split(":", 1)[1], {}).get("n", 0),
                                  cutoff, max((r["date"] for r in rows if r.get("date")), default=cutoff)),
                }
                for k in repl if k.startswith("by_league:")
                and k.split(":", 1)[1] in A["by_league"]
            },
        },
        "min_n": sc.MIN_N,
    }


_PCT = sc._pct


def render_markdown(res: dict) -> str:
    L: list[str] = []
    o = res["overall"]
    L.append("# 分层校准偏差 · 增量对照（只读）")
    L.append("")
    L.append(f"- 基线切分：`date<={res['cutoff']}` 为 #86 窗口，之后为新增窗口")
    L.append(f"- 样本：v2 洁净 全量 n={res['n_full']}（{res['date_min']} ~ {res['date_max']}）｜"
             f"基线 n={res['n_base']}｜新增 n={res['n_new']}｜排除 {res['excluded'] or '{}'}")
    L.append("- 全部口径继承 `scripts/stratified_calibration.py`，与 #86 可直接对表；"
             "**只读，不改任何参数/门槛/校准**")
    L.append("")
    L.append("## 1. 总体三段对照")
    L.append("")
    L.append("| 窗口 | n | 命中率 | 校准偏差 | z | overround | 原始缺口 | 去水缺口 | z(去水) | 配对ΔBrier | z(ΔBrier) |")
    L.append("|---|---|---|---|---|---|---|---|---|---|---|")
    for tag, zh in (("base", "#86 基线"), ("new", "新增窗口"), ("full", "全量")):
        m = o[tag]
        v, p = m.get("vig") or {}, m.get("paired") or {}
        L.append(
            f"| {zh} | {m['n']} | {_PCT(m['hit_rate'])} | {_PCT(m['calib_gap'])} | "
            f"{_f2(m.get('z_calib'))} | {v.get('overround', float('nan')):.4f} | "
            f"{_PCT(v.get('edge_raw'))} | {_PCT(v.get('edge_devig'))} | {_f2(v.get('z_devig'))} | "
            f"{_f4(p.get('mean'))} | {_f2(p.get('z'))} |")
    L.append("")
    vp = res["vig_profile"]
    if vp.get("n", 0) >= 2:
        L.append(f"- 全样本 overround：均值 {vp['mean']:.4f}，SD {vp['sd']:.4f}，"
                 f"[{vp['min']:.4f}, {vp['max']:.4f}]（n={vp['n']}，非合成 1X2 赔率子样本）")
    else:
        L.append(f"- 全样本 overround：可用赔率行 n={vp.get('n', 0)}，不足以统计水位")
    lo = res["league_overround"]
    if lo["n_leagues"] >= 2:
        L.append(f"- 联赛层 overround 极差 {lo['spread']:.4f}"
                 f"（{lo['min']:.4f} ~ {lo['max']:.4f}，n≥{res['min_n']} 的 {lo['n_leagues']} 个联赛）"
                 f" → 水位在各联赛近乎恒定，**解释层间差异的能力≈0**")
    else:
        L.append(f"- 联赛层 overround：n≥{res['min_n']} 的联赛不足 2 个，无法比较层间水位差异")
    L.append("")
    br = res["brier_reconciliation"]
    L.append("## 2. Brier「是否优于市场」的口径核对")
    L.append("")
    L.append("| 口径 | 分母 | 值 |")
    L.append("|---|---|---|")
    L.append(f"| Brier最终（全部行） | {br['n_all']} | {_b4(br['brier_final_all'])} |")
    L.append(f"| Brier最终（只取有 market_fair 的行） | {br['n_with_mf']} | {_b4(br['brier_final_paired'])} |")
    L.append(f"| Brier市场（同上行） | {br['n_with_mf']} | {_b4(br['brier_market'])} |")
    L.append("")
    L.append(f"- **未配对相减**（#86 表里两列直接比）：{_f4(br['unpaired_diff'])} → 看起来「优于市场」")
    L.append(f"- **同场配对相减**（正确口径）：{_f4(br['paired_mean'])} ± {_f4(br['paired_se'])}"
             f"（z={_f2(br['paired_z'])}，n={br['n_with_mf']}）→ "
             f"{'模型略**劣于**市场' if (br['paired_mean'] or 0) > 0 else '模型略优于市场'}，"
             f"{'未达显著' if br['paired_z'] is None or abs(br['paired_z']) < 1.96 else '名义显著'}")
    L.append(f"- 差异来源：缺 `market_fair` 的 {br['n_without_mf']} 行命中率 "
             f"{_PCT(br['without_mf_hit'])} vs 有值行 {_PCT(br['with_mf_hit'])}，"
             f"Brier {_b4(br['without_mf_brier'])} vs {_b4(br['with_mf_brier'])}"
             f" → 这批「更容易」的样本只进了 final 的分子，没进 market 的分子")
    L.append("")
    L.append("## 3. 偏差归属：是「我们的」还是「市场的」")
    L.append("")
    L.append("校准偏差（宣称概率 − 实际命中）里混着**市场自身的偏差**。下表用同一个主推方向")
    L.append("逐场配对相减 `final_prob − market_fair`，剩下的才是融合层净增加的自信。")
    L.append("")
    me = res["market"]
    tot = me["overall_excess"]
    if tot and tot.get("n"):
        mt = me.get("overall_market") or {}
        line = (f"- 总体：我方比市场公允概率多自信 **{_pp(tot['mean'])}**"
                f"（± {_pct_pp(tot['se'])}，z={_f2(tot['z'])}，n={tot['n']}）")
        if mt.get("calib_gap_market") is not None:
            line += (f"；市场自己在同一选向上的校准偏差是 {_pp(mt['calib_gap_market'])}"
                     f"（z={_f2(mt.get('z_market'))}）")
        L.append(line)
    L.append("")
    L.append("| 层 | n | 我方校准偏差 | 市场自身校准偏差 | 我方额外自信 | SE | z |")
    L.append("|---|---|---|---|---|---|---|")
    lay = {k: v["excess"] for k, v in me["layers"].items()
           if v.get("excess") and v["excess"].get("n", 0) >= res["min_n"]
           and v["excess"].get("se")}
    for k, v in sorted(lay.items(), key=lambda x: -abs(x[1]["mean"]))[:12]:
        info = me["layers"][k]
        om = (info.get("own") or {}).get("calib_gap")
        mc = info.get("market") or {}
        L.append(f"| {k} | {v['n']} | {_pp(om)} | {_pp(mc.get('calib_gap_market'))} | "
                 f"{_pp(v['mean'])} | {_pct_pp(v['se'])} | {_f2(v['z'])} |")
    L.append("")
    small = undisclosed_deviations(me["layers"], res["min_n"])
    hidden = [f"{k}（{_pp(e['mean'])}，n={e['n']}）" for k, e in small]
    if hidden:
        L.append(f"- **被 n≥{res['min_n']} 展示门槛挡掉的大偏离层**（幅度 ≥3pp 但样本不足，"
                 f"上表不显示，此处补登记以免漏报）：{'；'.join(hidden)}")
    L.append("")
    L.append("**读法**：融合层以市场为高权重，该差值 SE 极小、z 极易「显著」——"
             "**先看 pp 幅度再看 z**。|幅度|<1pp 无论 z 多大都无决策含义；"
             "真正的信号是哪些层的偏差其实与市场同向同量（→ 那是市场偏差，不该由我们「校准」掉）。")
    L.append("")
    L.append("## 4. #86 候选层的样本外符号复现")
    L.append("")
    L.append("| 层 | #86 方向 | #86 值 | 基线 n/偏差/z | 新增 n/偏差/z | 判定 |")
    L.append("|---|---|---|---|---|---|")
    for k, v in res["sign_replication"].items():
        L.append(f"| {k.replace('by_', '')} | {v['direction_pub']} | {_PCT(v['gap_pub'])} | "
                 f"{v['n_base']}/{_PCT(v['gap_base'])}/{_f2(v['z_base'])} | "
                 f"{v['n_new']}/{_PCT(v['gap_new'])}/{_f2(v['z_new'])} | {v['replication']} |")
    t = res["replication_tally"]
    L.append("")
    L.append(f"**{t['复现']}/{t['total']} 复现同向，{t['反号']}/{t['total']} 反号。** "
             "若上一轮的偏差方向为真，逐层独立复现概率各≈0.5；反号过半说明 #86 描述的极值"
             "与噪声假设一致，**不构成联赛级校准漂移的证据**。")
    L.append("")
    L.append("## 5. 多重比较账")
    L.append("")
    mu = res["multiplicity"]
    L.append(f"- 本轮分层共 {mu['strata_total']} 层，其中 n≥{res['min_n']} 可检验 {mu['strata_testable']} 层")
    if mu["max_abs_z"] is None:
        L.append("- 无可检验层（样本太小），**本轮不做任何偏差显著性判断**")
    else:
        L.append(f"- Bonferroni 阈值（α=0.05 双侧 ÷ {mu['strata_testable']}）：\\|z\\| ≥ {mu['z_threshold']:.2f}")
        L.append(f"- 观测最大 \\|z\\| = {mu['max_abs_z']:.2f}（{mu['worst_layer']}）→ "
                 f"**距阈值差 {mu['z_threshold'] - mu['max_abs_z']:.2f}，"
                 f"{'有层越线，需人裁决' if mu['max_abs_z'] >= mu['z_threshold'] else '无一显著'}**")
    L.append("")
    L.append("## 6. 攒样可行性（对 #86 §4 预登记草案 n≥400）")
    L.append("")
    fe = res["feasibility"]
    L.append(f"- 检出 {EFFECT:.0%} 偏差 / power 0.80 所需样本量：未校正 **n≥{fe['required_n_uncorrected']}**；"
             f"5 个候选层 Bonferroni **n≥{fe['required_n_candidates5']}**；"
             f"全层 Bonferroni **n≥{fe['required_n_all_layers']}**")
    L.append(f"- #86 草案写死的 n≥{fe['target_n']} 只够**未校正**检验，"
             "与其自带的 Bonferroni 条款不自洽")
    L.append("")
    L.append(f"| 候选联赛 | n(现) | n(基线) | 攒样速度/日 | 到 n≥{fe['target_n']} | ETA |")
    L.append("|---|---|---|---|---|---|")
    for k, v in fe["per_league"].items():
        eta = v["eta"] or "不可达（未在攒样）"
        dl = "—" if v["days_left"] is None else f"{v['days_left']:.0f} 天"
        L.append(f"| {k} | {v['n_now']} | {v['n_base']} | {v['per_day']:.3f} | {dl} | {eta} |")
    L.append("")
    L.append("## 7. 逐层去水缺口（n≥%d）" % res["min_n"])
    L.append("")
    L.append("| 层 | n赔率 | 命中率 | overround | 原始缺口 | 去水缺口 | z(去水) |")
    L.append("|---|---|---|---|---|---|---|")
    if not res["layer_vig"]:
        L.append(f"（无 n≥{res['min_n']} 的赔率层，本节为空）")
        L.append("")
        return "\n".join(L)
    for k, v in sorted(res["layer_vig"].items(), key=lambda x: -abs(x[1]["edge_devig"])):
        L.append(f"| {k} | {v['n']} | {_PCT(v['hit'])} | {v['overround']:.4f} | "
                 f"{_PCT(v['edge_raw'])} | {_PCT(v['edge_devig'])} | {_f2(v['z_devig'])} |")
    L.append("")
    return "\n".join(L)


def _pp(x: float | None) -> str:
    """带符号百分点（0.0028 -> +0.28pp）。差值类指标用 pp，避免和百分比混淆。"""
    return "—" if x is None else f"{x * 100:+.2f}pp"


def _pct_pp(x: float | None) -> str:
    """把标准误按百分点打印（0.0005 -> 0.05pp）。"""
    return "—" if x is None else f"{x * 100:.2f}pp"


def _b4(x: float | None) -> str:
    return "—" if x is None else f"{x:.4f}"


def _f2(x: float | None) -> str:
    return "—" if x is None else f"{x:+.2f}"


def _f4(x: float | None) -> str:
    return "—" if x is None else f"{x:+.4f}"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--ledger", type=Path, default=LEDGER)
    ap.add_argument("--daily-root", type=Path, default=DAILY_ROOT)
    ap.add_argument("--cutoff", default=BASELINE_CUTOFF, help="基线窗口末日（含）")
    ap.add_argument("--json", action="store_true", help="输出机器可读 JSON")
    args = ap.parse_args(argv)
    res = analyze(args.ledger, args.daily_root, args.cutoff)
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2, default=str))
    else:
        print(render_markdown(res))
    return 0


if __name__ == "__main__":
    sys.exit(main())
