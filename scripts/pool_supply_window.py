#!/usr/bin/env python3
"""池子供给窗口审计（**只读**：不写任何文件、不参与下单、不改判据）。

## 要回答的问题（issue #47 的第四类）
`匹配` 常年只有几个，到底是「对不上」还是「池子当天没到货」？
`scripts/match_gap_attribution.py` 把丢失拆成队名别名 / 日期窗口 / 联赛不在竞彩 / 没落库
四类，但它只在**有池快照的那些天**说话——快照断供的日子它直接跳过，
于是「匹配缺口」会被读成匹配面的问题，实际那几天连分母都没有。

本脚本只回答一层：**每一天有没有可用的池**，以及缺口窗口里
仓库自己记下了多少竞彩赛程与我方落库预测（这些条目在结构上不可能被匹配）。

## 口径（全部取仓库已落盘产物，无网络、无本机 duty.log，云端可复现）
| 名称 | 来源 | 判定 |
|---|---|---|
| 池快照 | `data/state/njstats/site_odds/<D>.json` | `matches` 非空 = `usable`；文件在但 `matches` 空 = `empty`（上游空板）；文件缺 = `missing`；JSON 坏 = `broken` |
| 竞彩赛程 | `data/daily/<D>/results.json` 里 `match_id` 前缀 = `<D>_` 的行 | 缺文件 = `None`（**未知**，绝不当 0） |
| 落库预测 | `data/daily/<D>/predictions.json` 条数 | 缺文件 = `None`（未知） |

上游空板时 duty 就不写当天文件（`scripts/njstats_duty.py:1207-1209`：
`odds-snapshot: 全板 0 场，不写快照，沿用旧文件`），所以**缺文件本身就是「当天没有池」的记录**，
不需要再去读本机的 duty.log。

## 与 `match_gap_attribution.py` 的分工
- 那份：**池子内部**的四级归因（别名/窗口/联赛/没落库），需要有池的天。
- 本份：**池子到货没有**（供给窗口），在有池/无池都能跑，用来界定前者的样本边界。
两份共用同一批仓库产物，互不改写；本脚本不 import 生产匹配器，也就不会与
下单口径产生第二份实现。
"""
from __future__ import annotations

import argparse
import json
from datetime import date, timedelta
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
SNAP_DIR = "data/state/njstats/site_odds"
DAILY_DIR = "data/daily"

POOL_LABEL = {
    "usable": "有池",
    "empty": "空板",
    "missing": "无快照",
    "broken": "快照损坏",
}


def _is_day(s: str) -> bool:
    try:
        date.fromisoformat(s)
    except ValueError:
        return False
    return True


def _load_json(path: Path) -> Any:
    """坏文件/缺文件 → None（调用方按「未知」处理，不按 0 处理）。"""
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError, UnicodeDecodeError):
        return "broken"


def pool_state(root: Path, day: str) -> dict[str, Any]:
    """那一天站点全板到货了没有。"""
    raw = _load_json(root / SNAP_DIR / f"{day}.json")
    if raw is None:
        return {"pool": "missing", "board_total": None, "pool_entries": None, "snapshot_at": None}
    if raw == "broken":
        return {"pool": "broken", "board_total": None, "pool_entries": None, "snapshot_at": None}
    matches = raw.get("matches") if isinstance(raw, dict) else None
    entries = len(matches) if isinstance(matches, list) else 0
    total = raw.get("total") if isinstance(raw, dict) else None
    return {
        "pool": "usable" if entries else "empty",
        "board_total": total if isinstance(total, int) else None,
        "pool_entries": entries,
        "snapshot_at": raw.get("snapshot_at") if isinstance(raw, dict) else None,
    }


def daily_facts(root: Path, day: str) -> dict[str, Any]:
    """那一天仓库记下的竞彩赛程数与落库预测数；缺文件一律 None（未知）。"""
    base = root / DAILY_DIR / day
    out: dict[str, Any] = {"sold": None, "predicted": None}

    results = _load_json(base / "results.json")
    if isinstance(results, list):
        out["sold"] = sum(
            1 for r in results
            if isinstance(r, dict) and str(r.get("match_id") or "").startswith(f"{day}_")
        )

    preds = _load_json(base / "predictions.json")
    if isinstance(preds, list):
        out["predicted"] = len(preds)
    return out


def _days_in_range(first: date, last: date) -> list[str]:
    return [(first + timedelta(days=i)).isoformat() for i in range((last - first).days + 1)]


def snapshot_days(root: Path) -> list[str]:
    return sorted(p.stem for p in (root / SNAP_DIR).glob("*.json") if _is_day(p.stem)) \
        if (root / SNAP_DIR).is_dir() else []


def evidence_days(root: Path) -> list[str]:
    return sorted(p.name for p in (root / DAILY_DIR).glob("*") if p.is_dir() and _is_day(p.name)) \
        if (root / DAILY_DIR).is_dir() else []


def build_audit(root: Path, start: str | None = None, end: str | None = None) -> dict[str, Any]:
    """按日历天逐日列出池子供给状态，并把连续无可用池的日子并成窗口。

    默认窗口 = 第一张池快照那天 → 最后一个有仓库证据的那天。
    不从最早的销售日目录起算：池子时代之前（站点快照还没上线）不是「断供」。
    """
    snaps = snapshot_days(root)
    evid = evidence_days(root)
    if not snaps and not evid:
        return {"available": False, "reason": "既没有池快照也没有 daily 目录，无供给可审计"}
    first = date.fromisoformat(start or snaps[0] or evid[0])
    last = date.fromisoformat(end or evid[-1] or snaps[-1])
    if last < first:
        return {"available": False, "reason": f"--end {last} 早于 --start {first}"}

    rows = []
    for day in _days_in_range(first, last):
        st = pool_state(root, day)
        facts = daily_facts(root, day)
        rows.append({"day": day, **st, **facts, "usable": st["pool"] == "usable"})

    windows: list[dict[str, Any]] = []
    cur: list[dict[str, Any]] = []
    for r in rows + [{"usable": True, "day": None}]:      # 哨兵：收尾最后一个窗口
        if r["usable"]:
            if cur:
                windows.append(_close_window(cur, last_iso=rows[-1]["day"]))
            cur = []
        else:
            cur.append(r)

    usable_rows = [r for r in rows if r["usable"]]
    gap_rows = [r for r in rows if not r["usable"]]
    last_usable = usable_rows[-1]["day"] if usable_rows else None
    last_evidence = next((r["day"] for r in reversed(rows)
                          if r["sold"] is not None or r["predicted"] is not None), None)
    stale_days = None
    if last_usable and last_evidence:
        stale_days = (date.fromisoformat(last_evidence) - date.fromisoformat(last_usable)).days

    return {
        "available": True,
        "range": {"start": first.isoformat(), "end": last.isoformat(), "days": len(rows)},
        "usable_days": len(usable_rows),
        "gap_days": len(gap_rows),
        "pool_board_total": sum(r["board_total"] or 0 for r in usable_rows),
        "pool_entries": sum(r["pool_entries"] or 0 for r in usable_rows),
        "sold_on_usable_days": sum(r["sold"] or 0 for r in usable_rows),
        "predicted_on_usable_days": sum(r["predicted"] or 0 for r in usable_rows),
        "sold_on_gap_days": sum(r["sold"] or 0 for r in gap_rows),
        "predicted_on_gap_days": sum(r["predicted"] or 0 for r in gap_rows),
        "gap_days_with_unknown_sold": sum(1 for r in gap_rows if r["sold"] is None),
        "gap_days_with_unknown_predicted": sum(1 for r in gap_rows if r["predicted"] is None),
        "last_usable_pool_day": last_usable,
        "last_evidence_day": last_evidence,
        "stale_days": stale_days,
        "windows": windows,
        "rows": rows,
    }


def _close_window(days: list[dict[str, Any]], last_iso: str) -> dict[str, Any]:
    return {
        "start": days[0]["day"],
        "end": days[-1]["day"],
        "days": len(days),
        "trailing": days[-1]["day"] == last_iso,
        "kinds": sorted({d["pool"] for d in days}),
        "sold": sum(d["sold"] or 0 for d in days),
        "predicted": sum(d["predicted"] or 0 for d in days),
        "unknown_sold_days": sum(1 for d in days if d["sold"] is None),
        "unknown_predicted_days": sum(1 for d in days if d["predicted"] is None),
    }


def render(rep: dict[str, Any]) -> str:
    if not rep.get("available"):
        return f"池子供给窗口：不可用（{rep.get('reason', '未知原因')}）"
    L: list[str] = []
    rg = rep["range"]
    L.append(f"窗口 {rg['start']}…{rg['end']}（{rg['days']} 天）：有可用池 {rep['usable_days']} 天，"
             f"无可用池 {rep['gap_days']} 天")
    L.append(f"有池天数里累计：全板 {rep['pool_board_total']} 行 / 带赔率池条目 {rep['pool_entries']}，"
             f"竞彩赛程记录 {rep['sold_on_usable_days']} 场，落库预测 {rep['predicted_on_usable_days']} 条")
    L.append(f"无池天数里累计：竞彩赛程记录 {rep['sold_on_gap_days']} 场"
             f"（{rep['gap_days_with_unknown_sold']} 天未知），"
             f"落库预测 {rep['predicted_on_gap_days']} 条"
             f"（{rep['gap_days_with_unknown_predicted']} 天未知）——这些条目当天结构上不可能被匹配")
    if rep["stale_days"] is not None:
        L.append(f"最后一张可用池快照 = {rep['last_usable_pool_day']}，"
                 f"最后的仓库证据日 = {rep['last_evidence_day']} → 样本已陈旧 {rep['stale_days']} 天")
    if rep["windows"]:
        L.append("【连续无可用池窗口】")
        for w in rep["windows"]:
            tag = "（截尾，仍未恢复）" if w["trailing"] else ""
            L.append(f"  {w['start']}…{w['end']} {w['days']:>3} 天{tag} 状态={'/'.join(w['kinds'])} "
                     f"赛程记录 {w['sold']:>4} 场 落库预测 {w['predicted']:>3} 条")
    else:
        L.append("【连续无可用池窗口】无：窗口内每天都有可用池")
    return "\n".join(L)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="池子供给窗口审计（只读，不改判据）")
    ap.add_argument("--root", default=str(ROOT), help="仓库根目录（默认脚本所在仓库）")
    ap.add_argument("--start", default="", help="窗口起始日（默认 = 第一张池快照那天）")
    ap.add_argument("--end", default="", help="窗口结束日（默认 = 最后一个有仓库证据的这天）")
    ap.add_argument("--json", action="store_true", help="输出机器可读 JSON")
    args = ap.parse_args(argv)
    rep = build_audit(Path(args.root), args.start or None, args.end or None)
    print(json.dumps(rep, ensure_ascii=False, indent=2) if args.json else render(rep))
    return 0            # 诊断工具：报告事实，不用退出码表达健康度


if __name__ == "__main__":
    raise SystemExit(main())
