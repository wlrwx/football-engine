"""CI 看门狗的回归测试（2026-10-21）。

背景：GitHub 对公开仓库的定时任务限流严重，实测 Challenge workflow 24h
只跑了 3/24 次。本机 duty 每 :05/:35 稳跑，所以链路没断；但 CI 侧的
补位通道形同虚设。看门狗在「CI 很久没跑 + 本机这轮零提交」时手动 dispatch。

**为什么必须锁死约束**：CI 与本机是两个真正独立的仓库副本，去重全靠
同一份 `data/state/challenge_state.json` 的 records。若看门狗在本地刚投完
注时又触发 CI，CI 拿到的 state 可能还没同步到本地刚写的记录 → 同一场被
重复下单。所以下面每条约束都是防重复投注的，不是防「多跑一次」。
"""

from __future__ import annotations

import importlib.util
import json
import sys
import time
from pathlib import Path

import pytest
import requests

ROOT = Path(__file__).resolve().parent.parent
SPEC = importlib.util.spec_from_file_location("njstats_duty", ROOT / "scripts" / "njstats_duty.py")
assert SPEC and SPEC.loader
duty = importlib.util.module_from_spec(SPEC)
sys.modules["njstats_duty"] = duty
SPEC.loader.exec_module(duty)


@pytest.fixture
def env(tmp_path, monkeypatch):
    """把 HOME 指到 tmp，并记录 dispatch 调用。"""
    monkeypatch.setattr(duty, "HOME", tmp_path)
    real_dir = tmp_path / ".football-engine"
    real_dir.mkdir(exist_ok=True)
    marker = real_dir / ".ci_watchdog_last"
    dispatched = []
    monkeypatch.setattr(duty, "_dispatch_ci_challenge", lambda: (dispatched.append(1), True)[1])
    monkeypatch.setattr(duty, "log", lambda m: None)
    return marker, dispatched


def test_dispatches_when_ci_stale_and_nothing_submitted(env, monkeypatch):
    marker, dispatched = env
    monkeypatch.setattr(duty, "_ci_last_run_age_h", lambda: 5.0)
    duty._maybe_dispatch_ci(0)
    assert len(dispatched) == 1
    assert marker.exists(), "补触发后应写 marker"


def test_dispatches_even_when_local_submitted(env, monkeypatch):
    """本地这轮投了注也照补——去重已改走服务端真值，不会重复下单。

    2026-10-21：challenge_hourly 现在用 api.my_predictions（msgId=11
    账号私有「我已预测」列表）并入去重名单，CI 与本机并发时后到者会
    看到服务端记录而跳过。所以这道闸撤了。
    """
    _, dispatched = env
    monkeypatch.setattr(duty, "_ci_last_run_age_h", lambda: 10.0)
    duty._maybe_dispatch_ci(3)
    assert len(dispatched) == 1


def test_skips_when_ci_recent(env, monkeypatch):
    """CI 只 1 小时没跑（阈值 3h）→ 不补，避免正常调度时叠加。"""
    _, dispatched = env
    monkeypatch.setattr(duty, "_ci_last_run_age_h", lambda: 1.0)
    duty._maybe_dispatch_ci(0)
    assert dispatched == []


def test_skips_when_age_unknown(env, monkeypatch):
    """取不到 CI 状态（无 token/网络/限流）→ 保守不补。"""
    _, dispatched = env
    monkeypatch.setattr(duty, "_ci_last_run_age_h", lambda: None)
    duty._maybe_dispatch_ci(0)
    assert dispatched == []


def test_at_most_once_per_hour(env, monkeypatch):
    """3 小时空档里会有 6 轮 duty，不能每轮都触发（否则堆一串并发 run）。"""
    _, dispatched = env
    monkeypatch.setattr(duty, "_ci_last_run_age_h", lambda: 5.0)
    duty._maybe_dispatch_ci(0)
    duty._maybe_dispatch_ci(0)
    duty._maybe_dispatch_ci(0)
    assert len(dispatched) == 1, f"一小时内应只补一次，实际 {len(dispatched)} 次"


def test_threshold_constant_is_sane():
    """阈值别被随手改成 0（那会把看门狗变成每轮都触发的噪声源）。"""
    assert duty.CI_STALE_H >= 1.0
    assert duty.CI_WORKFLOW_ID > 0


# ---------------------------------------------------------------- daily 看门狗

from datetime import datetime, timedelta  # noqa: E402


@pytest.fixture
def daily_env(tmp_path, monkeypatch):
    monkeypatch.setattr(duty, "HOME", tmp_path)
    # ROOT 也指到 tmp：_daily_landed_today() 看的是「仓库里当天有没有产物」，
    # 不隔离就会随真实仓库当天跑没跑过而变绿/变红。
    monkeypatch.setattr(duty, "ROOT", tmp_path)
    (tmp_path / ".football-engine").mkdir(exist_ok=True)
    marker = tmp_path / ".football-engine" / ".daily_watchdog_last"
    dispatched = []
    monkeypatch.setattr(duty, "_dispatch_daily_ci",
                        lambda: (dispatched.append(1), True)[1])
    monkeypatch.setattr(duty, "log", lambda m: None)
    return marker, dispatched


def _today():
    return datetime.now(duty.BJT).strftime("%Y-%m-%d")


def _yesterday():
    return (datetime.now(duty.BJT) - timedelta(days=1)).strftime("%Y-%m-%d")


def test_daily_dispatches_when_today_has_no_run(daily_env, monkeypatch):
    marker, dispatched = daily_env
    monkeypatch.setattr(duty, "_daily_last_run_info", lambda: (1.5, _yesterday()))
    assert duty._maybe_dispatch_daily_ci() is True
    assert len(dispatched) == 1 and marker.exists()


def test_daily_dispatches_when_stale_even_today(daily_env, monkeypatch):
    _, dispatched = daily_env
    monkeypatch.setattr(duty, "_daily_last_run_info", lambda: (7.0, _today()))
    assert duty._maybe_dispatch_daily_ci() is True


def test_daily_skips_when_recent_run_today(daily_env, monkeypatch):
    _, dispatched = daily_env
    monkeypatch.setattr(duty, "_daily_last_run_info", lambda: (2.0, _today()))
    assert duty._maybe_dispatch_daily_ci() is False
    assert dispatched == []


def test_daily_unknown_status_still_backfills_when_today_has_no_products(daily_env, monkeypatch):
    """2026-12-03：状态读不到时旧看门狗「保守不动」，当天预测空窗 8.5h（00:35→08:05）。

    daily-forecast 幂等（结算跳过已结算的），多跑一轮只多几分钟 runner；
    少跑一轮丢的是整天的样本与当天的注单机会。所以「读不到 + 当天没产物」= 照补。
    """
    marker, dispatched = daily_env
    monkeypatch.setattr(duty, "_daily_last_run_info", lambda: None)
    assert duty._maybe_dispatch_daily_ci() is True
    assert len(dispatched) == 1 and marker.exists(), "补触发后要写冷却 marker"


def test_daily_unknown_status_does_not_stack_when_products_landed(daily_env, monkeypatch):
    """当天产物已在 = CI 显然跑过了，缺的只是读数——这种时候不叠第二轮。"""
    _, dispatched = daily_env
    monkeypatch.setattr(duty, "_daily_last_run_info", lambda: None)
    day = duty.ROOT / "data" / "daily" / _today()
    day.mkdir(parents=True)
    (day / "import_manifest.json").write_text("{}", encoding="utf-8")
    assert duty._maybe_dispatch_daily_ci() is False
    assert dispatched == []


def test_daily_unknown_backfill_is_still_rate_limited(daily_env, monkeypatch):
    """补触发仍受同一个 2h 冷却约束：读不到状态的一夜里不会堆出一串并发 run。"""
    _, dispatched = daily_env
    monkeypatch.setattr(duty, "_daily_last_run_info", lambda: None)
    assert duty._maybe_dispatch_daily_ci() is True
    assert duty._maybe_dispatch_daily_ci() is False
    assert len(dispatched) == 1


def test_daily_cooldown(daily_env, monkeypatch):
    _, dispatched = daily_env
    monkeypatch.setattr(duty, "_daily_last_run_info", lambda: (1.5, _yesterday()))
    assert duty._maybe_dispatch_daily_ci() is True
    assert duty._maybe_dispatch_daily_ci() is False
    assert len(dispatched) == 1, "2h 冷却内不应重复补"


def test_daily_constants_sane():
    assert duty.DAILY_STALE_H >= 1.0
    assert duty.DAILY_WORKFLOW_ID > 0


# ------------------------------------------------- Actions 状态读取自身的韧性
#
# 2026-12-03 北京 00:35→07:35 连续 14 轮读不到 api.github.com（本机到 GitHub 的
# 链路间歇 connection reset，同一时刻 curl 与 duty 建 issue 都正常），而旧实现
# 静默 `return None`：duty.log 里一个字都没有。于是同一条链路上两个消费者一起瞎——
# 看门狗不补触发（当天预测直到 08:05 那轮才生成），摘要把「看不见」判成
# 「回仓被拦」，自动派了 issue #38 让 agent 去查一条全程没坏的 git push。

class _Resp:
    """够用的 requests.Response 形状：状态码 + json()。"""

    def __init__(self, status, payload=None, broken=False):
        self.status_code = status
        self._payload = payload if payload is not None else {}
        self._broken = broken

    def json(self):
        if self._broken:
            raise ValueError("not json")
        return self._payload


class _Seq:
    """按次序吐响应/异常，并记下每次调用（GET/POST）。

    duty 里 `except requests.RequestException` 取的是模块全局，所以被替掉的
    这个假模块也必须带上同一个异常类，否则「网络挂了」测不出来。
    """

    RequestException = requests.RequestException

    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = []

    def _next(self, kind, url):
        self.calls.append((kind, url))
        if not self.replies:
            raise AssertionError("测试里准备的假响应不够用了")
        item = self.replies.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    def get(self, url, **kw):
        return self._next("GET", url)

    def post(self, url, **kw):
        return self._next("POST", url)


def _runs_resp(created_at="2026-12-02T15:35:52Z", status=None):
    run = {"created_at": created_at}
    if status is not None:
        run["status"] = status
    return _Resp(200, {"workflow_runs": [run]})


@pytest.fixture
def api_env(tmp_path, monkeypatch):
    """HOME → tmp；重试的 2s 不真等；返回 (日志列表, tmp)。"""
    logs, slept = [], []

    class _NoSleepTime:
        sleep = staticmethod(slept.append)
        time = staticmethod(time.time)

    (tmp_path / ".football-engine").mkdir()
    (tmp_path / ".football-engine" / "github_token").write_text("tok-for-test", encoding="utf-8")
    monkeypatch.setattr(duty, "HOME", tmp_path)
    monkeypatch.setattr(duty, "log", lambda m: logs.append(m))
    monkeypatch.setattr(duty, "time", _NoSleepTime)
    # 「每个 workflow 每轮一行」的去重是跟着进程活的，测试之间必须清干净
    duty._ACTIONS_WARNED.clear()
    yield logs, tmp_path
    duty._ACTIONS_WARNED.clear()


def test_last_run_info_retries_once_then_succeeds(api_env, monkeypatch):
    logs, _ = api_env
    seq = _Seq([_Resp(500), _runs_resp()])
    monkeypatch.setattr(duty, "requests", seq)
    got = duty._last_run_info(duty.DAILY_WORKFLOW_ID)
    assert got is not None and got[1] == "2026-12-02", got
    assert len(seq.calls) == 2, "第一次抖动就该重试，而不是直接当未知"
    assert logs == [], f"重试成功不该留字：{logs}"


def test_last_run_info_falls_back_to_cache_and_says_so(api_env, monkeypatch):
    logs, _ = api_env
    boom_cls = duty.requests.RequestException     # 换掉 duty.requests 之前先取到异常类
    monkeypatch.setattr(duty, "requests", _Seq([_Resp(500)] * duty.LAST_RUN_ATTEMPTS))
    assert duty._last_run_info(duty.DAILY_WORKFLOW_ID) is None
    # 成功一次就落缓存；再读不到时按缓存回答（年龄按真实触发时间算，不是按缓存写入时间）
    duty._last_run_cache_put(duty.DAILY_WORKFLOW_ID, time.time() - 3 * 3600, "2026-12-02")
    duty._ACTIONS_WARNED.clear()
    monkeypatch.setattr(duty, "requests", _Seq([boom_cls("Connection reset by peer")] * duty.LAST_RUN_ATTEMPTS))
    got = duty._last_run_info(duty.DAILY_WORKFLOW_ID)
    assert got is not None and got[1] == "2026-12-02", got
    assert 2.9 < got[0] < 3.1, got
    assert any("缓存" in x and "3.0h" in x for x in logs), logs


def test_last_run_info_never_fabricates_from_a_stale_cache(api_env, monkeypatch):
    """缓存超过 26h 就回答不了「今天跑过没有」——宁可说不知道。"""
    logs, _ = api_env
    duty._last_run_cache_put(duty.DAILY_WORKFLOW_ID, time.time() - 30 * 3600, "2026-12-01")
    monkeypatch.setattr(duty, "requests", _Seq([_Resp(403)] * duty.LAST_RUN_ATTEMPTS))
    assert duty._last_run_info(duty.DAILY_WORKFLOW_ID) is None
    assert any("取不到" in x and "403" in x for x in logs), logs
    assert not any("2026-12-01" in x for x in logs), "旧日期不能被当成本轮事实传下去"


def test_last_run_info_reports_unparsable_response(api_env, monkeypatch):
    """200 但形状不对（改版/HTML 拦截页）也要留字，不能和「取不到」混成一类。"""
    logs, _ = api_env
    monkeypatch.setattr(duty, "requests", _Seq([_Resp(200, broken=True)] * duty.LAST_RUN_ATTEMPTS))
    assert duty._last_run_info(duty.DAILY_WORKFLOW_ID) is None
    assert any("不是 JSON" in x for x in logs), logs


def test_last_run_info_without_token_is_silent_and_blind(api_env, monkeypatch):
    """没 token 是配置状态，不是本轮故障——推送/派单侧各自会报，这里不留一行 × 48 轮/天的噪声。"""
    logs, tmp = api_env
    (tmp / ".football-engine" / "github_token").unlink()
    seq = _Seq([_runs_resp()])
    monkeypatch.setattr(duty, "requests", seq)
    assert duty._last_run_info(duty.DAILY_WORKFLOW_ID) is None
    assert seq.calls == [] and logs == [], (seq.calls, logs)


def test_challenge_watchdog_does_not_run_on_cached_state(api_env, monkeypatch):
    """Challenge 那一轮是去下注的：读不到状态就宁可这轮不补，不能吃缓存。

    缓存能给 daily-forecast 兜底（只生成不投注），但不能拿一个旧时间戳算出
    「已经 3h 没跑」然后多触发一轮 challenge——去重名单近期靠 msgId=11，而它一直
    返回 0 条（登录态半失效），这时候多跑一轮的重复下单风险由不得用脏数据兜。
    """
    logs, _ = api_env
    duty._last_run_cache_put(duty.CI_WORKFLOW_ID, time.time() - 5 * 3600, "2026-12-02")
    boom_cls = duty.requests.RequestException
    # 两次读取：一次是上面的 _ci_last_run_age_h()，一次是 _maybe_dispatch_ci 里的那次
    monkeypatch.setattr(duty, "requests",
                        _Seq([boom_cls("reset")] * duty.LAST_RUN_ATTEMPTS * 2))
    assert duty._ci_last_run_age_h() is None, "投注侧不许用缓存里的旧触发时间"
    dispatched = []
    monkeypatch.setattr(duty, "_dispatch_ci_challenge", lambda: (dispatched.append(1), True)[1])
    duty._maybe_dispatch_ci(0)
    assert dispatched == []
    assert any("本轮按未知保守判" in x for x in logs), logs


def test_dispatch_rejection_leaves_a_trace(api_env, monkeypatch):
    """被 API 拒掉也要留字：排查时得能区分「没试」与「试了被拒」。"""
    logs, _ = api_env
    monkeypatch.setattr(duty, "requests", _Seq([_Resp(403)]))
    assert duty._dispatch_workflow(duty.DAILY_WORKFLOW_ID) is False
    assert any("被拒" in x and "403" in x for x in logs), logs


# ---------- 那次 run 到底跑完了没有（2026-12-18 issue #48） ----------
#
# 摘要只能看仓库里有没有当天的产物，而 daily-forecast 实测要跑 2~5 分钟
# （近 100 轮 created_at→updated_at：中位数 2.35 分钟、最长 5.2 分钟，
# .github/workflows/daily-forecast.yml 写 timeout-minutes: 15）。
# 只把 created_at 传过去，摘要就只能把「刚触发」猜成「回仓被拦」——#48 就是这么开出来的。
# 同一个 API 响应里本来就有 status， duty 这边把它留下、只抬给摘要一个事实。

def test_run_status_is_recorded_from_the_api_response(api_env, monkeypatch):
    logs, _ = api_env
    monkeypatch.setattr(duty, "requests", _Seq([_runs_resp(status="in_progress")]))
    assert duty._last_run_info(duty.DAILY_WORKFLOW_ID) is not None
    assert duty._last_run_cache_status(duty.DAILY_WORKFLOW_ID) == "in_progress", \
        "本轮读到的状态必须能被摘要取到"


def test_run_status_absent_from_response_is_reported_as_unknown(api_env, monkeypatch):
    """形状变了（没 status 字段）就当不知道，绝不能编一个 completed 把真红线说没。"""
    logs, _ = api_env
    monkeypatch.setattr(duty, "requests", _Seq([_runs_resp()]))
    assert duty._last_run_info(duty.DAILY_WORKFLOW_ID) is not None
    assert duty._last_run_cache_status(duty.DAILY_WORKFLOW_ID) == ""


def test_run_status_from_a_previous_round_is_not_reused(api_env, monkeypatch, tmp_path):
    """in_progress 只在「本轮刚读到」时才算事实；一轮前的值可能早就跑完了。

    拿陈旧的 in_progress 去软化判据，等于让 11-04 那种真拦推永远喊不出来。
    """
    logs, _ = api_env
    duty._last_run_cache_put(duty.DAILY_WORKFLOW_ID, time.time() - 60, "2026-12-18", "in_progress")
    f = duty._last_run_cache_file()
    data = json.loads(f.read_text(encoding="utf-8"))
    data[str(duty.DAILY_WORKFLOW_ID)]["written_ts"] = time.time() - 3600   # 一小时前一轮写的
    f.write_text(json.dumps(data), encoding="utf-8")
    assert duty._last_run_cache_status(duty.DAILY_WORKFLOW_ID) == ""
