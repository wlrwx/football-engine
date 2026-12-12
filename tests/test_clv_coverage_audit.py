"""CLV 覆盖审计（scripts/clv_coverage_audit.py）的口径测试

两条硬约束：
1. **审计顶层 stats 必须与生产 `clv_pinnacle.main` 在同一份输入上逐项相等**
   （2026-11-27 上游 #131 给生产加了三段 fallback，审计脚本当时没跟着改，
   于是把生产已回收的注记成 no_en/no_match，面板与审计各说各话了一轮多。
   `test_audit_stats_equals_production_on_same_input` 就是防这次漂移复发的回归测试）。
2. **what-if 只进 recoverable，绝不改顶层 stats**（否则等于偷改判据）。
全部用 tmp_path 合成数据，不依赖仓库里的真实账本 / fdc 缓存。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))

import clv_coverage_audit as ca
import clv_pinnacle as cp


def _write(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")


def _root(tmp_path: Path, bets: list[dict], preds: dict[str, list] | None = None,
          fdc_rows: list[dict] | None = None, zh_en: dict | None = None,
          status: dict | None = None) -> Path:
    ledger = tmp_path / "data" / "state" / "review_ledger.jsonl"
    ledger.parent.mkdir(parents=True, exist_ok=True)
    ledger.write_text("".join(json.dumps(b, ensure_ascii=False) + "\n" for b in bets),
                      encoding="utf-8")
    for day, rows in (preds or {}).items():
        _write(tmp_path / "data" / "daily" / day / "predictions.json",
               {"predictions": rows})
    if fdc_rows is not None:
        p = tmp_path / "data" / "state" / "fdc" / "parsed.jsonl"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in fdc_rows),
                     encoding="utf-8")
    if zh_en:
        _write(tmp_path / "assets" / "team_zh_en.json", {"seed": zh_en})
    if status is not None:
        _write(tmp_path / "data" / "state" / "fdc" / "status.json", status)
    return tmp_path


def _bet(mid="2026-11-01_周日001", date="2026-11-01", league="英超", sel=0):
    return {"match_id": mid, "date": date, "league": league, "best_selection": sel}


def _pred(mid="2026-11-01_周日001", home="阿森纳", away="切尔西", odds=2.0):
    return {"match_id": mid, "home_team": home, "away_team": away,
            "home_odds": odds, "draw_odds": 3.4, "away_odds": 3.9}


def _fdc(date="2026-11-01", src="2627_E0", home="Arsenal", away="Chelsea",
         close=1.9):
    return {"src": src, "date": date, "home_en": home, "away_en": away,
            "b365c_h": close, "b365c_d": 3.5, "b365c_a": 4.0}


ZH_EN = {"阿森纳": "Arsenal", "切尔西": "Chelsea"}


# ---------------------------------------------------------------------------
# 1. 回归主戏：审计 stats 必须等于生产 stats（同输入）
# ---------------------------------------------------------------------------
def _run_production(root: Path) -> dict:
    """在同一份合成输入上跑生产 `clv_pinnacle.main`，返回它的 stats。

    生产用的是模块级常量路径（含 build_zh_en_dict 读的 ROOT/assets），
    这里临时整体指到 tmp，跑完恢复——绝不写仓库里的 data/state。
    """
    saved = (cp.ROOT, cp.LEDGER, cp.DAILY, cp.FDC, cp.OUT)
    try:
        cp.ROOT = root
        cp.LEDGER = root / "data" / "state" / "review_ledger.jsonl"
        cp.DAILY = root / "data" / "daily"
        cp.FDC = root / "data" / "state" / "fdc" / "parsed.jsonl"
        cp.OUT = root / "prod_panel.json"
        cp.main()
        return json.loads((root / "prod_panel.json").read_text(
            encoding="utf-8"))["stats"]
    finally:
        cp.ROOT, cp.LEDGER, cp.DAILY, cp.FDC, cp.OUT = saved


def test_audit_stats_equals_production_on_same_input(tmp_path):
    """混合样本：原口径 / 缺日期前缀 / 重音转写 / ±1 天 / 别名 / 未解析 / 未覆盖。

    只要审计与生产的分类有任何一项不一致就红——这是 #131 之后最该有的一条测试。
    """
    bets = [
        _bet(),                                        # pass1 同日原口径
        _bet(mid="周日002", date="2026-11-01"),         # 缺日期前缀（#131 已回收）
        _bet(mid="2026-11-01_周日003", date="2026-11-01"),  # 同日转写
        _bet(mid="2026-11-01_周日004", date="2026-11-01"),  # ±1 天严格全等
        _bet(mid="2026-11-01_周日005", date="2026-11-01"),  # 别名：生产仍 no_match
        _bet(mid="2026-11-01_周日006", date="2026-11-01"),  # 队名解不出
        _bet(mid="2026-11-01_周日007", date="2026-11-01", league="欧冠"),
    ]
    preds = {"2026-11-01": [
        _pred(),
        _pred(mid="2026-11-01_周日002"),
        _pred(mid="2026-11-01_周日003", home="马里迪莫", away="卡萨皮亚"),
        _pred(mid="2026-11-01_周日004", home="国际迈阿密", away="芝加哥"),
        _pred(mid="2026-11-01_周日005", home="拉科鲁尼亚", away="埃尔切"),
        _pred(mid="2026-11-01_周日006", home="大宫松鼠", away="阿森纳"),
        _pred(mid="2026-11-01_周日007"),
    ]}
    fdc = [
        _fdc(),
        _fdc(home="Maritimo", away="Casa Pia", src="2627_P1"),
        _fdc(date="2026-11-02", home="Inter Miami", away="Chicago Fire", src="new_USA"),
        _fdc(home="La Coruna", away="Elche", src="2627_SP1"),
    ]
    zh = {**ZH_EN, "马里迪莫": "Marítimo", "卡萨皮亚": "Casa Pia",
          "国际迈阿密": "Inter Miami", "芝加哥": "Chicago Fire",
          "拉科鲁尼亚": "Depor", "埃尔切": "Elche"}
    # 联赛→文件要对得上 LEAGUE_MAP，否则全落 league_uncovered
    bets[2]["league"] = "葡超"
    bets[3]["league"] = "美职"
    bets[4]["league"] = "西甲"
    root = _root(tmp_path, bets, preds, fdc, zh)

    prod = _run_production(root)
    aud = ca.audit(root)["stats"]
    assert aud == prod, f"审计 {aud} != 生产 {prod}"
    # 逐桶确认语义：别名与未解析仍是失败，三段兜底都已回收
    assert aud["ok"] == 4                     # pass1 + 补前缀 + 转写 + ±1 天
    assert aud["no_en"] == 1                  # 大宫松鼠解不出
    assert aud["no_match"] == 1               # Depor 别名：生产仍对不上
    assert aud["league_uncovered"] == 1


def test_audit_matches_production_on_empty_fdc(tmp_path):
    """fdc 存在但没有行时，审计与生产也必须给同一套顶层计数。"""
    root = _root(tmp_path, [_bet()], {"2026-11-01": [_pred()]},
                 fdc_rows=[], zh_en=ZH_EN)
    aud = ca.audit(root)
    prod = _run_production(root)
    assert aud["stats"] == prod
    assert aud["no_match_causes"] == {"no_fdc_rows_for_date": 1}


def test_fdc_unavailable_degrades_gracefully(tmp_path):
    root = _root(tmp_path, [_bet()], {"2026-11-01": [_pred()]},
                 fdc_rows=None, zh_en=ZH_EN)
    r = ca.audit(root)
    assert r["meta"]["fdc_available"] is False
    assert r["stats"]["no_match"] == 1
    assert r["no_match_causes"] == {"fdc_unavailable": 1}


def test_panel_parity_fields_reported(tmp_path):
    root = _root(tmp_path, [_bet()], {"2026-11-01": [_pred()]}, [_fdc()], ZH_EN)
    _write(root / "data" / "state" / "clv_pinnacle.json",
           {"stats": {"bets": 1, "league_uncovered": 0, "no_en": 0,
                      "no_match": 0, "no_close": 0, "ok": 1}})
    r = ca.audit(root)
    assert r["panel_matches"] is True


def test_panel_parity_flags_stale_panel(tmp_path):
    """面板是上一轮 CI 产物时，应显式承认不等，而不是静默产出两套数字。"""
    root = _root(tmp_path, [_bet()], {"2026-11-01": [_pred()]}, [_fdc()], ZH_EN)
    _write(root / "data" / "state" / "clv_pinnacle.json",
           {"stats": {"bets": 9, "league_uncovered": 9, "no_en": 0,
                      "no_match": 0, "no_close": 0, "ok": 0}})
    r = ca.audit(root)
    assert r["panel_matches"] is False
    assert r["panel_stats"]["bets"] == 9


# ---------------------------------------------------------------------------
# 2. 回收账：#131 三段兜底各回收了多少（legacy_stats 与 stats 对照）
# ---------------------------------------------------------------------------
def test_fallback_attribution_counts_each_pass(tmp_path):
    bets = [
        _bet(),
        _bet(mid="周日002"),                                     # 补日期前缀
        _bet(mid="2026-11-01_周日003", league="葡超"),            # 同日转写
        _bet(mid="2026-11-01_周日004", league="美职"),            # ±1 天严格全等
    ]
    preds = {"2026-11-01": [
        _pred(),
        _pred(mid="2026-11-01_周日002"),
        _pred(mid="2026-11-01_周日003", home="马里迪莫", away="卡萨皮亚"),
        _pred(mid="2026-11-01_周日004", home="国际迈阿密", away="芝加哥"),
    ]}
    fdc = [
        _fdc(),
        _fdc(src="2627_P1", home="Maritimo", away="Casa Pia"),
        _fdc(date="2026-11-02", src="new_USA", home="Inter Miami", away="Chicago Fire"),
    ]
    zh = {**ZH_EN, "马里迪莫": "Marítimo", "卡萨皮亚": "Casa Pia",
          "国际迈阿密": "Inter Miami", "芝加哥": "Chicago Fire"}
    r = ca.audit(_root(tmp_path, bets, preds, fdc, zh))

    assert r["stats"]["ok"] == 4
    assert r["legacy_stats"]["ok"] == 1          # #131 之前只有同日原口径能匹配
    assert r["recovered_total"] == 3
    assert r["fallback_recovery"] == {
        "already_matched_pre131": 1,
        "match_id_prefix": 1,
        "translit_same_day": 1,
        "date_shift_plus_minus_1": 1,
    }


def test_legacy_translit_recovered_by_production(tmp_path):
    root = _root(tmp_path, [_bet(league="葡超")],
                 {"2026-11-01": [_pred(home="马里迪莫", away="卡萨皮亚")]},
                 [_fdc(src="2627_P1", home="Maritimo", away="Casa Pia")],
                 {"马里迪莫": "Marítimo", "卡萨皮亚": "Casa Pia"})
    r = ca.audit(root)
    assert r["stats"]["ok"] == 1
    assert r["legacy_stats"]["no_match"] == 1
    assert r["fallback_recovery"]["translit_same_day"] == 1


def test_recovery_partitions_ok_exactly(tmp_path):
    """回收账必须把每个 ok 都归到某一段，且不许出现 other_* 兜底键。

    出现 other_* 说明生产的 `_match_fdc_row` 加了新的一段而审计没跟上——
    正是本轮漂移的早期信号。
    """
    root = _root(tmp_path, [_bet()], {"2026-11-01": [_pred()]}, [_fdc()], ZH_EN)
    r = ca.audit(root)
    assert sum(r["fallback_recovery"].values()) == r["stats"]["ok"]
    assert not [k for k in r["fallback_recovery"] if k.startswith("other_")]


# ---------------------------------------------------------------------------
# 3. 生产仍未做的部分：别名 / 严格校验挡掉的日期漂移
# ---------------------------------------------------------------------------
def test_what_if_alias_needs_flag_and_is_separate_bucket(tmp_path):
    # Depor→La Coruna 是别名（需交叉验证），生产没做 → 仍 no_match，只进 recoverable
    root = _root(tmp_path, [_bet(league="西甲")],
                 {"2026-11-01": [_pred(home="拉科鲁尼亚", away="埃尔切")]},
                 [_fdc(src="2627_SP1", home="La Coruna", away="Elche")],
                 {"拉科鲁尼亚": "Depor", "埃尔切": "Elche"})
    r = ca.audit(root)
    assert r["stats"]["no_match"] == 1
    assert r["recoverable"]["alias_only"] == 1


def test_date_shift_rejected_by_strict_guard_is_quantified(tmp_path):
    """±1 天有同名行，但生产要求严格全等；子集式近似名应被量化成「未回收」。

    美职「洛杉矶FC vs 盐湖城」→ fdc 次日写「Los Angeles Football Club」，
    宽松打分会命中（los angeles 交集），严格校验必须拒——这类不能算已回收。
    """
    bets = [_bet(league="美职", date="2026-11-01")]
    preds = {"2026-11-01": [_pred(home="洛杉矶FC", away="皇家盐湖城")]}
    fdc = [_fdc(date="2026-11-02", src="new_USA",
                home="Los Angeles Football Club", away="Real Salt Lake")]
    zh = {"洛杉矶FC": "Los Angeles", "皇家盐湖城": "Real Salt Lake"}
    r = ca.audit(_root(tmp_path, bets, preds, fdc, zh))
    assert r["stats"]["no_match"] == 1
    assert r["fallback_recovery"].get("date_shift_plus_minus_1", 0) == 0
    assert r["recoverable"]["date_shift_strict_reject"] == 1


# ---------------------------------------------------------------------------
# 4. 逐桶成因（沿用 #87 的口径）
# ---------------------------------------------------------------------------
def test_ok_path_counts_match_production_semantics(tmp_path):
    root = _root(tmp_path, [_bet()], {"2026-11-01": [_pred()]},
                 [_fdc()], ZH_EN)
    r = ca.audit(root)
    assert r["stats"] == {"bets": 1, "league_uncovered": 0, "no_en": 0,
                          "no_match": 0, "no_close": 0, "ok": 1}


def test_league_uncovered_breakdown_by_league(tmp_path):
    bets = [_bet(league="欧冠"), _bet(mid="x2", league="欧冠"),
            _bet(mid="x3", league="K1联赛")]
    r = ca.audit(_root(tmp_path, bets))
    assert r["stats"]["league_uncovered"] == 3
    assert r["league_uncovered_by_league"] == {"欧冠": 2, "K1联赛": 1}


def test_no_en_match_id_prefix_is_already_recovered_by_production(tmp_path):
    """#87 里这 6 注算「待回收」；#131 之后生产已能补前缀，审计必须跟着改口。"""
    root = _root(tmp_path, [_bet(mid="周日001")],
                 {"2026-11-01": [_pred(mid="2026-11-01_周日001")]},
                 [_fdc()], ZH_EN)
    r = ca.audit(root)
    assert r["stats"]["ok"] == 1
    assert r["stats"]["no_en"] == 0
    assert r["no_en_causes"] == {}
    assert r["legacy_stats"]["no_en"] == 1
    assert r["fallback_recovery"]["match_id_prefix"] == 1


def test_no_en_prediction_row_truly_missing(tmp_path):
    root = _root(tmp_path, [_bet()], {})
    r = ca.audit(root)
    assert r["no_en_causes"] == {"prediction_row_missing": 1}
    assert r["fallback_recovery"].get("match_id_prefix", 0) == 0


def test_no_en_prediction_row_missing_with_format_drift(tmp_path):
    """缺前缀且补上前缀也查不到 → 仍是行缺失，不能算成已回收。"""
    root = _root(tmp_path, [_bet(mid="周日009")],
                 {"2026-11-01": [_pred(mid="2026-11-01_周日001")]}, [_fdc()], ZH_EN)
    r = ca.audit(root)
    assert r["no_en_causes"] == {"prediction_row_missing": 1}
    assert r["fallback_recovery"].get("match_id_prefix", 0) == 0


def test_no_en_taken_odds_missing(tmp_path):
    root = _root(tmp_path, [_bet()], {"2026-11-01": [_pred(odds=None)]})
    r = ca.audit(root)
    assert r["stats"]["no_en"] == 1
    assert r["no_en_causes"] == {"taken_odds_missing": 1}


def test_no_en_team_unresolved_lists_names(tmp_path):
    root = _root(tmp_path, [_bet()],
                 {"2026-11-01": [_pred(home="大宫松鼠", away="阿森纳")]},
                 [_fdc()], {"阿森纳": "Arsenal"})
    r = ca.audit(root)
    assert r["no_en_causes"] == {"team_unresolved": 1}
    assert r["unresolved_team_names"] == {"大宫松鼠": 1}
    assert r["recoverable"]["dict_candidate_teams"] == 1
    assert r["recoverable"]["dict_candidate_bets"] == 1


def test_dict_candidate_split_by_whether_fdc_has_the_fixture(tmp_path):
    """补字典只在 fdc 真有这场时才有价值：已解析那支队当日有行 → in_fdc，否则 absent。

    这条口径直接决定「队名补全 40 注」是上行空间还是空头支票（#87 当年只能标候选）。
    """
    # 对手 Chelsea 在 fdc 当日有行 → 这场收录了，补字典可回收
    in_fdc = ca.audit(_root(tmp_path, [_bet()],
                            {"2026-11-01": [_pred(home="大宫松鼠", away="切尔西")]},
                            [_fdc()], {"切尔西": "Chelsea"}))
    assert in_fdc["recoverable"]["dict_fixture_in_fdc"] == 1
    assert in_fdc["recoverable"]["dict_fixture_absent"] == 0
    assert in_fdc["samples"]["dict_fixture_in_fdc"][0]["fdc_date"] == "2026-11-01"

    # fdc 那天只有别队的比赛 → 补字典也救不回来
    absent = ca.audit(_root(tmp_path, [_bet()],
                            {"2026-11-01": [_pred(home="大宫松鼠", away="切尔西")]},
                            [_fdc(home="Liverpool", away="Everton")],
                            {"切尔西": "Chelsea"}))
    assert absent["recoverable"]["dict_fixture_absent"] == 1
    assert absent["recoverable"]["dict_fixture_in_fdc"] == 0


def test_dict_candidate_both_sides_unresolved_counts_absent(tmp_path):
    """两边都解不出时无从判断，保守计入 absent，不给回收上限灌水。"""
    r = ca.audit(_root(tmp_path, [_bet()],
                       {"2026-11-01": [_pred(home="大宫松鼠", away="秋田闪电")]},
                       [_fdc()], {}))
    assert r["recoverable"]["dict_candidate_bets"] == 1
    assert r["recoverable"]["dict_fixture_absent"] == 1
    assert r["recoverable"]["dict_fixture_in_fdc"] == 0


def test_recoverable_buckets_are_disjoint(tmp_path):
    """一个 no_match 注只进一个回收桶，否则回收上限会被重复计数灌水。"""
    root = _root(tmp_path, [_bet(league="西甲")],
                 {"2026-11-01": [_pred(home="拉科鲁尼亚", away="埃尔切")]},
                 [_fdc(src="2627_SP1", home="La Coruna", away="Elche")],
                 {"拉科鲁尼亚": "Depor", "埃尔切": "Elche"})
    r = ca.audit(root)
    hits = [k for k in ("alias_only", "date_shift_strict_reject")
            if r["recoverable"][k]]
    assert hits == ["alias_only"]
    assert sum(r["stats"][k] for k in
               ("league_uncovered", "no_en", "no_match", "no_close", "ok")) == \
        r["stats"]["bets"]


def test_no_match_name_mismatch_reports_closest_row(tmp_path):
    root = _root(tmp_path, [_bet()], {"2026-11-01": [_pred()]},
                 [_fdc(home="Liverpool", away="Everton")], ZH_EN)
    r = ca.audit(root)
    assert r["stats"]["no_match"] == 1
    assert r["no_match_causes"] == {"name_mismatch": 1}
    s = r["samples"]["name_mismatch"][0]
    assert s["closest_fdc_row"] == "Liverpool vs Everton"
    assert s["best_score"] < 0.5


def test_no_match_stale_cache_detected_from_status(tmp_path):
    root = _root(tmp_path, [_bet()], {"2026-11-01": [_pred()]},
                 [_fdc(date="2026-10-20")], ZH_EN,
                 status={"latest_by_src": {"2627_E0": "2026-10-20"}})
    r = ca.audit(root)
    assert r["no_match_causes"] == {"cache_stale_for_date": 1}


def test_no_match_failed_source_file_detected(tmp_path):
    bets = [_bet(league="瑞士超")]
    preds = {"2026-11-01": [_pred(home="年轻人", away="巴塞尔")]}
    root = _root(tmp_path, bets, preds, [_fdc()],
                 {"年轻人": "Young Boys", "巴塞尔": "Basel"},
                 status={"failed": {"2627_SW1": "HTTP 300"}})
    r = ca.audit(root)
    assert r["no_match_causes"] == {"source_file_failed": 1}


def test_zero_yield_league_flagged_as_fake_mapping(tmp_path):
    """已映射但一注都没命中 = 映射是假的（真实案例：日乙→new_JPN 只有 J1 League）。

    这类联赛被算进 no_en/no_match，让「可回收」看起来比实际大；必须单独点出来。
    """
    bets = [_bet(mid=f"2026-11-0{(i % 5 + 1)}_周日{i}", date=f"2026-11-0{i % 5 + 1}",
                 league="日乙") for i in range(6)]
    preds = {b["date"]: [_pred(mid=b["match_id"], home="大宫松鼠", away="秋田闪电")]
             for b in bets}
    fdc = [{"src": "new_JPN", "date": b["date"], "home_en": "Kawasaki Frontale",
            "away_en": "Yokohama F Marinos", "league": "J1 League",
            "b365c_h": 1.9, "b365c_d": 3.5, "b365c_a": 4.0} for b in bets]
    r = ca.audit(_root(tmp_path, bets, preds, fdc, {}))
    assert r["stats"]["league_uncovered"] == 0     # 名义上「已覆盖」
    zy = r["zero_yield_leagues"]
    assert "日乙" in zy
    assert zy["日乙"]["bets"] == 6
    assert zy["日乙"]["league_values_in_fdc"] == ["J1 League"]


def test_league_with_matches_not_flagged(tmp_path):
    r = ca.audit(_root(tmp_path, [_bet()], {"2026-11-01": [_pred()]}, [_fdc()], ZH_EN))
    assert r["zero_yield_leagues"] == {}
    assert r["league_yield"]["英超"] == {"ok": 1}


def test_uncovered_league_signals_list_candidates(tmp_path):
    bets = [_bet(mid=f"x{i}", league="荷乙") for i in range(3)] + \
           [_bet(mid="u1", league="欧冠")]
    r = ca.audit(_root(tmp_path, bets))
    sig = r["uncovered_league_signals"]["荷乙"]
    assert sig["bets"] == 3
    assert sig["candidate_fdc_files"] == ["N2"]
    # 没有候选文件的联赛必须显式给空列表，不能假装排查过
    assert r["uncovered_league_signals"]["欧冠"]["candidate_fdc_files"] == []


def test_probe_reports_content_country_not_just_status(tmp_path, monkeypatch):
    """football-data 对未知代码返回 200 + 别国数据，所以探测必须带内容核对。

    2026-12-02 实测：new/KOR.csv → 挪威 Eliteserien，new/COL.csv → 波兰 Ekstraklasa。
    只看 HTTP 200 会得出「韩职可以补映射」的假结论。
    """
    class _Resp:
        status_code = 200
        content = b"x" * 100
        text = ("Country,League,Season,Date,Home,Away\n"
                "Norway,Eliteserien,2026,29/11/2026,Molde,KFUM\n")

    class _Sess:
        headers = {}

        def get(self, url, timeout=None):
            return _Resp()

    monkeypatch.setitem(sys.modules, "requests", type("M", (), {"Session": _Sess}))
    got = ca.probe_uncovered_league_files(["KOR"])
    assert got["KOR"]["status"] == 200
    assert got["KOR"]["content_countries"] == ["Norway"]
    assert got["KOR"]["content_leagues"] == ["Eliteserien"]


def test_probe_swallows_network_errors(tmp_path, monkeypatch):
    class _Sess:
        headers = {}

        def get(self, url, timeout=None):
            raise OSError("throttled")

    monkeypatch.setitem(sys.modules, "requests", type("M", (), {"Session": _Sess}))
    got = ca.probe_uncovered_league_files(["N2"])
    assert got["N2"]["error"] == "OSError"
    assert got["N2"]["status"] is None


def test_no_close_counted_separately(tmp_path):
    row = _fdc()
    row.update({"b365c_h": None, "b365c_d": None, "b365c_a": None})
    root = _root(tmp_path, [_bet()], {"2026-11-01": [_pred()]}, [row], ZH_EN)
    r = ca.audit(root)
    assert r["stats"]["no_close"] == 1
    assert r["stats"]["ok"] == 0


def test_bets_without_selection_are_excluded(tmp_path):
    root = _root(tmp_path, [{"match_id": "x", "date": "2026-11-01",
                             "league": "英超", "best_selection": None}])
    r = ca.audit(root)
    assert r["stats"]["bets"] == 0


# ---------------------------------------------------------------------------
# 5. 只读性与「what-if 不抬高生产 stats」
# ---------------------------------------------------------------------------
def test_audit_is_read_only(tmp_path):
    root = _root(tmp_path, [_bet()], {"2026-11-01": [_pred()]}, [_fdc()], ZH_EN)
    before = {p: p.read_bytes() for p in root.rglob("*") if p.is_file()}
    ca.audit(root)
    after = {p: p.read_bytes() for p in root.rglob("*") if p.is_file()}
    assert before == after


def test_what_if_does_not_inflate_production_stats(tmp_path):
    # 别名 what-if 只进 recoverable，绝不改顶层 stats（否则等于改判据）
    root = _root(tmp_path, [_bet(league="西甲")],
                 {"2026-11-01": [_pred(home="拉科鲁尼亚", away="埃尔切")]},
                 [_fdc(src="2627_SP1", home="La Coruna", away="Elche")],
                 {"拉科鲁尼亚": "Depor", "埃尔切": "Elche"})
    r = ca.audit(root)
    assert r["stats"]["ok"] == 0
    assert r["stats"]["no_match"] == 1
    assert sum(r["stats"][k] for k in
               ("league_uncovered", "no_en", "no_match", "no_close", "ok")) == \
        r["stats"]["bets"]


def test_legacy_stats_partition_all_bets(tmp_path):
    root = _root(tmp_path, [_bet(), _bet(mid="x", league="欧冠")])
    r = ca.audit(root)
    assert sum(v for k, v in r["legacy_stats"].items()) == r["stats"]["bets"]


# ---------------------------------------------------------------------------
# 6. 转写工具本身（诊断用的独立实现）
# ---------------------------------------------------------------------------
def test_translit_folds_diacritics_not_deletes():
    # 生产 _norm 把 Marítimo 删成 "mar timo"；转写应得 Maritimo
    assert ca._translit("Marítimo") == "Maritimo"
    assert ca._translit("Lillestrøm") == "Lillestrom"  # ø 需显式映射
    assert ca._translit("Málaga") == "Malaga"
    assert ca._name_match_translit("Marítimo", "Maritimo") == 1.0
    assert ca._name_match_translit("Lillestrøm", "Lillestrom") == 1.0
