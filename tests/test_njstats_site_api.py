"""NJStats 整站只读 API 客户端 protobuf 解码单测（零触网）。"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import njstats_site_api as sa
from njstats_api_submit import _field, _field_v


def test_decode_home_intel():
    match_msg = (
        _field(1, b"oid_1")
        + _field(3, "英超".encode("utf-8"))
        + _field(4, b"1798659000")
        + _field(5, "富勒姆".encode("utf-8"))
        + _field(6, "阿森纳".encode("utf-8"))
        + _field_v(9, 3)
        + _field(10, b"away")
        + _field(11, "萨卡伤缺".encode("utf-8"))
        + _field(13, "阿森纳核心缺阵".encode("utf-8"))
    )
    res = sa.decode_home_intel(_field(4, _field(1, match_msg)))
    assert len(res) == 1
    assert res[0]["oid"] == "oid_1"
    assert res[0]["league"] == "英超"
    assert res[0]["home"] == "富勒姆" and res[0]["away"] == "阿森纳"
    assert res[0]["intel_count"] == 3 and res[0]["side"] == "away"


def test_decode_injury_counts():
    match_info = (
        _field(1, b"oid_inj")
        + _field(2, _field(3, "英乙".encode("utf-8")))
        + _field(3, _field(3, "主队".encode("utf-8")))
        + _field(4, _field(3, "客队".encode("utf-8")))
    )
    entry = (
        _field(1, match_info)
        + _field(2, _field_v(1, 5) + _field_v(2, 180))
        + _field(3, _field_v(1, 2) + _field_v(2, 45))
    )
    res = sa.decode_injury_counts(_field(1, entry))
    assert len(res) == 1
    assert res[0]["home_injury_count"] == 5 and res[0]["away_played_rate"] == 45


def test_decode_lottery_dates_and_list():
    dates = sa.decode_lottery_dates(_field(1, _field(1, b"2026-12-30")) + _field(2, b"2026-12-30"))
    assert dates["now_page"] == "2026-12-30"
    assert dates["pages"][0]["page"] == "2026-12-30"

    item = (
        _field(1, b"m_jc")
        + _field(2, b"261230")
        + _field(3, "英超".encode("utf-8"))
        + _field(4, _field(1, "富勒姆".encode("utf-8")))
        + _field(5, _field(1, "阿森纳".encode("utf-8")))
        + _field(6, b"6.60,4.35,1.32")
        + _field(7, b"+1,2.68,3.30,2.16")
        + _field_v(14, 1)
        + _field_v(16, 3006)
    )
    res = sa.decode_lottery_list(_field(1, item))
    assert len(res) == 1
    assert res[0]["issue_num"] == 3006 and res[0]["vip_lock"] is True
    assert res[0]["spf"] == "6.60,4.35,1.32"


def test_decode_matches_and_leagues():
    xg = _field(5, b"1.82") + _field(6, b"1.16") + _field(10, b"1.52") + _field(11, b"1.62")
    odds = _field(2, "平*".encode("utf-8")) + _field(3, b"handicap") + _field(4, b"1.00")
    match = (
        _field(1, b"oid_m")
        + _field(2, _field(2, b"EPL") + _field(3, "英超".encode("utf-8")))
        + _field(3, _field(3, "主".encode("utf-8")))
        + _field(4, _field(3, "客".encode("utf-8")))
        + _field(22, xg)
        + _field(24, odds)
    )
    ms = sa.decode_matches(_field(1, match))
    assert ms[0]["xg_home"] == 1.82 and ms[0]["xga_away"] == 1.62
    assert ms[0]["odds"][0]["company"] == "平*"

    lg = (
        _field(1, b"sid_1")
        + _field(2, b"20262027")
        + _field(3, _field(2, b"Premier League") + _field(3, "英超".encode("utf-8")) + _field(4, b"England"))
        + _field_v(4, 380)
        + _field_v(5, 170)
        + _field_v(6, 45)
    )
    lgs = sa.decode_leagues(_field(1, lg))
    assert lgs[0]["league"] == "英超" and lgs[0]["progress_pct"] == 45
