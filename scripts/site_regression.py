#!/usr/bin/env python3
"""站点 HTML 回归对比：重构前后各 build 一次，逐文件对比（归一化时间戳后）。

用法: python3 scripts/site_regression.py <基线 web 目录> <新 web 目录>
退出码 0 = 全部一致；1 = 存在差异（打印前几处差异上下文）。
归一化：生成时间戳（YYYY-MM-DD HH:MM 与 ISO 时间）、构建版本号 vYYYY.MM.DD-HHMM；资产文件名带内容哈希，内容不变则不变。
"""
from __future__ import annotations

import difflib
import re
import sys
from pathlib import Path

_TS = [
    re.compile(r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(:\d{2})?(\.\d+)?([+-]\d{2}:\d{2})?"),
    re.compile(r"v\d{4}\.\d{2}\.\d{2}-\d{4}"),          # 构建版本号 v2026.12.16-1433
    re.compile(r'"inputs_digest": "[0-9a-f]+"'),           # 输入摘要（随源码文件内容变化，属预期）
    re.compile(r"(更新|截至)\s*\d{4}-\d{2}-\d{2}"),          # 仅日期的"更新 YYYY-MM-DD"（跨午夜构建）
]


def norm(t: str) -> str:
    for r in _TS:
        t = r.sub("<TS>", t)
    return t


def main(a: str, b: str) -> int:
    A, B = Path(a), Path(b)
    fa = {p.relative_to(A).as_posix() for p in A.rglob("*") if p.is_file() and p.suffix in (".html", ".css", ".js", ".json", ".md")}
    fb = {p.relative_to(B).as_posix() for p in B.rglob("*") if p.is_file() and p.suffix in (".html", ".css", ".js", ".json", ".md")}
    bad = 0
    for only, tag in ((fa - fb, "仅基线有"), (fb - fa, "仅新版有")):
        for f in sorted(only):
            print(f"{tag}: {f}"); bad += 1
    for f in sorted(fa & fb):
        x, y = norm((A / f).read_text(encoding="utf-8", errors="ignore")), norm((B / f).read_text(encoding="utf-8", errors="ignore"))
        if x != y:
            bad += 1
            if bad <= 5:
                print(f"差异: {f}")
                for ln in list(difflib.unified_diff(x.splitlines(), y.splitlines(), lineterm="", n=0))[:12]:
                    print("   ", ln[:200])
    print(f"对比 {len(fa & fb)} 个文件，差异 {bad} 处")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1], sys.argv[2]))
