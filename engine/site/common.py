"""站点构建公共工具：JSON/账本/赛果读取、编号与键、结算索引、构建戳。"""
from __future__ import annotations

import os
import json
from datetime import datetime
from pathlib import Path
from engine.beijing_time import beijing_now


def _root():
    """读取 engine.build_site.ROOT。

    测试通过 monkeypatch 改 build_site.ROOT 来重定向数据目录，所以这里必须动态读取（惰性导入避免循环依赖）。
    """
    from engine import build_site

    return build_site.ROOT


def _pipeline_desc():
    """流水线一句话描述——header/footer/系统面板共用同一数据源（fusion_weights 实时值），
    杜绝"页首页脚各说各话"（旧版 header 写 LGBM/Isotonic、footer 写死 模型10%+市场60%）。"""
    w = "模型? / 市场? / DJYY?"
    try:
        _fw = json.loads((_root() / "data" / "state" / "fusion_weights.json").read_text(encoding="utf-8"))
        _ch = _fw.get("champion", {})
        if _ch:
            w = f"模型{_ch.get('model', 0)*100:.0f}% / 市场{_ch.get('market', 0)*100:.0f}% / DJYY{_ch.get('djyy', 0)*100:.0f}%"
    except Exception:
        pass
    return f"DC+MC &rarr; Shin去水 &rarr; 四源融合({w}) &rarr; 后处理链(每步可开关)"


def _health_badge():
    """诚实徽章：由 selfcheck_report 的 critical 告警驱动；无文件显示"未监控"，
    不再永远显示"系统正常"（旧版读一个没人写的 health-status.json）。"""
    try:
        _sc = json.loads((_root() / "data" / "state" / "selfcheck_report.json").read_text(encoding="utf-8"))
        _alerts = _sc.get("alerts", [])
        _severe = [a for a in _alerts if any(k in a for k in ("全缺", "crs_odds", "ttg_odds", "hafu_odds"))]
        if _severe:
            return f'<span class="badge warn" title="{"; ".join(_severe[:2])}">数据告警 ×{len(_severe)}</span>'
        if _alerts:
            return f'<span class="badge ok" title="{"; ".join(_alerts[:2])}">正常（{len(_alerts)}条提示）</span>'
        _empty = _sc.get("empty_slate_days") or []
        if _empty and _sc.get("generated_at") in _empty:
            return '<span class="badge ok" title="当日无竞彩在售赛程（休赛/节假日空盘）">正常（休赛）</span>'
        return '<span class="badge ok">正常</span>'
    except Exception:
        return '<span class="badge" style="background:var(--surface3);color:var(--dim)">未监控</span>'


def _site_build_stamp() -> str:
    """返回页脚构建日期版本号，如 'v2026.12.02-0820 (05b12cd)'。"""
    now_str = beijing_now().strftime("%Y.%m.%d-%H%M")
    sha = (os.environ.get("GITHUB_SHA") or "").strip()[:7]
    if not sha:
        try:
            import subprocess
            sha = subprocess.check_output(
                ["git", "rev-parse", "--short=7", "HEAD"],
                cwd=str(_root()),
                stderr=subprocess.DEVNULL,
                text=True,
                timeout=2,
                encoding="utf-8",
                errors="replace",
            ).strip()[:7]
        except Exception:
            sha = ""
    return f"v{now_str} ({sha})" if sha else f"v{now_str}"


def _load_all_results(daily_root: Path, all_dates: list) -> dict:
    """扫描所有日期目录，构建全局 results 索引（按队名 + match_id）"""
    index = {}
    search_dates = set(all_dates)
    # 也扫描预测日期前后2天（结算可能跨天）
    for d in all_dates:
        try:
            dt = datetime.strptime(d, "%Y-%m-%d")
            for offset in range(-2, 3):
                from datetime import timedelta
                adj = (dt + timedelta(days=offset)).strftime("%Y-%m-%d")
                search_dates.add(adj)
        except Exception:
            pass

    for d in sorted(search_dates):
        results_file = daily_root / d / "results.json"
        if not results_file.exists():
            continue
        try:
            results = json.loads(results_file.read_text(encoding="utf-8"))
        except Exception:
            continue
        for r in results:
            mid = r.get("match_id", "")
            if mid:
                index[mid] = r
            hm = r.get("home_team", "")
            aw = r.get("away_team", "")
            if hm and aw:
                key = f"{hm}_vs_{aw}"
                # 不覆盖已有的精确 match_id 索引
                if key not in index:
                    index[key] = r
            # 注意：绝不按裸场次号（"001"/"周五001"）索引。
            # 2026-08-14 事故：周五001 被匹配成 7/28 周二001 的赛果 0-2，
            # 未开赛比赛在页面上显示伪造"实际比分"。
    return index


def _match_results_to_predictions(predictions: list, all_results: dict) -> list:
    """用全局索引为预测匹配赛果，返回匹配的 results 列表。

    只允许精确 match_id 或队名匹配；绝不用裸场次号（会跨日期/跨星期伪造赛果）。
    """
    matched = []
    for p in predictions:
        mid = p.get("match_id", "")
        r = all_results.get(mid)
        if not r:
            hm = p.get("home_team", "")
            aw = p.get("away_team", "")
            if hm and aw:
                r = all_results.get(f"{hm}_vs_{aw}")
        if r:
            matched.append(r)
    return matched


def _load_ledger(ledger_path: Path, target_date: str) -> list:
    """从 review_ledger.jsonl 读取指定日期的复盘记录"""
    records = []
    if ledger_path.exists():
        for line in ledger_path.read_text(encoding="utf-8").strip().split("\n"):
            if not line:
                continue
            try:
                r = json.loads(line)
                if r.get("date") == target_date:
                    records.append(r)
            except Exception:
                pass
    return records


def _load_json(path: Path, default):
    if path.exists():
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            pass
    return default


def _extract_fixture(match_id: str) -> str:
    """从 match_id 提取场次号，如 '2026-07-20_周日201' → '201'"""
    if not match_id:
        return ""
    import re
    parts = re.split(r'[_\-]', match_id)
    for part in reversed(parts):
        m = re.search(r'(\d+)$', part)
        if m:
            return m.group(1)
    return ""


def _extract_team_key(match_id: str) -> str:
    """从 match_id 提取队名键，如 '2026-07-21_周二201' → 从 predictions 中查找对应队名"""
    return ""


def _slug(s: str) -> str:
    """生成 CSS-safe slug"""
    import re
    return re.sub(r'[^a-zA-Z\u4e00-\u9fff]', '-', s)


def _prob3(value):
    if isinstance(value, dict):
        vals = [value.get(k) for k in ("home", "draw", "away")]
    elif isinstance(value, (list, tuple)) and len(value) >= 3:
        vals = list(value[:3])
    else:
        return None
    if not all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in vals):
        return None
    return [float(v) for v in vals]


def _jc_no(mid: str) -> str:
    """竞彩编号: '2026-08-29_周六023' → '周六023'（体彩官方对账口径）"""
    return mid.split("_", 1)[-1] if "_" in (mid or "") else (mid or "")


def _tk_key(t):
    """出票/结算票的关联键: (玩法, 排序后的腿 match_id 集)"""
    return (t.get("type", ""), tuple(sorted(lg.get("match", "") for lg in t.get("legs", []))))


def _settle_index(day_entry):
    """parlay_settle.json.by_date[date] → {关联键: 结算票}"""
    idx = {}
    if not isinstance(day_entry, dict):
        return idx
    for kind in ("parlay", "score_parlay"):
        block = day_entry.get(kind)
        if not isinstance(block, dict):
            continue
        for t in block.get("tickets") or []:
            if isinstance(t, dict) and t.get("legs"):
                idx[_tk_key(t)] = t
    return idx


def _settle_badge(st, stake_fallback=0.0):
    """结算状态徽章: ✅ 已中奖 +回报 / ❌ 未中 -投入 / ⏳ 待开赛"""
    if not st:
        return ""
    if st.get("pending"):
        return ('<span style="font-size:.68em;font-weight:700;color:var(--text-secondary);'
                'margin-left:6px">⏳ 待开赛</span>')
    if st.get("won"):
        ret = float(st.get("return") or 0)
        return (f'<span style="font-size:.68em;font-weight:700;color:var(--green);'
                f'margin-left:6px">✅ 中 +&yen;{ret:.2f}</span>')
    staked = float(st.get("stake") or stake_fallback or 0)
    return (f'<span style="font-size:.68em;font-weight:700;color:var(--red);'
            f'margin-left:6px">❌ 未中 -&yen;{staked:.0f}</span>')


def _is_value(p, value_matches=None):
    """判断是否为价值投注: 仅当被三票方案选中（稳胆/搏冷）"""
    if value_matches and p.get("match_id") in value_matches:
        return True
    return False


def _breaker_tier(breaker):
    """返回熔断级别，区分真实 tier 和 halted 原因"""
    streak = abs(min(breaker.get("current_streak", 0), 0))
    actual_tier = max(0, breaker.get("tier", 0))
    if streak >= 15:
        return 4, "连败≥15 停注"
    if streak >= 12:
        return 3, ""
    if streak >= 6:
        return 2, ""
    if streak >= 3:
        return 1, ""
    if breaker.get("halted"):
        # 非连败触发的停注（日/周止损），显示实际tier
        return actual_tier, "周/日止损停注"
    return actual_tier, ""
