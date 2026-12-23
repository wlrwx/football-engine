"""Tests for holiday / empty-slate handling across sources, pipeline, selfcheck, and site badge."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine import main as engine_main
from engine import selfcheck
from engine.site import common as site_common
from engine.sources.base import Fixture, ImportManifest
from engine.sources.manager import SourceManager
from scripts.revert_timestamp_only_diffs import is_timestamp_only_json_diff

DAY = "2026-12-23"


def _mk_fixture(match_id: str, kickoff: str = "2026-12-23 23:00") -> Fixture:
    return Fixture(
        match_id=match_id,
        competition="英超",
        home_team="主队",
        away_team="客队",
        kickoff=kickoff,
        home_odds=2.0,
        draw_odds=3.2,
        away_odds=3.6,
        source="mock",
    )


def _write_slate(daily_root: Path, day: str, payload: dict | str) -> Path:
    d = daily_root / day
    d.mkdir(parents=True, exist_ok=True)
    sf = d / "slate_status.json"
    if isinstance(payload, str):
        sf.write_text(payload, encoding="utf-8")
    else:
        sf.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return sf


class TestSelfcheckEmptySlate:
    def test_empty_slate_marker_skips_missing_predictions_alert(self, tmp_path, monkeypatch):
        daily = tmp_path / "daily"
        monkeypatch.setattr(selfcheck, "DAILY", daily)
        _write_slate(
            daily,
            DAY,
            {
                "date": DAY,
                "status": "empty_slate",
                "reason": "no_sporttery_fixtures",
                "source": "djyy",
                "raw_fixture_count": 19,
                "checked_at": "2026-12-23T17:40:22",
            },
        )

        alerts = selfcheck.check_day(DAY)

        assert alerts == []

    def test_missing_predictions_without_marker_still_alerts(self, tmp_path, monkeypatch):
        daily = tmp_path / "daily"
        (daily / DAY).mkdir(parents=True)
        monkeypatch.setattr(selfcheck, "DAILY", daily)

        alerts = selfcheck.check_day(DAY)

        assert alerts == [f"⚠ {DAY}: predictions.json 不存在"]

    @pytest.mark.parametrize("payload", ["{bad json", {"status": "unknown"}, []])
    def test_corrupt_or_non_empty_slate_marker_still_alerts(self, tmp_path, monkeypatch, payload):
        daily = tmp_path / "daily"
        monkeypatch.setattr(selfcheck, "DAILY", daily)
        _write_slate(daily, DAY, payload)  # type: ignore[arg-type]

        alerts = selfcheck.check_day(DAY)

        assert alerts == [f"⚠ {DAY}: predictions.json 不存在"]

    def test_main_writes_empty_slate_days_and_exits_zero(self, tmp_path, monkeypatch):
        daily = tmp_path / "daily"
        state = tmp_path / "state"
        state.mkdir(parents=True)
        monkeypatch.setattr(selfcheck, "DAILY", daily)
        monkeypatch.setattr(selfcheck, "STATE", state)
        monkeypatch.setattr(selfcheck, "beijing_today", lambda: DAY)
        _write_slate(
            daily,
            DAY,
            {"date": DAY, "status": "empty_slate", "reason": "no_fixtures_on_sale"},
        )
        monkeypatch.setattr("sys.argv", ["selfcheck.py", "--date", DAY, "--fail-on-critical"])

        rc = selfcheck.main()

        assert rc == 0
        report = json.loads((state / "selfcheck_report.json").read_text(encoding="utf-8"))
        assert report["n_alerts"] == 0
        assert report["alerts"] == []
        assert report["empty_slate_days"] == [DAY]


class TestSourceManagerFetchFixturesEmpty:
    def test_clean_empty_sources_return_empty_list_without_persisting_manifest(self, tmp_path):
        mgr = SourceManager(tmp_path)

        class _EmptySource:
            name = "empty_mock"
            priority = 1

            def fetch_fixtures(self, target_date: date):
                return []

        mgr.sources = [_EmptySource()]  # type: ignore[assignment]
        fixtures, manifest = mgr.fetch_fixtures(date.fromisoformat(DAY))

        assert fixtures == []
        assert isinstance(manifest, ImportManifest)
        assert manifest.fixture_count == 0
        assert manifest.source == "empty_mock"
        assert not (tmp_path / "daily" / DAY / "import_manifest.json").exists()

    def test_all_sources_raising_still_raises_runtime_error(self, tmp_path):
        mgr = SourceManager(tmp_path)

        class _BoomSource:
            name = "boom_mock"
            priority = 1

            def fetch_fixtures(self, target_date: date):
                raise ConnectionError("upstream down")

        mgr.sources = [_BoomSource()]  # type: ignore[assignment]

        with pytest.raises(RuntimeError, match="所有数据源均无法获取"):
            mgr.fetch_fixtures(date.fromisoformat(DAY))


class TestEmptySlateMarkerHelpers:
    def test_record_writes_timestamp_diff_ignored_json(self, tmp_path, monkeypatch):
        monkeypatch.setattr(engine_main, "ROOT", tmp_path)
        monkeypatch.setattr(
            engine_main,
            "beijing_now",
            lambda: engine_main.datetime(2026, 12, 23, 17, 0, 0, tzinfo=engine_main.BEIJING_TZ),
        )
        engine_main._record_empty_slate(
            date.fromisoformat(DAY),
            reason="no_sporttery_fixtures",
            source="djyy",
            raw_fixture_count=19,
        )
        marker = tmp_path / "data" / "daily" / DAY / "slate_status.json"
        first = marker.read_text(encoding="utf-8")
        data = json.loads(first)
        assert data["status"] == "empty_slate"
        assert data["reason"] == "no_sporttery_fixtures"
        assert "checked_at" in data

        monkeypatch.setattr(
            engine_main,
            "beijing_now",
            lambda: engine_main.datetime(2026, 12, 23, 18, 0, 0, tzinfo=engine_main.BEIJING_TZ),
        )
        engine_main._record_empty_slate(
            date.fromisoformat(DAY),
            reason="no_sporttery_fixtures",
            source="djyy",
            raw_fixture_count=19,
        )
        second = marker.read_text(encoding="utf-8")
        assert is_timestamp_only_json_diff(first, second, f"data/daily/{DAY}/slate_status.json")

    def test_record_does_not_write_if_predictions_exist_and_clear_removes(self, tmp_path, monkeypatch):
        monkeypatch.setattr(engine_main, "ROOT", tmp_path)
        day_dir = tmp_path / "data" / "daily" / DAY
        day_dir.mkdir(parents=True)
        (day_dir / "predictions.json").write_text("[]", encoding="utf-8")

        engine_main._record_empty_slate(date.fromisoformat(DAY), reason="no_fixtures_on_sale")
        assert not (day_dir / "slate_status.json").exists()

        marker = day_dir / "slate_status.json"
        marker.write_text("{}", encoding="utf-8")
        engine_main._clear_empty_slate(day_dir)
        assert not marker.exists()


class TestRunDailyPipelineEmptySlate:
    def _setup_pipeline(self, tmp_path, monkeypatch, fetch_fn):
        monkeypatch.setattr(engine_main, "ROOT", tmp_path)
        monkeypatch.setattr(engine_main, "load_config", lambda name: {})
        monkeypatch.setattr(
            engine_main,
            "beijing_now",
            lambda: engine_main.datetime(2026, 12, 23, 17, 40, 0, tzinfo=engine_main.BEIJING_TZ),
        )

        class _FakeMgr:
            def __init__(self, data_dir):
                pass

            def fetch_merged_fixtures(self, target_date):
                return fetch_fn(target_date)

            def fetch_fixtures(self, target_date):
                return fetch_fn(target_date)

        monkeypatch.setattr(engine_main, "SourceManager", _FakeMgr)

    def test_non_sporttery_fixtures_records_empty_slate(self, tmp_path, monkeypatch):
        manifest = SimpleNamespace(source="djyy")
        self._setup_pipeline(tmp_path, monkeypatch, lambda d: ([_mk_fixture("123456")], manifest))

        engine_main.run_daily_pipeline(date.fromisoformat(DAY))

        marker = tmp_path / "data" / "daily" / DAY / "slate_status.json"
        assert marker.exists()
        data = json.loads(marker.read_text(encoding="utf-8"))
        assert data["status"] == "empty_slate"
        assert data["reason"] == "no_sporttery_fixtures"
        assert data["raw_fixture_count"] == 1

    def test_empty_fixtures_list_records_no_fixtures_on_sale(self, tmp_path, monkeypatch):
        manifest = SimpleNamespace(source="sporttery")
        self._setup_pipeline(tmp_path, monkeypatch, lambda d: ([], manifest))

        engine_main.run_daily_pipeline(date.fromisoformat(DAY))

        marker = tmp_path / "data" / "daily" / DAY / "slate_status.json"
        assert marker.exists()
        data = json.loads(marker.read_text(encoding="utf-8"))
        assert data["reason"] == "no_fixtures_on_sale"

    def test_cross_day_only_fixtures_records_no_fixtures_for_date(self, tmp_path, monkeypatch):
        manifest = SimpleNamespace(source="sporttery")
        tomorrow_fix = _mk_fixture("2026-12-24_周四001", kickoff="2026-12-24 23:00")
        self._setup_pipeline(tmp_path, monkeypatch, lambda d: ([tomorrow_fix], manifest))

        engine_main.run_daily_pipeline(date.fromisoformat(DAY))

        marker = tmp_path / "data" / "daily" / DAY / "slate_status.json"
        assert marker.exists()
        data = json.loads(marker.read_text(encoding="utf-8"))
        assert data["reason"] == "no_fixtures_for_date"
        assert data["raw_fixture_count"] == 1

    def test_already_kicked_off_fixtures_does_not_record_empty_slate(self, tmp_path, monkeypatch):
        manifest = SimpleNamespace(source="sporttery")
        started_fix = _mk_fixture(f"{DAY}_周三001", kickoff=f"{DAY} 10:00")
        self._setup_pipeline(tmp_path, monkeypatch, lambda d: ([started_fix], manifest))

        engine_main.run_daily_pipeline(date.fromisoformat(DAY))

        marker = tmp_path / "data" / "daily" / DAY / "slate_status.json"
        assert not marker.exists()

    def test_source_outage_does_not_record_empty_slate(self, tmp_path, monkeypatch):
        def _boom(d):
            raise RuntimeError("all sources failed")

        self._setup_pipeline(tmp_path, monkeypatch, _boom)

        engine_main.run_daily_pipeline(date.fromisoformat(DAY))

        marker = tmp_path / "data" / "daily" / DAY / "slate_status.json"
        assert not marker.exists()


class TestHealthBadgeEmptySlate:
    def _write_report(self, tmp_path: Path, report: dict) -> None:
        state = tmp_path / "data" / "state"
        state.mkdir(parents=True, exist_ok=True)
        (state / "selfcheck_report.json").write_text(
            json.dumps(report, ensure_ascii=False), encoding="utf-8"
        )

    def test_today_empty_slate_shows_rest_badge(self, tmp_path, monkeypatch):
        monkeypatch.setattr(site_common, "_root", lambda: tmp_path)
        self._write_report(
            tmp_path,
            {"generated_at": DAY, "alerts": [], "empty_slate_days": [DAY]},
        )

        badge = site_common._health_badge()
        assert "正常（休赛）" in badge

    def test_normal_day_shows_ok_badge(self, tmp_path, monkeypatch):
        monkeypatch.setattr(site_common, "_root", lambda: tmp_path)
        self._write_report(
            tmp_path,
            {"generated_at": DAY, "alerts": [], "empty_slate_days": []},
        )

        badge = site_common._health_badge()
        assert ">正常</span>" in badge

    def test_stale_past_empty_slate_shows_ok_badge(self, tmp_path, monkeypatch):
        monkeypatch.setattr(site_common, "_root", lambda: tmp_path)
        self._write_report(
            tmp_path,
            {"generated_at": "2026-12-24", "alerts": [], "empty_slate_days": [DAY]},
        )

        badge = site_common._health_badge()
        assert ">正常</span>" in badge
        assert "休赛" not in badge
