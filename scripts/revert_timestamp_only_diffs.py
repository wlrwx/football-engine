#!/usr/bin/env python3
"""回退仅时间戳字段发生变化的已跟踪文件（防空转无意义提交）。

默认对比 HEAD 与工作区差异；若某 JSON 文件剔除易变时间戳字段
（generated_at / built_at / checked_at / audited_at / snapshot_updated_at / at / at_epoch，
以及 review.json 伴随 generated_at 的自校验 sha256）后与 HEAD 完全一致，
则执行 `git checkout -- <path>` 恢复，避免产生纯时间戳 commit。

特例保护：data/djyy_snapshot_status.json 若 HEAD 的 at_epoch 距今已超过
heartbeat_sec（默认 20 小时），则保留本次时间戳刷新，确保 health-check.yml
的 30h 新鲜度门槛不会误报。
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

VOLATILE_KEYS = frozenset({
    "generated_at",
    "built_at",
    "checked_at",
    "audited_at",
    "snapshot_updated_at",
    "at",
    "at_epoch",
})


def canonicalize_json(obj, rel_path: str = ""):
    if isinstance(obj, dict):
        is_review = rel_path.endswith("/review.json") or rel_path == "review.json"
        has_gen = "generated_at" in obj
        out = {}
        for k in sorted(obj.keys()):
            if k in VOLATILE_KEYS:
                continue
            if is_review and has_gen and k == "sha256":
                continue
            out[k] = canonicalize_json(obj[k], rel_path)
        return out
    if isinstance(obj, list):
        return [canonicalize_json(item, rel_path) for item in obj]
    return obj


def is_timestamp_only_json_diff(
    head_text: str,
    work_text: str,
    rel_path: str,
    now_epoch: float | None = None,
    snapshot_heartbeat_sec: int = 20 * 3600,
) -> bool:
    try:
        head_obj = json.loads(head_text)
        work_obj = json.loads(work_text)
    except Exception:
        return False

    if rel_path == "data/djyy_snapshot_status.json" and isinstance(head_obj, dict):
        head_epoch = head_obj.get("at_epoch")
        if isinstance(head_epoch, (int, float)):
            now_val = time.time() if now_epoch is None else now_epoch
            if (now_val - float(head_epoch)) >= snapshot_heartbeat_sec:
                return False

    return canonicalize_json(head_obj, rel_path) == canonicalize_json(work_obj, rel_path)


def revert_timestamp_only_diffs(
    repo_root: Path,
    prefixes: tuple[str, ...] = ("data", "web"),
    now_epoch: float | None = None,
    snapshot_heartbeat_sec: int = 20 * 3600,
) -> list[str]:
    p = subprocess.run(
        ["git", "diff", "--name-only", "--", *prefixes],
        cwd=str(repo_root),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if p.returncode != 0:
        return []

    reverted: list[str] = []
    for rel in [line.strip() for line in p.stdout.splitlines() if line.strip()]:
        if not rel.endswith(".json"):
            continue
        cur_path = repo_root / rel
        if not cur_path.is_file():
            continue
        head_p = subprocess.run(
            ["git", "show", f"HEAD:{rel}"],
            cwd=str(repo_root),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        if head_p.returncode != 0:
            continue
        try:
            work_text = cur_path.read_text(encoding="utf-8")
        except OSError:
            continue
        if is_timestamp_only_json_diff(
            head_p.stdout,
            work_text,
            rel,
            now_epoch=now_epoch,
            snapshot_heartbeat_sec=snapshot_heartbeat_sec,
        ):
            chk = subprocess.run(
                ["git", "checkout", "--", rel],
                cwd=str(repo_root),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                check=False,
            )
            if chk.returncode == 0:
                reverted.append(rel)
    return reverted


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="回退仅时间戳变更的 JSON 差异")
    ap.add_argument("--root", default=".", help="仓库根目录")
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args(argv)

    reverted = revert_timestamp_only_diffs(Path(args.root).resolve())
    if not args.quiet:
        print(f"[anti-idle] 回退纯时间戳文件 {len(reverted)} 个: {', '.join(reverted[:10])}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
