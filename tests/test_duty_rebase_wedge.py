"""duty 提交链撞车时必须自愈，且绝不能吃掉样本（2026-12-08，issue #41 根因）。

派单信号是「逐时快照已 26.0h 未入库 → 查 duty 的 commit_push 与远端权限」。
真因既不在网络也不在权限，在本机这段提交链的自锁回路。三步闭环，全部是
duty.log 与生产仓库 reflog 的实录：

① `scripts/fetch_djyy_ssr.py` 同时写 `data/djyy_matches.json` 与
   `data/djyy_snapshot_status.json`，而 duty 的提交名单里只有前者（1570 行前）——
   状态文件因此永远是个工作区脏文件，每轮被 `pull --rebase --autostash` 存取搬运，
   而 CI 的 daily-forecast 每几小时就在重写同一个文件（`git add data/ web/`）。
② pop 回来必然撞车。旧 `fix_conflicts()` 对**所有**未合并文件一律「取新生成侧」
   再 `git commit`，把 duty 根本不拥有、而且更旧的一份状态文件做成了 main 上的
   提交 `2b268b40a`。
③ 此后 CI 每写一次那个文件，`git pull --rebase` 就得重放 `2b268b40a` 一次、
   撞一次车；`commit_push()` 撞车后无条件 `git rebase --abort`，而 abort 退的是
   **那个陈旧 rebase 目录**记的 orig-head（不是本轮刚提交的位置）→ main 被硬退回，
   本轮的快照连提交带工作区文件一起蒸发。

生产仓库 reflog（12-08 00:05，社区 + 策略两份当日快照就是这么没的）：

    5abd9d32d main@{00:05:21+08:00}: commit: duty: njstats 每日快照（站点赔率/…）
    2b268b40a main@{00:05:26+08:00}: rebase (abort): returning to refs/heads/main

duty.log 里对应的形状（每轮三行 abort + 一行 push 失败，12-07 19:36 连刷到 12-08 00:07）：

    12-08 00:05:26 pull 冲突，已 abort: fatal: It seems that there is already a rebase-merge directory, and（本地提交待下一轮重放）
    12-08 00:05:35 pull 冲突，已 abort: error: could not apply 2b268b40a... duty: state 并发写冲突自愈（取新生成侧）（本地提交待下一轮重放）
    12-08 00:05:48 push 失败（3 次重试）: duty: njstats 每日快照（站点赔率/服务端真值/社区倾向/回测策略）

全部用真 git 跑（临时裸库当 origin + 真 clone + 真 pull/rebase/push）：这三步
都是 git 的语义，读源码读不出来 —— 把 abort 加进 commit_push 的那一轮正是以为
「退回起点」退的是自己刚提交的起点。
"""
from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
STATE = "data/state/challenge_state.json"
SNAP = "data/state/njstats/community/2026-12-08.json"
DJYY = "data/djyy_matches.json"
CAR = "data/djyy_snapshot_status.json"
# 别人（CI）在写、duty 提交名单里没有的文件：撞车时 duty 不许替它定版本
FOREIGN = "data/state/football_data_baselines.json"


def _load_duty():
    spec = importlib.util.spec_from_file_location(
        "njstats_duty_rebase_wedge", ROOT / "scripts" / "njstats_duty.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


duty = _load_duty()


def _bash() -> str | None:
    """Windows runner 上 `bash` 会命中没有发行版的 WSL 壳，必须指到真正的 Git Bash。

    与 tests/test_duty_main_watch.py 同一套约定：拿不到真 bash 就整份跳过，
    而不是在 Windows 上报出一堆假的 git 失败。
    """
    if os.name != "nt":
        return "bash"
    candidates = []
    git = shutil.which("git")
    if git:
        candidates.append(str(Path(git).resolve().parent.parent / "bin" / "bash.exe"))
    for base in (os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)")):
        if base:
            candidates.append(str(Path(base) / "Git" / "bin" / "bash.exe"))
    return next((c for c in candidates if Path(c).exists()), None)


BASH = _bash()
pytestmark = pytest.mark.skipif(BASH is None, reason="需要 Git Bash / POSIX bash")


def _sh(cwd: Path, cmd: str) -> subprocess.CompletedProcess:
    return subprocess.run([BASH, "-c", cmd], cwd=str(cwd), capture_output=True,
                          text=True, timeout=180, encoding="utf-8", errors="replace",
                          check=False)


def _must(cwd: Path, cmd: str) -> str:
    p = _sh(cwd, cmd)
    assert p.returncode == 0, f"{cmd} 失败 rc={p.returncode}\n{p.stdout}\n{p.stderr}"
    return p.stdout.strip()


@pytest.fixture
def rig(tmp_path, monkeypatch):
    """origin（裸库）+ duty 工作区 + CI 工作区；duty 模块的 sh 指到 duty 工作区。"""
    # 裸库用相对路径：Windows runner 上绝对路径带反斜杠，git 会当协议前缀解析。
    remote = tmp_path / "remote.git"
    _must(tmp_path, "git init -q --bare remote.git && "
                    "git -C remote.git symbolic-ref HEAD refs/heads/main")
    a = tmp_path / "duty"
    _must(tmp_path, "git init -q -b main duty")
    _must(a, "git config user.email bot@x && git config user.name bot")
    files = {STATE: '{"used":1,"records":[]}\n',
             SNAP: '{"snapshot_at":"2026-12-07 00:05:00"}\n',
             DJYY: '{"extracted_at":"2026-12-07T00:00:00Z"}\n',
             CAR: '{"at":"seed","source":"ci"}\n',
             FOREIGN: '{"seed":1}\n'}
    # 四份快照目录都要有内容：`git add -A -- <名单>` 里有个路径不存在会整体失败
    # （见 ci-sync.yml 里同一条注释），duty 的提交名单就一条都提交不上去。
    for d in duty.SNAPSHOT_PATHS:
        files.setdefault(d + "2026-12-07.json", '{"seed":"x"}\n')
    for rel, body in files.items():
        (a / rel).parent.mkdir(parents=True, exist_ok=True)
        (a / rel).write_text(body, encoding="utf-8")
    _must(a, 'git add -A && git commit -qm "daily: forecast" && '
             'git remote add origin "../remote.git" && git push -q origin main')
    ci = tmp_path / "ci"
    _must(tmp_path, 'git clone -q "remote.git" ci')
    _must(ci, "git config user.email ci@x && git config user.name ci")

    def sh(*args: str) -> subprocess.CompletedProcess:
        return subprocess.run(list(args), cwd=str(a), capture_output=True, text=True,
                              check=False, encoding="utf-8", errors="replace")

    logged: list[str] = []
    monkeypatch.setattr(duty, "ROOT", a)
    monkeypatch.setattr(duty, "sh", sh)
    monkeypatch.setattr(duty, "log", logged.append)
    monkeypatch.setattr(duty.time, "sleep", lambda s: None)
    return a, ci, remote, logged


def _ci_writes(ci: Path, rel: str, body: str, msg="daily: forecast") -> None:
    """CI 抢先改同一个文件并推上 main（daily-forecast 每几小时就这么干一次）。"""
    (ci / rel).parent.mkdir(parents=True, exist_ok=True)
    (ci / rel).write_text(body, encoding="utf-8")
    _must(ci, f"git add -A && git commit -qm '{msg}' && git push -q origin main")


def _remote_has(remote: Path, rel: str, needle: str) -> bool:
    """裸库里没有 remote-tracking ref，直接读它自己的 main。"""
    p = _sh(remote, f"git show main:{rel}")
    return p.returncode == 0 and needle in p.stdout


# ------------------------------------------------- ①②③ 全链路：卡死必须自愈

def test_poison_commit_blocked_chain_resumes_and_snapshot_lands(rig):
    """#41 现场：main 上已有一条「取新生成侧」的本地提交，CI 又改了同一个文件。

    这就是本机 12-07 10:05 之后到 12-08 08:00 的形状，旧代码在这里连撞 26 小时。
    修好之后 commit_push 必须自己把它解决/重放完并把当日快照推上 origin，不等人工。
    """
    a, ci, remote, logged = rig
    (a / CAR).write_text('{"at":"local-older","source":"local"}\n', encoding="utf-8")
    _must(a, "git add -A && git commit -qm 'duty: state 并发写冲突自愈（取新生成侧）'")
    _ci_writes(ci, CAR, '{"at":"ci-newer","source":"ci"}\n')

    (a / SNAP).write_text('{"snapshot_at":"2026-12-08 00:05:00"}\n', encoding="utf-8")
    assert duty.commit_push(duty.SNAPSHOT_PATHS, "duty: njstats 每日快照") is True, \
        f"提交链必须自愈，实际日志：{' | '.join(logged)}"

    assert _remote_has(remote, SNAP, "2026-12-08"), "当日社区快照没进仓 —— 样本又只活在笔记本上"
    assert duty.rebase_state() is None, "留下了 rebase 中间态，下一轮开头直接瘫"
    assert duty.unmerged() == []
    assert duty.sh("git", "status", "--porcelain").stdout.strip() == "", \
        "工作区还带着脏文件，等于给下一轮埋同一个雷"


def test_duty_never_versions_a_foreign_file(rig):
    """名单外的文件（CI 在写）撞车时取上游那一份，不许替别人定版本。

    ②的根：旧实现把 stash 侧无条件盖上 main，造出了那条重放不上的提交。
    """
    a, ci, remote, logged = rig
    (a / FOREIGN).write_text('{"seed":"local-stale"}\n', encoding="utf-8")
    _must(a, "git add -A && git commit -qm 'duty: 顺手提交了别人的状态文件'")
    _ci_writes(ci, FOREIGN, '{"seed":"ci-wins"}\n')
    (a / SNAP).write_text('{"snapshot_at":"本轮快照"}\n', encoding="utf-8")

    assert duty.commit_push(duty.SNAPSHOT_PATHS, "duty: 快照") is True, \
        f"名单外冲突不该卡住提交链，实际日志：{' | '.join(logged)}"
    assert "只动 duty 不拥有的文件" in " | ".join(logged), logged
    assert _remote_has(remote, FOREIGN, "ci-wins"), "duty 把 CI 那份覆盖掉了"


def test_djyy_status_file_leaves_no_dirty_worktree(rig):
    """①的源头：抓取写的第二个文件必须跟着本体一起进提交名单。

    `fetch_djyy_ssr.py` 成败都写 djyy_snapshot_status.json。它不在名单里 = duty
    每轮抓完都留一个脏文件在 main 上，下一句 pull 就得搬一次 autostash。
    """
    a, _, _, _ = rig
    (a / DJYY).write_text('{"extracted_at":"2026-12-08T00:00:00Z"}\n', encoding="utf-8")
    (a / CAR).write_text('{"at":"local","source":"local"}\n', encoding="utf-8")

    assert duty.commit_push(duty.DJYY_PATHS, "duty: DJYY 快照（本机住宅网络抓取）") is True
    assert duty.sh("git", "status", "--short", "--", CAR).stdout.strip() == "", \
        "状态文件还在工作区里当脏文件"
    for p in (DJYY, CAR):
        assert p in duty.DUTY_COMMIT_PREFIXES, f"{p} 没进 duty 的拥有名单"


# ---------------------------------------------------------- ③ 残骸不许退 main

def test_clearing_orphan_rebase_does_not_rewind_main(rig):
    """残骸只能 --quit 清；--abort 会把本轮刚提交的快照连文件一起退掉。

    钉住 12-08 00:05 那一下：main 从 5abd9d32d 被退回 2b268b40a。
    """
    a, ci, _, _ = rig
    (a / CAR).write_text('{"at":"l","source":"local"}\n', encoding="utf-8")
    _must(a, "git add -A && git commit -qm 'duty: 自愈'")
    _ci_writes(ci, CAR, '{"at":"ci","source":"ci"}\n')
    duty.sh("git", "pull", "--rebase", "--autostash", "origin", "main")
    assert duty.rebase_state() is not None, "前置条件：仓库要停在 rebase 中间"
    # ensure_on_main 当年的动作：只挪 HEAD、不管状态目录 → 残骸
    _must(a, "git checkout -f -q main")

    (a / SNAP).write_text('{"snapshot_at":"12-08 第二轮"}\n', encoding="utf-8")
    _must(a, "git add -A && git commit -qm 'duty: njstats 每日快照'")
    snap = duty.sh("git", "rev-parse", "main").stdout.strip()

    assert duty.clear_orphan_rebase() in ("quit", "abort")
    assert duty.rebase_state() is None
    assert duty.sh("git", "rev-parse", "main").stdout.strip() == snap, \
        "清残骸把 main 退回了旧位置，刚提交的快照会被吃掉"
    assert (a / SNAP).exists(), "工作区的当日快照文件被一起删了"


def test_sample_survives_a_full_round_of_conflict_and_orphan(rig):
    """端到端：撞车 + 残骸同时在场，本轮的快照文件必须既在 main 上也在 origin 上。

    这是 #41 的真实叠加形状（上一轮的残骸 + 这一轮 CI 抢先改同一份快照）。
    旧代码的结果是快照提交被 abort 吃掉、日志只留一行 push 失败。
    """
    a, ci, remote, logged = rig
    (a / CAR).write_text('{"at":"l","source":"local"}\n', encoding="utf-8")
    _must(a, "git add -A && git commit -qm 'duty: 自愈'")
    _ci_writes(ci, CAR, '{"at":"ci","source":"ci"}\n')
    duty.sh("git", "pull", "--rebase", "--autostash", "origin", "main")
    _must(a, "git checkout -f -q main")          # 残骸留下

    _ci_writes(ci, SNAP, '{"snapshot_at":"ci 也写了这一天"}\n', msg="ci-sync")
    (a / SNAP).write_text('{"snapshot_at":"本机 12-08 08:05"}\n', encoding="utf-8")

    assert duty.commit_push(duty.SNAPSHOT_PATHS, "duty: njstats 每日快照") is True, \
        f"这一轮的快照必须交得出，实际日志：{' | '.join(logged)}"
    assert _remote_has(remote, SNAP, "本机 12-08 08:05"), "本机新生成的快照没进仓"
    body = duty.sh("git", "show", f"HEAD:{STATE}").stdout
    assert json.loads(body)["records"] == [], "顺手改动了注单状态"


# -------------------------------------------- 名单内并集合并与判据不能被弄丢

def test_duty_owned_state_conflict_still_union_merged(rig):
    """回归保护：新逻辑不能把「不丢对侧注单」那条 2026-11 立下的规矩弄丢。"""
    a, ci, remote, logged = rig
    (a / STATE).write_text(json.dumps({"used": 3, "week": "2026-49",
                                       "records": [{"match": "A", "pick": "主胜"}]}) + "\n",
                           encoding="utf-8")
    _must(a, "git add -A && git commit -qm 'duty: challenge state 更新'")
    (a / STATE).write_text(json.dumps({"used": 4, "week": "2026-49",
                                       "records": [{"match": "B", "pick": "客胜"}]}) + "\n",
                           encoding="utf-8")
    _ci_writes(ci, STATE, json.dumps({"used": 9, "week": "2026-49",
                                      "records": [{"match": "C", "pick": "平"}]}) + "\n",
               msg="challenge: CI 状态回仓")

    assert duty.commit_push(duty.STATE_PATHS, "duty: challenge state 更新") is True, \
        f"名单内撞车也要把链走通，实际日志：{' | '.join(logged)}"
    body = json.loads(_sh(remote, "git show main:" + STATE).stdout)
    assert {r["match"] for r in body["records"]} >= {"A", "C"}, body
    assert body["used"] == 9
    assert duty.rebase_state() is None


def test_human_commit_is_never_dropped(rig):
    """别人在这台机器上的提交，撞车了也只能留在原地等人，不许 --skip。

    skip 那条捷径只针对 duty 自己写歪的提交（subject 前缀 + 通体名单外文件），
    否则一次误 skip 就是丢掉同事的工作。
    """
    a, ci, remote, logged = rig
    (a / FOREIGN).write_text('{"seed":"human"}\n', encoding="utf-8")
    _must(a, "git config user.email me@x && git config user.name me "
             "&& git commit -qam 'fix: 同事顺手改了同一个文件'")
    _ci_writes(ci, FOREIGN, '{"seed":"ci-wins"}\n')
    (a / SNAP).write_text('{"snapshot_at":"本轮"}\n', encoding="utf-8")

    assert duty.commit_push(duty.SNAPSHOT_PATHS, "duty: 快照") is False
    joined = " | ".join(logged)
    assert "丢掉重放不上的陈旧提交" not in joined, f"同事的提交被 duty skip 掉了：{joined}"
    assert "需人工判断" in joined, f"必须留一行叫人的字，实际：{joined}"
    tip = _sh(a, "git log --format=%s -6").stdout
    assert "fix: 同事顺手改了同一个文件" in tip, f"本地提交不见了：{tip}"
    assert duty.rebase_state() is None, "让仓库停在 rebase 中间态，下一轮照样瘫"
    assert (a / FOREIGN).exists()


def test_mixed_commit_versions_only_its_own_paths(rig):
    """同一个提交里既有 duty 的快照又有 CI 的 side-car：各按归属取，不能一刀切。"""
    a, ci, remote, logged = rig
    (a / SNAP).write_text('{"snapshot_at":"本机新的"}\n', encoding="utf-8")
    (a / CAR).write_text(json.dumps({"at": "old", "at_epoch": 10, "source": "local"}) + "\n",
                         encoding="utf-8")
    _must(a, "git add -A && git commit -qm 'duty: 混着提交'")
    _ci_writes(ci, SNAP, '{"snapshot_at":"CI 的"}\n')
    _ci_writes(ci, CAR, json.dumps({"at": "new", "at_epoch": 999, "source": "ci"}) + "\n")
    (a / "data/state/njstats/site_odds/2026-12-06.json").write_text('{"next":1}\n',
                                                                    encoding="utf-8")

    assert duty.commit_push(duty.SNAPSHOT_PATHS, "duty: 快照") is True, logged
    assert _remote_has(remote, SNAP, "本机新的"), "duty 自己的快照被上游盖掉了"
    assert _remote_has(remote, CAR, '"at_epoch": 999'), "CI 更新的 side-car 被本机旧数据盖掉了"


def test_shared_sidecar_resolves_to_the_newer_write(rig):
    """两边都在写的 side-car 没有「谁是权威」，只有「谁更晚」——按 at_epoch 取新的。

    按归属一律取本机侧会把 CI 更晚那一份盖掉，health-check 读到的状态时间倒退，
    「快照通道双断」就永远判不出来。
    """
    a, ci, remote, logged = rig
    mine = json.dumps({"at": "local", "at_epoch": 100, "ok": True, "source": "local"})
    theirs = json.dumps({"at": "ci", "at_epoch": 999999, "ok": True, "source": "ci"})
    (a / CAR).write_text(mine + "\n", encoding="utf-8")
    _must(a, "git add -A && git commit -qm 'duty: DJYY 快照（本机住宅网络抓取）'")
    _ci_writes(ci, CAR, theirs + "\n")
    (a / SNAP).write_text('{"snapshot_at":"本轮"}\n', encoding="utf-8")

    assert duty.commit_push(duty.SNAPSHOT_PATHS, "duty: 快照") is True, logged
    body = json.loads(_sh(remote, f"git show main:{CAR}").stdout)
    assert body["at_epoch"] == 999999, f"CI 更晚那一份被本机旧数据盖掉了：{body}"
    assert "取更新的一份" in " | ".join(logged), logged


def test_lossy_union_never_overwrites_the_ledger(rig):
    """并集只认 dict 形状的注单；对不上形状时绝不用「合并结果」覆盖账本。

    账本少一条注单比撞车解不开更糟 —— 这条钉住 _resolve_side 里的规模自检。
    """
    a, ci, remote, logged = rig
    thin = json.dumps({"used": 1, "week": "2026-49", "records": [{"match": "X", "pick": "主胜"}]})
    odd = json.dumps({"used": 5, "week": "2026-49", "records": ["旧形状的字符串注单", "另一条"]})
    (a / STATE).write_text(odd + "\n", encoding="utf-8")
    _must(a, "git add -A && git commit -qm 'duty: challenge state 更新'")
    _ci_writes(ci, STATE, thin + "\n", msg="challenge: CI 状态回仓")
    (a / SNAP).write_text('{"snapshot_at":"本轮"}\n', encoding="utf-8")

    duty.commit_push(duty.SNAPSHOT_PATHS, "duty: 快照")
    joined = " | ".join(logged)
    assert "请人工核对注单是否漏记" in joined, f"并集规模异常必须留字，实际：{joined}"
    body = json.loads(_sh(remote, f"git show main:{STATE}").stdout)
    assert body["used"] == 5, f"本机那一份被合并结果抹掉了：{body}"


def test_network_failure_is_still_not_reported_as_conflict(rig):
    """判据不能松：远端不可达仍然要写「pull 失败（未进入 rebase）」，别混成冲突。"""
    a, _, _, logged = rig
    _must(a, "git remote set-url origin /nonexistent/repo.git")
    (a / SNAP).write_text('{"snapshot_at":"x"}\n', encoding="utf-8")

    assert duty.commit_push(duty.SNAPSHOT_PATHS, "duty: 快照") is False
    joined = " | ".join(logged)
    assert "pull 失败（未进入 rebase）" in joined, joined
    assert "pull 冲突" not in joined, joined
    assert duty.rebase_state() is None


def test_unpushed_backlog_is_named_in_the_failure_line(rig):
    """push 失败那行必须写出积压了多少个提交、最久多久。

    #41 里 12-07 10:05 到 16:00 之间日志只有三行 abort，看不出样本在积压；
    26h 之后才由 snapshot_not_committed 兜住。失败行自己得报出规模。
    """
    a, _, _, logged = rig
    (a / "data/state/njstats/site_odds/2026-12-06.json").write_text('{"a":1}\n', encoding="utf-8")
    _must(a, "git add -A && git commit -qm 'duty: 第一轮快照'")
    (a / DJYY).write_text('{"extracted_at":"b"}\n', encoding="utf-8")
    _must(a, "git add -A && git commit -qm 'duty: 第二轮快照'")
    _must(a, "git remote set-url origin /nonexistent/repo.git")
    (a / SNAP).write_text('{"snapshot_at":"这一轮还没提交"}\n', encoding="utf-8")

    assert duty.commit_push(duty.SNAPSHOT_PATHS, "duty: 快照") is False
    joined = " | ".join(logged)
    assert "push 失败（3 次重试）" in joined, joined
    assert "积压 3 个未推提交" in joined, f"失败行没报出积压规模：{joined}"
