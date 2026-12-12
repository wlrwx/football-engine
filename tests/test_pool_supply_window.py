"""池子供给窗口审计（issue #47，2026-12-11）。

测的是**供给口径本身**：有没有可用池由快照决定、缺文件不等于 0 场、
连续无池日并成一个窗口、窗口不能从「池子时代之前」起算。
全部用合成仓库（tmp_path），CI 上没有真快照也不会红。
"""
import importlib.util
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SPEC = importlib.util.spec_from_file_location("pool_supply_window",
                                              ROOT / "scripts" / "pool_supply_window.py")
psw = importlib.util.module_from_spec(SPEC)
sys.modules["pool_supply_window"] = psw
SPEC.loader.exec_module(psw)


def write_snapshot(root: Path, day: str, *, total: int = 10, entries: int = 8,
                   raw: str | None = None) -> None:
    d = root / "data" / "state" / "njstats" / "site_odds"
    d.mkdir(parents=True, exist_ok=True)
    f = d / f"{day}.json"
    if raw is not None:
        f.write_text(raw, encoding="utf-8")
        return
    body = {"snapshot_at": f"{day} 23:35:12", "total": total, "with_odds": entries,
            "note": "", "matches": [{"sid": f"s{i}", "home": f"主{i}", "away": f"客{i}",
                                     "kick_ts": 1795194000 + i, "odds": [2.0, 3.0, 4.0]}
                                    for i in range(entries)]}
    f.write_text(json.dumps(body, ensure_ascii=False), encoding="utf-8")


def write_daily(root: Path, day: str, *, sold: int | None = 12, predicted: int | None = 5,
                foreign_rows: int = 0) -> None:
    d = root / "data" / "daily" / day
    d.mkdir(parents=True, exist_ok=True)
    if sold is not None:
        rows = [{"match_id": f"{day}_周五{i:03d}", "home_team": f"主{i}", "away_team": f"客{i}"}
                for i in range(sold)]
        # 别的销售日的行混在同一文件里：按 match_id 前缀必须被排除
        rows += [{"match_id": f"1999-01-01_周一{i:03d}", "home_team": "外", "away_team": "外"}
                 for i in range(foreign_rows)]
        (d / "results.json").write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
    if predicted is not None:
        preds = [{"match_id": f"{day}_周五{i:03d}", "home_team": f"主{i}", "away_team": f"客{i}"}
                 for i in range(predicted)]
        (d / "predictions.json").write_text(json.dumps(preds, ensure_ascii=False), encoding="utf-8")


def test_snapshot_state_separates_usable_empty_missing_and_broken(tmp_path):
    write_snapshot(tmp_path, "2026-12-01", entries=8)
    write_snapshot(tmp_path, "2026-12-02", entries=0, total=0)
    write_snapshot(tmp_path, "2026-12-03", raw="{not json")
    write_daily(tmp_path, "2026-12-03")

    assert psw.pool_state(tmp_path, "2026-12-01")["pool"] == "usable"
    assert psw.pool_state(tmp_path, "2026-12-02")["pool"] == "empty"
    assert psw.pool_state(tmp_path, "2026-12-03")["pool"] == "broken"
    assert psw.pool_state(tmp_path, "2026-12-04")["pool"] == "missing"


def test_gap_window_counts_empty_board_and_missing_file_together(tmp_path):
    write_snapshot(tmp_path, "2026-12-01", entries=8)
    write_snapshot(tmp_path, "2026-12-04", entries=6)
    write_snapshot(tmp_path, "2026-12-02", entries=0)      # 空板
    for day in ("2026-12-01", "2026-12-02", "2026-12-03", "2026-12-04"):
        write_daily(tmp_path, day, sold=10, predicted=4)
    # 12-03 没有快照文件

    rep = psw.build_audit(tmp_path)
    assert [w["days"] for w in rep["windows"]] == [2]
    w = rep["windows"][0]
    assert w["start"] == "2026-12-02" and w["end"] == "2026-12-03"
    assert w["trailing"] is False
    assert set(w["kinds"]) == {"empty", "missing"}
    assert (w["sold"], w["predicted"]) == (20, 8)


def test_unknown_results_never_counted_as_zero_sold(tmp_path):
    write_snapshot(tmp_path, "2026-12-01", entries=8)
    write_snapshot(tmp_path, "2026-12-02", entries=8)
    write_daily(tmp_path, "2026-12-01", sold=12, predicted=5)
    write_daily(tmp_path, "2026-12-02", sold=None, predicted=6)   # 当天未结算，文件还没落

    rep = psw.build_audit(tmp_path)
    by_day = {r["day"]: r for r in rep["rows"]}
    assert by_day["2026-12-02"]["sold"] is None
    assert by_day["2026-12-02"]["predicted"] == 6
    assert rep["sold_on_usable_days"] == 12
    assert rep["gap_days_with_unknown_sold"] == 0                 # 两天都有池 → 无缺口


def test_window_and_sold_ignore_rows_of_other_sales_days(tmp_path):
    write_snapshot(tmp_path, "2026-12-01", entries=5)
    write_daily(tmp_path, "2026-12-01", sold=7, predicted=2, foreign_rows=9)

    rep = psw.build_audit(tmp_path)
    assert rep["rows"][0]["sold"] == 7          # 9 行别的销售日的前缀被剔掉


def test_range_does_not_open_before_the_pool_era(tmp_path):
    # daily 目录比池快照早上一个季度：窗口不能从那段「池子还没上线」的日子起算
    write_daily(tmp_path, "2026-07-19", sold=20, predicted=9)
    write_snapshot(tmp_path, "2026-12-01", entries=5)
    write_daily(tmp_path, "2026-12-01", sold=20, predicted=9)
    write_snapshot(tmp_path, "2026-12-02", entries=5)
    write_daily(tmp_path, "2026-12-02", sold=20, predicted=9)

    rep = psw.build_audit(tmp_path)
    assert rep["range"]["start"] == "2026-12-01"
    assert rep["gap_days"] == 0 and rep["windows"] == []


def test_trailing_outage_marks_staleness_and_totals(tmp_path):
    write_snapshot(tmp_path, "2026-12-01", entries=5)
    write_daily(tmp_path, "2026-12-01", sold=20, predicted=9)
    for day in ("2026-12-02", "2026-12-03"):      # 上游暂停：快照不再写
        write_daily(tmp_path, day, sold=15, predicted=7)

    rep = psw.build_audit(tmp_path)
    assert rep["last_usable_pool_day"] == "2026-12-01"
    assert rep["stale_days"] == 2
    assert rep["windows"][0]["trailing"] is True
    assert (rep["sold_on_gap_days"], rep["predicted_on_gap_days"]) == (30, 14)
    assert rep["pool_entries"] == 5


def test_render_states_staleness_and_the_unmatchable_volume(tmp_path):
    write_snapshot(tmp_path, "2026-12-01", entries=5)
    write_daily(tmp_path, "2026-12-01", sold=20, predicted=9)
    write_daily(tmp_path, "2026-12-02", sold=15, predicted=7)

    text = psw.render(psw.build_audit(tmp_path))
    assert "有可用池 1 天，无可用池 1 天" in text
    assert "样本已陈旧 1 天" in text
    assert "竞彩赛程记录 15 场" in text and "落库预测 7 条" in text
    assert "结构上不可能被匹配" in text


def test_main_is_a_diagnostic_and_exits_zero_even_when_supply_is_dead(tmp_path, capsys):
    write_snapshot(tmp_path, "2026-12-01", entries=5)
    write_daily(tmp_path, "2026-12-01", sold=20, predicted=9)
    assert psw.main(["--root", str(tmp_path)]) == 0
    assert "有可用池 1 天" in capsys.readouterr().out

    assert psw.main(["--root", str(tmp_path), "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["last_usable_pool_day"] == "2026-12-01"


def test_start_and_end_override_narrow_the_window(tmp_path):
    for day in ("2026-12-01", "2026-12-02", "2026-12-03"):
        write_snapshot(tmp_path, day, entries=5)
        write_daily(tmp_path, day, sold=10, predicted=3)
    rep = psw.build_audit(tmp_path, start="2026-12-02", end="2026-12-02")
    assert rep["range"] == {"start": "2026-12-02", "end": "2026-12-02", "days": 1}
    assert rep["usable_days"] == 1 and rep["stale_days"] == 0

    bad = psw.build_audit(tmp_path, start="2026-12-03", end="2026-12-01")
    assert bad["available"] is False
