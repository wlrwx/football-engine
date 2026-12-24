#!/usr/bin/env python3
"""运维摘要：把两条模型自动化里的确定性部分整段脚本化（2026-11-03）。

为什么：实测 Qoder 1.1.79 之后单笔模型请求的 credits 大幅上升，而巡检（4 次/天）
与对账（2 次/天）做的事几乎全是确定性的——跑脚本、数轮次、拆池、算命中率、对账、
按预登记日期判延期。连「零合格归因」原 prompt 自己都写着「直接引用日志里的
匹配/候选/最高，不要自己复算」。所以判定与计数搬到这里，由 duty 每轮调用
（48 次/天、零模型成本，覆盖比原来 4 次/天更密）；模型只在 red_flags 非空时
被叫起来做排障，一天一次足够。

复用而不重写：两池 n/命中率/ROI/打平线、速度巡检、近 7 天快照缺口、账目对账
全部来自 challenge_reconcile（它又复用 experiment_pace 与 challenge_review 的
冻结判据）。这里只补它明确拿不到的两块：duty.log 的轮次/异常/归因，以及配额与
新注字段完整性。

只读仓库与 ~/.football-engine/duty.log；只写 ~/.football-engine/ops_digest.{txt,json}。
不碰 data/state/、不碰 engine/、不 commit/push、不打印任何凭据。
退出码：0=无红线，1=有红线（要人或模型看一眼），2=脚本自身出错。
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import challenge_reconcile as cr  # noqa: E402

BJT = timezone(timedelta(hours=8))
HOME = Path.home()
DUTY_LOG = HOME / ".football-engine" / "duty.log"
OUT_TXT = HOME / ".football-engine" / "ops_digest.txt"
OUT_JSON = HOME / ".football-engine" / "ops_digest.json"
# 无头续期脚本写的健康结论（auth_dead = 登录态已无法自动续期）
SESSION_HEALTH = HOME / ".football-engine" / "njstats_session_health.json"
EXPECT_ROUNDS_PER_DAY = 48          # launchd :05/:35
SNAPSHOT_STALE_H = 26.0             # 超过一天没入库就是断链
GATE_EV_SITE = 2.0                  # 冻结门槛，只用于归因文案，不参与判定
# duty 每轮自述服务端真值笔数；带「而本地有 N 条注单」后缀的那条就是半失效 token。
TRUTH_RE = re.compile(r"server-snapshot: 服务端真值 (\d+) 条(?:而本地有 (\d+) 条注单)?")
# 真值快照每天每轮都会重写，26h 没更新就说明采集中断（11-05→11-07 是整整三天没文件）。
TRUTH_STALE_H = 26.0

LINE_RE = re.compile(r"^(\d{2}-\d{2}) (\d{2}):\d{2}:\d{2} (.*)$")
# 「匹配0」那种零合格行**没有**「最高」字段（2026-11-03 实测），所以它必须可选：
# 要求它存在会让数据洞那一类归因直接返回 None，正好漏掉最该报的症状。
ZERO_RE = re.compile(r"零合格.*?池(\d+)/匹配(\d+)/候选(\d+)(?:/最高([+-]?\d+(?:\.\d+)?)%)?")
# 一轮 duty 恰好留一条这个标记：成功轮是 mint(新)/mint(无变化)，失败轮是登录/网络提示。
# 不能数日志行数——一轮会写 5~7 行（实测 24h 有 276 行，其实只有 46 轮）。
ROUND_MARK_RE = re.compile(r"mint\(|需人工登录|下轮自动重试")
SECRET_RE = re.compile(r"eyJ[A-Za-z0-9_.\-]{20,}|ghp_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}")

# 症状 → 人的动作。**顺序即优先级**：每行只取第一个匹配的规则，
# 因为 5xx 那条消息里也含「mint 失败」字样，排在 mint 后面就会被误分类成登录问题。
ERROR_RULES = (
    ("upstream", r"站点 API 服务端故障|站点 API 恢复|HTTP 5\d\d",
     "厂商 API 网关 5xx，与登录态无关（实测带/不带 cookie 都 502）；等厂商恢复，**不要人工播种**"),
    ("branch", r"duty 不在 main",
     "有进程/agent 切走了 duty 仓库的分支；确认已切回 main，并查是谁切的（2026-11-04 是执行器在大号仓库里 checkout）"),
    ("mint", r"需人工登录|mint 失败|\b401\b",
     "需用户跑 ./fe-agent seed（绝不尝试自动过验证码）"),
    ("credentials", r"Bad credentials|Permission denied|Authentication failed",
     "认证被拒：SSH 先跑 ssh -T git@github-football-engine 查 deploy key；REST 才需更新 github_token（./fe-agent ghtoken）"),
    # push/pull 失败多是代理/网络，不是凭据（2026-11-13 实测：Clash 进程死 → SSH 全失败，
    # 旧规则归成 credentials 叫人换 token，而 remote 走 SSH 根本不用 token）。
    ("git", r"push 失败|pull 失败|Could not read from remote repository",
     "git 读写失败：多为代理/网络（ssh 配置已带直连回退）；持续不恢复跑 "
     "ssh -T git@github-football-engine 实测，别先改 token"),
    ("network", r"ReadTimeout|SSLError|CERTIFICATE_VERIFY_FAILED|网络恢复",
     "站点/网络抖动，下轮自愈；持续不恢复才需人看"),
    ("djyy", r"blocked_by_edge|DJYY.*403",
     "已知 Cloudflare 拦截；快照补位生效即不算故障，不要改 cf-proxy/workflow"),
)
# 成功轮次的标记。**odds-snapshot 只认成功那种写法**：2026-11-27 起失败也写行
# （全板取数失败 / 全板 0 场），整族前缀当成功会把厂商故障洗成「本轮成功」，
# error_upstream 于是每轮开头被解除——#29 那张查错方向的工单就是这么派出去的。
SUCCESS_RE = re.compile(r"已推:|1x2:|odds-snapshot: 站点赔率")
# duty 的全板（msgId=1）取数结论，两个方向都要认：
#   成功 = 「odds-snapshot: 站点赔率 N/M 场」
#   失败 = 「odds-snapshot: 全板取数失败…；原因=X」/「odds-snapshot: 全板 0 场…；原因=X」
#          （以及改前就有的异常行「odds-snapshot: 取数失败 Timeout」）
ODDS_OK_RE = re.compile(r"odds-snapshot: 站点赔率 \d+/\d+ 场")
ODDS_BAD_RE = re.compile(r"odds-snapshot: (?:全板取数失败|全板 0 场|取数失败)(?:.*?原因=(?P<why>.+))?")


def mask(text: str) -> str:
    return SECRET_RE.sub("<凭据已掩码>", text)


def hour_keys(now: datetime, hours: int = 24) -> list[str]:
    return [(now - timedelta(hours=i)).strftime("%m-%d %H") for i in range(hours)][::-1]


def parse_log(text: str) -> list[tuple[str, str]]:
    out = []
    for line in text.splitlines():
        m = LINE_RE.match(line.strip())
        if m:
            out.append((f"{m.group(1)} {m.group(2)}", m.group(3)))
    return out


def recent(parsed: list[tuple[str, str]], now: datetime) -> list[tuple[str, str]]:
    keys = set(hour_keys(now))
    return [(k, body) for k, body in parsed if k in keys]


def round_summary(rows: list[tuple[str, str]], now: datetime) -> dict:
    keys = hour_keys(now)
    marks = [(k, b) for k, b in rows if ROUND_MARK_RE.search(b)]
    seen = {k for k, _ in marks}
    missing = [k for k in keys if k not in seen]
    return {"rounds": len(marks), "expect": EXPECT_ROUNDS_PER_DAY,
            "missing_hours": missing, "missing_count": len(missing)}


def error_summary(rows: list[tuple[str, str]]) -> dict:
    """每类症状的条数，以及「最后一次出错之后是否已有成功轮次」（=已自愈）。"""
    last_ok = max((i for i, (_, b) in enumerate(rows) if SUCCESS_RE.search(b)), default=-1)
    out = {}
    hits: dict[str, list[int]] = {}
    for i, (_, body) in enumerate(rows):
        for code, pattern, _action in ERROR_RULES:
            if re.search(pattern, body):
                hits.setdefault(code, []).append(i)
                break          # 每行只归一类，按 ERROR_RULES 顺序取优先级最高的
    for code, _pattern, action in ERROR_RULES:
        idx = hits.get(code)
        if not idx:
            continue
        out[code] = {"count": len(idx), "resolved": max(idx) < last_ok, "action": action}
    return out


def attribution(rows: list[tuple[str, str]]) -> dict | None:
    """最后一轮「零合格」的归因。只引用日志字段，不复算。"""
    for _, body in reversed(rows):
        m = ZERO_RE.search(body)
        if not m:
            continue
        pool_n, matched, cand = int(m[1]), int(m[2]), int(m[3])
        top = float(m[4]) if m[4] else None
        if matched == 0:
            kind, detail = "coverage_gap", "匹配0：当天预测没落库（没生成还是回仓被拦，见红线）"
        elif top is None:
            kind, detail = "unknown", f"匹配{matched}/候选{cand}，日志未给最高 ev_site，无法归因"
        elif top < GATE_EV_SITE:
            kind, detail = "price_gap", f"价差不足：最高 {top}% < {GATE_EV_SITE}% 门槛，属正常零合格"
        else:
            kind, detail = "other", f"匹配{matched}/候选{cand}/最高{top}% 却未提交，需人看门槛与上界"
        return {"pool": pool_n, "matched": matched, "candidates": cand, "max_ev": top,
                "kind": kind, "detail": detail, "line": mask(body)}
    return None


def state_summary(state: dict) -> dict:
    records = state.get("records") or []
    pools = {"E8": 0, "E10": 0}
    missing_fields = 0
    for r in records:
        if r.get("gate") != "ev_site":
            continue
        exp = r.get("exp") or "E8"
        pools[exp if exp in pools else "E8"] += 1
        if not all(k in r for k in ("gate", "ev_site", "site_odds")):
            missing_fields += 1
    return {"week": state.get("week"), "used": state.get("used"), "quota": state.get("quota"),
            "records": len(records), "pools": pools, "missing_fields": missing_fields}


def truth_check(rows: list[tuple[str, str]]) -> dict | None:
    """近 24h 最后一次「服务端真值」自述是不是 0 条而本地有注单。

    两个同族形状，别混：① 半失效 JWT（2026-11-08 用过期 token 实测）：
    msgId=1 全板照常 232 场、msgId=11 却 HTTP 200 + 空 body，旧代码把 count=0
    写进当天快照，覆盖上午的真值；② 私有端点非 200（2026-11-05→11-07 实测）：
    my_predictions() 返回 None，旧代码**连日志都不写**。本条只认「写进日志的
    最后一次自述是 0 条而本地有注单」；②那种"没有文件"的静默由
    truth_snapshot_age_h() + truth_snapshot_stale 兜（文件在不在是不依赖日志排版的事实）。
    """
    last = None
    for _k, body in rows:
        m = TRUTH_RE.search(body)
        if m:
            last = m
    if not last:
        return None
    count, local = int(last.group(1)), last.group(2)
    if count == 0 and local:
        return {"count": 0, "local_records": int(local)}
    return None


def truth_snapshot_age_h(now: datetime | None = None) -> float | None:
    """最新一份「我已预测」真值快照的年龄（小时）；没有可用快照返回 None。

    取文件而不是取日志：2026-11-05→11-07 那三天既没有日志也没有文件，而摘要
    仍按「最新的旧文件」报「未记 0 条」。文件时间戳是唯一不依赖日志排版的证据。
    """
    d = cr.STATE / "njstats" / "my_predictions"
    files = sorted(d.glob("*.json")) if d.exists() else []
    if not files:
        return None
    try:
        snap = json.loads(files[-1].read_text(encoding="utf-8"))
        ts = datetime.strptime(snap.get("snapshot_at", ""),
                               "%Y-%m-%d %H:%M:%S").replace(tzinfo=BJT)
    except (OSError, ValueError, TypeError):
        return None
    return ((now or datetime.now(BJT)) - ts).total_seconds() / 3600


def board_outage(rows: list[tuple[str, str]]) -> dict | None:
    """全板（msgId=1）现在是不是取不到数：最后一族 odds-snapshot 行是失败行才算。

    为什么单列一条，而不是复用 error_upstream：`resolved` 判的是「出错行之后有没有
    成功行」，而 duty 一轮里 mint 502 写在开头、「已推」写在结尾——同一个故障每轮
    都被自己末尾的提交洗成「已自愈」（2026-11-26 00:05 那轮 mint 直接失败退出，
    所以洗不掉，派单机按 ROOT_CAUSES 压住了症状；11-27 00:06 走的是缓存 JWT，
    洗干净了，于是照派 #29）。这条只顺着 odds-snapshot 自己那一族行看，
    跟同轮其它行谁先谁后无关，形状稳定。

    近 24h 一条 odds 行都没有（机器没跑 / 采集步没执行）返回 None：那种形状
    仍然是提交链问题，照旧走可派单的 today_site_odds_missing。
    """
    bad: str | None = None
    for _k, body in rows:
        if ODDS_OK_RE.search(body):
            bad = None
            continue
        m = ODDS_BAD_RE.search(body)
        if m:
            bad = (m.group("why") or "").strip() or "未记原因"
    if bad is None:
        return None
    return {"why": bad[:80]}


def session_health() -> dict | None:
    """最近一次无头续期的结论，只认 auth_dead。

    auth_dead = remember-me 也失效了，缓存 JWT 烧完（约 20h）就再也续不上——
    这是**提前**预警：人还有余量从容播种，不用等 truth_snapshot_* 真正断掉。
    vendor（厂商 5xx）已有 error_upstream 专门报，ok/文件缺失都无事，不重复。
    """
    try:
        d = json.loads(SESSION_HEALTH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(d, dict) or d.get("result") != "auth_dead":
        return None
    return d


def snapshot_commit_age_h() -> float | None:
    p = subprocess.run(["git", "log", "-1", "--format=%ct", "--", "data/state/njstats/"],
                       cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8",
                       errors="replace", check=False, timeout=60)
    if p.returncode != 0 or not p.stdout.strip().isdigit():
        return None
    return (datetime.now(BJT).timestamp() - int(p.stdout.strip())) / 3600


# 新北京日里「今天还没跑过」能原谅多久（小时）。daily-forecast 的 cron 是
# `15,45 * * * *`，新日首轮最早 00:15、约 2 分钟跑完回仓；duty 看门狗最迟在 :35 补一轮。
# 超过这个点当天还是空的，就不能再算「时序空窗」——2026-12-03 实测：状态读到的那三轮
# （00:05 / 01:05 / 08:05）全都写着「这是时序空窗，不是回仓被拦」，红线 0 条，
# 而当天预测真的直到 08:07 才由看门狗补出来。判据仍是 CI 自己报的事实，不猜时钟。
NOT_DUE_GRACE_H = 2.5

# 「今天这一轮触发过」不等于「那一轮已经回仓」——Actions API 给的是 run 的 created_at，
# 那一轮还在跑的时候产物本来就不可能进仓库，这一段空窗是必然的，不是故障。
# 实测尺寸（2026-12-18 issue #48 排查，近 100 轮 daily-forecast 的 created_at→updated_at，
# conclusion 全为 success）：中位数 2.35 分钟、最长 5.2 分钟；workflow 自己写死
# `timeout-minutes: 15`（.github/workflows/daily-forecast.yml）。
# 00:05 那轮 duty 读到的正是 00:03:11 触发、还在跑的那一轮（它本轮的 pull 在 00:05:0x，
# 而那一轮到 00:06:49 才推上 main）：当天目录空 + forecast_today=True
# → 旧判据直接落 `hole`（= 唯一会被派成 agent 工单的 `prediction_coverage_gap`），
# 00:06:09 建了 issue #48，而同一轮 daily-forecast 00:06:49 就把 predictions.json 推了进来。
# 取 0.5h：既覆盖 15 分钟的 runner 上限，也不多于 duty 的轮距（:05/:35），
# 真回仓被拦（11-04 分支保护那种）最迟在下一轮照样喊出来，不会被这个窗吞掉。
FORECAST_LANDING_GRACE_H = 0.5
# Actions run 里「还没跑完」的状态集合（GitHub Docs: workflow run 的 status 枚举）。
# 只有落在这个集合里才算「还在路上」；`completed` 与任何没见过的字样一律按「已结束」处理——
# 方向是宁吵不漏：认错了顶多早一轮喊洞，反过来会把真拦推说成「还在跑」。
FORECAST_RUN_LIVE_STATES = frozenset(
    {"queued", "requested", "waiting", "pending", "in_progress"})


def slate_reason(day_dir: Path) -> str:
    """daily 自己写的休市/空盘标记，返回 reason；空串 = 没有 / 不可信。

    为什么摘要也得读它：#167 只把这份标记接进了 CI 侧的 `engine/selfcheck.py`，
    duty 摘要这条链没跟上——2026-12-23、24 两天 slate_status 早写着
    `no_fixtures_for_date`（当天无在售），摘要仍拿「manifest 在、predictions 不在」
    喊 prediction_pending，把人叫去看一条没坏的路。
    判定口径与 `engine/selfcheck._load_empty_slate` 一致：缺失、损坏、
    status 不是 empty_slate 一律算没有（宁可照旧喊，也不要拿坏文件闭嘴）。
    """
    try:
        data = json.loads((day_dir / "slate_status.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    if isinstance(data, dict) and data.get("status") == "empty_slate":
        return str(data.get("reason") or "no_fixtures_for_date")
    return ""


def daily_products(day_dir: Path, today_iso: str, forecast_last_date: str = "",
                   forecast_age_h: float | None = None,
                   forecast_run_status: str = "",
                   now: datetime | None = None) -> dict:
    """当天 daily 目录的事实：预测在不在、manifest 在不在、今天这一轮 CI 跑过没有。

    `forecast_last_date` 由 duty 传（它本来就为看门狗查这个 API）：最近一次
    daily-forecast **触发**的北京日期。空串 = 取不到 = 未知（见 coverage_state 的 unknown）。
    `forecast_age_h` 是同一批输入里的「距那次触发过了几小时」，用来给时序空窗划上限，
    也用来认「那一轮还在回仓路上」（见 FORECAST_LANDING_GRACE_H）。
    `forecast_run_status` 是同一轮读到的那次 run 状态（completed / in_progress…）；
    空串 = 本轮没读到（API 挂了，或只能拿旧缓存）——那就当不知道，默认行为保持保守。
    """
    now = now or datetime.now(BJT)
    return {"predictions": (day_dir / "predictions.json").exists(),
            "manifest": (day_dir / "import_manifest.json").exists(),
            # 休市/空盘理由（空串=没有）：当天本来就没场次可投时，缺 predictions 是正常结果
            "empty_slate": slate_reason(day_dir),
            "forecast_today": (forecast_last_date == today_iso) if forecast_last_date else None,
            "forecast_last_date": forecast_last_date,
            "forecast_age_h": forecast_age_h,
            "forecast_run_status": forecast_run_status,
            # True = 本轮还在跑（产物不在是应该的）；False = 已跑完；None = 不知道
            "forecast_running": (forecast_run_status in FORECAST_RUN_LIVE_STATES)
                                if forecast_run_status else None,
            # 这个北京日已经过了多久：00:35 → 0.58，08:05 → 8.08
            "elapsed_today_h": round(now.hour + now.minute / 60.0, 2)}


def coverage_state(daily: dict | None) -> str:
    """「匹配0」在 daily 产物侧的形状：
    overlap / empty_slate / pending / not_due / not_generated / landing / stuck / unknown / hole。

    只有 **hole**（今天这一轮 CI 跑过了却什么都没落库）才够格说「回仓被拦」——
    2026-12-03 那张工单就是栽在这里：Actions 状态读不到时旧判据把「看不见」
    直接算成「回仓被拦」，而真因是当天那一轮根本没跑（GitHub cron 限流 +
    duty 看门狗读不到状态整晚没补触发）。
    """
    d = daily or {}
    if d.get("predictions"):
        return "overlap"
    if d.get("empty_slate"):
        # 休市/空盘日：daily 已写明当天没有场次，产物本来就不该在（12-23/24 实测）。
        # 排在 manifest 前面：空盘日 import_manifest 常常照写（拉了源文件才发现没盘）。
        return "empty_slate"
    if d.get("manifest"):
        return "pending"
    if d.get("forecast_today") is None:
        return "unknown"
    if d.get("forecast_today") is False:
        elapsed = d.get("elapsed_today_h")
        # 没有 elapsed 输入（旧的调用方）时保持 #101 的老行为：算时序空窗，不喊洞
        return "not_due" if elapsed is None or elapsed < NOT_DUE_GRACE_H else "not_generated"
    age = d.get("forecast_age_h")
    running = d.get("forecast_running")
    has_age = isinstance(age, (int, float))
    if running is True:
        # CI 自己说那一轮还没结束：产物本来就不该已经回仓。runner 上限 15 分钟，
        # 拖过 NOT_DUE_GRACE_H（2.5h）还在「跑」就是队列/runner 卡住了——那是另一件事
        # （今天没产出、且不是拦推），单独成类喊人，不派 agent 去查一条没坏的 push。
        return "landing" if not has_age or age < NOT_DUE_GRACE_H else "stuck"
    if running is False:
        # CI 说这一轮已经结束：只给一个「runner 已推、本机本轮 pull 在后头」的落地窗口，
        # 超窗就是 11-04 那种「绿了（或红了）而东西就是没进仓」。
        return "landing" if has_age and age < FORECAST_LANDING_GRACE_H else "hole"
    # 状态未知（旧调用方，或 duty 本轮只吃到旧缓存）：保持改判前的行为，
    # 只拿时间窗软化；没 age 就照旧喊洞——宁吵不漏。
    return "landing" if has_age and age < FORECAST_LANDING_GRACE_H else "hole"


def coverage_note(daily: dict | None) -> str:
    """not_due / landing / empty_slate 只写进正文、不占红线位：派单器按 code 派单，模型只在有红线时才被叫醒。"""
    state = coverage_state(daily)
    if state == "empty_slate":
        return (f"当天没有可投场次（slate_status=empty_slate/{(daily or {}).get('empty_slate')}），"
                "daily 不产 predictions.json 是正常结果——既不是没跑过，也不是回仓被拦")
    if state == "landing":
        d = daily or {}
        age = d.get("forecast_age_h")
        since = f"{age:.2f}h 前" if isinstance(age, (int, float)) else "刚"
        why = (f"还在跑（status={d.get('forecast_run_status')}）"
               if d.get("forecast_running") is True else "刚结束，还没到本机这一轮的 pull")
        return (f"当天 data/daily/ 两个产物还不在，但 daily-forecast 最近一轮是 "
                f"{d.get('forecast_last_date') or '?'} {since}触发的，{why}"
                f"——产物本来就不该已经回仓，不是回仓被拦；下一轮 duty 再认")
    if state != "not_due":
        return ""
    return (f"当天 data/daily/ 两个产物都不在，但 daily-forecast 今天这一轮还没跑过"
            f"（上次 {daily.get('forecast_last_date') or '?'}）——新北京日的首轮最早 00:15，"
            f"{NOT_DUE_GRACE_H:g}h 内算时序空窗，不是回仓被拦")


def truth_cause(board_down: dict | None, session_dead: dict | None) -> tuple[str, str]:
    """truth_snapshot_* 的成因口径，返回（判因, 人的动作）。

    写死一句就会指错方向：两种成因的修法正好相反（2026-12-23 定下的判别法）。

      ① 厂商侧：全板（msgId=1）本身就 0 场或取数失败，私有端点（msgId=11）跟着
         没数据——2026-12-20 起就是这种（消息「预测挑战功能已暂停」）。修法是等厂商，
         **播种改不动厂商侧**，叫人登录只会白跑。
      ② 登录态半失效：全板照常出数，msgId=11 却 HTTP 200 + 0 条（2026-11-08 实测），
         或无头续期已写 auth_dead——只有这种该叫人在浏览器重新登录播种。

    全板证据优先于续期结论：全板取不到时，「真值 0 条」已经被厂商解释完了。
    """
    if board_down:
        why = str(board_down.get("why") or "未记原因")
        extra = ("" if not session_dead else
                 f"（另：无头续期已判 auth_dead（{session_dead.get('at', '?')}），"
                 "等厂商恢复后跑 ./fe-agent seed 重登一次）")
        return (f"厂商侧全板取不到数（{why}）",
                f"全板 msgId=1 本身就取不到（{why}），私有端点 msgId=11 跟着没数据，与登录态无关："
                f"等厂商恢复，**不要播种、不要改账本**，也别把旧快照当今天的真值；"
                f"恢复后 duty 首轮会自己补上{extra}")
    if session_dead:
        return ("登录态已无法自动续期（auth_dead）",
                f"无头续期已判 auth_dead（{session_dead.get('at', '?')}）：让用户跑 ./fe-agent seed "
                "在浏览器重新登录再播种；修好前别把旧快照当今天的真值，也别改账本")
    return ("缓存 JWT 半失效（全板正常、私有端点静默返回空）",
            "半失效的旧 JWT 只剩公开接口能用（全板正常、私有端点静默返回空）："
            "让用户在浏览器重新登录再播种（./fe-agent seed），别改账本、也别信这份空快照；"
            "若 JWT 解出来仍在效期，那就不是登录态，而是 msgId=11 被降级/网关变更或解析退化"
            "——查 duty.log 的 server-snapshot 行")


def build_red_flags(rounds: dict, errors: dict, attr: dict | None, st: dict,
                    snap_age: float | None, account_line: str, today_site_odds: bool,
                    truth: dict | None = None,
                    truth_age: float | None = None,
                    daily: dict | None = None,
                    session_dead: dict | None = None,
                    board_down: dict | None = None) -> list[dict]:
    flags: list[dict] = []

    def add(code, detail, action):
        flags.append({"code": code, "detail": detail, "action": action})

    if rounds["missing_count"] >= 2:
        add("duty_missing_hours",
            f"过去24h 缺 {rounds['missing_count']} 个整小时（{'、'.join(rounds['missing_hours'][:6])}）",
            "机器合盖/未运行；漏掉的逐时样本不可补，检查电源与唤醒设置")
    for code, info in errors.items():
        if not info["resolved"]:
            add(f"error_{code}", f"{code} 出现 {info['count']} 次且之后无成功轮次", info["action"])
    if attr and attr["kind"] == "coverage_gap":
        # 「匹配0」的成因完全不同，用 daily 自己的产物 + CI 报的触发事实区分（不用猜时钟）：
        # predictions.json 在 = 有预测但零命中 → 多半是译名/覆盖，不是数据洞
        #   （2026-11-10 实例：我方写"诺茨郡"、站点写"诺斯郡"，别名漏一条就丢一注）；
        # predictions 缺、manifest 在 = daily 跑过但当天没产出（2026-11-09 实测：体彩当日无在售）；
        # 两个都缺 + 今天没跑过 = 新日 :0x 那几轮的时序空窗（not_due），
        #   空窗超过 NOT_DUE_GRACE_H 就是「未生成」（2026-12-03 实测空窗 8.5h 无人报）；
        # 两个都缺 + Actions 状态读不到 = 「看不见」（unknown），不能替 CI 断言回仓被拦；
        # 两个都缺 + 今天刚触发 = 那一轮还在跑/刚推完还没 pull（landing），也不喊洞；
        # 两个都缺 + 今天这一轮**已经结束且超窗** = 没产出/没回仓，那才是 11-04 那种数据洞。
        state = coverage_state(daily)
        d = daily or {}
        if state == "overlap":
            add("pool_no_overlap",
                "有预测但今天站点池零命中：预测已产出，是「没对上」而不是「没产出」",
                "先查译名差异（实例：诺茨郡 vs 诺斯郡），再查站点是否真没覆盖该联赛；"
                "别当数据洞、别改门槛")
        elif state == "pending":
            add("prediction_pending",
                "当天预测未产出：daily 已跑（import_manifest 在）但没有 predictions.json",
                "先查体彩当天是否有在售（编号日期==今天）：无在售=当日无机会，属正常；"
                "有在售却没产出，才查那一轮 CI 是否红/回仓是否被拦")
        elif state == "empty_slate":
            # 休市/空盘日：daily 已在 slate_status.json 写明当天没场次（12-23、24 连红
            # 两天的 prediction_pending 就是这个形状）。与 not_due/landing 同一处理：
            # 只在正文留一行（collect 里的 coverage_note），不占红线位——红线会派单、
            # 会叫醒模型，而当天没有任何东西要修。判定只多分这一类：slate 文件缺失、
            # 损坏或 status 不是 empty_slate 时，上面的 prediction_pending 照旧喊。
            pass
        elif state == "stuck":
            add("prediction_run_stuck",
                (f"当天 data/daily/ 两个产物都不在，而今天这一轮 daily-forecast 触发已 "
                 f"{d.get('forecast_age_h'):.1f}h 还在「{d.get('forecast_run_status') or '?'}」"
                 "（runner 上限 15 分钟）" if isinstance(d.get("forecast_age_h"), (int, float)) else
                 f"当天产物都不在，而今天这一轮 daily-forecast 迟迟不结束"
                 f"（status={d.get('forecast_run_status') or '?'}）"),
                "是那一轮自己卡住了（排队/runner），不是回仓被拦：先看 gh run list 里它的 status，"
                "必要时在 Actions 页面 cancel 掉等下一轮；duty 看门狗会在 4h 后补触发。"
                "不要改提交链、不要改门槛")
        elif state == "landing":
            # 2026-12-18 issue #48：这一类和 not_due 一样只是时序（触发的瞬间必然没有产物），
            # 只是形状相反——not_due 是「今天还没触发」，landing 是「今天刚触发、还没跑完」。
            # 超窗（≥ FORECAST_LANDING_GRACE_H）仍落回下面的 hole，真拦推不会被藏住。
            pass
        elif state == "not_due":
            # 2026-11-16：每天北京 00:00 后的第一轮 duty（:05）必然看到「两个都缺」——
            # daily-forecast 是新日 00:15 之后才跑，产物那时还不存在是应该的。
            # 这一类只在正文留一行（collect 里算进 coverage_note），不喊红线：
            # 红线会派 agent 工单，而 11-10 起连开七张（#12/#14/#16/#18/#21/#22/#24）
            # 查的全是同一个不存在的数据洞，真洞反被淹在噪声里。
            pass
        elif state == "not_generated":
            age = d.get("forecast_age_h")
            since = f"，距今 {age:.1f}h" if isinstance(age, (int, float)) else ""
            add("prediction_not_generated",
                (f"当天预测未生成：今天这一轮 daily-forecast 还没跑过"
                 f"（上次 {d.get('forecast_last_date') or '?'}{since}"
                 f"，已过新北京日 {NOT_DUE_GRACE_H:g}h 宽限窗）"),
                "是「没生成」不是「回仓被拦」：GitHub 对公开仓的 schedule 限流（实测每天只落地 1~2 次），"
                "duty 看门狗会按 2h 冷却补触发；先 gh run list --workflow daily-forecast.yml 确认补没补上，"
                "补不上才查这台机器到 api.github.com 的链路与 token；别动提交链、别动门槛")
        elif state == "unknown":
            add("prediction_status_unknown",
                (f"当天 data/daily/ 两个产物都不在，而 daily-forecast 今天有没有跑过**取不到**"
                 f"（Actions 状态读不到；本地缓存里最近一次是 {d.get('forecast_last_date') or '无'}）"),
                "症状与回仓被拦一样，但这条是「看不见」不是「查到了没落库」：先实测 "
                "gh run list --repo wlrwx/football-engine --workflow daily-forecast.yml；"
                "红/压根没跑=生成侧（duty 看门狗补触发），绿且当天跑过=才轮到查回仓被拦（11-04 那种）。"
                "读不到本身多半是这台机器的 GitHub API 链路问题，不是 CI 的 git push 坏了")
        else:
            add("prediction_coverage_gap", attr["detail"],
                "确认是「回仓被拦」的形状：daily-forecast 今天这一轮**跑过**（Actions API 读到的），"
                "而 data/daily/<今天>/ 两个产物都不在 → 查那一轮是否红、回仓 push 是否被拦（11-04 分支保护那种）")
    if attr and attr["kind"] in ("other", "unknown"):
        add("zero_qualify_unexplained", attr["detail"], "只读排查门槛/上界，绝不为了有注可投而改门槛")
    if snap_age is None or snap_age > SNAPSHOT_STALE_H:
        add("snapshot_not_committed",
            "快照从未入库" if snap_age is None else f"快照已 {snap_age:.1f}h 未入库",
            "样本只活在本机等于没攒；查 duty 的 commit_push 与远端权限")
    if board_down:
        # 厂商全板 msgId=1 取不到数：断供在厂商侧，不在提交链。
        # 两个形状都要喊，但都不是 agent 工单：
        #   当天文件已不在 = E8/E10 少一天样本（#29 就是这个形状派出去的）；
        #   当天文件还在 = 上午攒的那份之后不再更新，11-26 21:35→23:35 三连败
        #     就是这么静默过去的——旧判据只看文件在不在，晚上根本不会报。
        # code 是派单器的唯一路由依据，所以这里换新 code；沿用
        # today_site_odds_missing 等于派 agent 去查一条没坏的 git push。
        add("odds_board_upstream",
            ("今天的站点赔率快照不在仓库里，而 duty 记录全板取不到数"
             f"（{board_down['why']}）") if not today_site_odds else
            (f"站点赔率快照今天不再更新：duty 记录全板取不到数（{board_down['why']}）"),
            "厂商全板 msgId=1 侧故障：duty 在跑、也在推其它快照，恢复后首轮自动补当天文件；"
            "等厂商恢复，别改提交链、别改门槛、别人工播种")
    elif not today_site_odds:
        add("today_site_odds_missing", "今天的站点赔率快照不在仓库里",
            "E8/E10 的配对回放前提；查 duty 是否跑过、是否推成功")
    m = re.search(r"仓库未记 (\d+) 条", account_line)
    if m and int(m[1]) > 0:
        add("account_gap", account_line, "历史上出过让球注漏记；逐场核对后再决定要不要补")
    if session_dead:
        add("njstats_session_expiring",
            f"登录态无法自动续期（{session_dead.get('at', '?')}：{session_dead.get('detail', '')}）",
            "网关 JWT 实测可活 7 天+（20h 只是 mint 续期上限、不是失效时间）：不用抢时间但别拖，"
            "择机跑 ./fe-agent seed；厂商 5xx 不算此类（已按上游单独报）")
    if truth:
        cause, action = truth_cause(board_down, session_dead)
        add("truth_snapshot_empty",
            f"最后一次服务端真值 0 条，而本地账已有 {truth['local_records']} 条注单（判因：{cause}）",
            action)
    # 「文件断更」与「空返回」是两种形状：前者连日志都没有（11-05→11-07 三天没文件），
    # 只能靠文件时间戳发现。厂商 5xx 已由 error_upstream 报（修法是等），同根因不重复报。
    if st.get("records") and (truth_age is None or truth_age > TRUTH_STALE_H):
        if not any(f["code"] == "error_upstream" for f in flags):
            age = "从未落盘" if truth_age is None else f"已 {truth_age:.0f}h 未更新"
            cause, action = truth_cause(board_down, session_dead)
            add("truth_snapshot_stale",
                f"服务端真值快照{age}，而本地账已有 {st['records']} 条注单（判因：{cause}）",
                action)
    if st.get("missing_fields"):
        add("record_fields_missing", f"{st['missing_fields']} 条 ev_site 注缺 gate/ev_site/site_odds 字段",
            "实验采集前提受损，查提交脚本写盘字段")
    return flags


def render(ctx: dict) -> list[str]:
    r, e, st = ctx["rounds"], ctx["errors"], ctx["state"]
    lines = [
        f"巡检: 过去24h {r['rounds']} 轮（基准 {r['expect']}），缺 {r['missing_count']} 个整小时"
        + (f"（{'、'.join(r['missing_hours'][:6])}）" if r["missing_hours"] else ""),
        "异常: " + ("；".join(f"{k}×{v['count']}{'(已自愈)' if v['resolved'] else ''}"
                              for k, v in e.items()) or "无"),
        "快照入库: " + (f"{ctx['snap_age']:.1f}h 前" if ctx["snap_age"] is not None else "从未"),
        f"配额: {st['week']} used={st['used']}/{st['quota']}，records={st['records']}；"
        f"ev_site 池 E8={st['pools']['E8']} / E10={st['pools']['E10']}；缺字段 {st['missing_fields']} 条",
    ]
    a = ctx["attribution"]
    if a:
        top = f"/最高{a['max_ev']}%" if a["max_ev"] is not None else ""
        lines.append(f"归因: {a['detail']}（池{a['pool']}/匹配{a['matched']}/候选{a['candidates']}{top}）")
    else:
        lines.append("归因: 近24h 无零合格轮")
    if ctx.get("coverage_note"):
        lines.append(f"当天产物: {ctx['coverage_note']}")
    lines += ctx["reconcile"]
    flags = ctx["red_flags"]
    lines.append(f"红线: {len(flags)} 条" + ("——" + "；".join(f["code"] for f in flags) if flags else "（无需模型介入）"))
    for f in flags:
        lines.append(f"  · {f['code']}: {f['detail']} → {f['action']}")
    return [mask(x) for x in lines]


def collect(now: datetime | None = None, forecast_last_date: str = "",
            forecast_age_h: float | None = None, forecast_run_status: str = "") -> dict:
    now = now or datetime.now(BJT)
    text = DUTY_LOG.read_text(encoding="utf-8", errors="replace") if DUTY_LOG.exists() else ""
    rows = recent(parse_log(text), now)
    state = cr._load(cr.STATE / "challenge_state.json", {})
    records = cr._records()
    today = now.date()
    reconcile = [cr._fmt_pool(exp, cr.pool_stats(records, exp), today, records) for exp in ("E8", "E10")]
    reconcile += [cr.snapshot_gap_line(), cr.snapshot_line()]
    account_line = reconcile[-1]
    ctx = {
        "generated_at": now.isoformat(),
        "rounds": round_summary(rows, now),
        "errors": error_summary(rows),
        "attribution": attribution(rows),
        "state": state_summary(state),
        "snap_age": snapshot_commit_age_h(),
        "reconcile": reconcile,
    }
    day_dir = ROOT / "data" / "daily" / today.isoformat()
    daily = daily_products(day_dir, today.isoformat(), forecast_last_date,
                           forecast_age_h=forecast_age_h, now=now,
                           forecast_run_status=forecast_run_status)
    ctx["daily"] = daily
    # 时序空窗（not_due）不进红线，只进正文，所以这行得单独算——红线列表里没有它。
    ctx["coverage_note"] = (coverage_note(daily)
                            if (ctx["attribution"] or {}).get("kind") == "coverage_gap" else "")
    ctx["red_flags"] = build_red_flags(
        ctx["rounds"], ctx["errors"], ctx["attribution"], ctx["state"], ctx["snap_age"],
        account_line, (cr.STATE / "njstats" / "site_odds" / f"{today.isoformat()}.json").exists(),
        truth=truth_check(rows), truth_age=truth_snapshot_age_h(),
        daily=daily,
        board_down=board_outage(rows),
        session_dead=session_health())
    ctx["report"] = render(ctx)
    return ctx


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="确定性运维摘要（巡检 + 对账）")
    ap.add_argument("--write", action="store_true", help="写 ~/.football-engine/ops_digest.{txt,json}")
    ap.add_argument("--quiet", action="store_true", help="不打印报告，只给退出码")
    ap.add_argument("--forecast-last-date", default="",
                    help="最近一次 daily-forecast 触发的北京日期（YYYY-MM-DD，由 duty 传）；"
                         "留空=未知，此时当天缺产物报 prediction_status_unknown（不是回仓被拦）")
    ap.add_argument("--forecast-age-h", default="",
                    help="距那次触发过了几小时（同一个 API 给的，duty 传）；"
                         "留空/非数字=不参与判定")
    ap.add_argument("--forecast-run-status", default="",
                    help="那次触发对应的 run 状态（completed / in_progress / queued…，"
                         "同一个 API 本轮读到的，duty 传）；留空=不知道，"
                         "此时只拿时间窗判定（保持改前的保守行为）")
    args = ap.parse_args(argv)
    try:
        age_h = float(args.forecast_age_h) if args.forecast_age_h else None
    except ValueError:
        age_h = None
    try:
        ctx = collect(forecast_last_date=args.forecast_last_date, forecast_age_h=age_h,
                      forecast_run_status=args.forecast_run_status.strip())
    except Exception as exc:
        print(f"ops_digest 自身出错: {type(exc).__name__}: {exc}")
        return 2
    if args.write:
        try:
            OUT_TXT.parent.mkdir(parents=True, exist_ok=True)
            OUT_TXT.write_text("\n".join(ctx["report"]) + "\n", encoding="utf-8")
            OUT_JSON.write_text(json.dumps(ctx, ensure_ascii=False, indent=1), encoding="utf-8")
        except OSError as exc:
            print(f"ops_digest 写盘失败: {exc}")
            return 2
    if not args.quiet:
        print("\n".join(ctx["report"]))
    return 1 if ctx["red_flags"] else 0


if __name__ == "__main__":
    sys.exit(main())
