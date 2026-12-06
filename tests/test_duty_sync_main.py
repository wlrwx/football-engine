"""duty 每轮开头与 origin/main 的同步：失败要留字，并把「本机看不见」交给摘要（#39）。

钉的真缺陷：`main()` 里那句 `git pull --rebase --autostash origin main` 把返回值丢了。
2026-12-06 22:05 之后这台机器的 fetch 一次都没成过（本机 refs/remotes/origin/main 停在
74792a857，FETCH_HEAD 空文件），而 4dd30ea9「daily: forecast 2026-12-07」早在 01:37 就在
远端 main 上。duty.log 里除了 00:05 那三轮 commit_push 的 pull 失败之外一行都没有，
摘要于是拿「工作区没有当天产物」断言「CI 回仓被拦」，自动派单机建了 issue #39。

这里不 mock git：临时 bare 仓 + 真 clone + 真提交真 pull，断言的是**工作区文件的真实
内容**、duty.log 的**真实行**，以及这行能不能被 ops_digest 的错误规则认成 git 故障。
"""
from __future__ import annotations

import importlib.util
import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


def _load(name: str, file: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / file)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


duty = _load("njstats_duty_sync", "scripts/njstats_duty.py")
ops = _load("ops_digest_sync", "scripts/ops_digest.py")


def _git(cwd: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=str(cwd), capture_output=True,
                          text=True, check=False, encoding="utf-8", errors="replace")


def _git_ok(cwd: Path, *args: str) -> str:
    p = _git(cwd, *args)
    assert p.returncode == 0, f"git {' '.join(args)}: {p.stdout}{p.stderr}"
    return p.stdout


@pytest.fixture
def clone(tmp_path, monkeypatch):
    """一对真仓库：remote.git(bare) + work(duty 的工作副本)，main 上已有 1 个提交。"""
    remote = tmp_path / "remote.git"
    remote.mkdir()
    _git_ok(remote, "init", "--bare", "--initial-branch=main")
    _git_ok(tmp_path, "clone", str(remote), "work")
    work = tmp_path / "work"
    _git_ok(work, "config", "user.name", "duty")
    _git_ok(work, "config", "user.email", "duty@example.invalid")
    day = work / "data" / "daily" / "2026-12-06"
    day.mkdir(parents=True)
    (day / "predictions.json").write_text('{"n": 1}', encoding="utf-8")
    _git_ok(work, "add", "-A")
    _git_ok(work, "commit", "-m", "daily: forecast 2026-12-06")
    _git_ok(work, "push", "-q", "origin", "main")
    # CI 的提交：另一个克隆往 main 推当天的两个产物（远端形状与 4dd30ea9 一致）
    _git_ok(tmp_path, "clone", str(remote), "other")
    other = tmp_path / "other"
    _git_ok(other, "config", "user.name", "github-actions[bot]")
    _git_ok(other, "config", "user.email", "github-actions[bot]@users.noreply.github.com")
    new_day = other / "data" / "daily" / "2026-12-07"
    new_day.mkdir(parents=True)
    (new_day / "predictions.json").write_text('{"n": 11}', encoding="utf-8")
    (new_day / "import_manifest.json").write_text('{"ok": true}', encoding="utf-8")
    _git_ok(other, "add", "-A")
    _git_ok(other, "commit", "-m", "daily: forecast 2026-12-07")
    _git_ok(other, "push", "-q", "origin", "main")

    logs_dir = tmp_path / ".football-engine"
    logs_dir.mkdir()
    log_file = logs_dir / "duty.log"
    monkeypatch.setattr(duty, "ROOT", work)      # sh() 的 cwd
    monkeypatch.setattr(duty, "LOG", log_file)   # log() 的落盘位置
    return {"work": work, "remote": remote, "log": log_file, "tmp": tmp_path}


def _duty_products(work: Path, day: str) -> dict:
    """按摘要的口径看本地产物在不在——同步成功与否的最终判据就是它。"""
    return ops.daily_products(work / "data" / "daily" / day, day, day)


def test_sync_main_actually_pulls_the_new_day_products_into_the_tree(clone):
    """绿路径：同步成功 → 工作区真的有当天产物，摘要那侧就是 overlap 而不是洞。"""
    work = clone["work"]
    assert _duty_products(work, "2026-12-07")["predictions"] is False   # 同步前本地确实没有
    assert duty.sync_main() is True
    d = _duty_products(work, "2026-12-07")
    assert d["predictions"] is True and d["manifest"] is True, d
    assert (work / "data" / "daily" / "2026-12-07" / "predictions.json").read_text(
        encoding="utf-8") == '{"n": 11}'
    assert ops.coverage_state(d) == "overlap"
    assert not clone["log"].exists() or clone["log"].read_text(encoding="utf-8") == ""


def test_sync_main_failure_leaves_one_loud_line_and_says_nothings_landed(clone):
    """#39 的形状：远端有、本机取不到 → 必须返回 False 并在 duty.log 留一行原因。"""
    work, log_file = clone["work"], clone["log"]
    _git_ok(work, "remote", "set-url", "origin", str(clone["tmp"] / "gone.git"))
    before = _git_ok(work, "rev-parse", "origin/main").strip()

    assert duty.sync_main() is False

    text = log_file.read_text(encoding="utf-8")
    lines = [l for l in text.splitlines() if l.strip()]
    assert len(lines) == 1, lines
    assert re.match(r"^\d\d-\d\d \d\d:\d\d:\d\d ", lines[0]), lines[0]   # duty.log 的行格式
    assert "pull 失败" in lines[0]
    assert "回仓被拦" in lines[0] and "看不见" in lines[0], lines[0]
    # 取不到就是取不到：本地产物仍缺，而这正是摘要不能喊「回仓被拦」的那个输入
    assert _duty_products(work, "2026-12-07")["predictions"] is False
    assert _git_ok(work, "rev-parse", "origin/main").strip() == before
    assert not (work / ".git" / "rebase-merge").exists()
    assert not (work / ".git" / "rebase-apply").exists()


def test_the_failure_line_is_classified_as_git_not_credentials(clone):
    """留的字必须被摘要的错误规则数到，否则 error_git 仍是瞎的（11-13 那次归错成 token）。

    同时钉住「留的是 git 那行真因、不是它后面那句通用提示」：本机 launchd 是 C locale、
    人在终端前是 zh_CN，两种下都不能把病因写成一句正确的废话。
    """
    work, log_file = clone["work"], clone["log"]
    bad = str(clone["tmp"] / "gone.git")
    _git_ok(work, "remote", "set-url", "origin", bad)
    assert duty.sync_main() is False
    line = log_file.read_text(encoding="utf-8").splitlines()[0]
    truth = _git(work, "pull", "--rebase", "--autostash", "origin", "main")
    assert truth.returncode != 0, truth.stdout + truth.stderr
    assert bad in line, (line, truth.stderr)     # git 指的是哪个 remote，一眼可见
    assert "Please make sure you have the correct access rights" not in line, line
    assert "请确认您有正确的访问权限" not in line, line
    rows = ops.recent(ops.parse_log(line), datetime.now(ops.BJT))
    codes = {c for c, _pat, _act in ops.ERROR_RULES if any(re.search(_pat, b) for _k, b in rows)}
    assert codes == {"git"}, f"pull 失败被归成 {codes}——人会去查一条没坏的 token"


def test_a_failed_round_does_not_wedge_the_next_one(clone):
    """链路通了就照常同步：一轮失败不能把这台机器永久钉在旧 main 上。"""
    work = clone["work"]
    _git_ok(work, "remote", "set-url", "origin", str(clone["tmp"] / "gone.git"))
    assert duty.sync_main() is False
    _git_ok(work, "remote", "set-url", "origin", str(clone["remote"]))
    assert duty.sync_main() is True
    assert _duty_products(work, "2026-12-07")["predictions"] is True


def test_git_reason_keeps_the_cause_under_both_git_locales():
    """同一句 pull 失败，launchd（C locale）与人在终端前（zh_CN）写法不同。

    只认 `fatal:`/`error:` 前缀时，中文输出会掉进「取最后一行」的兜底，
    留进 duty.log 的反倒成了那句通用提示——病被藏回去了。
    """
    en = ("fatal: '/x/gone.git' does not appear to be a git repository\n"
          "fatal: Could not read from remote repository.\n\n"
          "Please make sure you have the correct access rights\nand the repository exists.\n")
    zh = ("致命错误：'/x/gone.git' does not appear to be a git repository\n"
          "致命错误：无法读取远程仓库。\n\n"
          "请确认您有正确的访问权限并且仓库存在。\n")
    for text in (en, zh):
        got = duty._git_reason(text)
        assert "does not appear to be a git repository" in got, got
        assert "access rights" not in got and "请确认" not in got, got
    assert duty._git_reason("") == "无输出"
