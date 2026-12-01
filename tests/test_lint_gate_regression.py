"""F 级 lint 闸门的**行为**回归测试：真的调用 ruff，只断言退出码。

## 为什么要把它搬进 pytest

run #624（wlrwx/football-engine，2026-12-01 push，head=abfd8436）红了：
新增的 `tests/test_reference_and_sharp_plan.py` 里留着两行草稿期没用上的 import
（`import json`、`from pathlib import Path`），`ruff check --select F` 报两条 F401
→ 步骤 6 exit 1。因为 test.yml 把 lint 排在 `Run pytest` **之前**，lint 一挂，
4 个本来就全绿的功能用例被整段 skip（ubuntu + windows 两个 job 一起红），
两行噪音伪装成"这轮改动有问题"。

lint 只在 push/PR 时由 CI 执行，本地门禁（AGENTS.md 第三步 `pytest tests/ -q &&
ruff check ...`）靠人自觉，这次就是没过门禁直接推。把同一条命令做成 pytest 用例后，
任何只跑 `python -m pytest tests/` 的人（或 workflow 里的 pytest 步骤）
都会在同一轮里看到 F 级回归，不再出现"lint 红、测试根本没跑"的错位。

## 为什么第二个用例是负向的

只断言"现在能过"的闸门用例，在 ruff 装不上、参数写错、或哪天多了个
`per-file-ignores` 时会**静默变成永远绿的摆设**（正是本次要防的那类失效）。
第二个用例在临时目录里造一个未用 import，真跑同一条命令，断言它确实红，
证明这把锁本身咬得住。
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
# 与 .github/workflows/test.yml 的 "Ruff (F-level regressions)" 步骤逐字一致；
# 改了 workflow 的 lint 范围就要同步这里，否则 pytest 侧的锁查的是旧目录集。
LINT_TARGETS = ["engine", "scripts", "tests", "evolution"]


def _ruff_available() -> bool:
    try:
        proc = subprocess.run(
            [sys.executable, "-m", "ruff", "--version"],
            cwd=str(ROOT), capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=60,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return proc.returncode == 0


def _run_ruff(*targets: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-m", "ruff", "check", "--select", "F", *targets],
        cwd=str(ROOT), capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=300,
    )


def test_repo_f_level_lint_gate_passes():
    """仓库现在必须过 CI 里那条 lint 命令（run #624 就是挂在这一步）。"""
    if not _ruff_available():
        pytest.skip("ruff 未安装，闸门由 CI 的独立步骤覆盖（pip install -r requirements-dev.txt）")

    proc = _run_ruff(*LINT_TARGETS)
    assert proc.returncode == 0, (
        "`ruff check --select F engine scripts tests evolution` 退出码 "
        f"{proc.returncode}（CI 步骤 6 会因此红并 skip 掉整个 pytest）：\n"
        f"stdout:\n{proc.stdout}\nstderr:\n{proc.stderr}"
    )


def test_lint_gate_actually_catches_unused_import(tmp_path):
    """负向验证：同一条命令遇到未用 import 必须红，否则这把锁是摆设。"""
    if not _ruff_available():
        pytest.skip("ruff 未安装，无法验证闸门有效性")

    bad = tmp_path / "draft_leftover.py"
    # 复刻 run #624 的两条 F401：未使用的 import json / from pathlib import Path
    bad.write_text("import json\nfrom pathlib import Path\n\nX = 1\n", encoding="utf-8")

    proc = _run_ruff(str(bad))
    assert proc.returncode != 0, (
        f"造出来的未用 import 没被拦住（退出码 {proc.returncode}），"
        f"说明 F 级闸门已经失效：\nstdout:\n{proc.stdout}\nstderr:\n{proc.stderr}"
    )
    assert "F401" in proc.stdout, f"拦下了别的规则而不是 F401：\n{proc.stdout}"
