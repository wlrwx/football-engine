#!/usr/bin/env python3
"""确定性挑战值守（零模型版）——launchd 每小时 :05/:35 触发。

流程：cookie→mint JWT→（变化时）推 GitHub secret→跑 challenge_hourly→state 冲突自愈→commit/push。
退出码：0 正常（含网络异常跳过，日志会写明）；20 需人工登录（浏览器 session 死，
跑 scripts/njstats_seed_login.py 重新播种）。网络异常 ≠ 登录失效：2026-10-30~11-01 断网
42 小时里 81 轮全被报成「需人工登录」，把人和自动化都带偏。
依赖：~/.football-engine/njstats_session.json（由 seed_login 播种）、pynacl、requests。
状态文件：~/.football-engine/actions_last_run.json（0600）记 Actions 最近一次**成功读到**的
触发时间，用于该端点间歇读不到时给摘要与看门狗兜底（见 `_last_run_info`）。
"""
from __future__ import annotations

import base64
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))
import njstats_api_submit as api  # noqa: E402

HOME = Path.home()
SESS = HOME / ".football-engine" / "njstats_session.json"
JWT_FILE = HOME / ".football-engine" / "njstats_jwt"
LOG = HOME / ".football-engine" / "duty.log"
# 主动续期：距上次**成功**续期超过 12h 才续；未成功时最多每 6h 重试一次
# （别每轮烧 10s 起浏览器，也别让厂商 5xx 期间每小时起一次）。
SESSION_REFRESH_H = 12.0
SESSION_RETRY_GAP_H = 6.0
SESSION_REFRESH_MARKER = HOME / ".football-engine" / ".njstats_refresh_attempt"
SESSION_HEALTH = HOME / ".football-engine" / "njstats_session_health.json"
# 本地状态日备（2026-11-17）：只落同盘、绝不进仓/网络——目录里有凭据。
STATE_BACKUP_DIR = HOME / "Backups" / "football-engine"
STATE_BACKUP_MARKER = HOME / ".football-engine" / ".state_backup_date"
STATE_BACKUP_KEEP = 7
BASE = "https://www.njstats.cn"
REPO = "wlrwx/football-engine"
# GitHub Actions 里 Challenge (1x2) workflow 的数字 ID（gh api 可查）。
# 平台对公开仓库的定时任务限流严重（实测 24h 只跑 3/24 次），这个看门狗
# 在本机这一轮零提交、且 CI 已超 CI_STALE_H 小时没跑时补触发一轮。
CI_WORKFLOW_ID = 385270775
CI_STALE_H = 3.0
# daily-forecast 的看门狗（2026-10-23）：它负责生成当天预测，GitHub 限流会让
# 「今天还没跑过」变成挑战池匹配 0（10-23 01:30 实测匹配0/候选0）。
DAILY_WORKFLOW_ID = 316265897
DAILY_STALE_H = 4.0
DAILY_COOLDOWN_H = 2.0
# Actions 状态读取的韧性参数（2026-12-03：00:35→07:35 的 15 轮里 14 轮读不到且不留字，
# 看门狗与摘要同时瞎掉，当天预测空窗 8.5h）。共试 2 次（间隔 2s），daily 侧再退回 <26h 的
# 触发时间缓存；投注侧（Challenge）不吃缓存，见 `_ci_last_run_age_h`。
LAST_RUN_ATTEMPTS = 2
LAST_RUN_RETRY_PAUSE_S = 2.0
LAST_RUN_CACHE_MAX_H = 26.0
BJT = timezone(timedelta(hours=8))
# duty 自己拥有的落盘路径。分成两组是因为提交时机不同：state 在投完注就要推
# （CI 那边靠它去重），四类快照在所有采集步跑完后才齐。
# 只列这四个目录，不整目录 add——njstats/ 下还有别的脚本的产物，
# 让 duty 顺手提交它们等于替别人决定版本，会和 ci-sync 抢写。
STATE_PATHS = ["data/state/challenge_state.json"]
SNAPSHOT_PATHS = ["data/state/njstats/site_odds/",
                  "data/state/njstats/my_predictions/",
                  "data/state/njstats/community/",
                  "data/state/njstats/strategies/"]
# DJYY 快照必须由本机住宅网络抓（见 _maybe_djyy_snapshot 的归因）。
DJYY_PATH = "data/djyy_matches.json"
# 抓取状态文件：本机与 daily-forecast **都**在写它（at / source / base 三行每轮必变）。
# duty 不提交它，所以绝不让它留在工作区——见 _maybe_djyy_snapshot 里的清理。
DJYY_STATUS_PATH = "data/djyy_snapshot_status.json"
# duty 有权决定版本的路径 = 上面两组提交名单 + DJYY 快照本体。
# 冲突自愈只对这里面的文件「取新生成侧」，名单外的一律取上游（见 fix_conflicts）。
DJYY_PATHS = [DJYY_PATH, DJYY_STATUS_PATH]
DUTY_COMMIT_PREFIXES = tuple(STATE_PATHS) + tuple(SNAPSHOT_PATHS) + tuple(DJYY_PATHS)
# 本机与 CI 都在写、只有「谁更晚」没有「谁是权威」的 side-car：撞车按这个字段比时间。
DUTY_FRESHER_BY_FIELD = {DJYY_STATUS_PATH: "at_epoch"}
DJYY_MAX_AGE_H = 10.0
DJYY_ATTEMPT_GAP_H = 2.0
DJYY_MARKER = HOME / ".football-engine" / "djyy_last_attempt"
NET_STATE = HOME / ".football-engine" / "net_fail_state.json"
CHALLENGE_STATE = "data/state/challenge_state.json"
# 一次 pull 里最多替连续几个撞车提交收尾。正常是 1~3 个（state + 快照 + DJYY），
# 上限只是防止 git 卡在别的什么形状上时把这一轮跑成死循环。
REBASE_RESOLVE_MAX = 12
# main 写入者监督（见 watch_main_writes）：小号拿到 Write 之后，main 的作者不再是常量。
MAIN_WATCH = HOME / ".football-engine" / "main_watch.json"
MAIN_WATCH_SEED_DAYS = "90.days"
# GitHub 网页/API 执行 squash 合并时的 committer 身份。它不是「陌生人直推」，
# 而是有合并权的人（或 CI）通过 GitHub 完成的合并；小号对上游零写权限，做不到这件事。
GITHUB_MERGE_IDENTITIES = {"noreply@github.com"}
MINT_NET = "__net__"  # mint 因网络/SSL 拦截失败的哨兵（不是登录问题）
MINT_SERVER = "__server__"  # mint 因站点 5xx 失败的哨兵（厂商故障，也不是登录问题）
UPSTREAM_STATE = HOME / ".football-engine" / "upstream_fail_state.json"
PX = {"http": None, "https": None}  # 直连；显式 None 防环境代理回落
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126 Safari/537.36"


def log(msg: str) -> None:
    line = f"{time.strftime('%m-%d %H:%M:%S')} {msg}"
    print(line)
    try:
        if LOG.exists() and LOG.stat().st_size > 512_000:
            LOG.rename(LOG.with_suffix(".log.old"))
        with LOG.open("a") as f:
            f.write(line + "\n")
    except OSError:
        pass


def sh(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(args, cwd=ROOT, capture_output=True, text=True, check=False, encoding="utf-8", errors="replace")


def git_dir() -> Path:
    p = sh("git", "rev-parse", "--absolute-git-dir").stdout.strip()
    return Path(p) if p else ROOT / ".git"


def rebase_state() -> Path | None:
    """进行中的 rebase 状态目录（.git/rebase-merge 或 .git/rebase-apply），没有则 None。"""
    d = git_dir()
    for name in ("rebase-merge", "rebase-apply"):
        if (d / name).is_dir():
            return d / name
    return None


def rebase_file(name: str) -> str:
    """读 rebase 状态目录里的一个文件（orig-head / head-name / stopped-sha…）。"""
    st = rebase_state()
    if st is None:
        return ""
    try:
        return (st / name).read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def unmerged() -> list[str]:
    return sh("git", "diff", "--name-only", "--diff-filter=U").stdout.split()


def clear_orphan_rebase() -> str:
    """清掉 rebase 中间态，且**绝不**把 main 退回到比它更新的位置之前。

    返回 none（没中间态）/ abort / quit / fail。

    两种状态必须分开对待，混起来就是 #41 那 26 小时：

    · **真在重放中** —— HEAD 分离，或指向的不是这个 rebase 的目标分支。
      这时 `rebase --abort` 退回的是本轮自己刚记下的起点，退不掉任何东西。
    · **残骸** —— HEAD 已经回到目标分支上（12-07 22:35 那句
      `checkout: moving from c3eb92d62 to main` 就是 ensure_on_main 切的），
      没人还在跑它，只有状态目录留着。这时 abort 会把分支硬退回到
      `.git/rebase-merge/orig-head` 那份**旧**位置，连带删掉本轮刚提交、
      还没推上去的快照。12-08 00:05 实测就是这么蒸发了一整天的社区/策略快照
      （reflog：`5abd9d32d main@{00:05:21}: commit: duty: njstats 每日快照` →
      `2b268b40a main@{00:05:26}: rebase (abort): returning to refs/heads/main`，
      而 data/state/njstats/community/2026-12-08.json 从此在盘上和仓里一起消失）。
      `--quit` 只删状态目录、不动任何 ref，是这里唯一安全的清法。
    """
    st = rebase_state()
    if st is None:
        return "none"
    branch = sh("git", "branch", "--show-current").stdout.strip()
    head_name = rebase_file("head-name")
    if not branch or (head_name and head_name != f"refs/heads/{branch}"):
        if sh("git", "rebase", "--abort").returncode == 0:
            return "abort"
    return "quit" if sh("git", "rebase", "--quit").returncode == 0 else "fail"


def _rebase_stopped_sha() -> str:
    """正在重放的那个提交的 sha。读不到返回空串（= 未知，调用方不许猜方向）。"""
    return rebase_file("stopped-sha") or rebase_file("orig-head")


def _commit_paths(sha: str) -> list[str]:
    """某个提交改了哪些路径。读不到返回空列表（= 未知，调用方按保守处理）。"""
    if not sha:
        return []
    p = sh("git", "show", "--format=", "--name-only", "--no-renames", sha)
    if p.returncode != 0:
        return []
    return [l.strip() for l in (p.stdout or "").splitlines() if l.strip()]


def _unpushed_note() -> str:
    """「本机有 N 个提交没推上去，最久 X h」——一句话给排障用，不改任何判定口径。

    #41 的教训：红线只有 `snapshot_not_committed`（阈值 26h）会喊，而提交链从
    12-07 10:05 就断了，中间 16 小时日志里只有三行 abort，看不出积压了多少样本。
    """
    p = sh("git", "rev-list", "--format=%ct", "origin/main..HEAD")
    if p.returncode != 0:
        return ""
    stamps = [int(l) for l in p.stdout.splitlines() if l.strip().isdigit()]
    if not stamps:
        return ""
    oldest_h = (time.time() - min(stamps)) / 3600
    return f"（本机积压 {len(stamps)} 个未推提交，最久 {oldest_h:.1f}h）"


def resolve_rebase_conflict() -> str:
    """把停在内容冲突上的 rebase **收尾**，返回 clean / skip / stuck / noop / human。

    human = 撞车的那个提交不是 duty 写的、又改了 duty 名单外的文件：
    duty 不判断这个方向，调用方只清中间态、把提交留在原地等人。

    两种撞车分开处理，共同点是绝不把中间态留给下一轮：

    · 正在重放的提交改的文件**没有一个**是 duty 拥有的 → `rebase --skip` 丢掉它。
      #41 现场就是这条：`2b268b40a duty: state 并发写冲突自愈（取新生成侧）` 只动了
      `data/djyy_snapshot_status.json`（duty 不拥有的 side-car，CI 每轮重写），
      于是它永远重放不上去，`error: could not apply 2b268b40a` 从 12-07 19:36 刷到
      12-08 00:07，四份 njstats 快照 26h 进不了仓。
    · 撞车文件里有 duty 拥有的（注单状态 / 四类快照 / DJYY 本体）→ 按 _resolve_side
      的归属规矩解决，然后 `rebase --continue` 走完。这些文件 duty 每轮都会重新生成，
      方向是确定的；旧代码在这里只 `git commit` 不 `--continue`，把解决结果提交到
      分离 HEAD 上、再把 `.git/rebase-merge` 留给下一轮 —— 那才是死局的来源。

    安全底线：读不出 stopped-sha 就一律不动（noop），交回调用方走 clear_orphan_rebase，
    不猜方向。
    """
    if rebase_state() is None:
        return "noop"
    env = dict(os.environ, GIT_EDITOR="true")

    def run(*args: str) -> int:
        return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True,
                              env=env, check=False, encoding="utf-8",
                              errors="replace").returncode

    touched = 0
    skipped = 0
    # 一轮里可能有**好几个**本地提交各自撞车：解决一个 --continue，git 接着停在下一个。
    # 只走单步的话调用方会看到「解完了还停在中间态」，下一轮又是同一副样子。
    for _ in range(REBASE_RESOLVE_MAX):
        if rebase_state() is None:
            break
        stopped = _rebase_stopped_sha()
        paths = _commit_paths(stopped)
        if not paths:
            return "stuck" if touched or skipped else "noop"
        subject = sh("git", "show", "--no-patch", "--format=%s", stopped).stdout.strip()
        if not subject.startswith("duty: ") and any(not _duty_owns(f) for f in paths):
            # 别人（人或别的脚本）在这台机器上的提交，而且撞的文件不归 duty 管 ——
            # duty 没有判断它该保哪一侧的资格，绝不自动解决、也绝不 skip：
            # 停在原地交给人。上一版这里按「名单外取上游」处理，等于把同事的改动
            # 直接判给上游，提交变空再被 --skip 吃掉 —— 那是丢别人的工作，比卡住更糟。
            log(f"⚠ 撞车提交 {stopped[:9]}「{subject[:60]}」不是 duty 写的，"
                f"且改的文件不在 duty 名单内 → 不自动处理，需人工判断")
            return "human"
        if not any(_duty_owns(f) for f in paths) and subject.startswith("duty: "):
            # 这份提交是 duty 自己写的、通体改的都是别人的文件 → 它跟上游永远对不上，
            # 丢掉它。限定 subject 前缀是为了绝不动别人在这台机器上的提交
            # （人的提交就算撞车也该留在原地等人，见 2026-11-04 的分支保护教训）。
            if run("rebase", "--skip") != 0:
                return "stuck"
            skipped += 1
            log(f"⚠ 丢掉重放不上的陈旧提交 {stopped[:9]}「{subject[:60]}」："
                f"只动 duty 不拥有的文件")
            continue
        # mine 的判据是「归属」不是「在不在那个提交里」：同一个提交里既有 duty 的快照、
        # 又有 CI 也在写的 side-car 时，前者取本机新生成侧、后者取上游（见 _resolve_side）。
        u = unmerged()
        _resolve_side([f for f in u if _duty_owns(f)], [f for f in u if not _duty_owns(f)],
                      rebasing=True)
        touched += len(paths)
        if run("rebase", "--continue") == 0 or rebase_state() is None:
            continue
        # continue 没成功只有两种可能，必须分清，否则会吃掉真样本：
        #   · stopped-sha 变了 → 是**下一个**提交也撞了，回循环顶接着解；
        #   · 没有未合并文件、起点也没变 → 这个提交按新生成侧解完与上游逐字相同，
        #     本来就是空提交，skip 掉（内容已在上游那一份里，不算丢数据）。
        if unmerged() or _rebase_stopped_sha() != stopped:
            continue
        if run("rebase", "--skip") != 0:
            return "stuck"
    if rebase_state() is not None:
        return "stuck"
    if touched or skipped:
        log(f"冲突已清并重放完成: {touched} 文件解决 / {skipped} 个陈旧提交丢掉")
    return "clean" if touched or skipped else "noop"


def commit_push(paths: list[str], msg: str) -> bool:
    """把指定路径的工作区变更提交并推送（3 次重试）。无变更视为已完成，返回 True。

    2026-10-22 修：原先这里是一段只认 `challenge_state.json` 的内联 commit，
    而 duty 每天另外写的三份快照（site_odds / my_predictions / community）
    **从来没人提交**——它们只存在于这台笔记本的工作区里。站点赔率快照存在的
    唯一理由就是攒样本做配对回放（docs/CHALLENGE_ODDS_GAP_20261021.md），
    不进 origin 等于没攒；已知坑②「git reset --hard 清归档」已经发生过两次。
    与 rho 写回「进工作区无人提交」是同一个病。

    2026-12-08（#41）补的两条纪律：
    ① 进函数先 `clear_orphan_rebase()`。上一轮遗留的 rebase 中间态会把这一轮的
       `pull --rebase` 直接挡在门外（`already a rebase-merge directory`），而旧代码
       在 pull 失败后无条件 `rebase --abort` —— abort 退的是**那个陈旧目录**记的起点，
       比 main 现在的位置更旧，于是本轮刚提交的快照连提交带工作区文件一起蒸发。
       reflog 实录：`5abd9d32d main@{00:05:21}: commit: duty: njstats 每日快照` →
       `2b268b40a main@{00:05:26}: rebase (abort): returning to refs/heads/main`，
       12-08 的社区/策略快照就是这么从盘上和仓里同时消失的。
    ② pull 真的撞在内容上时先把 rebase 解决并收尾（resolve_rebase_conflict），
       而不是 abort 后原地等下一轮 —— 撞车提交永远撞同一处，等 100 轮也一样。
    """
    if clear_orphan_rebase() not in ("none", "abort", "quit"):
        log("⚠ 上一轮遗留的 rebase 中间态清不掉，本轮不提交，需人工处理")
        return False
    if not sh("git", "status", "--short", "--", *paths).stdout.strip():
        return True
    sh("git", "add", "-A", "--", *paths)
    if sh("git", "commit", "-m", msg).returncode != 0:
        log(f"commit 失败: {msg}")
        return False
    for _ in range(3):
        pull = sh("git", "pull", "--rebase", "--autostash", "origin", "main")
        if pull.returncode == 0:
            if sh("git", "push", "origin", "main").returncode == 0:
                log(f"已推: {msg}")
                return True
            time.sleep(4)
            continue
        lines = [l.strip() for l in (pull.stderr or pull.stdout).splitlines() if l.strip()]
        msg_line = next((l for l in lines if l.startswith(("fatal:", "error:"))),
                        lines[-1] if lines else "无输出")
        if rebase_state() is None and not unmerged():
            # 根本没进 rebase：远端不可达/凭据问题。别写成「冲突」，两者修法不同。
            log(f"pull 失败（未进入 rebase）: {msg_line}（本地提交待下一轮重放）")
            time.sleep(4)
            continue
        got = resolve_rebase_conflict()
        if got == "human":
            # 不是 duty 的提交：清掉本轮的中间态（abort 退的是本轮起点，退不掉任何东西），
            # 提交留在 main 上等人工判断，别再拿它试第二、第三轮。
            cleared = clear_orphan_rebase()
            log(f"pull 冲突，撞在非 duty 的提交上（已清中间态 {cleared}）: {msg_line}"
                f"（本地提交留在原地待人工）{_unpushed_note()}")
            return False
        if got in ("clean", "skip"):
            if sh("git", "push", "origin", "main").returncode == 0:
                log(f"已推: {msg}")
                return True
            time.sleep(4)
            continue
        # 解不掉（名单外的代码冲突 / continue 仍卡住）：不猜方向，把本地提交留在原地，
        # 但清中间态必须走 clear_orphan_rebase —— 它只 --quit，不会把 main 退回旧位置。
        cleared = clear_orphan_rebase()
        log(("pull 冲突，已 abort" if cleared == "abort" else
             "pull 冲突，已清中间态（main 未回退）" if cleared == "quit" else
             "pull 冲突，中间态清不掉") + f": {msg_line}（本地提交待下一轮重放）")
        time.sleep(4)
    log(f"push 失败（3 次重试）: {msg}{_unpushed_note()}")
    return False



def autoheal_session() -> bool:
    """SESSION cookie 过期时用持久 profile 的 remember-me 无头续期，无需人工过验证码。

    只在 mint 拿到非 200 时调用。失败返回 False，由调用方按「需人工播种」处理。
    """
    if not (HOME / ".football-engine" / "pwprofile").exists():
        return False
    p = subprocess.run([str(ROOT / ".venv" / "bin" / "python3"),
                        "scripts/njstats_refresh_session.py"],
                       cwd=ROOT, capture_output=True, text=True, check=False, timeout=180, encoding="utf-8", errors="replace")
    ok = p.returncode == 0
    log(f"续期脚本 rc={p.returncode} {(p.stdout or p.stderr).strip().splitlines()[-1] if (p.stdout or p.stderr).strip() else ''}")
    return ok


def _health_ok_age_h() -> float | None:
    """最近一次**成功**续期距今多少小时；没有成功记录返回 None。"""
    try:
        d = json.loads(SESSION_HEALTH.read_text(encoding="utf-8"))
        if d.get("result") != "ok":
            return None
        ts = datetime.strptime(d["at"], "%Y-%m-%d %H:%M:%S").replace(tzinfo=BJT)
    except (OSError, ValueError, TypeError, KeyError):
        return None
    return (datetime.now(BJT) - ts).total_seconds() / 3600


def _self_login_available() -> bool:
    """凭据文件形状校验（只查形状与权限意图，**绝不读进日志/异常栈**）。"""
    if os.environ.get("DUTY_SKIP_SELF_LOGIN") == "1":
        return False
    try:
        lines = (HOME / ".football-engine" / "njstats_account").read_text(
            encoding="utf-8").splitlines()
    except OSError:
        return False
    return len(lines) >= 2 and "@" in lines[0] and bool(lines[1].strip())


def _maybe_proactive_session_refresh() -> None:
    """不等 mint 失败，定期把登录态续新（2026-11-09 用户要求「提前解决红线」）。

    为什么单独做：被动续期只在 mint 已经失败时触发，那时只能赌网关的未记录寿命
    （2026-11-17 实测：11-09 播种的 JWT 到 11-17 仍被网关接受——「20h 过期」只是
    mint 侧续期上限，不是失效证明；但没记录的行为不能当依赖）；而 remember-me
    是否失效，也只有真去续一次才知道。
    这里每 12h 主动续一次：成功=登录态始终新鲜；失败=在 JWT 还活着时就落进
    health 文件（auth_dead），由 ops_digest 出 njstats_session_expiring 提前预警。
    厂商 5xx 只记 vendor、不喊人；任何结果都不影响本轮采集与提交。
    """
    if os.environ.get("DUTY_SKIP_SESSION_REFRESH") == "1":
        return
    ok_age = _health_ok_age_h()
    if SESS.exists() and ok_age is not None and ok_age < SESSION_REFRESH_H:
        return
    try:
        last = float(SESSION_REFRESH_MARKER.read_text(encoding="utf-8").strip() or 0)
    except (OSError, ValueError):
        last = 0.0
    if time.time() - last < SESSION_RETRY_GAP_H * 3600:
        return
    try:
        SESSION_REFRESH_MARKER.write_text(str(int(time.time())), encoding="utf-8")
    except OSError:
        pass
    p = subprocess.run([str(ROOT / ".venv" / "bin" / "python3"),
                        "scripts/njstats_refresh_session.py"],
                       cwd=ROOT, capture_output=True, text=True, check=False,
                       timeout=180, encoding="utf-8", errors="replace")
    out = (p.stdout or p.stderr).strip().splitlines()
    log(f"session-refresh: {out[-1] if out else f'无输出 rc={p.returncode}'}")
    # 2026-11-22 用户裁决：登录态死了先拿存的账号密码**自助重登**，不再叫人手工会话。
    # refresh rc=1 = remember-me 死（auth_dead 已落 health）。自助登录成功会经 seed
    # 的 _save 把 health 置回 ok，红线自动清；只有验证码（rc=21）才喊人。
    if p.returncode == 1 and _self_login_available():
        q = subprocess.run([str(ROOT / ".venv" / "bin" / "python3"),
                            "scripts/njstats_self_login.py"],
                           cwd=ROOT, capture_output=True, text=True, check=False,
                           timeout=240, encoding="utf-8", errors="replace")
        qout = (q.stdout or q.stderr).strip().splitlines()
        log(f"self-login: {qout[-1] if qout else f'无输出 rc={q.returncode}'}")
        if q.returncode == 21:
            log("⚠ 运维红线 njstats_session_expiring: 自助重登被人机验证拦住（我不自动解验证码）"
                " → 需人工跑 ./.venv/bin/python scripts/njstats_seed_login.py")


def mint() -> str | None:
    if not SESS.exists():
        log("无 session 文件，需播种登录")
        return None
    cookie = json.loads(SESS.read_text(encoding="utf-8")).get("SESSION", "")
    if not cookie:
        log("session 文件缺 SESSION")
        return None
    try:
        r = requests.get(f"{BASE}/api/user/current",
                         headers={"Cookie": f"SESSION={cookie}", "User-Agent": UA,
                                  "Accept": "application/json", "Referer": BASE + "/prediction/mine"},
                         timeout=20, proxies=PX)
    except requests.RequestException as e:
        log(f"mint 网络异常 {e}")
        return MINT_NET
    if 500 <= r.status_code < 600:
        # 2026-11-07：5xx 是厂商网关/后端故障，与登录态无关。实测站点首页 200、
        # /api/* 全部 502，且**带 cookie 与不带 cookie 都是 502** —— 重新登录修不好。
        # 原来一律判「session 死」并喊人工登录，导致 11-04→11-07 三天报警指错方向。
        log(f"mint HTTP {r.status_code}（站点 API 服务端故障，与登录态无关，不做无头续期）")
        return MINT_SERVER
    if r.status_code != 200:
        log(f"mint HTTP {r.status_code}（session 死，尝试无头续期）")
        if not autoheal_session():
            log("无头续期失败，需人工登录（跑 njstats_seed_login.py）")
            return None
        cookie = json.loads(SESS.read_text(encoding="utf-8")).get("SESSION", "")
        try:
            r = requests.get(f"{BASE}/api/user/current",
                             headers={"Cookie": f"SESSION={cookie}", "User-Agent": UA,
                                      "Accept": "application/json", "Referer": BASE + "/prediction/mine"},
                             timeout=20, proxies=PX)
        except requests.RequestException as e:
            log(f"续期后 mint 网络异常 {e}")
            return MINT_NET
        if 500 <= r.status_code < 600:
            log(f"续期后仍 HTTP {r.status_code}（站点服务端故障，非登录问题）")
            return MINT_SERVER
        if r.status_code != 200:
            log(f"续期后仍 HTTP {r.status_code}，需人工登录")
            return None
        log("无头续期成功")
    tok = ((r.json() or {}).get("data") or {}).get("token")
    return tok or None


def _mint_action(tok):
    """把 mint() 结果翻成 (退出码, 日志)；退出码 None 表示继续本轮。

    网络异常与站点 5xx 都返回 0 而不是 20：让 launchd/巡检能分清「等下轮自愈」
    和「要人登录」。5xx 是厂商故障，喊人工登录只会让人白跑（2026-11-04→11-07 实测）。
    """
    if tok == MINT_NET:
        return 0, "本轮：网络异常导致 mint 失败，跳过（不需人工登录，下轮自动重试）"
    if tok == MINT_SERVER:
        return 0, ("本轮：站点 API 服务端故障（5xx）导致 mint 失败，跳过"
                   "（厂商侧问题，与登录态无关，不需人工登录）"
                   + _net_fail_note(time.time(), path=UPSTREAM_STATE))
    if not tok:
        return 20, "本轮：mint 失败，需人工登录（跑 njstats_seed_login.py）"
    return None, ""


def _cached_jwt_usable(probe=None) -> str | None:
    """磁盘上的旧 JWT 是否仍被网关接受。

    2026-11-08 实测：`/api/user/current`（mint 换 token 的端点）502 挂了四天，
    但**真正采数据/投注的 `/njserver/openApi/` 网关返回 200，旧 JWT 照样取到
    全板 235 场 / 222 场带赔率**。duty 原来把整条链闸在 mint 成功上，于是明明
    能干活却四天不采集不下注。这里用一次轻量请求（msgId=11, size=1）实测旧 token。
    """
    try:
        tok = JWT_FILE.read_text(encoding="utf-8").strip()
    except OSError:
        return None
    if not tok:
        return None
    # 探测端点必须挑**实测可用**的：msgId=11 的 list_items 在厂商故障期返回 None
    # （端点本身坏了），用它探测会把可用 JWT 误判成不可用、继续停摆。
    # msgId=1 的 board_items 实测正常（233 场），且正是本轮采集要用的能力。
    check = probe or (lambda t: api.board_items(t))
    try:
        return tok if check(tok) is not None else None
    except Exception:
        return None


def _resolve_mint(tok):
    """决定本轮用哪个 token：返回 (可用token, 需退出的码, 日志行)。

    mint 失败不等于不能干活：只要缓存 JWT 经网关实测仍可用就降级继续。
    只有缓存也不可用时才退出，并且此时才跑监控/派单（失败轮也要留证据）。
    """
    code, msg = _mint_action(tok)
    if code is None:
        return tok, None, ""
    cached = _cached_jwt_usable()
    if cached:
        return cached, None, ("⚠ mint 端点不可用，但缓存 JWT 经网关实测仍可用 → 本轮改用缓存 JWT 继续"
                              "（厂商 mint 故障，不是登录态问题，不需人工播种）")
    return None, code, msg + (_net_fail_note(time.time()) if tok == MINT_NET else "")


def _net_fail_note(now_ts: float, path: Path | None = None) -> str:
    """断网计时：让一条日志就能看出「断了多久」，而不是每轮重复同一句话。"""
    p = path or NET_STATE
    st: dict = {}
    try:
        if p.exists():
            st = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        st = {}
    since = st.get("since")
    if not since:
        st = {"since": now_ts, "last": now_ts}
    else:
        st["last"] = now_ts
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(st), encoding="utf-8")
    except OSError:
        pass
    dur = (now_ts - float(st["since"])) / 3600
    start = datetime.fromtimestamp(float(st["since"])).strftime("%m-%d %H:%M")
    return f"（自 {start} 起已 {dur:.1f}h，下轮自动重试）"


def _net_fail_clear(now_ts: float, path: Path | None = None) -> str:
    """恢复时给出总停机时长并清计时；没在计时则返回空串。"""
    p = path or NET_STATE
    if not p.exists():
        return ""
    try:
        since = json.loads(p.read_text(encoding="utf-8")).get("since")
    except (OSError, ValueError):
        since = None
    try:
        p.unlink()
    except OSError:
        pass
    if not since:
        return ""
    return f"（中断 {(now_ts - float(since)) / 3600:.1f}h 后恢复）"


def merge_challenge_state(a: str, b: str) -> str | None:
    """challenge_state 冲突按并集合并，而不是取某一边（2026-11-01）。

    27/28 配额 + E8/E10 是实验样本；原来「取新生成侧」会整份覆盖对侧记录，
    CI 侧写入的 ev_site/site_odds/exp 字段可能整批消失，而服务端去重只防重复
    下单、不防样本丢失。records 按 (match, pick) 去重并保留字段更全的一条。
    任一侧解析失败返回 None，由调用方回退到原有「取新侧」逻辑。
    """
    try:
        da = json.loads(a) if (a or "").strip() else {}
        db = json.loads(b) if (b or "").strip() else {}
    except json.JSONDecodeError:
        return None
    if not isinstance(da, dict) or not isinstance(db, dict):
        return None
    newer = da if str(da.get("week") or "") >= str(db.get("week") or "") else db
    out = dict(newer)
    keyed: dict[tuple, dict] = {}
    for src in (da, db):
        recs = src.get("records")
        for r in (recs if isinstance(recs, list) else []):
            if not isinstance(r, dict):
                continue
            k = (str(r.get("match")), str(r.get("pick")))
            old = keyed.get(k)
            if old is None or len(json.dumps(r, sort_keys=True)) > len(json.dumps(old, sort_keys=True)):
                keyed[k] = r
    out["records"] = list(keyed.values())
    def _int(v, dflt):
        try:
            return int(v)
        except (TypeError, ValueError):
            return dflt
    out["used"] = max(_int(da.get("used"), 0), _int(db.get("used"), 0))
    out["quota"] = max(_int(da.get("quota"), 28), _int(db.get("quota"), 28))
    return json.dumps(out, ensure_ascii=False, indent=1)


def push_secret(jwt: str) -> None:
    try:
        from nacl.encoding import Base64Encoder
        from nacl.public import PublicKey, SealedBox
    except ImportError:
        log("无 pynacl，跳过推 secret"); return
    p = subprocess.run(["git", "credential", "fill"], input="protocol=https\nhost=github.com\n\n",
                       capture_output=True, text=True, cwd=ROOT, check=False, encoding="utf-8", errors="replace")
    tok = next((l.split("=", 1)[1] for l in p.stdout.splitlines() if l.startswith("password=")), "")
    # launchd 环境可能碰不到 keychain：文件 token 优先
    ftok = HOME / ".football-engine" / "github_token"
    if ftok.exists():
        tok = ftok.read_text(encoding="utf-8").strip() or tok
    if not tok:
        log("无 GitHub token，跳过推 secret"); return
    h = {"Authorization": f"Bearer {tok}", "Accept": "application/vnd.github+json"}
    pk = requests.get(f"https://api.github.com/repos/{REPO}/actions/secrets/public-key", headers=h, timeout=30, proxies=PX).json()
    if "key" not in pk:
        log(f"取 public-key 失败 {pk.get('message')}"); return
    sealed = SealedBox(PublicKey(pk["key"], Base64Encoder)).encrypt(jwt.encode())
    rr = requests.put(f"https://api.github.com/repos/{REPO}/actions/secrets/NJSTATS_JWT", headers=h,
                      json={"key_id": pk["key_id"], "encrypted_value": base64.b64encode(sealed).decode()},
                      timeout=30, proxies=PX)
    log(f"推 secret → {rr.status_code}")


def _duty_owns(path: str) -> bool:
    """这个路径是不是 duty 有权决定版本的（名单外的文件一律不替别人定版本）。"""
    return any(path == p or path.startswith(p) for p in DUTY_COMMIT_PREFIXES)


def _fresher_side(path: str) -> str:
    """撞车的两份谁写得更晚就取谁，返回 --ours / --theirs；判不出来返回空串。

    `data/djyy_snapshot_status.json` 这类 side-car 是本机与 CI 的 daily-forecast
    **都在写**的：它没有「谁是权威」，只有「谁更新」。按归属一律取本机侧会把 CI
    更晚那份盖掉，health-check 读到的状态时间就此倒退。
    """
    key = DUTY_FRESHER_BY_FIELD.get(path)
    if not key:
        return ""
    vals = {}
    for stage, name in (("2", "--ours"), ("3", "--theirs")):
        out = sh("git", "show", f":{stage}:{path}").stdout
        try:
            vals[name] = float(json.loads(out).get(key))
        except (TypeError, ValueError, json.JSONDecodeError):
            return ""
    return "--theirs" if vals["--theirs"] >= vals["--ours"] else "--ours"


def _resolve_side(mine: list[str], foreign: list[str], rebasing: bool) -> None:
    """按归属把未合并文件各归其位：名单内取本机新生成侧，名单外取上游。

    `--ours` 在两种撞车里都是上游那一侧（重放时 = 落下的 base，pop 时 = HEAD），
    `--theirs` 相应地就是本机那一份，所以两侧方向不用分开写。
    """
    if foreign:
        sh("git", "checkout", "--ours", "--", *foreign)
        sh("git", "add", "-A", "--", *foreign)
        log(f"名单外文件冲突，取上游版本不入库: {foreign}")
    if not mine:
        return
    done = []
    for f in [x for x in mine if x in DUTY_FRESHER_BY_FIELD]:
        side = _fresher_side(f)          # 判不出来（缺字段/坏 JSON）返回空串 → 走下面的常规侧
        if side and sh("git", "checkout", side, "--", f).returncode == 0:
            sh("git", "add", "-A", "--", f)
            log(f"{f} 撞车取更新的一份（{side}）")
            done.append(f)
    mine = [f for f in mine if f not in done]
    if not mine:
        return
    merged = None
    if CHALLENGE_STATE in mine:
        head = sh("git", "show", f"HEAD:{CHALLENGE_STATE}").stdout
        side = (sh("git", "show", f":3:{CHALLENGE_STATE}").stdout if rebasing
                else sh("git", "show", f"stash@{{0}}:{CHALLENGE_STATE}").stdout)
        merged = merge_challenge_state(head, side)
        if merged is not None:
            # 并集只认 dict 形状的注单；对不上形状时它会少算。这份是账本，
            # 少一条都比「撞车解不开」更糟 —— 宁可退回本机侧交给人看。
            def _n(txt: str) -> int:
                try:
                    recs = json.loads(txt).get("records")
                    return len(recs) if isinstance(recs, list) else 0
                except Exception:
                    return 0
            got = _n(merged)
            if got < max(_n(head), _n(side)):
                log(f"⚠ challenge_state 并集结果比两侧都少（{got} 条），"
                    f"按本机新生成侧提交，请人工核对注单是否漏记")
                merged = None
    if sh("git", "checkout", "--theirs", "--", *mine).returncode != 0:
        # 没有 stage3（delete/modify 这类撞车）：本机这一份都无从取，退回上游，
        # 下一轮 duty 会重新生成，不值得为它把仓库钉在中间态上。
        sh("git", "checkout", "--ours", "--", *mine)
        log(f"取不到本机侧，退回上游版本: {mine}")
    if merged:
        (ROOT / CHALLENGE_STATE).write_text(merged + "\n", encoding="utf-8")
        log("challenge_state 冲突已按并集合并（不丢对侧注单）")
    bad = []
    for f in mine:
        if f.endswith(".json"):
            try:
                json.loads((ROOT / f).read_text(encoding="utf-8"))
            except Exception:
                bad.append(f)
    if bad:
        # 坏 JSON 回退到远端版本
        sh("git", "checkout", "origin/main", "--", *bad)
        log(f"坏 JSON 回退远端: {bad}")
    sh("git", "add", "-A", "--", *mine)


def fix_conflicts() -> bool:
    """撞车自愈：分得清是「rebase 停在半路」还是「autostash pop 撞车」，并且**必须收尾**。

    返回「仓库是否已经干净到可以接着提交」。

    2026-12-08（#41）重写。原实现有两个坑，叠起来把这台机器的提交链钉死了 26 小时：

    ① 它对**所有** unmerged 文件一律取新生成侧再 commit，包括
       `data/djyy_snapshot_status.json` —— 那份状态文件是本机与 daily-forecast
       交替覆盖的（at / source / base 三行每轮必变），本机那一份永远更旧。
       12-07 10:05 的 `2b268b40a` 就是这么落进 main 的：它只改这一个文件，
       而 CI 之后每写一次同一份文件，`git pull --rebase` 就得重放它一次、撞一次车
       （`error: could not apply 2b268b40a`，19:36→00:07 连刷 8 行）。
       一个 duty 根本不拥有的文件，让四类快照全部进不了仓。
    ② 它只在 autostash pop 撞车时成立。轮开头那句 pull 停在 rebase 中间时
       （HEAD 分离），`git commit` 把解决结果提交到没人指向的 HEAD 上就返回，
       既不 `rebase --continue` 也不 `--abort` → `.git/rebase-merge` 留给下一轮，
       下一轮的 pull 直接报「already a rebase-merge directory」，而 ensure_on_main 的
       `git checkout main` 只挪 HEAD、不清目录 —— 死循环，而且每一轮都要吃掉
       上一轮的快照提交（见 commit_push 的 reflog 实录）。

    现在的规矩：名单内取本机新生成侧（challenge_state 仍按并集合并，不丢对侧注单）、
    名单外取上游且不进 duty 的提交；只要 rebase 在进行中，就必须把它 continue 到底。
    """
    u = unmerged()
    if rebase_state() is not None:
        if not u:
            return clear_orphan_rebase() in ("abort", "quit")
        return resolve_rebase_conflict() in ("clean", "skip", "human")
    if not u:
        return True
    mine = [f for f in u if _duty_owns(f)]
    _resolve_side(mine, [f for f in u if not _duty_owns(f)], rebasing=False)
    # autostash pop 撞车：stash@{0} 是本轮开头自动存的那一份，解决完就该走掉。
    # 只认 subject=autostash 的那条 —— 人工 stash 绝不能被 duty 顺手删。
    if sh("git", "stash", "list", "--format=%gs", "-1").stdout.strip() == "autostash":
        sh("git", "stash", "drop")
    if mine and sh("git", "diff", "--cached", "--quiet").returncode != 0:
        sh("git", "commit", "-m", "duty: state 并发写冲突自愈（取新生成侧）")
    log(f"冲突已清: {len(mine)} 文件")
    return not unmerged()



def _main_rows(rng: str = "", limit: int = 25) -> list[dict]:
    """读 origin/main 的提交（sha/**推送者**邮箱/标题）。rng 给定时按范围取。

    用 committer（%ce）而不是 author（%ae）：PR 合并的 author 是 PR 作者（例如小号
    dykily），committer 才是实际把它推进 main 的人。用 author 会把每个经人审核合并的
    agent PR 都误报成「陌生作者直推」（2026-11-08 实测误报了 PR #87）。
    """
    args = ["git", "log", "--format=%H%x09%ce%x09%s"]
    args += [rng] if rng else [f"-n{limit}"]
    args.append("origin/main")
    rows = []
    for line in sh(*args).stdout.splitlines():
        parts = line.split("\t")
        if len(parts) == 3:
            rows.append({"sha": parts[0], "email": parts[1], "subject": parts[2]})
    return rows


def unexpected_authors(rows: list[dict], known: set[str]) -> list[str]:
    """不在基线里的作者邮箱，按出现顺序去重。"""
    seen: set[str] = set()
    out: list[str] = []
    for r in rows:
        if r["email"] not in known and r["email"] not in seen:
            seen.add(r["email"])
            out.append(r["email"])
    return out


def watch_main_writes(path: Path = MAIN_WATCH) -> list[str]:
    """核对上次以来 origin/main 的新增提交作者，返回需要上报的行。

    为什么现在加它：一年多来 main 的直推只有两类来源——duty（wlrwx 的 SSH key）
    和 github-actions[bot]。接 dsh-superagent 必须给小号 Write（006 的 setup 校验
    push 权限），而 Write 也能直推 main，所以「谁改了 main」从此不再是常量。

    只报警、不自动 revert：第一次给第二个身份开写权限，既没有坏样本可以校准
    allowlist，也没有好样本的完备清单（同事邮箱、未来换的 commit identity 都算
    变量）。把 revert 建在猜出来的名单上，误判就是撤掉真提交——比漏报严重。
    所以 v1 只做可见性，出事由人决定；state 里的 last_sha 就是取证起点。
    首次运行不比对，只用近 90 天的真实历史建基线。
    """
    tip = sh("git", "log", "-n1", "--format=%H", "origin/main").stdout.strip()
    if not tip:
        return []
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        state = None
    if not isinstance(state, dict) or "known_authors" not in state:
        known = {r["email"] for r in _main_rows(rng=f"--since={MAIN_WATCH_SEED_DAYS}")} | GITHUB_MERGE_IDENTITIES
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps({"last_sha": tip, "known_authors": sorted(known)},
                                       ensure_ascii=False), encoding="utf-8")
            os.chmod(path, 0o600)
        except OSError:
            pass
        log(f"main 作者基线建立：{len(known)} 个邮箱（近 90 天历史）")
        return []

    known = set(state.get("known_authors") or []) | GITHUB_MERGE_IDENTITIES
    last = str(state.get("last_sha") or "")
    alerts: list[str] = []
    if last and last != tip and sh("git", "merge-base", "--is-ancestor", last,
                                   "origin/main").returncode != 0:
        # 非快进：历史被重写或 force-push，基线作废，重建后继续盯。
        alerts.append(f"⚠ main 非快进（{last[:8]} 不在 origin/main 上）——"
                      f"有人 force-push 或重写了历史，作者基线重建")
        known = {r["email"] for r in _main_rows(rng=f"--since={MAIN_WATCH_SEED_DAYS}")} | GITHUB_MERGE_IDENTITIES
    elif last:
        rows = _main_rows(rng=f"{last}..origin/main")
        for email in unexpected_authors(rows, known):
            who = next((r for r in rows if r["email"] == email), {})
            alerts.append(f"⚠ main 陌生作者 {email}（{who.get('sha','')[:8]} {who.get('subject','')[:40]}）"
                          f"——不自动回退，请人工确认这轮提交是谁推的")
        # 陌生作者不进基线：进了就等于「看过一次就永久合法」，持续偷推只在第一轮出声。
        # 基线只在首次运行或历史被重写时从近 90 天真实历史重建。
    try:
        path.write_text(json.dumps({"last_sha": tip, "known_authors": sorted(known)},
                                   ensure_ascii=False), encoding="utf-8")
        os.chmod(path, 0o600)
    except OSError:
        pass
    return alerts


def _maybe_ops_digest() -> None:
    """每轮跑确定性运维摘要（零模型成本），红线写进 duty.log。

    2026-11-03：原来巡检 4 次/天 + 对账 2 次/天都是模型会话，实测新版客户端下
    约 500+ credits/天，而它们做的事全是确定性的。判定搬进 scripts/ops_digest.py
    后由这里每轮调用（48 次/天，覆盖更密），模型只在有红线时才需要介入。
    摘要自身出错只记一行，绝不影响本轮采集与提交链。
    """
    if os.environ.get("DUTY_SKIP_OPS_DIGEST") == "1":
        return
    # 把「daily-forecast 今天到底跑过没有、距那次过了多久」一起传给摘要：只有 Actions
    # API 知道答案，而摘要是离线的。北京 00:00 后第一轮 duty（:05）必然看到当天目录是空的，
    # 但那是新日首轮（最早 00:15）还没跑的时序空窗，不是 11-04 那种回仓被拦；而空窗一旦
    # 超过 2.5h 就变成「未生成」——两个输入缺任何一个，摘要都只能瞎猜（2026-12-03 就是这么
    # 把「看不见」报成「回仓被拦」、自动派了一张查不出故障的工单）。
    args = [str(ROOT / ".venv" / "bin" / "python3"), "scripts/ops_digest.py", "--write", "--quiet"]
    try:
        _daily = _daily_last_run_info()
    except Exception as exc:  # noqa: BLE001
        # 这只是给摘要多带一个输入。API 返回形状变了也不能拖垮本轮——摘要拿不到
        # 输入时会自己报 prediction_status_unknown（仍然喊，只是不再替 CI 断言回仓被拦）。
        _daily = None
        log(f"⚠ daily-forecast 触发日期取不到（{type(exc).__name__}），摘要按未知保守判")
    if _daily:
        # 日期 + 距今小时数一起给：只给日期的话「今天没跑过」这一类没有尽头，
        # 2026-12-03 就是这么在 08:05 还写着「时序空窗，不是回仓被拦」。
        args += ["--forecast-last-date", _daily[1], "--forecast-age-h", f"{_daily[0]:.2f}"]
        # 那一轮跑完了没有（同一个 API 本轮读到的）：取不到就不传，摘要那边保持保守判。
        _status = _last_run_cache_status(DAILY_WORKFLOW_ID)
        if _status:
            args += ["--forecast-run-status", _status]
    try:
        p = subprocess.run(args, cwd=ROOT, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", check=False, timeout=180)
    except (OSError, subprocess.SubprocessError) as exc:
        log(f"⚠ ops_digest 跑不起来: {type(exc).__name__}")
        return
    if p.returncode == 2:
        log(f"⚠ ops_digest 自身出错: {(p.stdout or p.stderr).strip()[:160]}")
        return
    try:
        ctx = json.loads((HOME / ".football-engine" / "ops_digest.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        log("⚠ ops_digest 没产出可读摘要")
        return
    flags = ctx.get("red_flags") or []
    if not flags:
        log("ops: 无红线")
        return
    for f in flags:
        log(f"⚠ 运维红线 {f.get('code')}: {f.get('detail')} → {f.get('action')}")
    _notify_human_flags(flags)


def _notify_human_flags(flags: list[dict]) -> None:
    """HUMAN_ONLY 红线立刻弹 macOS 通知并留痕。

    2026-11-17 前的形状：「只报给人」的红线只写 duty.log，等人看——而看的行为
    发生在 22:40 的分诊会话里，机器那时睡着就整体顺延，像登录到期这种带时限的
    预警会被静默压掉。通知与派单同一份 HUMAN_ONLY 名单（agent_dispatch），
    名单变化即自动跟随。任何失败只写一行日志，绝不影响本轮采集与提交。
    osascript 走 argv 传参：红线文本只当数据，不会进 AppleScript 源码被执行。
    """
    if os.environ.get("DUTY_SKIP_HUMAN_NOTIFY") == "1":
        return
    try:
        import agent_dispatch as dispatch_mod
    except Exception:  # noqa: BLE001  拿不到名单就不推，不拖垮 duty
        return
    human = [{"code": str(f.get("code")),
              "detail": " ".join(str(f.get("detail") or "").split())[:80]}
             for f in flags if str(f.get("code")) in dispatch_mod.HUMAN_ONLY]
    codes = {h["code"] for h in human}
    state = HOME / ".football-engine" / "human_redline_notified.json"
    try:
        prev = set(json.loads(state.read_text(encoding="utf-8")).get("codes") or [])
    except (OSError, ValueError, AttributeError):
        prev = set()
    if not codes and not prev:
        return
    if codes != prev or codes:
        if codes and codes != prev:
            msg = (human[0]["detail"] if len(codes) == 1
                   else f"{len(codes)} 条：{'、'.join(sorted(codes))}")
            script = ("on run argv\ndisplay notification (item 1 of argv) "
                      "with title (item 2 of argv)\nend run")
            try:
                p = subprocess.run(["osascript", "-e", script, msg,
                                    "football-engine 运维红线（需人处理）"],
                                   capture_output=True, text=True, encoding="utf-8",
                                   errors="replace", timeout=15, check=False)
                ok = p.returncode == 0
            except (OSError, subprocess.SubprocessError):
                ok = False
            log(f"红线推送: {'已通知' if ok else 'osascript 失败'}"
                f"（{'、'.join(sorted(codes))}）")
        elif not codes:
            log(f"红线推送: 已解除（{'、'.join(sorted(prev))}），不再提醒")
    try:
        state.parent.mkdir(parents=True, exist_ok=True)
        state.write_text(json.dumps({"codes": sorted(codes), "at": time.strftime("%F %T")},
                                    ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass


def _maybe_state_backup() -> None:
    """每天把 ~/.football-engine 压成 tar.gz 备到 ~/Backups/football-engine，留 7 份。

    2026-11-17：Time Machine 从未配置（tmutil: No destinations），会话/JWT/健康/
    看门狗 marker 这些本地状态零副本——一次误删就是整条登录/续期链人工重建
    （10-20 旧 SESSION 失踪那种账）。**只备同盘：防误删防损坏，不防丢盘；
    目录含凭据，绝不进仓库、绝不过网络。** 失败只记一行，不影响本轮。
    """
    if os.environ.get("DUTY_SKIP_STATE_BACKUP") == "1":
        return
    today = datetime.now(BJT).date().isoformat()
    try:
        if STATE_BACKUP_MARKER.exists() and STATE_BACKUP_MARKER.read_text(
                encoding="utf-8").strip() == today:
            return
    except OSError:
        pass
    src = HOME / ".football-engine"
    dst = STATE_BACKUP_DIR / f"fe-state-{today}.tar.gz"
    try:
        STATE_BACKUP_DIR.mkdir(parents=True, exist_ok=True)
        p = subprocess.run(["tar", "-czf", str(dst), "-C", str(src.parent), src.name],
                           capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=120, check=False)
        if p.returncode != 0 or not dst.exists():
            log(f"⚠ state-backup 失败 rc={p.returncode} {(p.stderr or '').strip()[:80]}")
            return
        os.chmod(dst, 0o600)
        for old in sorted(STATE_BACKUP_DIR.glob("fe-state-*.tar.gz"))[:-STATE_BACKUP_KEEP]:
            try:
                old.unlink()
            except OSError:
                pass
        STATE_BACKUP_MARKER.write_text(today, encoding="utf-8")
        log(f"state-backup: {dst.name}（{dst.stat().st_size // 1024} KiB，留 {STATE_BACKUP_KEEP} 份）")
    except (OSError, subprocess.SubprocessError) as exc:
        log(f"⚠ state-backup 异常: {type(exc).__name__}")


def _maybe_agent_dispatch() -> None:
    """把可安全自动修的信号派成 dsh-superagent 工单（fork 上的 issue）。

    2026-11-04：agent 的 Source 只能是它可 push 的 fork（指向只读上游会被保存时拒绝），
    所以它看不见上游 CI。判定留在脚本这边，由 agent_dispatch 决定派什么、去重限流，
    并把涉及账本/策略/凭据的红线只留给人。派单失败不影响本轮采集与提交链。
    """
    if os.environ.get("DUTY_SKIP_AGENT_DISPATCH") == "1":
        return
    try:
        p = subprocess.run([str(ROOT / ".venv" / "bin" / "python3"), "scripts/agent_dispatch.py"],
                           cwd=ROOT, capture_output=True, text=True, encoding="utf-8",
                           errors="replace", check=False, timeout=240)
    except (OSError, subprocess.SubprocessError) as exc:
        log(f"⚠ agent_dispatch 跑不起来: {type(exc).__name__}")
        return
    for line in (p.stdout or p.stderr).strip().splitlines():
        if line.strip():
            log(line.strip()[:200])
    if p.returncode not in (0,):
        log(f"⚠ agent_dispatch 退出码 {p.returncode}")


def ensure_on_main() -> bool:
    """duty 必须在 main 上提交；不在就自愈或停下报警。

    2026-11-04 事故：dsh-superagent 的执行器在**大号的仓库**里跑了 `git checkout`，
    把 /Users/dykily/football-engine 切到了它自己的 agent/ 分支（reflog:
    `checkout: moving from main to agent/pr-guard-…`）。duty 随后把 3 轮快照提交到
    那条分支上，`git push origin main` 推的是本地 main（没动），于是快照一直没进仓，
    而日志只表现为 pull/push 失败。样本差点白丢。

    干净就切回 main（常见情形：duty 自己的改动都已提交）；不干净绝不硬切，
    停下来报警交给人——硬切会丢掉别人正在做的改动。
    """
    # 上一轮没收尾的 rebase 先把状态目录清掉。放在最前面是因为下面的
    # `git checkout main` 只挪 HEAD、不清 .git/rebase-merge —— 那正是 #41 里
    # 让本机连续 26h 交不出东西的残骸：每一轮开头/每一句 commit_push 里的
    # `pull --rebase` 都撞在 `already a rebase-merge directory` 上，
    # 而它随后的 rebase --abort 又把 main 退回到旧位置、吃掉刚提交的快照。
    cleaned = clear_orphan_rebase()
    if cleaned in ("abort", "quit"):
        log(f"⚠ 本轮开头清掉了上一轮遗留的 rebase 中间态（{cleaned}）")
    elif cleaned == "fail":
        log("⚠ 上一轮遗留的 rebase 中间态清不掉，本轮不提交，需人工处理")
        return False
    branch = sh("git", "branch", "--show-current").stdout.strip()
    if branch == "main":
        return True
    if sh("git", "status", "--porcelain").stdout.strip():
        log(f"⚠ duty 不在 main（当前 {branch or 'detached'}）且工作区不干净，本轮不提交，需人工处理")
        return False
    if sh("git", "checkout", "main").returncode == 0:
        log(f"⚠ duty 不在 main（当前 {branch or 'detached'}），已切回 main")
        return True
    log(f"⚠ duty 不在 main（当前 {branch or 'detached'}）且切回失败，本轮不提交")
    return False


def _log_recovery(minted) -> None:
    """只有真正 mint 成功才算恢复；降级用缓存 JWT 时厂商其实还没好。

    2026-11-08：降级成功那轮打印了「站点 API 恢复（中断 0.1h 后恢复）」，而 mint
    仍然 502 —— 假恢复消息会让人以为厂商好了，也会把中断计时清零、丢掉真实停摆时长。
    """
    if minted in (None, MINT_NET, MINT_SERVER):
        return
    back = _net_fail_clear(time.time())
    if back:
        log("网络恢复" + back)
    up = _net_fail_clear(time.time(), path=UPSTREAM_STATE)
    if up:
        log("站点 API 恢复" + up)


def _api_ensure_jwt() -> str | None:
    """优先走新版 openApi 纯 API（LMI_RELOAD / LMI_WEB_LOGIN）获取新鲜 JWT。

    与旧 `/api/user/current`（持续 502）解耦；遇到验证码绝不绕过，返回 None
    交回旧 mint()/缓存兜底逻辑，保持既有测试与安全边界零回归。
    """
    if os.environ.get("DUTY_SKIP_API_LOGIN") == "1":
        return None
    try:
        import njstats_api_login
        tok, reason = njstats_api_login.ensure_jwt(min_ttl_h=6.0)
    except Exception as exc:  # noqa: BLE001
        log(f"⚠ api-login 调用异常（回退旧 mint）: {type(exc).__name__}")
        return None
    if tok:
        if reason in ("reloaded", "logged_in"):
            log(f"api-login: {reason}")
        return tok
    if reason == "captcha":
        log("⚠ 运维红线 njstats_session_expiring: 纯 API 登录触发验证码（我不自动解验证码）"
            " → 需人工登录播种")
    elif reason == "auth_error":
        log("⚠ api-login: 账号密码被拒，回退旧 mint（请核对 ~/.football-engine/njstats_account）")
    return None


def main() -> int:
    os.chdir(ROOT)
    if not ensure_on_main():
        return 22
    sh("git", "pull", "--rebase", "--autostash", "origin", "main")
    for _line in watch_main_writes():
        log(_line)
    # 撞车有两种形状，都必须当场收尾（fix_conflicts 自己分辨）：
    #   · pull 已经完成、autostash pop 撞车 —— 未合并文件在 main 上；
    #   · pull 停在重放中途 —— HEAD 分离，此时只 git commit 不把 rebase 走完，
    #     就是把 .git/rebase-merge 留给下一轮（#41 的死循环入口）。
    if unmerged() or rebase_state() is not None:
        fix_conflicts()
    _minted = _api_ensure_jwt() or mint()
    tok, _code, _msg = _resolve_mint(_minted)
    if _msg:
        log(_msg)
    if _code is not None:
        # 2026-11-07 事故：监控与派单原来只在成功轮末尾跑，于是 session 一死，
        # 摘要就停在最后一次成功（实测停在 11-04 16:05、red_flags 为空长达 73 小时），
        # 每日分诊只能靠「摘要过期」猜成合盖/launchd 掉了，报不出真因；
        # 每日探索工单也一并断了 3 天。**恰恰在失败轮更需要监控**，所以这里也跑。
        _maybe_ops_digest()
        _maybe_agent_dispatch()
        return _code
    # 降级用缓存 JWT 也算本轮成功，但**厂商 mint 并没有恢复**，不能报「站点 API 恢复」
    _log_recovery(_minted)
    old = JWT_FILE.read_text(encoding="utf-8").strip() if JWT_FILE.exists() else ""
    JWT_FILE.write_text(tok, encoding="utf-8")
    os.chmod(JWT_FILE, 0o600)
    if tok != old:
        push_secret(tok)
        log("mint(新)")
    else:
        log("mint(无变化)")
    env = dict(os.environ, NJSTATS_JWT=tok)
    p = subprocess.run([str(ROOT / ".venv" / "bin" / "python3"), "scripts/challenge_hourly.py"],
                       cwd=ROOT, capture_output=True, text=True, env=env, check=False, encoding="utf-8", errors="replace")
    tail = (p.stdout or p.stderr).strip().splitlines()
    log("1x2: " + (tail[-1] if tail else "无输出"))
    # 本轮到底投了几注——看门狗要不要补跑 CI 取决于这个
    _submitted = 0
    for line in tail:
        m = re.search(r"提交\s+(\d+)\s+注", line)
        if m:
            _submitted = int(m.group(1))
            break
    commit_push(STATE_PATHS, "duty: challenge state 更新")
    # 社区倾向快照（E6 观测，见 docs/EXPERIMENTS.md）。放在最后：前面 1x2 该投
    # 的都投完了，这一步再慢/再失败都不会影响提交链。每天只跑一次（date 门控），
    # 用 marker 而不是看快照文件在不在——避免手工删了文件后一轮轮重跑。
    if os.environ.get("DUTY_SKIP_SERVER_SNAPSHOT") != "1":
        _maybe_server_records_snapshot()
    if os.environ.get("DUTY_SKIP_COMMUNITY") != "1":
        _maybe_community_snapshot()
    # 站点回测策略快照（store-only，不参与下单）。放在快照组里、DJYY 之前，
    # 失败只影响这一份数据，不影响提交链。
    if os.environ.get("DUTY_SKIP_STRATEGIES") != "1":
        _maybe_strategy_snapshot()
    # 四份 njstats 快照一写完就先提交，不等 DJYY：后者是 600s 超时的外网抓取，
    # 2026-10-23 00:10 实测把快照落地拖了 10 分钟（文件已写盘，只是没进仓）。
    # 提交失败不影响本轮采集（文件在本地，下一轮再试）——但要可见，否则又回到
    # 「静默不提交、样本只活在笔记本上」。
    commit_push(SNAPSHOT_PATHS, "duty: njstats 每日快照（站点赔率/服务端真值/社区倾向/回测策略）")
    # 登录态主动续期（2026-11-09）：放在摘要之前，本轮就能把最新 health 写进去。
    # 失败只影响这一行日志，不影响采集/提交；厂商 5xx 不喊人。
    if os.environ.get("DUTY_SKIP_SESSION_REFRESH") != "1":
        _maybe_proactive_session_refresh()
    # 摘要放在快照提交之后、DJYY 之前：快照龄/入库检查要反映本轮，而 DJYY 是
    # 600s 级的外网抓取，不该让摘要等它。
    _maybe_ops_digest()
    _maybe_agent_dispatch()
    # 本地状态日备（2026-11-17）：放在派发之后、DJYY 长抓取之前——
    # 备份要抓「本轮已落盘」的状态，又不能排在整条链最后被 DJYY 超时拖住。
    if os.environ.get("DUTY_SKIP_STATE_BACKUP") != "1":
        _maybe_state_backup()
    if os.environ.get("DUTY_SKIP_DJYY") != "1":
        _maybe_djyy_snapshot()
    # CI 看门狗：平台定时任务限流严重，CI 长时间没跑时补一轮。
    # 放在最后、且只在本地零提交时动手（见函数 docstring 的三条约束）。
    if os.environ.get("DUTY_SKIP_CI_WATCHDOG") != "1":
        # 先保证当天预测存在；daily 刚补过就不要再叠一轮 challenge（下一轮再看）。
        if not _maybe_dispatch_daily_ci():
            _maybe_dispatch_ci(_submitted)
    return 0


def _gh_token() -> str:
    ftok = HOME / ".football-engine" / "github_token"
    try:
        return ftok.read_text(encoding="utf-8").strip()
    except OSError:
        return ""


_ACTIONS_WARNED: set[int] = set()   # duty 每轮一个进程，所以这个去重就是「每轮最多一行」


def _warn_actions_once(workflow_id: int, msg: str) -> None:
    """摘要 + 两个看门狗同一轮里都会读同一个 Actions 状态，坏一次不该刷三行。"""
    if workflow_id in _ACTIONS_WARNED:
        return
    _ACTIONS_WARNED.add(workflow_id)
    log(msg)


def _last_run_cache_file() -> Path:
    """Actions 触发时间的本地缓存路径。写成函数而不是模块常量：测试里 HOME 是临时目录。"""
    return HOME / ".football-engine" / "actions_last_run.json"


def _last_run_cache_put(workflow_id: int, ts_epoch: float, date: str, status: str = "") -> None:
    p = _last_run_cache_file()
    data = _last_run_cache_read()
    entry = {"ts": ts_epoch, "date": date}
    if status:
        entry["status"] = status
    # 写盘时刻（不是 run 的触发时刻）：下游只认「本轮刚读到的 run 状态」——
    # 拿一轮前的 in_progress 去软化真红线，比多喊一声糟得多。
    entry["written_ts"] = time.time()
    data[str(workflow_id)] = entry
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        os.chmod(p, 0o600)
    except OSError:
        pass                                    # 缓存只是兜底，写不进不影响本轮


def _last_run_cache_read() -> dict:
    try:
        d = json.loads(_last_run_cache_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return d if isinstance(d, dict) else {}


def _last_run_cache_get(workflow_id: int) -> tuple[float, str] | None:
    """缓存里那次触发的 (距今小时数, 北京日期)；没有/坏了/超过 26h → None。

    26h 的上限是故意的：缓存太旧就回答不了「今天跑过没有」，
    与其拿一个假日期骗过判据（那等于把真故障判成时序空窗），不如说「不知道」。
    """
    entry = _last_run_cache_read().get(str(workflow_id))
    if not isinstance(entry, dict):
        return None
    try:
        ts = float(entry["ts"])
        date = str(entry["date"])
    except (KeyError, TypeError, ValueError):
        return None
    age_h = (time.time() - ts) / 3600.0
    if age_h < 0 or age_h > LAST_RUN_CACHE_MAX_H:
        return None
    return age_h, date


def _last_run_cache_status(workflow_id: int) -> str:
    """本轮刚读到的那次 run 状态（queued / in_progress / completed…）；不是本轮的 → ""。

    为什么要把状态单独抖出来：Actions 端点只给 created_at，而「今天触发过」不等于
    「那一轮已经回仓」——daily-forecast 实测要跑 2~5 分钟（写死上限 15 分钟）。2026-12-18
    00:05 那轮 duty 就是拿「00:03 刚触发」当成了「回仓被拦」，自动派了 issue #48，
    而同一轮 00:06:49 就把当天预测推上去了。判据留在摘要那边，这里只多抬一个事实。
    只认 `written_ts` 距今 <900s 的条目（duty 每轮一个进程、30 分钟一轮，15 分钟
    足够隔开「本轮」与「上一轮」），免得拿一个陈旧的 in_progress 把真故障说没。
    """
    entry = _last_run_cache_read().get(str(workflow_id))
    if not isinstance(entry, dict):
        return ""
    try:
        if time.time() - float(entry["written_ts"]) > 900:
            return ""
        return str(entry.get("status") or "")
    except (KeyError, TypeError, ValueError):
        return ""


def _fetch_last_run(workflow_id: int, tok: str) -> tuple[tuple[float, str] | None, str]:
    """问一次 Actions API。成功 → ((age_h, 北京日期), "")；失败 → (None, 原因)。

    原因只放状态码/异常类名这类可判定的字，绝不放 token、URL 参数以外的东西。
    """
    url = f"https://api.github.com/repos/{REPO}/actions/workflows/{workflow_id}/runs"
    try:
        r = requests.get(url, headers={"Authorization": f"Bearer {tok}",
                                       "Accept": "application/vnd.github+json"},
                         params={"per_page": 1}, timeout=25, proxies=PX)
    except requests.RequestException as exc:
        return None, f"{type(exc).__name__}"
    if r.status_code != 200:
        return None, f"HTTP {r.status_code}"
    try:
        runs = (r.json() or {}).get("workflow_runs") or []
    except ValueError:
        return None, "响应不是 JSON"
    if not runs:
        return None, "workflow_runs 为空"
    try:
        # created_at 是 UTC ISO8601（形如 2026-10-20T18:26:16Z）
        ts = datetime.fromisoformat(str(runs[0]["created_at"]).replace("Z", "+00:00"))
    except (KeyError, TypeError, ValueError):
        return None, "created_at 解析失败"
    age_h = (datetime.now(timezone.utc) - ts).total_seconds() / 3600.0
    date = ts.astimezone(BJT).strftime("%Y-%m-%d")
    # 形状变了（没这个字段）就当不知道，不能编一个 completed 出来把红线说没
    status = str(runs[0].get("status") or "") if isinstance(runs[0], dict) else ""
    _last_run_cache_put(workflow_id, ts.timestamp(), date, status)
    return (age_h, date), ""


def _last_run_info(workflow_id: int, use_cache: bool = True) -> tuple[float, str] | None:
    """返回 (距上次触发小时数, 上次触发的北京日期)；实在拿不到才 None。

    2026-12-03 的教训：00:35→07:35 的 15 轮里 14 轮读不到这个状态（00:05、01:05、08:05
    又读到了 → 间歇性；本轮排查时同一个 12 次采样里仍有 2 次 `SSLError ... Max retries
    exceeded`、5.0s 才放弃，其余 10 次 0.8~1.3s 返回 200），而**旧版失败时 `return None`
    一条日志都不写**，事后连失败形状都复原不出来。于是同一轮
    里两个消费者一起瞎——daily-forecast 的补触发整晚没跑（当天预测到 08:05 才生成），
    摘要那边因为缺这个输入把「时序空窗」判成「回仓被拦」，自动派了张查不出故障的工单。
    现在：① 失败重试一次；② 拿不到就退回上次成功看到的触发时间（缓存 <26h）；
    ③ 无论走哪条兜底，都在 duty.log 留一行写明原因（每个 workflow 每轮最多一行——
    摘要与两个看门狗同一轮里都会读它，不该刷三遍）。
    无 token 是配置状态、不是本轮故障，交给摘要那边的红线去说，这里不留字。
    """
    tok = _gh_token()
    if not tok:
        return None                       # 配置状态，不是本轮故障：推送/派单侧各自会报
    reason = ""
    for attempt in range(1, LAST_RUN_ATTEMPTS + 1):
        got, reason = _fetch_last_run(workflow_id, tok)
        if got is not None:
            return got
        if attempt < LAST_RUN_ATTEMPTS:
            time.sleep(LAST_RUN_RETRY_PAUSE_S)
    if use_cache:
        cached = _last_run_cache_get(workflow_id)
        if cached:
            _warn_actions_once(workflow_id, f"⚠ Actions 状态取不到 wf={workflow_id}（{reason}）"
                                            f"→ 用 {cached[0]:.1f}h 前的缓存：上次触发 {cached[1]}")
            return cached
        _warn_actions_once(workflow_id, f"⚠ Actions 状态取不到 wf={workflow_id}（{reason}）"
                                        f"，且无 {LAST_RUN_CACHE_MAX_H:g}h 内缓存 → 本轮按未知保守判")
    else:
        _warn_actions_once(workflow_id, f"⚠ Actions 状态取不到 wf={workflow_id}（{reason}）"
                                        f"→ 本轮按未知保守判")
    return None


def _ci_last_run_age_h() -> float | None:
    """Challenge workflow 距上次触发的小时数（测试与旧调用点保留这个名字）。

    **故意不吃缓存**：Challenge 那一轮是去下注的。读不到状态时宁可这轮不补，
    也不能拿一个旧时间戳算出「已经 3h 没跑」然后多触发一轮——msgId=11 的私有读
    近期一直返回 0 条（登录态半失效），去重名单本就是残的，这时候多跑一轮
    challenge 的重复下单风险由不得我们用脏数据兜。daily-forecast 没有这个问题：
    它只生成/结算，不投注。
    """
    info = _last_run_info(CI_WORKFLOW_ID, use_cache=False)
    return info[0] if info else None


def _daily_last_run_info() -> tuple[float, str] | None:
    return _last_run_info(DAILY_WORKFLOW_ID)


def _dispatch_workflow(workflow_id: int) -> bool:
    """手动触发一轮 workflow（补跑）。返回是否成功受理。

    被拒也要留字：2026-12-03 排查时无法从 duty.log 区分「看门狗没试」和
    「试了被 API 拒」，因为两条路径都是静默 return False。
    """
    tok = _gh_token()
    if not tok:
        log(f"⚠ 补触发 wf={workflow_id} 没做：无 GitHub token")
        return False
    url = f"https://api.github.com/repos/{REPO}/actions/workflows/{workflow_id}/dispatches"
    try:
        r = requests.post(url, headers={"Authorization": f"Bearer {tok}",
                                        "Accept": "application/vnd.github+json"},
                          json={"ref": "main"}, timeout=25, proxies=PX)
    except requests.RequestException as exc:
        log(f"⚠ 补触发 wf={workflow_id} 失败: {type(exc).__name__}")
        return False
    if r.status_code in (204, 201):
        return True
    log(f"⚠ 补触发 wf={workflow_id} 被拒: HTTP {r.status_code}")
    return False


def _dispatch_ci_challenge() -> bool:
    return _dispatch_workflow(CI_WORKFLOW_ID)


def _dispatch_daily_ci() -> bool:
    return _dispatch_workflow(DAILY_WORKFLOW_ID)


def _daily_landed_today() -> bool:
    """当天（北京日）的 daily 产物是否已经在仓库里——一个不看 API 的本地事实。

    只看两个产物，跟 ops_digest.daily_products 同一口径：`import_manifest.json`
    在 = 那一轮跑了并有产出（哪怕当天体彩无在售、没有 predictions.json，
    2026-11-09 实测就是这个形状）。所以「两个都不在」才等价于「今天还没生成」。
    """
    day_dir = ROOT / "data" / "daily" / datetime.now(BJT).strftime("%Y-%m-%d")
    return (day_dir / "predictions.json").exists() or (day_dir / "import_manifest.json").exists()


def _maybe_dispatch_daily_ci() -> bool:
    """daily-forecast 今天还没跑过（或已 4h 没跑）时补一轮。

    GitHub 对公开仓的 cron 限流实测 24h 只有 4-6 次；而 daily-forecast 负责生成
    当天预测。2026-10-23 01:30 实测：上次 daily 是 10-22 23:15，10-23 的预测
    一直没生成 → 挑战池连续两轮「匹配0/候选0」，页面/结算/rho 也全停。
    只在「北京时间今天还没跑过」或「已超 DAILY_STALE_H（4h）」时补；2h 冷却防叠。

    2026-12-03 改：取不到状态时不再「保守不动」。当天是旧版的反面——
    Actions 状态 15 轮里 14 轮读不到，看门狗于是 8.5h 一次都没补触发，
    预测整天没生成；而 daily-forecast 幂等（结算会跳过已结算的），多跑一轮只多
    几分钟 runner，少跑一轮丢的是整天的样本。现在按本地产物决定：
    当天产物已在 = CI 显然跑过（缺的只是读数）→ 不叠；当天产物不在 → 照旧补，
    仍受同一个 2h 冷却约束，所以最坏是每 2h 多一轮，不会堆成一串并发 run。
    """
    info = _daily_last_run_info()
    today = datetime.now(BJT).strftime("%Y-%m-%d")
    if info is None:
        if _daily_landed_today():
            return False
        why = "状态取不到且当天产物缺失（保守补触发）"
    else:
        age_h, last_date = info
        if not (last_date < today or age_h >= DAILY_STALE_H):
            return False
        why = f"上次 {last_date}（{age_h:.1f}h 前）"
    marker = HOME / ".football-engine" / ".daily_watchdog_last"
    now = time.time()
    try:
        if marker.exists() and now - float(marker.read_text(encoding="utf-8").strip()) < DAILY_COOLDOWN_H * 3600:
            return False
    except (OSError, ValueError):
        pass
    if _dispatch_daily_ci():
        log(f"CI 看门狗: Daily Forecast {why}，已补触发一轮")
        try:
            marker.write_text(str(int(now)), encoding="utf-8")
        except OSError:
            pass
        return True
    return False


def _maybe_dispatch_ci(local_submitted: int) -> None:
    """CI 长时间没跑时补触发一轮。

    2026-10-21 更新：去重已改走服务端真值（challenge_hourly 用
    `api.my_predictions` 取 msgId=11 的「我已预测」列表并入去重名单），
    所以**不再需要「本地零提交」这道闸**——CI 与本机即使完全并发，
    后到的那个也会看到服务端多出来的记录而跳过，不会重复下单。

    保留的两条约束是防刷爆和防叠加，与重复投注无关：
      1) 只在 CI 距上次运行超过 CI_STALE_H 小时时才补，正常调度时不叠加；
      2) 每小时最多补一次（marker），避免 3 小时空档里 6 轮 duty 各触发
         一次、堆出一串并发 run（那会挤占 Actions 配额，反过来加剧限流）。

    `local_submitted` 参数保留只为兼容旧调用点与日志，不再参与判断。
    """
    age = _ci_last_run_age_h()
    if age is None:
        return
    if age < CI_STALE_H:
        return
    marker = HOME / ".football-engine" / ".ci_watchdog_last"
    now = time.time()
    try:
        if marker.exists() and now - float(marker.read_text(encoding="utf-8").strip()) < 3600:
            return
    except (OSError, ValueError):
        pass
    if _dispatch_ci_challenge():
        log(f"CI 看门狗: Challenge 已 {age:.1f}h 未跑，已补触发一轮")
        try:
            marker.write_text(str(int(now)), encoding="utf-8")
        except OSError:
            pass


def _local_submits() -> set[str]:
    """本地账本里投过的场次名（"主队 vs 客队"）。读不到就当空——只用于日志与对照。"""
    try:
        st = json.loads((ROOT / CHALLENGE_STATE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return set()
    return {str(r.get("match") or "") for r in (st.get("records") or []) if r.get("match")}


def _maybe_server_records_snapshot() -> None:
    """每次把服务端「我已预测」真值落盘，作为账本缺口的对照物。

    为什么需要：challenge_state.json 历史上出现过回写失败（5 条缺口），
    而那 5 条的服务端记录现在只能靠猜口径。以后每天存一份真值，
    一旦 state 再漏，就能直接 diff 出来、按当时的 market 码+赔率还原。
    成本很低（一次请求），但能让「账目对不上」从无解变成可追。

    落盘到 data/state/njstats/my_predictions/<YYYY-MM-DD>.json，
    每次覆盖当天（一天内多次轮询以最后一次为准，只会变多不会变少）。

    例外：服务端返回 0 条而本地有注单时**不覆盖**当天快照。半失效的旧 JWT
    就是这种表现（msgId=1 全板返回 232 场、msgId=11 静默返回 0 条），
    覆盖会把上午拿到的真值清成空表——对账行按服务端条数遍历，服务端一空
    它就报「仓库未记 0 条」，看起来一切正常。宁可留下旧快照 + 一条日志红线。
    """
    try:
        recs = api.my_predictions()
    except Exception as e:  # noqa: BLE001 - 快照失败绝不能影响值守
        log(f"server-snapshot: 取数失败 {type(e).__name__}")
        return
    if recs is None:
        # 2026-11-05→11-07 实测形状：私有端点非 200 时 my_predictions() 返回 None，
        # 旧代码在这里静默 return——没有日志、没有文件，摘要读最新的旧文件照样报
        # 「仓库未记 0 条」。静默比「写了个 0」更难发现，所以这条必须留字。
        log("server-snapshot: 私有端点取不到（不写快照，沿用旧文件）")
        return
    day = time.strftime("%Y-%m-%d")
    local_n = len(_local_submits())
    out_dir = ROOT / "data" / "state" / "njstats" / "my_predictions"
    if not recs and local_n:
        log(f"server-snapshot: 服务端真值 0 条而本地有 {local_n} 条注单 → 保留当天旧快照"
            "（缓存 JWT 可能只剩公开接口可用，见 ops_digest 红线 truth_snapshot_empty）")
    else:
        try:
            out_dir.mkdir(parents=True, exist_ok=True)
            payload = {
                "snapshot_at": time.strftime("%F %T"),
                "count": len(recs),
                "local_records": local_n,
                "note": ("msgId=11 账号私有「我已预测」服务端真值；与 challenge_state 对照用。"
                         "local_records = 写这份快照时本地账本的注单笔数"),
                "records": recs,
            }
            (out_dir / f"{day}.json").write_text(
                json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
            log(f"server-snapshot: 服务端真值 {len(recs)} 条")
        except OSError as e:
            log(f"server-snapshot: 写盘失败 {e}")

    # 站点赔率快照（含让球/大小球场次的 1x2 三档）。
    #
    # 为什么单独存：本地算 edge 用体彩官方赔率，而挑战赛按站点赔率结算，
    # 两者差约 10%（见 docs/CHALLENGE_ODDS_GAP_20261021.md）。站点赔率
    # 只在「当前板」可见，赛后就变了，不存下来永远没法回测「换成站点
    # 赔率算 EV 能不能提高命中」。每天存一份，攒够再做配对回放。
    try:
        board, why = api.board_fetch()
    except Exception as e:  # noqa: BLE001
        log(f"odds-snapshot: 取数失败 {type(e).__name__}")
        return
    if not board:
        # 拿不到场次就**不写**当天快照：这份文件是覆盖式的，一轮空响应会把当天
        # 上午攒下的 300+ 场清成 0 场，配对回放直接报废（同 my_predictions 在
        # 2026-11-05→11-07 的教训）。但必须留字：2026-11-26 21:35 起厂商 msgId=1
        # 在 HTTP 200 里返回「系统错误!!」，旧代码在这里 `if not board: return`
        # 一个字都不写，duty.log 上「odds-snapshot 行凭空消失」是唯一线索——
        # 于是运维摘要只能报「今天的站点赔率快照不在仓库里，查 duty 是否跑过、
        # 是否推成功」，把一条厂商侧故障派成查提交链路的 agent 工单（#29）。
        # 「根本没拿到响应」（None：无 JWT / HTTP 非 200）与「拿到了但 0 场」
        # 是两种形状，分开写，别混成一行。
        if board is None:
            log(f"odds-snapshot: 全板取数失败，不写快照，沿用旧文件；原因={why or '未知'}")
        else:
            log(f"odds-snapshot: 全板 0 场，不写快照，沿用旧文件；原因={why or '上游未给原因'}")
        return
    with_odds = [b for b in board if b.get("odds")]
    odds_dir = ROOT / "data" / "state" / "njstats" / "site_odds"
    try:
        odds_dir.mkdir(parents=True, exist_ok=True)
        (odds_dir / f"{day}.json").write_text(json.dumps({
            "snapshot_at": time.strftime("%F %T"),
            "total": len(board),
            "with_odds": len(with_odds),
            "note": "msgId=1 全板 + 站点赔率（挑战赛结算口径）。与 predictions 的体彩赔率对照用",
            "matches": [{"sid": b["sid"], "home": b["home"], "away": b["away"],
                         "kick_ts": b["kick_ts"], "odds": b["odds"]} for b in with_odds],
        }, ensure_ascii=False, indent=1), encoding="utf-8")
        log(f"odds-snapshot: 站点赔率 {len(with_odds)}/{len(board)} 场")
    except OSError as e:
        log(f"odds-snapshot: 写盘失败 {e}")


def _maybe_community_snapshot() -> None:
    """每天一轮把社区倾向落盘（站点无历史接口，只能自己攒）。"""
    marker = ROOT / "data" / "state" / ".community_snapshot_done"
    today = time.strftime("%Y-%m-%d")
    try:
        if marker.exists() and marker.read_text(encoding="utf-8").strip() == today:
            return
    except OSError:
        pass
    p = subprocess.run([str(ROOT / ".venv" / "bin" / "python3"),
                        "scripts/njstats_community_snapshot.py"],
                       cwd=ROOT, capture_output=True, text=True, check=False, timeout=300, encoding="utf-8", errors="replace")
    out = (p.stdout or p.stderr).strip().splitlines()
    log("community: " + (out[-1] if out else f"无输出 rc={p.returncode}"))
    if p.returncode == 0:
        try:
            marker.write_text(today, encoding="utf-8")
        except OSError:
            pass


def _maybe_strategy_snapshot() -> None:
    """每天一轮把站点回测策略的定义与汇总落盘（站点无历史接口，只能自己攒）。

    明细（联赛分布 + 周/月序列）体积 160KB，由脚本按 ISO 周门控，所以这里
    每天调用一次不会天天变大。marker 与社区快照同理：看日期而不是看文件在不在。
    """
    marker = ROOT / "data" / "state" / ".njstats_strategy_done"
    today = time.strftime("%Y-%m-%d")
    try:
        if marker.exists() and marker.read_text(encoding="utf-8").strip() == today:
            return
    except OSError:
        pass
    p = subprocess.run([str(ROOT / ".venv" / "bin" / "python3"),
                        "scripts/fetch_njstats_strategies.py"],
                       cwd=ROOT, capture_output=True, text=True, check=False,
                       timeout=180, encoding="utf-8", errors="replace")
    out = (p.stdout or p.stderr).strip().splitlines()
    last = out[-1] if out else f"无输出 rc={p.returncode}"
    # 脚本自己也带 strategies: 前缀（单独跑时用），这里别再叠一层
    log(last if last.startswith("strategies:") else f"strategies: {last}")
    if p.returncode == 0:
        try:
            marker.write_text(today, encoding="utf-8")
        except OSError:
            pass


def _maybe_djyy_snapshot() -> None:
    """快照超过 10h 才由本机直连抓一次，成功即提交（失败 2h 内不重试）。

    2026-10-22 归因：djyylive 的 Cloudflare 对 Worker 出口整体返回
    `cf-mitigated: challenge`（ORD/IAD/SJC/DFW 实测，连首页都 403），
    GitHub Actions 直连同样 403；重试、cookie、浏览器头都不改变结果。
    本机住宅网络直连 200，所以把「抓取」放在 duty，「消费」留给 CI：
    CI 每轮仍会尝试刷新，失败时保留仓库里这份快照。
    """
    age_h = float("inf")
    try:
        prev = json.loads((ROOT / DJYY_PATH).read_text(encoding="utf-8"))
        ts = datetime.fromisoformat(prev.get("extracted_at", ""))
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone.utc)
        age_h = (datetime.now(timezone.utc) - ts).total_seconds() / 3600
    except (OSError, ValueError, TypeError):
        pass
    if age_h < DJYY_MAX_AGE_H:
        return
    try:
        if time.time() - float(DJYY_MARKER.read_text(encoding="utf-8")) < DJYY_ATTEMPT_GAP_H * 3600:
            return
    except (OSError, ValueError):
        pass
    try:
        DJYY_MARKER.parent.mkdir(parents=True, exist_ok=True)
        DJYY_MARKER.write_text(str(time.time()), encoding="utf-8")
    except OSError:
        pass
    env = dict(os.environ)
    env.pop("DJYY_KEY", None)
    # 清空 DJYY_PROXY 只是别用 Worker 地址（Worker 出口被上游整体挑战）。
    # 注意：本机 urllib 会走系统代理，2026-10-23 实测比 Python 直连快 5 倍
    # （单请求 4.6s vs 26s）——不要为了「直连」去禁系统代理。
    env["DJYY_PROXY"] = ""
    try:
        p = subprocess.run([str(ROOT / ".venv" / "bin" / "python3"),
                            "scripts/fetch_djyy_ssr.py"],
                           cwd=ROOT, capture_output=True, text=True, env=env,
                           check=False, timeout=600, encoding="utf-8", errors="replace")
    except subprocess.TimeoutExpired:
        log("djyy: 抓取超时（>600s），保留旧快照")
        return
    out = (p.stdout or p.stderr).strip().splitlines()
    log(f"djyy({age_h:.1f}h): " + (out[-1] if out else f"无输出 rc={p.returncode}"))
    # fetch_djyy_ssr.py 无论成败都会写状态文件（_write_status 两边都调），失败那一份
    # 同样要入库 —— health-check 判「快照通道是否双断」吃的就是它。留在工作区里
    # 不提交，它就变成每轮 autostash 的固定撞车点（#41 的毒提交由此而来）。
    if p.returncode != 0:
        commit_push([DJYY_STATUS_PATH], "duty: DJYY 快照状态（本机抓取失败）")
        return
    # 状态文件必须跟本体一起走：fetch_djyy_ssr.py 两个都写，而名单里只有本体，
    # 于是它每轮都作为脏文件留在工作区被 --autostash 反复搬运。CI 侧同一条
    # daily-forecast 也在写同一个文件，pop 回来必然撞车 —— #41 的毒提交
    # （2b268b40a 只改 djyy_snapshot_status.json）就是这么造出来的。
    commit_push(DJYY_PATHS, "duty: DJYY 快照（本机住宅网络抓取）")


# ------------------------------------------------------------------ 并发锁
#
# 原先这把锁只写在 harness/run_duty.sh 里（2026-10-21 加，mkdir 而不是 flock：
# macOS 自带的 flock 只在部分版本有）。那正是 PROJECT.md「下一步②」记的缺陷
# ——脚本本身无锁，手动跑一轮撞上 :05/:35 就是两个进程并发
# `git pull --rebase --autostash` + 写 njstats_jwt + 写 challenge_state.json，
# 实测撞过一次（08:35:03 与 08:35:10 并存约 7 秒，侥幸没事）。
#
# 现在入口要从壳脚本换成 Qoder 自动化，壳要退役，所以锁必须搬进脚本本身：
# 否则删掉壳脚本 = 连同唯一那份并发保护一起删掉。
# 锁路径必须是**跨入口一致**的固定值。原先壳脚本用 ${TMPDIR:-/tmp}，
# 但 launchd 的 TMPDIR 是每用户私有目录（/var/folders/...），
# 而 launchd / Qoder 自动化 / 手工 shell 三者不一定拿到同一个值——
# 路径不一致 = 三个入口各锁各的，并发保护形同不存在。
# 凭据目录 ~/.football-engine 是所有入口都有的（本文件已经依赖它）。
LOCK = HOME / ".football-engine" / "duty.lock"
LOCK_STALE_SEC = 1800


def acquire_lock() -> bool:
    """拿到锁返回 True；已被占且锁龄未过陈限返回 False（调用方应直接退 0）。"""
    if LOCK.is_dir():
        try:
            age = time.time() - LOCK.stat().st_mtime
        except OSError:
            age = 0.0
        if age < LOCK_STALE_SEC:
            log(f"已有 duty 在跑（锁龄 {age:.0f}s），本轮跳过")
            return False
        log(f"清理陈锁（{age:.0f}s，进程被 kill -9 时不会自己清）")
        try:
            LOCK.rmdir()
        except OSError:
            return False
    try:
        LOCK.mkdir()
    except FileExistsError:
        log("抢锁失败（并发），本轮跳过")
        return False
    return True


def release_lock() -> None:
    try:
        LOCK.rmdir()
    except OSError:
        pass


def _locked_main() -> int:
    """进程级入口：壳脚本退役后，唯一能保证「同时只有一个 duty」的地方。

    `DUTY_SKIP_LOCK=1` 供手工调试用（明确知道自己不会撞车时）。
    测试直接调 main()，不走这里。
    """
    if os.environ.get("DUTY_SKIP_LOCK") == "1":
        return main()
    if not acquire_lock():
        return 0
    try:
        return main()
    finally:
        release_lock()


if __name__ == "__main__":
    # 本机值守是唯一跑在 Windows 上的生产入口：控制台默认 cp936，
    # 日志里的中文/符号（✅ ⚠ 🧹）会 UnicodeEncodeError 打断整轮（本机实测）。
    for _s in (sys.stdout, sys.stderr):
        if hasattr(_s, "reconfigure"):
            _s.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(_locked_main())
