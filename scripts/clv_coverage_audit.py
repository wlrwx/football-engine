#!/usr/bin/env python3
"""CLV 面板覆盖失败的只读审计（2026-11-08 首发，2026-12-02 与生产重新对齐）

`clv_pinnacle.py` 只报三个失败桶的总数（league_uncovered / no_en / no_match），
本脚本把每个桶拆到**可行动的成因**，并量化「本可回收却丢了」的部分：

- league_uncovered → 按联赛名分布（哪些是 fdc 结构性不覆盖，哪些疑似映射缺口）
- no_en           → prediction 行缺失 / taken 赔率缺失 / 中英字典解不出（列队名与次数）
- no_match        → 该日该文件没有 fdc 行（缓存过期 / 源文件失败 / fdc 缺该场）
                    / 有行但队名对不上（给最接近候选与得分）

**口径跟生产走**（2026-12-02 修正，重要）：
2026-11-27 上游 #131 给 `clv_pinnacle` 加了三段 fallback（match_id 补日期前缀、
同日重音转写、±1 天严格全等），本脚本当时**没有跟着改**，仍然只用「同日原口径」
分类。结果：同一份输入下审计把生产已回收的注记成 no_en/no_match，顶层 stats 与
面板 stats 不再逐项相等（2026-12-02 在本地 62729 行快照上实测：审计 ok 919 / 生产 ok 983，
差 64 注）。现在顶层分类直接复用 `clv_pinnacle` 的生产函数
（`_lookup_pred` / `_match_fdc_row` / `pick_close`），保证同一份输入必然相等；
what-if（生产**还没做**的别名字典等）只进 `recoverable`，绝不改顶层 stats。

同时给出 `legacy_stats`（#131 之前的同日原口径），用于量化「三段兜底各回收了多少」
——`fallback_recovery` 是 #87 提案落地后的实际回收账，不是估算。

**只读**：不写 data/state 下任何文件，不改判定口径。
fdc parsed.jsonl 不在 git 里（Actions 缓存传递），缺它时 no_match 只能标
`fdc_unavailable`，先跑 `scripts/fetch_football_data.py` 再审计。

用法：
    python scripts/clv_coverage_audit.py            # JSON 报告打到 stdout
    python scripts/clv_coverage_audit.py --out /tmp/clv_coverage_audit.json
    # 可选：现场问源站「未覆盖联赛的候选 CSV 到底有没有、内容是哪国」（只读网络，不写文件）
    python scripts/clv_coverage_audit.py --probe-leagues
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import unicodedata
from collections import Counter, defaultdict
from datetime import date as _date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import clv_pinnacle as cp  # noqa: E402  复用生产函数与 LEAGUE_MAP，保证口径一致

SAMPLE_CAP = 25  # 每个子成因最多留这么多个样本，计数不受影响


def _shift(d: str, days: int) -> str:
    y, m, dd = (int(x) for x in d.split("-"))
    return (_date(y, m, dd) + timedelta(days=days)).isoformat()


def build_zh_en_dict(root: Path) -> dict:
    """与 clv_pinnacle.build_zh_en_dict 相同，但 root 可参数化（便于测试）。"""
    zh_en: dict = {}
    seed = root / "assets" / "team_zh_en.json"
    if seed.exists():
        try:
            raw = json.loads(seed.read_text(encoding="utf-8"))
            for group in raw.values():
                if isinstance(group, dict):
                    zh_en.update(group)
        except (OSError, ValueError):
            pass
    for f in (root / "data" / "daily").glob("*/context_cache.json"):
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        for v in d.values():
            if not isinstance(v, dict):
                continue
            lu = v.get("lineups")
            if not isinstance(lu, dict):
                continue
            for side in ("home", "away"):
                s = lu.get(side) or {}
                if s.get("name_zh") and s.get("name_en"):
                    zh_en.setdefault(s["name_zh"], s["name_en"])
    return zh_en


def load_bets(root: Path) -> list[dict]:
    bets = []
    ledger = root / "data" / "state" / "review_ledger.jsonl"
    if not ledger.exists():
        return bets
    for line in ledger.read_text(encoding="utf-8").splitlines():
        try:
            r = json.loads(line)
        except ValueError:
            continue
        if r.get("best_selection") is not None:
            bets.append(r)
    return bets


def load_fdc(root: Path) -> tuple[dict, dict, bool]:
    """返回 (fdc_by_file, fdc_index[(src,date)], available)。"""
    path = root / "data" / "state" / "fdc" / "parsed.jsonl"
    by_file: dict[str, list] = defaultdict(list)
    index: dict[tuple, list] = defaultdict(list)
    if not path.exists():
        return by_file, index, False
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            r = json.loads(line)
        except ValueError:
            continue
        by_file[r["src"]].append(r)
        index[(r["src"], r["date"])].append(r)
    return by_file, index, True


# ---------------------------------------------------------------------------
# 生产口径复刻（顶层 stats 用）：全部走 cp.*，与 clv_pinnacle.main 同函数
# ---------------------------------------------------------------------------
def _legacy_lookup(taken_map: dict, match_id: str) -> dict:
    """#131 之前的查法：只按原始 match_id 精确查，不补日期前缀。"""
    return taken_map.get(match_id) or {}


def _same_day_match(files: list[str], day: str, home_en: str, away_en: str,
                    fdc_index: dict, matcher=cp._name_match) -> tuple[dict | None, float, dict | None]:
    """同日匹配 + 记录最接近候选（即使低于 0.5 阈值）。

    全 0 分时 best_row 保留该日第一行作诊断样本（说明「fdc 有该日数据，
    只是没有这场」），best 仍为 None。
    """
    best, best_score, best_row = None, 0.0, None
    for fname in files:
        for r in fdc_index.get((fname, day), []):
            sc = min(matcher(home_en, r["home_en"]), matcher(away_en, r["away_en"]))
            if best_row is None or sc > best_score:
                best_score, best_row = sc, r
                if sc >= 0.5:
                    best = r
    return best, best_score, best_row


def _matched_via(files: list[str], day: str, home_en: str, away_en: str,
                 fdc_index: dict) -> str | None:
    """生产 `_match_fdc_row` 命中的是哪一段兜底（回收账，不改判据）。"""
    best, _sc, _row = _same_day_match(files, day, home_en, away_en, fdc_index)
    if best is not None:
        return "pass1_same_day"
    best, _sc, _row = _same_day_match(files, day, home_en, away_en, fdc_index,
                                      matcher=cp._name_match_translit)
    if best is not None:
        return "pass2_translit"
    row, _score = cp._match_fdc_row(files, day, home_en, away_en, fdc_index)
    if row is not None:
        return "pass3_date_shift"
    return None


def _date_shift_match(files: list[str], date: str, home_en: str, away_en: str,
                      fdc_index: dict) -> tuple[dict | None, float]:
    """±1 天找同名行（宽松打分口径，生产兜底要求严格全等，这里只看有没有这场）。"""
    for shift in (-1, 1):
        alt, score, _ = _same_day_match(files, _shift(date, shift),
                                        home_en, away_en, fdc_index)
        if alt is not None:
            return alt, score
    return None, 0.0


def _fixture_located(files: list[str], date: str, home_en: str | None,
                     away_en: str | None, fdc_index: dict) -> tuple[bool, str | None]:
    """一侧队名解不出时，用**已解析的那支队**判断这场在不在 fdc。

    只用于「字典补全值不值得做」的判定：已解析队在 fdc 当日（或 ±1 天）有行，
    说明这场大概率收录了，补字典能回收；一行都没有则说明是 fdc 缺场，
    补多少字典都救不回来。这是候选判断，不是同场证明。
    """
    known = home_en or away_en
    if not known:
        return False, None
    for day in (date, _shift(date, 1), _shift(date, -1)):
        for fname in files:
            for r in fdc_index.get((fname, day), []):
                if (cp._name_match(known, r["home_en"]) >= 0.5
                        or cp._name_match(known, r["away_en"]) >= 0.5):
                    return True, day
    return False, None


# ---------------------------------------------------------------------------
# what-if 诊断：量化「生产**还没做**的归一能多回收多少」。**不是生产改动**。
# 2026-11-27 #131 已落地：重音转写（pass2）与 ±1 天严格全等（pass3），
# 所以这里只剩别名字典 —— 主观映射，错一个就把 A 队收盘价配到 B 队。
# ---------------------------------------------------------------------------
# ø/ß/æ 不在 NFKD 分解范围，需显式映射
_TRANSLIT_MAP = {"ø": "o", "Ø": "O", "ß": "ss", "æ": "ae", "Æ": "AE",
                  "đ": "d", "Đ": "D", "ł": "l", "Ł": "L"}

# **诊断假设，非生产映射**：这些别名在 fdc 里确有同场对手可核对（见提案文档），
# 但上线前必须走 verify_team_zh_en.py 的交叉验证。
PROPOSED_NAME_ALIASES = {"depor": "la coruna", "sporting cp": "sp lisbon",
                         "cologne": "fc koln"}


def _translit(s: str) -> str:
    """重音转写（Marítimo→Maritimo、Lillestrøm→Lillestrom），而非删字符。"""
    for a, b in _TRANSLIT_MAP.items():
        s = s.replace(a, b)
    return "".join(c for c in unicodedata.normalize("NFKD", s)
                   if not unicodedata.combining(c))


def _norm_translit(s: str) -> str:
    s = _translit(s).lower()
    s = re.sub(r"\b(fc|sc|if|ac|as|afc|cfc|bk|sk|fk|cf)\b", " ", s)
    s = re.sub(r"[^a-z ]", " ", s)
    return " ".join(s.split())


def _name_match_translit(a: str, b: str) -> float:
    ta = {t for t in _norm_translit(a).split() if len(t) > 2}
    tb = {t for t in _norm_translit(b).split() if len(t) > 2}
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / max(1, min(len(ta), len(tb)))


def _what_if_score(files: list[str], day: str, home: str, away: str,
                   fdc_index: dict, use_alias: bool) -> float:
    if use_alias:
        home = PROPOSED_NAME_ALIASES.get(_norm_translit(home), home)
        away = PROPOSED_NAME_ALIASES.get(_norm_translit(away), away)
    best = 0.0
    for fname in files:
        for r in fdc_index.get((fname, day), []):
            sc = min(_name_match_translit(home, r["home_en"]),
                     _name_match_translit(away, r["away_en"]))
            if sc > best:
                best = sc
    return best


# **诊断假设，待源站核实**：这些中文联赛名可能在 football-data 上有对应文件，
# 只是本仓库没下载。列表只用来生成探测目标，**不代表结论**：
# 2026-12-02 实测站方对未知代码返回 200 + 别国数据（KOR→挪威 Eliteserien、
# COL→波兰 Ekstraklasa、JPN3→J1、EC→国家联赛而非 EFL Trophy），
# 所以只有 `probe_uncovered_league_files()` 核对过响应内容才算证据，HTTP 200 不算。
PROPOSED_LEAGUE_FILES = {
    "荷乙": ["N2"], "韩职": ["KOR"], "K1联赛": ["KOR"], "澳超": ["AUS"],
    "沙职": ["SAF"],
}


def _uncovered_signals(uncovered: Counter) -> dict:
    """未覆盖联赛：注数 + 有没有现成的候选文件可探（映射缺口的排查入口）。"""
    return {lg: {"bets": n, "candidate_fdc_files": PROPOSED_LEAGUE_FILES.get(lg, [])}
            for lg, n in uncovered.most_common()}


def probe_uncovered_league_files(candidates: list[str] | None = None,
                                 timeout: int = 25) -> dict:
    """问源站这些 new/{CODE}.csv 在不在，并**核对返回内容是不是那个联赛**。

    只读网络探测，不写任何文件；football-data 对未知代码返回 200 + 别国数据，
    因此这里返回 `content_country`，由人判断是否真是那个联赛（不是就丢弃）。
    """
    import requests
    codes = candidates or sorted({c for v in PROPOSED_LEAGUE_FILES.values() for c in v})
    sess = requests.Session()
    sess.headers["User-Agent"] = "Mozilla/5.0"
    out: dict = {}
    for code in codes:
        url = f"https://www.football-data.co.uk/new/{code}.csv"
        try:
            resp = sess.get(url, timeout=timeout)
        except Exception as exc:                      # 网络抖动/被限流：如实报告不确定
            out[code] = {"status": None, "error": type(exc).__name__}
            continue
        countries, leagues, rows = set(), set(), 0
        if resp.status_code == 200:
            import csv as _csv
            import io
            for row in _csv.DictReader(io.StringIO(resp.text)):
                rows += 1
                if row.get("Country"):
                    countries.add(row["Country"])
                if row.get("League"):
                    leagues.add(row["League"])
        out[code] = {"status": resp.status_code, "bytes": len(resp.content),
                     "rows": rows, "content_countries": sorted(countries),
                     "content_leagues": sorted(leagues)}
    return out


def _zero_yield(league_yield: dict, fdc_by_file: dict, min_bets: int = 5) -> dict:
    """已映射但**一注都没匹配上**的联赛：映射是假的，该走 league_uncovered 口径。

    附带证据：映射文件里实际存在的 `league` 取值（例如 new_JPN 只有 J1 League），
    这样「映射了但源里没有这个级别」不用人工猜。
    """
    out: dict = {}
    for lg, c in league_yield.items():
        n = sum(c.values())
        if n < min_bets or c.get("ok"):
            continue
        files = cp.LEAGUE_MAP.get(lg) or []
        vals = sorted({str(r.get("league")) for f in files for r in fdc_by_file.get(f, [])
                       if r.get("league")})
        out[lg] = {"bets": n, "causes": dict(c), "files": files,
                   "league_values_in_fdc": vals[:8]}
    return out


def audit(root: Path) -> dict:
    """只读审计。返回 JSON 可序列化的报告；不写任何文件。"""
    bets = load_bets(root)
    zh_en = build_zh_en_dict(root)
    fdc_by_file, fdc_index, fdc_available = load_fdc(root)
    token_index = cp.build_token_index(fdc_by_file) if fdc_available else {}

    status_path = root / "data" / "state" / "fdc" / "status.json"
    status = {}
    if status_path.exists():
        try:
            status = json.loads(status_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            status = {}
    latest_by_src = status.get("latest_by_src") or {}
    failed_files = status.get("failed") or {}

    stats = {"bets": len(bets), "league_uncovered": 0, "no_en": 0,
             "no_match": 0, "no_close": 0, "ok": 0}
    legacy_stats = {"league_uncovered": 0, "no_en": 0, "no_match": 0,
                    "no_close": 0, "ok": 0}
    # 每个**已映射**联赛的实际命中情况：0 命中说明映射本身是假的
    league_yield: dict[str, Counter] = defaultdict(Counter)
    uncovered_leagues: Counter = Counter()
    no_en_causes: Counter = Counter()
    no_match_causes: Counter = Counter()
    unresolved_teams: Counter = Counter()
    # 回收账：生产每注 ok 是**靠哪一段**匹配上的（#131 的兜底各买了多少单）
    fallback_recovery: Counter = Counter()
    samples: dict[str, list] = defaultdict(list)
    # 仍未回收的可行动部分（生产还没做的归一）
    recoverable = {"alias_only": 0, "date_shift_strict_reject": 0,
                   "dict_candidate_teams": 0, "dict_candidate_bets": 0,
                   "dict_fixture_in_fdc": 0, "dict_fixture_absent": 0}

    def add_sample(bucket: str, item: dict) -> None:
        if len(samples[bucket]) < SAMPLE_CAP:
            samples[bucket].append(item)

    taken_cache: dict[str, dict] = {}
    daily = root / "data" / "daily"
    for b in bets:
        date, lg = b.get("date", ""), b.get("league", "")
        mid = b.get("match_id")
        base = {"date": date, "match_id": mid, "league": lg}
        files = cp.LEAGUE_MAP.get(lg)
        if not files:
            stats["league_uncovered"] += 1
            legacy_stats["league_uncovered"] += 1
            uncovered_leagues[lg] += 1
            continue

        if date not in taken_cache:
            pf = daily / date / "predictions.json"
            preds = []
            if pf.exists():
                try:
                    d = json.loads(pf.read_text(encoding="utf-8"))
                    preds = d.get("predictions", d) if isinstance(d, dict) else d
                except (OSError, ValueError):
                    preds = []
            taken_cache[date] = {p.get("match_id"): p for p in preds}
        pred = cp._lookup_pred(taken_cache[date], date, mid or "")
        legacy_pred = _legacy_lookup(taken_cache[date], mid or "")
        sel = int(b["best_selection"])

        # --- legacy（#131 之前）走一遍，只为算回收账，不参与顶层分类 ---
        def legacy_bucket(pred_row: dict) -> tuple[str, str]:
            """返回 (桶, 死在哪一步)。stage 用来给回收归因，别当成生产判据。"""
            if not pred_row:
                return "no_en", "pred_row_missing"
            t = pred_row.get(cp.SELECTION_ODDS[sel])
            if not t or t <= 1.0:
                return "no_en", "taken_odds_missing"
            h = cp._resolve_team(pred_row.get("home_team", ""), zh_en, token_index)
            a = cp._resolve_team(pred_row.get("away_team", ""), zh_en, token_index)
            if not h or not a:
                return "no_en", "team_unresolved"
            if not fdc_available:
                return "no_match", "fdc_unavailable"
            row, _sc, _br = _same_day_match(files, date, h, a, fdc_index)
            if row is None:
                return "no_match", "same_day_only"
            bench, _bn = cp.pick_close(row, sel)
            return ("no_close", "no_close") if not bench else ("ok", "ok")

        legacy_bucket_name, legacy_stage = legacy_bucket(legacy_pred)
        legacy_stats[legacy_bucket_name] += 1

        def bump(bucket: str) -> None:
            """顶层计数 + 该联赛的命中账，一起加，避免两套数字。"""
            stats[bucket] += 1
            league_yield[lg][bucket] += 1

        # --- 生产口径（与 clv_pinnacle.main 同一批函数）---
        taken = pred.get(cp.SELECTION_ODDS[sel])
        if not taken or taken <= 1.0:
            bump("no_en")
            if pred:
                # 行查到了（含 #131 补日期前缀的情况）但选中腿没有价
                no_en_causes["taken_odds_missing"] += 1
                add_sample("taken_odds_missing", {**base, "taken": taken})
            else:
                no_en_causes["prediction_row_missing"] += 1
                add_sample("prediction_row_missing", base)
            continue

        home_zh = pred.get("home_team", "")
        away_zh = pred.get("away_team", "")
        home_en = cp._resolve_team(home_zh, zh_en, token_index)
        away_en = cp._resolve_team(away_zh, zh_en, token_index)
        if not home_en or not away_en:
            bump("no_en")
            no_en_causes["team_unresolved"] += 1
            missing = [z for z, e in ((home_zh, home_en), (away_zh, away_en)) if not e]
            for z in missing:
                unresolved_teams[z] += 1
            recoverable["dict_candidate_bets"] += 1
            # 字典补全**只有在 fdc 真有这场时**才有意义：用已解析的那一队去找这场
            located, near_date = _fixture_located(files, date, home_en, away_en,
                                                  fdc_index)
            if located:
                recoverable["dict_fixture_in_fdc"] += 1
                add_sample("dict_fixture_in_fdc",
                           {**base, "unresolved_zh": missing, "fdc_date": near_date})
            else:
                recoverable["dict_fixture_absent"] += 1
                add_sample("dict_fixture_absent",
                           {**base, "unresolved_zh": missing})
            add_sample("team_unresolved", {**base, "unresolved_zh": missing})
            continue

        if not fdc_available:
            bump("no_match")
            no_match_causes["fdc_unavailable"] += 1
            continue

        best, best_score, best_row = _same_day_match(files, date, home_en, away_en,
                                                     fdc_index)
        via = "pass1_same_day"
        row = best
        if row is None:
            row, _s = cp._match_fdc_row(files, date, home_en, away_en, fdc_index)
            via = _matched_via(files, date, home_en, away_en, fdc_index) or "unknown"

        if row is None:
            bump("no_match")
            day_rows = sum(len(fdc_index.get((f, date), [])) for f in files)
            if day_rows == 0:
                # 该日该文件一行都没有：缓存旧 / 源文件失败 / fdc 缺该日
                if any(f in failed_files for f in files):
                    cause = "source_file_failed"
                elif any(latest_by_src.get(f, "") < date for f in files
                         if f in latest_by_src):
                    cause = "cache_stale_for_date"
                else:
                    cause = "no_fdc_rows_for_date"
                no_match_causes[cause] += 1
                add_sample(cause, {**base, "pair_en": f"{home_en} vs {away_en}"})
            else:
                no_match_causes["name_mismatch"] += 1
                add_sample("name_mismatch", {
                    **base, "pair_en": f"{home_en} vs {away_en}",
                    "best_score": round(best_score, 2),
                    "closest_fdc_row": (f"{best_row['home_en']} vs {best_row['away_en']}"
                                        if best_row else None),
                })
            # 一个注只进一个回收桶（优先同日别名，其次 ±1 天严格校验挡掉的），
            # 否则同一注会被两条路径重复计数，回收上限就是假的。
            sc_t = _what_if_score(files, date, home_en, away_en,
                                  fdc_index, use_alias=False)
            sc_ta = _what_if_score(files, date, home_en, away_en,
                                   fdc_index, use_alias=True)
            if sc_t < 0.5 <= sc_ta:
                recoverable["alias_only"] += 1
                add_sample("name_alias_recoverable",
                           {**base, "pair_en": f"{home_en} vs {away_en}",
                            "score": round(sc_ta, 2)})
                continue
            # 生产的 ±1 天兜底要求「严格全等」；这里量化被严格校验挡掉的场次：
            # 宽松打分能在 ±1 天找到同名行、严格校验不过 → 仍需更强归一/交叉验证
            alt, alt_score = _date_shift_match(files, date, home_en, away_en, fdc_index)
            if alt is not None and not (
                    cp._is_strict_team_match(home_en, alt["home_en"])
                    and cp._is_strict_team_match(away_en, alt["away_en"])):
                recoverable["date_shift_strict_reject"] += 1
                add_sample("date_shift_strict_reject",
                           {**base, "fdc_date": alt["date"],
                            "pair_en": f"{home_en} vs {away_en}",
                            "pair_fdc": f"{alt['home_en']} vs {alt['away_en']}",
                            "loose_score": round(alt_score, 2)})
            continue

        bench, _bench_name = cp.pick_close(row, sel)
        if not bench:
            bump("no_close")
            add_sample("no_close", base)
            continue
        bump("ok")
        # 回收账：这注在 #131 之前能不能匹配
        if legacy_bucket_name == "ok":
            fallback_recovery["already_matched_pre131"] += 1
        elif legacy_stage == "pred_row_missing":
            fallback_recovery["match_id_prefix"] += 1
            add_sample("recovered_match_id_prefix",
                       {**base, "normalized_match_id": f"{date}_{mid}"})
        elif via == "pass2_translit":
            fallback_recovery["translit_same_day"] += 1
            add_sample("recovered_translit", {**base, "pair_en": f"{home_en} vs {away_en}"})
        elif via == "pass3_date_shift":
            fallback_recovery["date_shift_plus_minus_1"] += 1
            add_sample("recovered_date_shift", {**base, "pair_en": f"{home_en} vs {away_en}"})
        else:
            fallback_recovery[f"other_{legacy_stage}_{via}"] += 1

    recoverable["dict_candidate_teams"] = len(unresolved_teams)
    panel_stats = None
    panel_path = root / "data" / "state" / "clv_pinnacle.json"
    if panel_path.exists():
        try:
            panel_stats = json.loads(panel_path.read_text(encoding="utf-8")).get("stats")
        except (OSError, ValueError):
            panel_stats = None
    report = {
        "meta": {
            "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "fdc_available": fdc_available,
            "fdc_rows": sum(len(v) for v in fdc_by_file.values()),
            "fdc_status_at": status.get("at"),
            "fdc_latest_date": status.get("latest_date"),
            "fdc_failed_files": failed_files,
            "zh_en_dict_size": len(zh_en),
            "bet_date_range": ([min(b["date"] for b in bets),
                                max(b["date"] for b in bets)] if bets else None),
        },
        "stats": stats,
        "pct_of_bets": {k: (round(v / len(bets), 4) if bets else 0.0)
                        for k, v in stats.items() if k != "bets"},
        "legacy_stats": legacy_stats,
        "fallback_recovery": dict(fallback_recovery.most_common()),
        "recovered_total": (stats["ok"] - legacy_stats["ok"]),
        "panel_stats": panel_stats,
        "panel_matches": panel_stats is not None and panel_stats == stats,
        "league_uncovered_by_league": dict(uncovered_leagues.most_common()),
        "uncovered_league_signals": _uncovered_signals(uncovered_leagues),
        "league_yield": {k: dict(v) for k, v in sorted(
            league_yield.items(), key=lambda x: -sum(x[1].values()))},
        "zero_yield_leagues": _zero_yield(league_yield, fdc_by_file),
        "no_en_causes": dict(no_en_causes.most_common()),
        "no_match_causes": dict(no_match_causes.most_common()),
        "unresolved_team_names": dict(unresolved_teams.most_common()),
        "recoverable": recoverable,
        "samples": {k: v for k, v in sorted(samples.items())},
    }
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="CLV 面板覆盖失败只读审计")
    parser.add_argument("--root", type=Path, default=ROOT,
                        help="仓库根目录（默认脚本所在仓库）")
    parser.add_argument("--out", type=Path, default=None,
                        help="报告写入该路径（默认 stdout）；不要指向 data/state")
    parser.add_argument("--probe-leagues", action="store_true",
                        help="附带问源站：未覆盖联赛的候选 CSV 到底存不存在（只读，不写文件）")
    args = parser.parse_args(argv)
    report = audit(args.root)
    if args.probe_leagues:
        codes = sorted({c for v in report["uncovered_league_signals"].values()
                        for c in v["candidate_fdc_files"]})
        report["league_file_probe"] = probe_uncovered_league_files(codes or None)
    text = json.dumps(report, ensure_ascii=False, indent=1)
    if args.out:
        args.out.write_text(text, encoding="utf-8")
        print(f"报告已写入 {args.out}")
    else:
        print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
