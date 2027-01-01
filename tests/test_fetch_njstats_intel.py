"""NJStats 整站 store-only 每日采集脚本单测（全 mock，零触网、零真实凭据）。"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import fetch_njstats_intel as fni  # noqa: E402
import revert_timestamp_only_diffs as rt  # noqa: E402


def test_side_match_and_dual_team_matching():
    preds = [
        {"match_id": "2026-12-31_周三001", "home_team": "中央海岸", "away_team": "墨尔本城"},
        {"match_id": "2026-12-31_周三002", "home_team": "阿森纳", "away_team": "切尔西"},
    ]
    intel_rows = [
        {
            "home": "中央海岸水手",
            "away": "墨尔本城",
            "side": "away",
            "title": "攻击线伤停",
            "summary": "A" * 400,
            "pub_time": "1798611986",
        },
        # 单侧匹配不得命中
        {"home": "中央海岸水手", "away": "悉尼FC", "side": "home", "title": "不应命中", "summary": "x"},
    ]
    injury_rows = [
        {
            "home": "中央海岸水手",
            "away": "墨尔本城",
            "home_injury_count": 2,
            "home_played_rate": 45,
            "away_injury_count": 5,
            "away_played_rate": 130,
        }
    ]
    match_rows = [
        {
            "oid": "m1",
            "home": "中央海岸水手",
            "away": "墨尔本城",
            "xg_home": 1.38,
            "xga_home": 1.79,
            "xg_away": 1.45,
            "xga_away": 1.40,
            "odds": [
                {"company": "未知公司", "market": "europeOdds", "vals": ["1", "2", "3", "1", "2", "3"]},
                {"company": "36*", "market": "handicap", "vals": ["0.98", "-0.5", "0.83", "1.00", "-0.75", "0.80"], "changes": ["2", "", "-3"]},
                {"company": "平*", "market": "europeOdds", "vals": ["4.10", "3.80", "1.68", "4.35", "3.90", "1.62"], "changes": ["5", "2", "-4"]},
                {"company": "平*", "market": "europeOdds", "vals": ["9.99", "9.99", "9.99", "9.99", "9.99", "9.99"]},  # 重复忽略
                {"company": "澳*", "market": "europeOdds", "vals": ["1.0", "2.0"]},  # 长度不足6忽略
            ],
        }
    ]

    matched = fni.match_predictions(preds, intel_rows, injury_rows, match_rows)
    assert list(matched.keys()) == ["2026-12-31_周三001"]
    e = matched["2026-12-31_周三001"]
    assert e["injuries"]["home_count"] == 2 and e["injuries"]["away_count"] == 5
    assert e["xg"] == {"home": 1.38, "home_xga": 1.79, "away": 1.45, "away_xga": 1.40}
    # 方案 B：公开仓库不落盘第三方文字情报原文
    assert "intel" not in e
    # 白名单与稳定排序：平*排在36*前，去重并过滤短数组
    assert [(o["company"], o["market"]) for o in e["odds"]] == [
        ("平*", "europeOdds"),
        ("36*", "handicap"),
    ]
    assert e["odds"][0]["init"] == ["4.10", "3.80", "1.68"]
    assert e["odds"][0]["curr"] == ["4.35", "3.90", "1.62"]


def test_main_anon_fallback_and_incremental_merge(tmp_path, monkeypatch):
    day_dir = tmp_path / "data" / "daily" / "2026-12-31"
    day_dir.mkdir(parents=True)
    (day_dir / "predictions.json").write_text(
        json.dumps([{"match_id": "2026-12-31_周三001", "home_team": "中央海岸", "away_team": "墨尔本城"}]),
        encoding="utf-8",
    )
    existing = {
        "generated_at": "2026-12-31 00:01:00",
        "date": "2026-12-31",
        "source": fni.SOURCE_NAME,
        "has_jwt": True,
        "raw_counts": {"intel_items": 1, "injury_rows": 1, "match_rows": 1},
        "matched_count": 1,
        "by_match_id": {
            "2026-12-31_周三001": {
                "home_team": "中央海岸",
                "away_team": "墨尔本城",
                "nj_home": "中央海岸水手",
                "nj_away": "墨尔本城",
                "intel": [{"side": "away", "title": "旧文字情报应被剥离", "summary": "旧摘要"}],
                "xg": {"home": 1.38, "home_xga": 1.79, "away": 1.45, "away_xga": 1.4},
                "odds": [{"company": "平*", "market": "europeOdds", "init": ["4.1", "3.8", "1.7"], "curr": ["4.3", "3.9", "1.6"], "changes": []}],
            },
            "2026-12-31_周三002": {
                "home_team": "已开赛主",
                "away_team": "已开赛客",
                "injuries": {"home_count": 3, "home_played_rate": 60, "away_count": 1, "away_played_rate": 20},
            },
        },
    }
    (day_dir / "njstats_intel.json").write_text(json.dumps(existing, ensure_ascii=False), encoding="utf-8")

    monkeypatch.setattr(fni, "ROOT", tmp_path)
    monkeypatch.delenv("NJSTATS_JWT", raising=False)
    monkeypatch.setattr(fni.al, "load_saved_jwt", lambda: "")
    monkeypatch.setattr(
        fni.sa,
        "fetch_home_intel",
        lambda token="": {
            "intel_count": 0,
            "intel": [],
            "injury_count": 1,
            "injuries": [
                {
                    "home": "中央海岸水手",
                    "away": "墨尔本城",
                    "home_injury_count": 1,
                    "home_played_rate": 30,
                    "away_injury_count": 4,
                    "away_played_rate": 110,
                }
            ],
        },
    )

    rc = fni.main(["--date", "2026-12-31"])
    assert rc == 0
    saved = json.loads((day_dir / "njstats_intel.json").read_text(encoding="utf-8"))
    assert saved["has_jwt"] is False
    assert saved["matched_count"] == 2
    # 已开赛场次完整保留
    assert saved["by_match_id"]["2026-12-31_周三002"]["injuries"]["home_count"] == 3
    # 既有 xg/odds 不被本轮匿名运行清空，新伤停正常合入，历史 intel 原文被剥离
    m1 = saved["by_match_id"]["2026-12-31_周三001"]
    assert "intel" not in m1
    assert m1["xg"]["home"] == 1.38
    assert m1["odds"][0]["company"] == "平*"
    assert m1["injuries"]["away_count"] == 4
    assert saved["unmatched"] == []


def test_timestamp_only_diff_detected():
    base = {
        "generated_at": "2026-12-31 08:00:00",
        "date": "2026-12-31",
        "raw_counts": {"intel_items": 1, "injury_rows": 1, "match_rows": 0},
        "matched_count": 1,
        "by_match_id": {"m1": {"injuries": {"home_count": 2, "away_count": 3}}},
    }
    newer = dict(base, generated_at="2026-12-31 09:00:00")
    assert rt.is_timestamp_only_json_diff(
        json.dumps(base, ensure_ascii=False),
        json.dumps(newer, ensure_ascii=False),
        "data/daily/2026-12-31/njstats_intel.json",
    )


def test_started_matches_are_not_overwritten_and_captured_at_is_stable():
    from datetime import datetime

    now = datetime(2027, 1, 1, 12, 0, tzinfo=fni.BJT)
    preds = [
        {"match_id": "a", "kickoff": "2027-01-01 11:00:00"},
        {"match_id": "b", "kickoff": "2027-01-01 13:00:00"},
        {"match_id": "c", "kickoff": ""},
        {"match_id": "d", "kickoff": "2027-01-01 11:30"},
        {"match_id": "e", "kickoff": "2027-01-01T10:00:00+08:00"},
        {"match_id": "", "kickoff": "2027-01-01 09:00:00"},
    ]
    assert fni.started_match_ids(preds, now) == {"a", "d", "e"}

    before = {"b": {"odds": [1], "captured_at": "2027-01-01 08:00:00"}}
    same = fni.stamp_captured_at(before, {"b": {"odds": [1]}}, now)
    assert same["b"]["captured_at"] == "2027-01-01 08:00:00"
    moved = fni.stamp_captured_at(before, {"b": {"odds": [2]}}, now)
    assert moved["b"]["captured_at"] == "2027-01-01 12:00:00"


def test_main_keeps_started_match_prematch_snapshot_and_quiet_on_explicit_anon(tmp_path, monkeypatch, capsys):
    day_dir = tmp_path / "data" / "daily" / "2026-12-31"
    day_dir.mkdir(parents=True)
    # kickoff 已远早于当前时间 -> 视为已开赛
    (day_dir / "predictions.json").write_text(
        json.dumps([{"match_id": "m_started", "home_team": "中央海岸", "away_team": "墨尔本城", "kickoff": "2020-01-01 12:00"}]),
        encoding="utf-8",
    )
    old_odds = [{"company": "平*", "market": "europeOdds", "init": ["4.1", "3.8", "1.7"], "curr": ["4.2", "3.8", "1.68"], "changes": []}]
    existing = {
        "generated_at": "2020-01-01 11:00:00",
        "date": "2026-12-31",
        "source": fni.SOURCE_NAME,
        "has_jwt": True,
        "raw_counts": {"intel_items": 0, "injury_rows": 0, "match_rows": 1},
        "matched_count": 1,
        "by_match_id": {
            "m_started": {
                "home_team": "中央海岸",
                "away_team": "墨尔本城",
                "nj_home": "中央海岸水手",
                "nj_away": "墨尔本城",
                "odds": old_odds,
                "captured_at": "2020-01-01 11:00:00",
            }
        },
    }
    (day_dir / "njstats_intel.json").write_text(json.dumps(existing, ensure_ascii=False), encoding="utf-8")

    monkeypatch.setattr(fni, "ROOT", tmp_path)
    monkeypatch.setenv("NJSTATS_JWT", "hdr.eyJleHAiOjQxMDI0NDQ4MDB9.sig")
    monkeypatch.setattr(
        fni.sa,
        "fetch_home_intel",
        lambda token="": {"intel_count": 0, "intel": [], "injury_count": 0, "injuries": []},
    )
    # 远端返回新的滚球赔率
    monkeypatch.setattr(
        fni.sa,
        "fetch_matches",
        lambda page=1, page_size=20, token="": {
            "count": 1,
            "matches": [
                {
                    "oid": "m1",
                    "home": "中央海岸水手",
                    "away": "墨尔本城",
                    "odds": [{"company": "平*", "market": "europeOdds", "vals": ["4.1", "3.8", "1.7", "9.9", "5.5", "1.1"], "changes": []}],
                }
            ],
        },
    )

    rc = fni.main(["--date", "2026-12-31"])
    assert rc == 0
    saved = json.loads((day_dir / "njstats_intel.json").read_text(encoding="utf-8"))
    rec = saved["by_match_id"]["m_started"]
    # 旧赛前赔率与旧 captured_at 未被滚球价覆盖
    assert rec["odds"] == old_odds
    assert rec["captured_at"] == "2020-01-01 11:00:00"

    # 显式 --anon 不应打印匿名降级 ::warning::
    capsys.readouterr()
    rc2 = fni.main(["--date", "2026-12-31", "--anon"])
    assert rc2 == 0
    out_txt = capsys.readouterr().out
    assert "::warning::" not in out_txt


def test_short_sporttery_names_match_vendor_full_names():
    v = fni._build_team_variants([
        {"home_team": "雷克斯", "away_team": "谢菲联"},
        {"home_team": "米尔沃尔", "away_team": "伍尔弗"},
    ])
    assert fni.side_match(v["雷克斯"], "雷克瑟姆")
    assert fni.side_match(v["谢菲联"], "谢菲尔德联")
    assert fni.side_match(v["伍尔弗"], "狼队")
    assert not fni.side_match(v["谢菲联"], "谢周三")
