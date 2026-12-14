#!/usr/bin/env python3
"""E15（平局高发区提示）/ E16（伤停新闻影子检验）前瞻追踪。只读，输出 data/state/e15_e16_status.json。

用法: python3 scripts/eval_prospective_experiments.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from engine.beijing_time import beijing_today  # noqa: E402
from engine.review.experiments_prospective import e15_status, e16_status, load_ledger  # noqa: E402


def main() -> None:
    ledger = load_ledger(ROOT / "data" / "state" / "review_ledger.jsonl")
    today = str(beijing_today())
    out = {
        "generated_for": today,
        "e15": e15_status(ledger, today),
        "e16": e16_status(ledger, str(ROOT / "data" / "daily" / "*" / "news.json"), today),
    }
    (ROOT / "data" / "state" / "e15_e16_status.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print(json.dumps(out, ensure_ascii=False, indent=2, default=str))


if __name__ == "__main__":
    main()
