"""跨联赛等级强度先验与平滑 xG 饱和工具（Hierarchical League Strength Offset）。

背景实证（2026-12-01 v2 洁净账本 n=1,189）：
  - 本国联赛（n=943）：原始模型 vs 市场 Brier 差距 +0.0419
  - 洲际/杯赛（n=246）：差距翻倍至 +0.0905（2.16x）
  典型案例如亚冠精英 `浦项制铁 vs 上海海港`：海港凭中超内部零和刷分获得极高国内 Elo，
  与韩职球队在无跨联赛偏移下直接比较，导致模型给出客场 xG=3.352 / 客胜 71.1% 的幻觉。

设计原则：
  - 同联赛对阵偏移恒为 0.0（零扰动）
  - 跨联赛/杯赛交锋按双方所属国内联赛等级差给予有界 Elo 偏移（[-220, +220]）
  - 提供平滑 xG 差饱和函数（tanh），替代 dixon_coles 的 1.5 球硬折线截断
"""
from __future__ import annotations

import json
import math
import sqlite3
from collections import Counter, defaultdict
from pathlib import Path

# 全球主流联赛基础实力等级先验（Elo 偏移点，以英超/欧洲顶级为基准锚）
LEAGUE_STRENGTH_OFFSET: dict[str, float] = {
    # 欧洲五大联赛
    "英超": 160.0,
    "西甲": 135.0,
    "德甲": 125.0,
    "意甲": 125.0,
    "法甲": 100.0,
    # 欧洲次级强联赛 & 五大次级
    "葡超": 55.0,
    "荷甲": 50.0,
    "比甲": 35.0,
    "英冠": 35.0,
    "土超": 20.0,
    "俄超": 15.0,
    "奥甲": 15.0,
    "苏超": 10.0,
    "丹超": 10.0,
    "瑞士超": 10.0,
    "德乙": 5.0,
    "西乙": 5.0,
    "意乙": 0.0,
    "法乙": -5.0,
    "希超": 0.0,
    "捷甲": 0.0,
    "挪超": -10.0,
    "瑞典超": -15.0,
    "英甲": -35.0,
    "英乙": -75.0,
    "芬超": -85.0,
    # 美洲
    "巴甲": 75.0,
    "阿甲": 45.0,
    "墨超": 25.0,
    "美职联": 10.0,
    "巴乙": -20.0,
    # 亚洲与大洋洲
    "日职": 15.0,
    "J1联赛": 15.0,
    "沙特联": 10.0,
    "韩职": 0.0,
    "K1联赛": 0.0,
    "日乙": -45.0,
    "澳超": -50.0,
    "中超": -75.0,
}

CROSS_LEAGUE_COMPETITIONS: tuple[str, ...] = (
    "欧冠", "欧联", "欧协", "亚冠", "解放者", "南美杯", "世俱杯",
    "足总杯", "英联杯", "联赛杯", "国王杯", "德国杯", "意大利杯",
    "法国杯", "天皇杯", "日联杯", "荷兰杯", "葡杯", "巴西杯",
)


def is_cross_league_competition(competition: str | None) -> bool:
    """判断赛事是否为洲际赛或跨级别国内杯赛。"""
    comp = str(competition or "").strip()
    if not comp:
        return False
    return any(tag in comp for tag in CROSS_LEAGUE_COMPETITIONS)


def league_offset(league: str | None) -> float | None:
    """查询联赛等级偏移（未知联赛返回 None，不强猜）。"""
    if not league:
        return None
    key = str(league).strip()
    if key in LEAGUE_STRENGTH_OFFSET:
        return LEAGUE_STRENGTH_OFFSET[key]
    for k, v in LEAGUE_STRENGTH_OFFSET.items():
        if k in key:
            return v
    return None


def cross_league_elo_adjustment(
    home_domestic_league: str | None,
    away_domestic_league: str | None,
    competition: str | None = None,
    *,
    max_abs_shift: float = 220.0,
) -> float:
    """计算跨联赛/跨级别交锋的主客 Elo 偏移（正=利于主队，负=利于客队）。

    同联赛对阵（或任一方国内归属联赛未知）恒返回 0.0。
    """
    if not home_domestic_league or not away_domestic_league:
        return 0.0
    if str(home_domestic_league).strip() == str(away_domestic_league).strip():
        return 0.0
    if competition and not is_cross_league_competition(competition):
        # 常规单国联赛内部赛事不施加跨联赛偏移
        return 0.0
    h_off = league_offset(home_domestic_league)
    a_off = league_offset(away_domestic_league)
    if h_off is None or a_off is None:
        return 0.0
    diff = h_off - a_off
    return round(max(-max_abs_shift, min(max_abs_shift, diff)), 2)


def soft_cap_xg_pair(
    home_xg: float,
    away_xg: float,
    *,
    soft_gap: float = 2.2,
    min_xg: float = 0.15,
    max_xg: float = 4.5,
) -> tuple[float, float]:
    """平滑 tanh 饱和 xG 差距，避免 1.5 球硬折线截断推高强弱悬殊场的平局概率。"""
    mid = 0.5 * (home_xg + away_xg)
    gap = home_xg - away_xg
    if soft_gap > 0.0:
        capped_gap = soft_gap * math.tanh(gap / soft_gap)
    else:
        capped_gap = gap
    h = max(min_xg, min(max_xg, mid + 0.5 * capped_gap))
    a = max(min_xg, min(max_xg, mid - 0.5 * capped_gap))
    return (round(h, 4), round(a, 4))


def infer_domestic_leagues(
    match_db_path: Path | str | None = None,
    daily_dir: Path | str | None = None,
) -> dict[str, str]:
    """从历史比赛数据库与每日预测归档推断各球队所属主国内联赛（忽略洲际/国内杯赛）。

    用于在 EloUpdater.domestic_league 尚未全量积累完毕前提供冷启动回退，
    确保跨联赛/杯赛偏移（E12）首日即可覆盖 460+ 支历史常驻球队。
    """
    team_counts: dict[str, Counter[str]] = defaultdict(Counter)

    def _record(team: str | None, comp: str | None, weight: int = 1) -> None:
        t = str(team or "").strip()
        c = str(comp or "").strip()
        if not t or not c:
            return
        if is_cross_league_competition(c) or league_offset(c) is None:
            return
        team_counts[t][c] += max(1, int(weight))

    if match_db_path is not None:
        db_p = Path(match_db_path)
        if db_p.exists():
            con: sqlite3.Connection | None = None
            try:
                con = sqlite3.connect(str(db_p))
                tables = {
                    r[0]
                    for r in con.execute(
                        "SELECT name FROM sqlite_master WHERE type='table'"
                    ).fetchall()
                }
                if "match_history" in tables:
                    for ht, at, lg in con.execute(
                        "SELECT home_team, away_team, league FROM match_history"
                    ):
                        _record(ht, lg, 1)
                        _record(at, lg, 1)
                if "team_season_stats" in tables:
                    for tn, lg, mp in con.execute(
                        "SELECT team_name, league, matches_played FROM team_season_stats"
                    ):
                        _record(tn, lg, int(mp or 1))
            except Exception:
                pass
            finally:
                if con is not None:
                    try:
                        con.close()
                    except Exception:
                        pass

    if daily_dir is not None:
        d_root = Path(daily_dir)
        if d_root.exists():
            for p in sorted(d_root.glob("*/predictions.json")):
                try:
                    raw = json.loads(p.read_text(encoding="utf-8"))
                except Exception:
                    continue
                preds = raw.get("predictions", []) if isinstance(raw, dict) else (raw if isinstance(raw, list) else [])
                for m in preds:
                    if not isinstance(m, dict):
                        continue
                    comp = m.get("competition") or m.get("league")
                    _record(m.get("home_team"), comp, 1)
                    _record(m.get("away_team"), comp, 1)

    return {team: counts.most_common(1)[0][0] for team, counts in team_counts.items() if counts}
