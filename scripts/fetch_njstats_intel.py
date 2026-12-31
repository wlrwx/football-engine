#!/usr/bin/env python3
"""NJStats 整站赛前情报/伤停/xG/多机构盘口每日采集（store-only）。

数据源：scripts/njstats_site_api.py（POST /njserver/openApi/ 只读免费接口）：
  - intel   (2002/0 + 1008/1)：赛前情报摘要 + 主/客结构化伤停计数与累计出场占比（支持匿名）
  - matches (2000/1)：        赛季场均 xG/xGA + 多机构（含平博/365/皇冠/澳彩）初盘与即时盘（需 JWT）

边界声明：
  - 仅写入 data/daily/<date>/njstats_intel.json，供 build_site 只读展示。
  - 绝不进入 engine/main.py、模型、融合、EV、选注、review_ledger.jsonl 或 challenge 状态。
  - 与 data/daily/<date>/news.json 同级，自动受 _site_inputs_digest 与防空转时间戳回退保护。

用法：
  python scripts/fetch_njstats_intel.py [--date YYYY-MM-DD] [--anon] [--max-pages 15]
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import njstats_api_login as al  # noqa: E402
import njstats_site_api as sa  # noqa: E402
from engine.team_aliases import TEAM_ALIASES, normalize_team  # noqa: E402

BJT = timezone(timedelta(hours=8))
SOURCE_NAME = "NJStats 鸟叫整站（store-only）"

COMPANY_ORDER = ("平*", "36*", "皇*", "澳*", "威廉*", "竟彩官*", "Inter*", "明*")
MARKET_ORDER = ("europeOdds", "handicap")
_COMPANY_RANK = {c: i for i, c in enumerate(COMPANY_ORDER)}
_MARKET_RANK = {m: i for i, m in enumerate(MARKET_ORDER)}
PAGE_SIZE = 20
MAX_INTEL_PER_MATCH = 3
MAX_SUMMARY_LEN = 280


def resolve_ci_token(anon: bool = False) -> str:
    """按环境变量 NJSTATS_JWT → 本地缓存 JWT 解析可用令牌；无有效令牌返回空串（降级匿名）。"""
    if anon:
        return ""
    env_tok = os.environ.get("NJSTATS_JWT", "").strip()
    if env_tok:
        meta = al.decode_jwt_meta(env_tok)
        ttl = meta.get("ttl_h")
        if meta.get("valid_shape") and (ttl is None or float(ttl) > 0):
            return env_tok
    try:
        saved = al.load_saved_jwt().strip()
    except Exception:
        saved = ""
    if saved:
        meta = al.decode_jwt_meta(saved)
        ttl = meta.get("ttl_h")
        if meta.get("valid_shape") and (ttl is None or float(ttl) > 0):
            return saved
    return ""


def _build_team_variants(predictions: list[dict[str, Any]]) -> dict[str, set[str]]:
    """预测队名 → 规范名/别名/挑战池反查变体集合（同 fetch_news.py）。"""
    try:
        from challenge_hourly import _POOL_ALIAS
        rev_pool = {v: k for k, v in _POOL_ALIAS.items()}
    except Exception:
        rev_pool = {}
    out: dict[str, set[str]] = {}
    for p in predictions or []:
        for team in (p.get("home_team"), p.get("away_team")):
            t = str(team or "").strip()
            if not t or t in out:
                continue
            canon = normalize_team(t)
            names = {t, canon}
            names |= {k for k, v in TEAM_ALIASES.items() if v == canon}
            for key in (t, canon):
                if key in rev_pool:
                    names.add(rev_pool[key])
            out[t] = {n for n in names if len(n) >= 2}
    return out


def side_match(pred_variants: set[str], nj_name: str) -> bool:
    """单侧队名安全匹配：规范变体命中，或与任一 len>=2 变体互为子串。"""
    nj_raw = str(nj_name or "").strip()
    if not nj_raw or not pred_variants:
        return False
    nj_norm = normalize_team(nj_raw)
    cands = {c for c in (nj_raw, nj_norm) if len(c) >= 2}
    if not cands:
        return False
    if cands & pred_variants:
        return True
    for pv in pred_variants:
        if len(pv) < 2:
            continue
        for cn in cands:
            if pv in cn or cn in pv:
                return True
    return False


def _normalize_odds(raw_odds: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """按白名单机构与市场顺序清洗初/即赔率。"""
    seen: set[tuple[str, str]] = set()
    rows: list[dict[str, Any]] = []
    for o in raw_odds or []:
        company = str(o.get("company") or "").strip()
        market = str(o.get("market") or "").strip()
        if company not in _COMPANY_RANK or market not in _MARKET_RANK:
            continue
        vals = [str(v) for v in (o.get("vals") or [])]
        if len(vals) < 6:
            continue
        key = (company, market)
        if key in seen:
            continue
        seen.add(key)
        changes = [str(v) for v in (o.get("changes") or [])[:3]]
        rows.append({
            "company": company,
            "market": market,
            "init": vals[:3],
            "curr": vals[3:6],
            "changes": changes,
        })
    rows.sort(key=lambda r: (_COMPANY_RANK[r["company"]], _MARKET_RANK[r["market"]]))
    return rows


def _trim_intel_item(row: dict[str, Any]) -> dict[str, Any]:
    summary = str(row.get("summary") or "").strip()
    if len(summary) > MAX_SUMMARY_LEN:
        summary = summary[:MAX_SUMMARY_LEN].rstrip() + "…"
    return {
        "side": str(row.get("side") or "").strip(),
        "title": str(row.get("title") or "").strip(),
        "summary": summary,
        "pub_time": str(row.get("pub_time") or "").strip(),
    }


def match_predictions(
    predictions: list[dict[str, Any]],
    intel_rows: list[dict[str, Any]],
    injury_rows: list[dict[str, Any]],
    match_rows: list[dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    """将 NJStats 的伤停/情报/xG/多机构盘口按主客队双侧同时匹配到当日预测场次。"""
    variants = _build_team_variants(predictions)
    matched: dict[str, dict[str, Any]] = {}

    for p in predictions or []:
        mid = str(p.get("match_id") or "").strip()
        home_t = str(p.get("home_team") or "").strip()
        away_t = str(p.get("away_team") or "").strip()
        if not mid or not home_t or not away_t:
            continue
        hv = variants.get(home_t) or {normalize_team(home_t)}
        av = variants.get(away_t) or {normalize_team(away_t)}

        inj_hit = next(
            (r for r in (injury_rows or []) if side_match(hv, r.get("home", "")) and side_match(av, r.get("away", ""))),
            None,
        )
        intel_hits = [
            _trim_intel_item(r)
            for r in (intel_rows or [])
            if side_match(hv, r.get("home", "")) and side_match(av, r.get("away", ""))
        ][:MAX_INTEL_PER_MATCH]
        mat_hit = next(
            (r for r in (match_rows or []) if side_match(hv, r.get("home", "")) and side_match(av, r.get("away", ""))),
            None,
        )

        if not inj_hit and not intel_hits and not mat_hit:
            continue

        entry: dict[str, Any] = {
            "home_team": home_t,
            "away_team": away_t,
            "nj_home": str((mat_hit or inj_hit or {}).get("home") or ""),
            "nj_away": str((mat_hit or inj_hit or {}).get("away") or ""),
        }
        if inj_hit:
            entry["injuries"] = {
                "home_count": int(inj_hit.get("home_injury_count") or 0),
                "home_played_rate": int(inj_hit.get("home_played_rate") or 0),
                "away_count": int(inj_hit.get("away_injury_count") or 0),
                "away_played_rate": int(inj_hit.get("away_played_rate") or 0),
            }
        if intel_hits:
            entry["intel"] = intel_hits
        if mat_hit:
            if any(mat_hit.get(k) is not None for k in ("xg_home", "xga_home", "xg_away", "xga_away")):
                entry["xg"] = {
                    "home": mat_hit.get("xg_home"),
                    "home_xga": mat_hit.get("xga_home"),
                    "away": mat_hit.get("xg_away"),
                    "away_xga": mat_hit.get("xga_away"),
                }
            odds_norm = _normalize_odds(mat_hit.get("odds") or [])
            if odds_norm:
                entry["odds"] = odds_norm

        if not entry["nj_home"] and intel_hits:
            raw_first = next(
                (r for r in (intel_rows or []) if side_match(hv, r.get("home", "")) and side_match(av, r.get("away", ""))),
                {},
            )
            entry["nj_home"] = str(raw_first.get("home") or "")
            entry["nj_away"] = str(raw_first.get("away") or "")

        matched[mid] = entry

    return {k: matched[k] for k in sorted(matched)}


def merge_existing_entries(
    existing_map: dict[str, dict[str, Any]],
    fresh_map: dict[str, dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    """增量合并：比赛开赛后从赛前列表消失时，保留已落盘的赛前伤停/xG/赔率。"""
    merged: dict[str, dict[str, Any]] = {}
    for mid, prev in (existing_map or {}).items():
        if isinstance(prev, dict):
            merged[mid] = dict(prev)

    for mid, cur in (fresh_map or {}).items():
        if not isinstance(cur, dict):
            continue
        base = dict(merged.get(mid) or {})
        for k, v in cur.items():
            if k in ("injuries", "intel", "xg", "odds"):
                if v:
                    base[k] = v
            elif v or k not in base:
                base[k] = v
        merged[mid] = base

    return {k: merged[k] for k in sorted(merged)}


_DATA_KEYS = ("injuries", "intel", "xg", "odds")


def started_match_ids(predictions: list[dict[str, Any]], now: datetime) -> set[str]:
    """已开赛（kickoff <= now，北京时间）的场次。开赛后的盘口可能是滚球价，不得覆盖赛前快照。"""
    now_bjt = now.replace(tzinfo=BJT) if now.tzinfo is None else now.astimezone(BJT)
    out: set[str] = set()
    for p in predictions or []:
        mid = str(p.get("match_id") or "").strip()
        raw = str(p.get("kickoff") or "").strip()
        if not mid or not raw:
            continue
        try:
            ko = datetime.fromisoformat(raw)
        except ValueError:
            continue
        ko = ko.replace(tzinfo=BJT) if ko.tzinfo is None else ko.astimezone(BJT)
        if ko <= now_bjt:
            out.add(mid)
    return out


def stamp_captured_at(before: dict[str, dict], after: dict[str, dict], now: datetime) -> dict[str, dict]:
    """逐场记录当前这版数据的抓取时间；数据未变沿用旧值（防空转）。"""
    ts = now.strftime("%Y-%m-%d %H:%M:%S")
    for mid, cur in after.items():
        prev = (before or {}).get(mid) or {}
        changed = any(cur.get(k) != prev.get(k) for k in _DATA_KEYS)
        if changed or not prev:
            cur["captured_at"] = ts
        elif prev.get("captured_at"):
            cur["captured_at"] = prev["captured_at"]
    return after


def fetch_all_matches_paginated(token: str, max_pages: int = 15) -> list[dict[str, Any]]:
    """分页拉取 2000/1 赛程与内嵌 xG/多机构盘口；单页异常保留已抓页。"""
    if not token:
        return []
    rows: list[dict[str, Any]] = []
    seen_oids: set[str] = set()
    for page in range(1, max(1, max_pages) + 1):
        try:
            res = sa.fetch_matches(page=page, page_size=PAGE_SIZE, token=token)
        except Exception as exc:
            print(f"  ⚠ NJStats matches 第 {page} 页抓取失败（保留已抓 {len(rows)} 场）: {type(exc).__name__}: {exc}")
            break
        batch = res.get("matches") or []
        if not batch:
            break
        for m in batch:
            oid = str(m.get("oid") or "")
            if oid and oid in seen_oids:
                continue
            if oid:
                seen_oids.add(oid)
            rows.append(m)
        if len(batch) < PAGE_SIZE:
            break
    return rows


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="NJStats 整站赛前情报/伤停/xG/赔率每日采集（store-only）")
    ap.add_argument("--date", default=datetime.now(BJT).date().isoformat())
    ap.add_argument("--anon", action="store_true", help="强制匿名模式（仅拉情报与伤停）")
    ap.add_argument("--max-pages", type=int, default=15, help="matches 接口最大翻页数（每页20场）")
    args = ap.parse_args(argv)

    day_dir = ROOT / "data" / "daily" / args.date
    pred_file = day_dir / "predictions.json"
    try:
        raw = json.loads(pred_file.read_text(encoding="utf-8"))
        preds = raw if isinstance(raw, list) else raw.get("predictions", [])
    except (OSError, json.JSONDecodeError) as exc:
        print(f"  ⚠ NJStats 情报采集跳过：读不到 {pred_file}: {exc}")
        return 1

    tok = resolve_ci_token(anon=args.anon)
    has_jwt = bool(tok)

    intel_rows: list[dict[str, Any]] = []
    injury_rows: list[dict[str, Any]] = []
    intel_ok = False
    try:
        res_intel = sa.fetch_home_intel(token=tok)
        intel_rows = res_intel.get("intel") or []
        injury_rows = res_intel.get("injuries") or []
        intel_ok = True
    except Exception as exc:
        if tok:
            print(f"  ⚠ NJStats intel 带令牌失败，尝试匿名重试: {type(exc).__name__}: {exc}")
            try:
                res_intel = sa.fetch_home_intel(token="")
                intel_rows = res_intel.get("intel") or []
                injury_rows = res_intel.get("injuries") or []
                intel_ok = True
            except Exception as exc2:
                print(f"  ⚠ NJStats intel 匿名重试仍失败: {type(exc2).__name__}: {exc2}")
        else:
            print(f"  ⚠ NJStats intel 抓取失败: {type(exc).__name__}: {exc}")

    match_rows = fetch_all_matches_paginated(tok, max_pages=args.max_pages) if has_jwt else []
    matches_ok = bool(match_rows)

    if not intel_ok and not matches_ok:
        print("  ⚠ NJStats 情报与赛程均未拉取成功，放弃写入")
        return 1

    out_file = day_dir / "njstats_intel.json"
    existing_map: dict[str, dict[str, Any]] = {}
    if out_file.is_file():
        try:
            old_data = json.loads(out_file.read_text(encoding="utf-8"))
            if isinstance(old_data, dict) and isinstance(old_data.get("by_match_id"), dict):
                existing_map = old_data["by_match_id"]
        except (OSError, json.JSONDecodeError):
            existing_map = {}

    fresh_map = match_predictions(preds, intel_rows, injury_rows, match_rows)
    now = datetime.now(BJT)
    for mid in started_match_ids(preds, now):
        fresh_map.pop(mid, None)  # 开赛后只保留此前的赛前快照
    merged_map = stamp_captured_at(existing_map, merge_existing_entries(existing_map, fresh_map), now)
    if not has_jwt and not args.anon:
        print("::warning::鸟叫采集处于匿名模式（NJSTATS_JWT 缺失或过期）：xG 与多机构赔率不会更新")
    elif has_jwt and not match_rows:
        print("::warning::鸟叫 matches 接口本轮返回 0 场：xG 与多机构赔率不会更新")

    out = {
        "generated_at": now.strftime("%Y-%m-%d %H:%M:%S"),
        "date": args.date,
        "source": SOURCE_NAME,
        "has_jwt": has_jwt,
        "raw_counts": {
            "intel_items": len(intel_rows),
            "injury_rows": len(injury_rows),
            "match_rows": len(match_rows),
        },
        "matched_count": len(merged_map),
        "by_match_id": merged_map,
    }
    out_file.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(
        f"  ✓ NJStats 情报落盘 {out_file.relative_to(ROOT)}："
        f"jwt={has_jwt} | 原始(intel={len(intel_rows)}, injury={len(injury_rows)}, matches={len(match_rows)}) | "
        f"本轮命中={len(fresh_map)} | 合并后={len(merged_map)}/{len(preds)}"
    )
    return 0


if __name__ == "__main__":
    for _stream in (sys.stdout, sys.stderr):
        if hasattr(_stream, "reconfigure"):
            _stream.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(main())
