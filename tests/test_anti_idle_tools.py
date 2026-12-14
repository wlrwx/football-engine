"""防空转辅助脚本 revert_timestamp_only_diffs 单测。"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import revert_timestamp_only_diffs as rt


def test_is_timestamp_only_json_diff_review_and_reports():
    head = json.dumps({
        "total_pnl": 12.5,
        "generated_at": "2026-12-13T23:07:21",
        "sha256": "aaaa1111",
    })
    work_ts_only = json.dumps({
        "total_pnl": 12.5,
        "generated_at": "2026-12-13T23:47:25",
        "sha256": "bbbb2222",
    })
    work_changed = json.dumps({
        "total_pnl": 18.0,
        "generated_at": "2026-12-13T23:47:25",
        "sha256": "bbbb2222",
    })

    assert rt.is_timestamp_only_json_diff(head, work_ts_only, "data/daily/2026-12-10/review.json") is True
    assert rt.is_timestamp_only_json_diff(head, work_changed, "data/daily/2026-12-10/review.json") is False

    cfg_head = json.dumps({"generated_at": "2026-12-13T23:07:25", "ok": True})
    cfg_work = json.dumps({"generated_at": "2026-12-13T23:47:29", "ok": True})
    assert rt.is_timestamp_only_json_diff(cfg_head, cfg_work, "data/state/config_audit.json") is True


def test_djyy_snapshot_heartbeat_preserved_after_20h():
    head = json.dumps({"at": "2026-12-13T00:00:00Z", "at_epoch": 1000, "ok": False, "reason": "blocked"})
    work = json.dumps({"at": "2026-12-13T21:00:00Z", "at_epoch": 1000 + 21 * 3600, "ok": False, "reason": "blocked"})

    assert rt.is_timestamp_only_json_diff(
        head, work, "data/djyy_snapshot_status.json", now_epoch=1000 + 3600
    ) is True
    assert rt.is_timestamp_only_json_diff(
        head, work, "data/djyy_snapshot_status.json", now_epoch=1000 + 21 * 3600
    ) is False
