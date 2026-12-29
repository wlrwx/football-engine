"""本机 Cindy 自动化脚本（前置钩子 / 历史清理）纳入版本控制后的行为测试。

这些 `.mjs` 由本机 Cindy 定时任务直接执行（AGENTS.md 的调度现状一节），
仓库里必须留着它们的副本：换机、重装或误删都会让整条值班链当场断掉。
CI 上没有那台机器，所以这里只锁三种**跑得出结果**的行为：

1. 语法有效（`node --check`）——钩子坏一个字符就整轮静默跳过，比红更难发现；
2. 前置闸门在「读不到 gh」时必须 `exit 2` 跳过本轮、并且**不**打 `CINDY_PRECHECK_OK`
   （不烧 token，但也不把读不到 GitHub 说成「一切正常」）；
   值守钩子在「跑不了 njstats_duty.py」时必须 `exit 0` 唤醒模型（宁可多喊一声，
   不能把值班静默掉）。两者都用「脚本里写死的本机路径不存在」这一事实触发，
   在值守机上自动跳过——那台机器上真跑会打真 GitHub、真跑 duty，绝不能在测试里发生；
3. 历史清理脚本在临时库副本上必须按 `cindy-script/1` 协议只发一帧 `complete`
   （Cindy 的 script 模式收不到 complete 帧会把整轮判失败），`--db` 要真的生效、
   `--dry-run` 要真的不写，并且把「运行中」的那轮排除在清理量之外。
"""

from __future__ import annotations

import json
import re
import shutil
import sqlite3
import subprocess
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
HOOK_DIR = ROOT / "scripts" / "schedule-checks"
PRUNE = ROOT / "scripts" / "maintenance" / "prune-cindy-history.mjs"
FE_HOME = Path.home() / ".football-engine"
REPORT = FE_HOME / "cindy_history_prune_report.json"

NODE = shutil.which("node")
needs_node = pytest.mark.skipif(not NODE, reason="钩子是 .mjs，CI 上没有 node 就没法验")
# 清理脚本走的是写死的 /usr/bin/sqlite3（不是 PATH 上的 sqlite3），
# 所以跳过条件必须照它真正依赖的那个路径判——windows runner 上 PATH 里可能什么都有，
# 但 /usr/bin/sqlite3 照样不存在，那时脚本只会 ENOENT，测不出清理逻辑。
needs_sqlite = pytest.mark.skipif(
    not Path("/usr/bin/sqlite3").exists(), reason="prune-cindy-history.mjs 写死用 /usr/bin/sqlite3"
)

# 脚本 ↔ 自动化对照（docs/DUTY_RUNBOOK.md 的调度表里是同一批；这里锁「文件在不在」）
HOOK_SCRIPTS = [
    HOOK_DIR / "football-engine-duty.mjs",
    HOOK_DIR / "football-engine-ci.mjs",
    HOOK_DIR / "football-engine.mjs",
    PRUNE,
]

SCHEMA = """
create table schedules (id text, session_id text, target_session_id text);
create table sessions (id text primary key, source text, created_at integer);
create table messages (id text primary key, session_id text);
create table session_pr_refs (session_id text);
create table schedule_session_latest_runs (session_id text);
create table schedule_runs (id integer primary key, fired_at integer, status text, session_id text);
"""


def _const(script: Path, name: str) -> str:
    """取脚本里写死的那个常量，避免测试与本文件之外的第二份路径各说各话。"""
    text = script.read_text(encoding="utf-8")
    m = re.search(rf'^const {name} = "([^"]+)"', text, re.M)
    assert m, f"{script.name} 里找不到常量 {name}"
    return m.group(1)


@needs_node
@pytest.mark.parametrize("script", HOOK_SCRIPTS, ids=lambda p: p.name)
def test_hook_scripts_parse_as_valid_javascript(script: Path):
    assert script.exists(), f"{script.name} 不在仓库里：本机的定时任务没有可执行副本"
    res = subprocess.run([NODE, "--check", str(script)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert res.returncode == 0, f"node --check 失败：{res.stderr.strip()[:500]}"


@needs_node
@pytest.mark.parametrize(
    "script",
    [HOOK_DIR / "football-engine-ci.mjs", HOOK_DIR / "football-engine.mjs"],
    ids=["ci-gate", "scout-gate"],
)
def test_gate_hook_skips_the_round_instead_of_burning_tokens_when_github_is_unreadable(script: Path):
    """闸门读不到 gh：exit 2 跳过本轮，但不打 CINDY_PRECHECK_OK。

    两者是刻意的两种形状：exit 2 让本轮不烧 token，不打 OK 帧才让「读不到 GitHub」
    在宿主侧留下痕迹（见脚本里的 skipNotReady）。
    """
    gh_bin = _const(script, "GH")
    if Path(gh_bin).exists():
        pytest.skip(f"{gh_bin} 在这台机器上是真的，测试会打真 GitHub，留给值守机自己跑")
    res = subprocess.run([NODE, str(script)], capture_output=True, text=True, encoding="utf-8", timeout=90)
    assert res.returncode == 2, f"应为 exit 2 跳过本轮，实得 {res.returncode}：{res.stdout[-400:]}"
    assert "CINDY_PRECHECK_OK" not in res.stdout, "读不到 GitHub 不能报 OK，否则断供会被静音"
    assert "not ready" in res.stderr, f"跳过原因要留在 stderr 里供宿主记录：{res.stderr[-300:]}"


@needs_node
def test_duty_hook_wakes_the_model_instead_of_going_silent_when_duty_cannot_run():
    """值守钩子跑不了 duty：必须 exit 0 唤醒分诊，并明确否认「本轮无事」。"""
    py = Path(_const(HOOK_DIR / "football-engine-duty.mjs", "REPO_DIR")) / ".venv" / "bin" / "python3"
    if py.exists():
        pytest.skip(f"{py} 在这台机器上是真的，测试会跑真 duty（打厂商 API、可能提交仓库）")
    res = subprocess.run([NODE, str(HOOK_DIR / "football-engine-duty.mjs")],
                         capture_output=True, text=True, encoding="utf-8", timeout=90)
    assert res.returncode == 0, f"duty 跑不起来时该唤醒模型（exit 0），实得 {res.returncode}"
    assert "CINDY_PRECHECK_OK" not in res.stdout, "duty 都没跑成，绝不能声明本轮无事"


def _seed_db(tmp_path: Path) -> Path:
    """一库假历史：2 条过期记录 + 1 条过期但仍在跑 + 1 条新记录；会话分过期/在用/非自动化。"""
    db = tmp_path / "cindy-fake.db"
    now_ms = int(time.time() * 1000)
    old = now_ms - 40 * 86_400_000
    con = sqlite3.connect(db)
    con.executescript(SCHEMA)
    con.executemany(
        "insert into sessions values (?,?,?)",
        [("s-old", "scheduler", old), ("s-running", "scheduler", old), ("s-user", "user", old)],
    )
    con.executemany(
        "insert into schedule_runs values (?,?,?,?)",
        [
            (1, old, "completed", "s-old"),      # 过期 → 该清
            (2, old, "failed", "s-old"),         # 过期 → 该清
            (3, old, "running", "s-running"),    # 过期但还在跑 → 豁免
            (4, now_ms, "completed", "s-user"),  # 没到期 → 保留
        ],
    )
    con.executemany(
        "insert into messages values (?,?)",
        [("m1", "s-old"), ("m2", "s-running"), ("m3", "s-user")],
    )
    con.commit()
    con.close()
    return db


def _run_prune(args: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run([NODE, str(PRUNE), *args], capture_output=True, text=True, encoding="utf-8", timeout=180)


def _rows(db: Path, table: str) -> int:
    con = sqlite3.connect(db)
    try:
        return int(con.execute(f"select count(*) from {table}").fetchone()[0])
    finally:
        con.close()


@needs_node
@needs_sqlite
@pytest.mark.parametrize("protocol", [True, False], ids=["script-mode", "plain-cli"])
def test_prune_reports_over_protocol_in_script_mode_and_never_writes_on_dry_run(tmp_path: Path, protocol: bool):
    """清理脚本：--protocol 只发一帧 complete / 普通 CLI 不打协议帧；--dry-run 一个字节都不写。"""
    db = _seed_db(tmp_path)
    args = ["--dry-run", "--skip-logs", "--db", str(db)] + (["--protocol"] if protocol else [])
    # 报告固定写 ~/.football-engine/cindy_history_prune_report.json：测试跑完原样还原，
    # 在 CI 上把目录建出来即可（脚本对不存在的目录会直接抛）。
    FE_HOME.mkdir(parents=True, exist_ok=True)
    saved = REPORT.read_bytes() if REPORT.exists() else None
    try:
        res = _run_prune(args)
    finally:
        if saved is None:
            REPORT.unlink(missing_ok=True)
        else:
            REPORT.write_bytes(saved)
    assert res.returncode == 0, f"dry-run 应当正常结束：{res.stderr[-500:]}"
    frames = [line for line in res.stdout.splitlines() if line.strip()]
    if protocol:
        assert len(frames) == 1, f"script 模式 stdout 只该有一帧协议帧，实得：{frames}"
        frame = json.loads(frames[0])
        assert frame["protocol"] == "cindy-script/1" and frame["type"] == "complete"
        assert frame["ok"] is True and frame["data"]["dryRun"] is True
        assert "记录 2 条" in frame["summary"], f"清理量算错（运行中的那轮必须豁免）：{frame['summary']}"
        assert "会话 1 个" in frame["summary"], f"会话量算错（在用/非自动化的必须豁免）：{frame['summary']}"
    else:
        assert frames == [], f"普通 CLI 调用不该往 stdout 打协议帧：{frames}"
    assert _rows(db, "schedule_runs") == 4, "dry-run 居然写了库"
    assert _rows(db, "sessions") == 3, "dry-run 居然写了库"
    assert _rows(db, "messages") == 3, "dry-run 居然写了库"
