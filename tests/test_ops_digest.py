"""确定性运维摘要（2026-11-03）：把巡检/对账从模型自动化里搬出来。

重点覆盖真实踩到的几种「零合格」：匹配5/最高-0.71% 是正常的价差不足；
匹配0 还要再分两种——daily 已跑但当天无场次（体彩凌晨未开售，等下一次即可）
vs manifest 都没有（根本没跑/回仓被拦，才是数据洞）。混在一起要么天天误报、
要么把真故障当正常。
"""
import importlib.util
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SPEC = importlib.util.spec_from_file_location("ops_digest", ROOT / "scripts" / "ops_digest.py")
ops = importlib.util.module_from_spec(SPEC)
sys.modules["ops_digest"] = ops
SPEC.loader.exec_module(ops)

BJT = timezone(timedelta(hours=8))
NOW = datetime(2026, 11, 3, 11, 40, tzinfo=BJT)


def loglines(bodies, start=None):
    """每个 body 造一轮：先一条 round 标记（真实 duty 每轮恰好一条），再一条内容。"""
    start = start or (NOW - timedelta(hours=23)).replace(minute=5, second=0)
    out = []
    for i, body in enumerate(bodies):
        ts = start + timedelta(hours=i // 2, minutes=30 * (i % 2))
        if not ops.ROUND_MARK_RE.search(body):
            out.append(ts.strftime("%m-%d %H:%M:%S ") + "mint(新)")
        out.append((ts + timedelta(seconds=1)).strftime("%m-%d %H:%M:%S ") + body)
    return "\n".join(out)


def rows_of(text):
    return ops.recent(ops.parse_log(text), NOW)


def test_full_48_rounds_has_no_missing_hour():
    text = loglines(["1x2: challenge: 零合格（池196/匹配5/候选5/最高-0.71%）——正常"] * 48)
    s = ops.round_summary(rows_of(text), NOW)
    assert s["rounds"] == 48 and s["missing_count"] == 0, s


def test_missing_hours_are_counted():
    text = loglines(["已推: duty: 快照"] * 44)          # 少 4 条 = 2 个整小时
    s = ops.round_summary(rows_of(text), NOW)
    assert s["missing_count"] == 2, s


def test_error_resolved_when_a_later_round_succeeded():
    text = loglines(["mint 失败: 401"] * 4 + ["1x2: challenge: 零合格（池1/匹配1/候选1/最高-1%）"] * 44)
    e = ops.error_summary(rows_of(text))
    assert e["mint"]["resolved"] is True


def test_unresolved_error_is_flagged():
    text = loglines(["1x2: challenge: 零合格（池1/匹配1/候选1/最高-1%）"] * 44 + ["需人工登录"] * 4)
    rows = rows_of(text)
    e = ops.error_summary(rows)
    assert e["mint"]["resolved"] is False
    flags = ops.build_red_flags(ops.round_summary(rows, NOW), e, None,
                                {"missing_fields": 0}, 1.0, "账目: 仓库未记 0 条：无", True)
    assert any(f["code"] == "error_mint" for f in flags), flags


def test_price_gap_zero_qualify_is_not_a_red_flag():
    body = "1x2: challenge: 零合格（ev_site 门槛2.0%/池196/匹配5/候选5/最高-0.71%）——正常"
    a = ops.attribution(rows_of(loglines([body] * 48)))
    assert a["kind"] == "price_gap" and a["matched"] == 5 and a["max_ev"] == -0.71
    flags = ops.build_red_flags({"missing_count": 0, "missing_hours": []}, {}, a,
                                {"missing_fields": 0}, 1.0, "账目: 仓库未记 0 条：无", True)
    assert flags == [], f"正常零合格被误报成红线: {flags}"


def test_positive_ev_with_plus_sign_is_parsed():
    # 实测日志里 EV 会写成「最高+0.88%」，只允许负号会把最新一轮误判成无法归因。
    body = "1x2: challenge: 零合格（ev_site 门槛2.0%/池179/匹配5/候选5/最高+0.88%）——正常"
    a = ops.attribution(rows_of(loglines([body] * 48)))
    assert a["max_ev"] == 0.88 and a["kind"] == "price_gap", a


def test_zero_matches_is_a_data_hole():
    """「数据洞」这一类现在必须有正面证据：今天这一轮 CI 确实跑过，而产物一个都没有。

    2026-12-03 之后 daily 传不到状态时不再算洞（见
    test_forecast_api_unreadable_is_not_reported_as_a_blocked_push），所以这里显式给
    forecast_today=True——那正是 11-04 分支保护拦推那一天的形状。
    """
    body = "1x2: challenge: 零合格（ev_site 门槛2.0%/池199/匹配0/候选0）——正常"
    a = ops.attribution(rows_of(loglines([body] * 48)))
    assert a["kind"] == "coverage_gap"
    hole = {"predictions": False, "manifest": False,
            "forecast_today": True, "forecast_last_date": "2026-11-03"}
    flags = ops.build_red_flags({"missing_count": 0, "missing_hours": []}, {}, a,
                                {"missing_fields": 0}, 1.0, "账目: 仓库未记 0 条：无", True,
                                daily=hole)
    assert any(f["code"] == "prediction_coverage_gap" for f in flags), flags


def test_pools_split_by_exp_and_gate():
    state = {"week": "2026-W44", "used": 3, "quota": 28, "records": [
        {"gate": "ev_site", "ev_site": 0.03, "site_odds": 1.9},                    # 无 exp → E8
        {"gate": "ev_site", "exp": "E8", "ev_site": 0.04, "site_odds": 2.0},
        {"gate": "ev_site", "exp": "E10", "ev_site": 0.05, "site_odds": 1.5},
        {"gate": "edge", "exp": "E8"},                                            # 实验前旧注不计
        {"gate": "ev_site", "exp": "E10"},                                        # 缺字段
    ]}
    s = ops.state_summary(state)
    assert s["pools"] == {"E8": 2, "E10": 2}, s
    assert s["missing_fields"] == 1 and s["used"] == 3 and s["quota"] == 28


def test_stale_snapshot_and_account_gap_are_flagged():
    flags = ops.build_red_flags({"missing_count": 0, "missing_hours": []}, {}, None,
                                {"missing_fields": 0}, 30.0,
                                "账目: 快照 12 条/13.0h（可能过期） vs 仓库 7；仓库未记 5 条：A vs B",
                                False)
    codes = {f["code"] for f in flags}
    assert {"snapshot_not_committed", "account_gap", "today_site_odds_missing"} <= codes, codes


def test_credentials_are_masked_in_report():
    secret = "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.abcdefghij.klmnopqrst"
    assert secret not in ops.mask(f"mint 失败 {secret}")
    assert "<凭据已掩码>" in ops.mask(secret)


def test_cli_exit_codes_and_write(tmp_path, monkeypatch):
    txt, js = tmp_path / "d.txt", tmp_path / "d.json"
    monkeypatch.setattr(ops, "OUT_TXT", txt)
    monkeypatch.setattr(ops, "OUT_JSON", js)
    clean = {"red_flags": [], "report": ["巡检: 48/48"]}
    monkeypatch.setattr(ops, "collect", lambda **kw: clean)
    assert ops.main(["--write", "--quiet"]) == 0
    assert json.loads(js.read_text(encoding="utf-8"))["red_flags"] == []
    assert "48/48" in txt.read_text(encoding="utf-8")

    monkeypatch.setattr(ops, "collect", lambda **kw: {"red_flags": [{"code": "x"}], "report": ["红线: 1 条"]})
    assert ops.main(["--quiet"]) == 1

    def boom(**kw):
        raise RuntimeError("炸了")
    monkeypatch.setattr(ops, "collect", boom)
    assert ops.main(["--quiet"]) == 2


def test_cli_forwards_forecast_last_date_and_age(monkeypatch):
    """duty 传进来的日期与「距今几小时」必须落到 collect，否则那六种形状永远分不开。"""
    seen = {}
    monkeypatch.setattr(ops, "collect",
                        lambda **kw: seen.update(kw) or {"red_flags": [], "report": []})
    assert ops.main(["--quiet", "--forecast-last-date", "2026-11-15", "--forecast-age-h", "8.50"]) == 0
    assert seen == {"forecast_last_date": "2026-11-15", "forecast_age_h": 8.5,
                    "forecast_run_status": ""}, seen
    assert ops.main(["--quiet"]) == 0
    assert seen["forecast_last_date"] == "" and seen["forecast_age_h"] is None, seen
    assert seen["forecast_run_status"] == "", seen
    # 传进来的是命令行文本，坏值只能当「没有这个输入」，不能让摘要自身出错（退出码 2）
    assert ops.main(["--quiet", "--forecast-age-h", "abc"]) == 0
    assert seen["forecast_age_h"] is None, seen


# ---------- 服务端真值空快照（2026-11-08） ----------
#
# 11-04→11-07 实测：半失效的旧 JWT 下 msgId=1 全板返回 232 场，msgId=11
# 「我已预测」却静默返回 0 条。降级探测只看 board 所以照旧放行，账目行按
# 服务端条数遍历所以报「仓库未记 0 条」——四天里每轮都「无红线」。

def _flags(rows, **kw):
    base = {"missing_count": 0, "missing_hours": []}
    return ops.build_red_flags(base, {}, None, {"missing_fields": 0}, 1.0,
                               "账目: 快照 60 条/1.0h vs 仓库 60；仓库未记 0 条",
                               True, **kw)


def test_truth_check_flags_only_reported_zero_with_local_bets():
    rows = rows_of(loglines(["server-snapshot: 服务端真值 0 条而本地有 60 条注单"]))
    assert ops.truth_check(rows) == {"count": 0, "local_records": 60}
    codes = {f["code"] for f in _flags(rows, truth=ops.truth_check(rows))}
    assert "truth_snapshot_empty" in codes


def test_truth_check_uses_the_last_self_report_not_the_worst():
    """一次轮询一条，看最后一次。上午坏、下午好 → 不该再报警。"""
    bad, good = ("server-snapshot: 服务端真值 0 条而本地有 60 条注单",
                 "server-snapshot: 服务端真值 60 条")
    assert ops.truth_check(rows_of(loglines([bad, good]))) is None
    assert ops.truth_check(rows_of(loglines([good, bad])))["local_records"] == 60


def test_truth_check_ignores_clean_and_absent_reports():
    assert ops.truth_check(rows_of(loglines(["server-snapshot: 服务端真值 60 条"]))) is None
    # 本地账也是空的 = 账号真没投过，说真话，不是 JWT 半失效
    assert ops.truth_check(rows_of(loglines(["server-snapshot: 服务端真值 0 条"]))) is None
    assert ops.truth_check(rows_of(loglines(["1x2: 已推: 2 注"]))) is None


def test_truth_flag_action_is_the_human_fix_and_reaches_the_report():
    rows = rows_of(loglines(["server-snapshot: 服务端真值 0 条而本地有 61 条注单"]))
    flags = _flags(rows, truth=ops.truth_check(rows))
    hit = next(f for f in flags if f["code"] == "truth_snapshot_empty")
    assert "61" in hit["detail"]
    # 修法是用户重新登录；不能写成「改账本」或「重跑快照」这类自动可做的动作
    assert "重新登录" in hit["action"] and "别改账本" in hit["action"]
    ctx = {"rounds": {"rounds": 48, "expect": 48, "missing_count": 0, "missing_hours": []},
           "errors": {}, "state": {"week": "2026-W45", "used": 0, "quota": 28, "records": 0,
                                   "pools": {"E8": 0, "E10": 0}, "missing_fields": 0},
           "snap_age": 1.0, "reconcile": ["账目: …"], "attribution": None, "red_flags": flags}
    assert any("truth_snapshot_empty" in line for line in ops.render(ctx))


def test_duty_log_line_and_digest_regex_stay_in_lockstep(tmp_path, monkeypatch):
    """跨模块契约：红线读的是 duty 写日志的**原话**，改措辞就得同时改正则。

    这类「一边改文案、一边改解析」的漂移不会报错，只会让红线永远不响——
    所以这里用真 duty 函数产出真日志，再喂给真 ops.truth_check。
    """
    spec = importlib.util.spec_from_file_location(
        "njstats_duty_for_truth", ROOT / "scripts" / "njstats_duty.py")
    duty = importlib.util.module_from_spec(spec)
    sys.modules["njstats_duty_for_truth"] = duty
    spec.loader.exec_module(duty)

    monkeypatch.setattr(duty, "ROOT", tmp_path)
    monkeypatch.setattr(duty.api, "my_predictions", lambda *a, **k: [])
    monkeypatch.setattr(duty.api, "board_fetch", lambda *a, **k: ([], ""))
    state = tmp_path / "data" / "state"
    state.mkdir(parents=True, exist_ok=True)
    (state / "challenge_state.json").write_text(
        json.dumps({"records": [{"match": "A vs B"}, {"match": "C vs D"}]}), encoding="utf-8")
    lines = []
    monkeypatch.setattr(duty, "log", lines.append)

    duty._maybe_server_records_snapshot()
    truth_line = next(l for l in lines if "server-snapshot" in l)
    rows = ops.parse_log(NOW.strftime("%m-%d %H:%M:%S ") + truth_line)
    assert ops.truth_check(rows) == {"count": 0, "local_records": 2}


# ---------- 真值快照断更（2026-11-09） ----------
#
# 11-05→11-07 的真实形状是**三天没有文件**：私有端点非 200 → my_predictions()
# 返回 None → 旧代码静默 return，既不写日志也不写文件。只盯日志的规则抓不到这种。

def _snap_dir(tmp_path, monkeypatch, files: dict):
    state = tmp_path / "state"
    d = state / "njstats" / "my_predictions"
    d.mkdir(parents=True)
    (state / "challenge_state.json").write_text("{}", encoding="utf-8")
    for name, stamp in files.items():
        (d / name).write_text(json.dumps({"snapshot_at": stamp, "count": 3}), encoding="utf-8")
    monkeypatch.setattr(ops.cr, "STATE", state)
    return d


def _flags_with_age(age, records=60, errors=None, **kw):
    return ops.build_red_flags({"missing_count": 0, "missing_hours": []}, errors or {},
                               None, {"missing_fields": 0, "records": records}, 1.0,
                               "账目: …", True, truth_age=age, **kw)


def test_truth_snapshot_age_reads_file_timestamp(tmp_path, monkeypatch):
    now = datetime(2026, 11, 9, 1, 0, tzinfo=BJT)
    _snap_dir(tmp_path, monkeypatch, {
        "2026-11-05.json": "2026-11-05 08:00:00",
        "2026-11-08.json": "2026-11-08 23:30:00",
    })
    assert round(ops.truth_snapshot_age_h(now)) == round(1.5)
    # 只看最新一份：把最新那份拿掉，年龄就退回到 11-05（89h 前）
    (tmp_path / "state" / "njstats" / "my_predictions" / "2026-11-08.json").unlink()
    assert round(ops.truth_snapshot_age_h(now)) == 89


def test_truth_snapshot_age_none_without_files_or_timestamp(tmp_path, monkeypatch):
    monkeypatch.setattr(ops.cr, "STATE", tmp_path / "empty")
    assert ops.truth_snapshot_age_h() is None
    _snap_dir(tmp_path, monkeypatch, {"2026-11-09.json": ""})
    assert ops.truth_snapshot_age_h() is None, "时间戳读不出等于不可判定，按断更处理"


def test_stale_truth_snapshot_is_flagged_when_local_bets_exist():
    codes = {f["code"] for f in _flags_with_age(50.0)}
    assert "truth_snapshot_stale" in codes
    assert "truth_snapshot_stale" in {f["code"] for f in _flags_with_age(None)}, "从未落盘同罪"
    assert "truth_snapshot_stale" not in {f["code"] for f in _flags_with_age(2.0)}


def test_stale_truth_not_flagged_without_local_bets():
    """本地没注单时，旧快照没有对账价值——这是"还没开始玩"，不是故障。"""
    assert "truth_snapshot_stale" not in {f["code"] for f in _flags_with_age(50.0, records=0)}


def test_stale_truth_is_suppressed_when_vendor_5xx_already_reported():
    """厂商 5xx 已经由 error_upstream 报了（修法是等），不要同一根因报两条。"""
    errs = {"upstream": {"count": 12, "resolved": False, "action": "等厂商恢复"}}
    codes = {f["code"] for f in _flags_with_age(50.0, errors=errs)}
    assert "error_upstream" in codes and "truth_snapshot_stale" not in codes
    # 厂商恢复后 error_upstream 不再出现，断更快照仍要被抓住
    assert "truth_snapshot_stale" in {f["code"] for f in _flags_with_age(50.0)}


# ---------- 「匹配0」的两种成因（2026-11-09） ----------
#
# 当天实测：体彩只在售 4 场，编号日期全是 11-10/11-11 → 当日竞彩无在售，
# daily 跑过（import_manifest 在）但没有 predictions.json，属正常。
# 旧代码一律报 prediction_coverage_gap 并写死「数据洞」，派单器当晚就建了张查不出故障的工单。
# 区分依据是 daily 自己的产物，不是时钟：manifest 在=跑过没产出；manifest 不在=没跑/没回仓。

def _zero_match_flags(daily):
    body = "1x2: challenge: 零合格（ev_site 门槛2.0%/池77/匹配0/候选0）——正常"
    a = ops.attribution(rows_of(loglines([body] * 48)))
    return ops.build_red_flags({"missing_count": 0, "missing_hours": []}, {}, a,
                               {"missing_fields": 0}, 1.0, "账目: 仓库未记 0 条：无", True,
                               daily=daily)


def test_daily_ran_but_no_predictions_is_pending_not_a_data_hole():
    flags = _zero_match_flags({"predictions": False, "manifest": True})
    codes = {f["code"] for f in flags}
    assert "prediction_pending" in codes
    assert "prediction_coverage_gap" not in codes, "daily 已跑过就别喊回仓被拦"
    hit = next(f for f in flags if f["code"] == "prediction_pending")
    assert "import_manifest" in hit["detail"]
    assert "无在售" in hit["action"] and "CI 是否红" in hit["action"]


def test_missing_manifest_still_is_the_real_data_hole():
    """manifest 也不在 + 今天这一轮确实跑过 = 没产出/没回仓（11-04 分支保护那次就是这个形状）。"""
    codes = {f["code"] for f in _zero_match_flags(
        {"predictions": False, "manifest": False,
         "forecast_today": True, "forecast_last_date": "2026-11-04"})}
    assert "prediction_coverage_gap" in codes and "prediction_pending" not in codes


# ---------- 北京日刚翻篇的时序空窗（2026-11-16） ----------
#
# 实测 11-10~11-16 连续七晚，00:05 那轮 duty 必报 prediction_coverage_gap，
# 派单机连建 #12/#14/#16/#18/#21/#22/#24 七张工单，而每天查下去都是同一句结论：
# 回仓没被拦，11-15 的 predictions.json 好好的（11 场），daily-forecast 全绿。
# 真因是顺序：daily-forecast 的 cron 是 `15,45 * * * *`，新北京日最早 00:15 才跑，
# duty 却在 :05 就审计「今天的产物在不在」——那时产物不该在。
# 判据用 CI 自己报的「最近一次触发日期」（duty 传给摘要），不猜时钟。

def _hole_products(tmp_path, today_iso, forecast_last_date):
    """真造一份仓库骨架，看 daily_products 读出什么——不靠手搭 dict。"""
    day_dir = tmp_path / "data" / "daily" / today_iso
    day_dir.mkdir(parents=True)
    return ops.daily_products(day_dir, today_iso, forecast_last_date)


def test_daily_products_reports_the_three_facts(tmp_path):
    d = _hole_products(tmp_path, "2026-11-16", "2026-11-15")
    assert d["predictions"] is False and d["manifest"] is False, d
    assert d["forecast_today"] is False and d["forecast_last_date"] == "2026-11-15", d
    (tmp_path / "data" / "daily" / "2026-11-16" / "import_manifest.json").write_text("{}", encoding="utf-8")
    d2 = ops.daily_products(tmp_path / "data" / "daily" / "2026-11-16", "2026-11-16", "2026-11-16")
    assert d2["manifest"] is True and d2["forecast_today"] is True, d2


def test_daily_products_knows_how_far_into_the_beijing_day_we_are(tmp_path):
    """时序空窗必须有尽头，而尽头只能由「这个北京日已经过了多久」来定。"""
    early = ops.daily_products(tmp_path, "2026-12-03", "2026-12-02",
                               forecast_age_h=0.5, now=datetime(2026, 12, 3, 0, 35, tzinfo=ops.BJT))
    late = ops.daily_products(tmp_path, "2026-12-03", "2026-12-02",
                              forecast_age_h=8.5, now=datetime(2026, 12, 3, 8, 5, tzinfo=ops.BJT))
    assert early["elapsed_today_h"] < 1 < late["elapsed_today_h"], (early, late)
    assert early["forecast_age_h"] == 0.5 and late["forecast_age_h"] == 8.5


def test_forecast_api_unreadable_is_not_reported_as_a_blocked_push(tmp_path):
    """读不到 Actions 状态 ≠ 回仓被拦。

    2026-12-03 实测：这台机器到 api.github.com 的链路从北京 00:35 起连续十几轮失败，
    旧判据把「未知」折成 hole → 红线 prediction_coverage_gap → 自动派了 issue #38，
    工单让 agent 去查一条全程没坏的 CI 回仓（当天 8 轮 daily-forecast 全绿、
    b504a46c 正常由 github-actions[bot] 推上 main）。现在单独成类，且只报给人。
    """
    d = ops.daily_products(tmp_path, "2026-12-03", "", now=datetime(
        2026, 12, 3, 8, 5, tzinfo=ops.BJT))
    assert d["forecast_today"] is None and ops.coverage_state(d) == "unknown"
    codes = {f["code"] for f in _zero_match_flags(d)}
    assert "prediction_status_unknown" in codes
    assert "prediction_coverage_gap" not in codes, "看不见的时候不许替 CI 断言回仓被拦"
    hit = next(f for f in _zero_match_flags(d) if f["code"] == "prediction_status_unknown")
    assert "gh run list" in hit["action"], hit["action"]


def test_timing_gap_window_does_not_stay_open_forever():
    """#101 的 not_due 只看「今天没跑过」，于是空窗 8.5h 也仍写「时序空窗、不是回仓被拦」。

    2026-12-03 08:05 那轮的实录（当天产物直到 08:07 才由看门狗补出来）：
    红线列表里没有 prediction_*，正文却断言「新北京日的首轮最早 00:15」。
    宽限窗按首轮 cron（00:15）+ duty 最迟 :35 补跑来定，超过就该喊「未生成」。
    """
    early = {"predictions": False, "manifest": False, "forecast_today": False,
             "forecast_last_date": "2026-12-02", "forecast_age_h": 1.0, "elapsed_today_h": 0.58}
    late = dict(early, forecast_age_h=8.5, elapsed_today_h=8.08)
    assert ops.coverage_state(early) == "not_due"
    assert ops.coverage_state(late) == "not_generated"
    assert _zero_match_flags(early) == [], "宽限窗内仍不喊红线"
    codes = {f["code"] for f in _zero_match_flags(late)}
    assert codes == {"prediction_not_generated"}, codes
    hit = next(f for f in _zero_match_flags(late) if f["code"] == "prediction_not_generated")
    assert "未生成" in hit["detail"] and "8.5h" in hit["detail"], hit["detail"]
    assert "回仓被拦" in hit["action"] and "别动门槛" in hit["action"], hit["action"]


def test_unknown_without_elapsed_input_keeps_the_old_not_due_silence():
    """老调用方（不传 elapsed/age）时不引入新红线：#101 的静默只由「宽限窗」接管。"""
    legacy = {"predictions": False, "manifest": False,
              "forecast_today": False, "forecast_last_date": "2026-11-15"}
    assert ops.coverage_state(legacy) == "not_due"


def test_missing_forecast_date_is_classified_separately(tmp_path):
    """duty 取不到 API 时不再照旧喊「回仓被拦」，而是喊「取不到」——仍是红线，不静默。"""
    assert ops.daily_products(tmp_path, "2026-11-16", "")["forecast_today"] is None
    codes = {f["code"] for f in _zero_match_flags(
        {"predictions": False, "manifest": False, "forecast_today": None})}
    assert "prediction_status_unknown" in codes and "prediction_coverage_gap" not in codes


def test_first_duty_round_after_midnight_is_not_a_data_hole():
    """00:05 那轮的形状：当天目录空的 + CI 最近一次触发还是昨天 → 时序空窗。"""
    daily = {"predictions": False, "manifest": False,
             "forecast_today": False, "forecast_last_date": "2026-11-15"}
    assert ops.coverage_state(daily) == "not_due"
    assert ops.build_red_flags({"missing_count": 0, "missing_hours": []}, {},
                               ops.attribution(rows_of(loglines(
                                   ["1x2: challenge: 零合格（ev_site 门槛2.0%/池59/匹配0/候选0）——正常"] * 48))),
                               {"missing_fields": 0}, 1.0, "账目: 仓库未记 0 条：无", True,
                               daily=daily) == []


def test_ci_ran_today_and_still_nothing_landed_is_the_real_hole():
    daily = {"predictions": False, "manifest": False,
             "forecast_today": True, "forecast_last_date": "2026-11-16"}
    assert ops.coverage_state(daily) == "hole"
    codes = {f["code"] for f in _zero_match_flags(daily)}
    assert "prediction_coverage_gap" in codes


def test_not_due_is_written_into_the_report_without_a_red_flag():
    """不喊红线不等于瞒着人：正文要留一行，否则排障时看不到这轮为什么没报。"""
    daily = {"predictions": False, "manifest": False,
             "forecast_today": False, "forecast_last_date": "2026-11-15"}
    ctx = {"rounds": {"rounds": 48, "expect": 48, "missing_count": 0, "missing_hours": []},
           "errors": {}, "state": {"week": "2026-W47", "used": 0, "quota": 28, "records": 0,
                                   "pools": {"E8": 0, "E10": 0}, "missing_fields": 0},
           "snap_age": 0.0, "reconcile": ["账目: …"], "attribution": None,
           "daily": daily, "coverage_note": ops.coverage_note(daily), "red_flags": []}
    text = "\n".join(ops.render(ctx))
    assert "时序空窗" in text and "红线: 0 条" in text, text
    assert ops.coverage_note({"predictions": True, "manifest": True}) == ""


def test_not_due_produces_no_dispatchable_ticket():
    """派单机只认 DISPATCHABLE 里的 code；这一类必须一张都派不出去。"""
    import importlib.util
    spec = importlib.util.spec_from_file_location("agent_dispatch", ROOT / "scripts" / "agent_dispatch.py")
    ad = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ad)
    not_due = {"predictions": False, "manifest": False,
               "forecast_today": False, "forecast_last_date": "2026-11-15"}
    hole = dict(not_due, forecast_today=True, forecast_last_date="2026-11-16")
    assert ad.candidates_from_flags(_zero_match_flags(not_due)) == []
    got = ad.candidates_from_flags(_zero_match_flags(hole))
    assert [c["key"] for c in got] == ["flag:prediction_coverage_gap"], got


# 2026-11-13 实测：Clash 代理进程死 → ssh 别名全失败，duty 整轮 pull/push 报
# 「Could not read from remote repository」。旧规则把 push 失败归成 credentials、
# 叫人更新 github_token——但 remote 走 SSH，token 根本无关，纯误导。
def test_push_failure_is_git_not_credentials():
    text = loglines(["1x2: challenge: 零合格（池1/匹配1/候选1/最高-1%）"] * 44
                    + ["pull 失败（未进入 rebase）: fatal: Could not read from remote repository.（本地提交待下一轮重放）",
                       "push 失败（3 次重试）: duty: challenge state 更新"] * 2)
    rows = rows_of(text)
    e = ops.error_summary(rows)
    assert "git" in e and "credentials" not in e, e
    flags = ops.build_red_flags(ops.round_summary(rows, NOW), e, None,
                                {"missing_fields": 0}, 1.0, "账目: 仓库未记 0 条：无", True)
    codes = {f["code"] for f in flags}
    assert "error_git" in codes and "error_credentials" not in codes, codes
    hit = next(f for f in flags if f["code"] == "error_git")
    assert "ssh -T" in hit["action"] and "别先改 token" in hit["action"]


def test_real_auth_failure_still_credentials():
    text = loglines(["1x2: challenge: 零合格（池1/匹配1/候选1/最高-1%）"] * 44
                    + ["ci-sync: Bad credentials"] * 4)
    e = ops.error_summary(rows_of(text))
    assert "credentials" in e and "git" not in e, e


def test_predictions_exist_but_zero_overlap_is_not_a_data_hole():
    """2026-11-10 实例：预测已产出（2 场），但站点池里写的是「诺斯郡」、我们写「诺茨郡」，
    别名漏一条 → 零命中。这是「没对上」，既不是没产出，也不是数据洞。"""
    flags = _zero_match_flags({"predictions": True, "manifest": True})
    codes = {f["code"] for f in flags}
    assert "pool_no_overlap" in codes
    assert not ({"prediction_pending", "prediction_coverage_gap"} & codes)
    hit = next(f for f in flags if f["code"] == "pool_no_overlap")
    assert "译名" in hit["action"] and "诺茨郡" in hit["action"]
    assert "别改门槛" in hit["action"]


def test_pending_flag_reaches_the_report():
    flags = _zero_match_flags({"predictions": False, "manifest": True})
    ctx = {"rounds": {"rounds": 48, "expect": 48, "missing_count": 0, "missing_hours": []},
           "errors": {}, "state": {"week": "2026-W46", "used": 0, "quota": 28, "records": 0,
                                   "pools": {"E8": 0, "E10": 0}, "missing_fields": 0},
           "snap_age": 1.0, "reconcile": ["账目: …"], "attribution": None, "red_flags": flags}
    assert any("prediction_pending" in line for line in ops.render(ctx))


# ---------- 登录态提前预警（2026-11-09） ----------
#
# 被动续期要等 mint 失败才跑，那时缓存 JWT 只剩 ≤20h。主动续期每 12h 试一次，
# 只在「登录态真的无法自动续期」（auth_dead）时提前报——厂商 5xx 不报（已有上游红线）。

def _health(tmp_path, monkeypatch, payload):
    p = tmp_path / "njstats_session_health.json"
    if payload is not None:
        p.write_text(json.dumps(payload), encoding="utf-8")
    monkeypatch.setattr(ops, "SESSION_HEALTH", p)


def test_session_health_only_surfaces_auth_dead(tmp_path, monkeypatch):
    _health(tmp_path, monkeypatch, {"result": "auth_dead", "at": "2026-11-09 19:00:00",
                                    "detail": "HTTP 401"})
    assert ops.session_health()["result"] == "auth_dead"
    for payload in ({"result": "vendor", "at": "x", "detail": "HTTP 502"},
                    {"result": "ok", "at": "x", "detail": "已续期"}, None):
        _health(tmp_path, monkeypatch, payload)
        assert ops.session_health() is None, payload


def test_session_expiring_flag_says_seed_is_not_urgent_but_do_it():
    flags = ops.build_red_flags(
        {"missing_count": 0, "missing_hours": []}, {}, None, {"missing_fields": 0},
        1.0, "账目: …", True,
        session_dead={"result": "auth_dead", "at": "2026-11-09 19:00:00", "detail": "HTTP 401"})
    hit = next(f for f in flags if f["code"] == "njstats_session_expiring")
    assert "2026-11-09 19:00:00" in hit["detail"]
    assert "./fe-agent seed" in hit["action"]
    assert "7 天" in hit["action"] and "厂商 5xx" in hit["action"]


def test_no_session_flag_when_healthy():
    codes = {f["code"] for f in ops.build_red_flags(
        {"missing_count": 0, "missing_hours": []}, {}, None, {"missing_fields": 0},
        1.0, "账目: …", True, session_dead=None)}
    assert "njstats_session_expiring" not in codes


# ---------- 整条 collect() 的真跑回放（2026-12-03） ----------
#
# 上面每条都只喂手搭的 dict，这里改成真造仓库骨架 + 真 duty.log 跑 collect()：
# 00:35 那 16 轮与 08:05 那 1 轮是同一个症状的两种错法，只有整条链路才看得出区别。

def _replay(tmp_path, monkeypatch, now, forecast_last_date, forecast_age_h, forecast_run_status="",
            slate=None):
    """整条 collect() 的回放：forecast_run_status 就是 duty 从同一个 API 捎来的那次 run 状态。

    slate 给了就往当天目录写 slate_status.json（daily 在无在售日写的那份空盘标记）。
    """
    root = tmp_path / "repo"
    (root / "data" / "daily" / now.strftime("%Y-%m-%d")).mkdir(parents=True)   # 空目录：两个产物都不在
    if slate is not None:
        (root / "data" / "daily" / now.strftime("%Y-%m-%d") / "slate_status.json").write_text(
            json.dumps(slate, ensure_ascii=False), encoding="utf-8")
    state = root / "data" / "state"
    (state / "njstats" / "my_predictions").mkdir(parents=True)
    body = "1x2: challenge: 零合格（ev_site 门槛2.0%/池77/匹配0/候选0）——正常"
    lines = []
    for i in range(24):
        t = now - timedelta(hours=i)
        lines.append(t.strftime("%m-%d %H:%M:%S ") + "mint(无变化)")
        lines.append((t + timedelta(seconds=1)).strftime("%m-%d %H:%M:%S ") + body)
    log = tmp_path / "duty.log"
    log.write_text("\n".join(reversed(lines)), encoding="utf-8")
    monkeypatch.setattr(ops, "ROOT", root)
    monkeypatch.setattr(ops.cr, "STATE", state)
    monkeypatch.setattr(ops, "DUTY_LOG", log)
    return ops.collect(now=now, forecast_last_date=forecast_last_date, forecast_age_h=forecast_age_h,
                       forecast_run_status=forecast_run_status)


def test_collect_replays_the_nightly_false_alarm_as_unknown_not_a_blocked_push(tmp_path, monkeypatch):
    """00:35 的形状：读不到 Actions 状态 → 旧代码喊「回仓被拦」并自动开工单。"""
    now = datetime(2026, 12, 3, 0, 35, tzinfo=BJT)
    ctx = _replay(tmp_path, monkeypatch, now, "", None)
    codes = {f["code"] for f in ctx["red_flags"]}
    assert "prediction_status_unknown" in codes, codes
    assert "prediction_coverage_gap" not in codes
    import importlib.util
    spec = importlib.util.spec_from_file_location("ad_replay", ROOT / "scripts" / "agent_dispatch.py")
    ad = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ad)
    gap_flags = [f for f in ctx["red_flags"] if f["code"].startswith("prediction_")]
    assert ad.candidates_from_flags(gap_flags) == [], "这类不该变成 agent 工单"


def test_collect_replays_the_0805_round_as_not_generated(tmp_path, monkeypatch):
    """08:05 的形状：状态读到了，但上一轮是昨天 23:35（8.5h 前）。

    旧判据在这里写的是「这是时序空窗，不是回仓被拦」，红线一条没有——而当天预测
    确实整晚没生成。现在必须出 prediction_not_generated，正文不能再断言时序空窗。
    """
    now = datetime(2026, 12, 3, 8, 5, tzinfo=BJT)
    ctx = _replay(tmp_path, monkeypatch, now, "2026-12-02", 8.5)
    pred = [f["code"] for f in ctx["red_flags"] if f["code"].startswith("prediction_")]
    assert pred == ["prediction_not_generated"], ctx["red_flags"]
    text = "\n".join(ctx["report"])
    assert "时序空窗" not in text, text
    assert "8.5h" in text, text


def test_collect_keeps_the_early_morning_window_quiet(tmp_path, monkeypatch):
    """新日头几轮（首轮 cron 都还没跑到）仍然不该喊红线——#101 的初衷要保住。"""
    now = datetime(2026, 12, 3, 0, 5, tzinfo=BJT)
    ctx = _replay(tmp_path, monkeypatch, now, "2026-12-02", 0.5)
    codes = {f["code"] for f in ctx["red_flags"]}
    assert not ({"prediction_not_generated", "prediction_coverage_gap",
                 "prediction_status_unknown"} & codes), codes
    assert "时序空窗" in "\n".join(ctx["report"])


def test_collect_flags_the_real_blocked_push(tmp_path, monkeypatch):
    """真·回仓被拦：今天这一轮 daily-forecast 跑过了（Actions API 读到的），产物却没有。"""
    now = datetime(2026, 12, 3, 12, 5, tzinfo=BJT)
    ctx = _replay(tmp_path, monkeypatch, now, "2026-12-03", 0.6)
    codes = {f["code"] for f in ctx["red_flags"]}
    assert "prediction_coverage_gap" in codes, codes


# ---------- 「那一轮还没跑完」不是回仓被拦（2026-12-18 issue #48） ----------
#
# 实录（全部取自上游 Actions API、上游 git 历史与本机 duty.log）：
#   16:03:11Z  daily-forecast 触发 = 北京 12-18 00:03:11（新北京日的第一轮）
#   00:05:0x   duty 本轮 `git pull --rebase`（在 main 上还看不到当天产物）
#   00:05:29   摘要读到 forecast_last_date=2026-12-18（今天）、age≈0.04h、当天目录两个产物都不在
#              → 旧判据落 `hole` → 红线 prediction_coverage_gap
#   00:06:09   派单机照这条红线在 fork 建了工单 #48，让 agent 去查「回仓 push 是否被拦」
#   16:06:49Z  同一轮把 `67aa8b941 daily: forecast 2026-12-18` 推上 main（predictions.json 120KB +
#              import_manifest.json 都在），比工单还晚 40 秒；该 run conclusion=success，
#              updated_at=16:07:00Z——摘要跑起来时它根本还没结束。
# 形状与 11-04 真拦推的差别只在一个字：那一轮**跑完了没有**。旧链路里 duty 只把
# created_at（触发时刻）传给摘要，摘要没条件区分「刚触发」与「跑完没落库」，
# 于是每晚新北京日头几轮都可能替 CI 抢答一次「回仓被拦」。
# 修法：duty 把同一个 API 已经带回来的 run.status 一起传过来，摘要据此分
# landing（还在跑 / 刚跑完还没到本轮 pull）与 hole（那一轮已结束而产物仍不在）。

def _ad_48():
    import importlib.util
    spec = importlib.util.spec_from_file_location("ad_48", ROOT / "scripts" / "agent_dispatch.py")
    ad = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ad)
    return ad


def test_in_flight_forecast_round_is_not_reported_as_a_blocked_push(tmp_path, monkeypatch):
    """issue #48 那一轮整条 collect() 回放：00:03 刚触发（还在跑），00:05 审计。"""
    now = datetime(2026, 12, 18, 0, 5, 29, tzinfo=BJT)
    ctx = _replay(tmp_path, monkeypatch, now, "2026-12-18", 0.04, "in_progress")
    codes = {f["code"] for f in ctx["red_flags"]}
    assert "prediction_coverage_gap" not in codes, ctx["red_flags"]
    assert ctx["daily"]["forecast_today"] is True, ctx["daily"]        # 前提没变：今天确实触发过
    assert ops.coverage_state(ctx["daily"]) == "landing"
    text = "\n".join(ctx["report"])
    assert "不是回仓被拦" in text and "in_progress" in text, text      # 不占红线位，但要留痕
    ad = _ad_48()
    gap_keys = [c["key"] for c in ad.candidates_from_flags(ctx["red_flags"])
                if c["key"].startswith("flag:prediction_")]
    assert gap_keys == [], f"这一形状不该变成 agent 工单，却派出了 {gap_keys}"


def test_run_still_marked_running_days_later_is_stuck_not_a_blocked_push(tmp_path, monkeypatch):
    """触发 3h 后还写着 in_progress（runner 上限 15 分钟）= 卡住，另开一类、不派 agent。"""
    now = datetime(2026, 12, 18, 3, 5, tzinfo=BJT)
    ctx = _replay(tmp_path, monkeypatch, now, "2026-12-18", 3.0, "queued")
    codes = {f["code"] for f in ctx["red_flags"]}
    assert "prediction_run_stuck" in codes, ctx["red_flags"]
    assert "prediction_coverage_gap" not in codes
    ad = _ad_48()
    gap_keys = [c["key"] for c in ad.candidates_from_flags(ctx["red_flags"])
                if c["key"].startswith("flag:prediction_")]
    assert gap_keys == [], f"卡住的 run 不该派 agent 去查提交链，却派出了 {gap_keys}"
    assert "prediction_run_stuck" in ad.HUMAN_ONLY, "这一类只报给人"


def test_just_finished_run_gets_one_round_to_reach_the_local_repo(tmp_path, monkeypatch):
    """那一轮刚结束（本机 pull 发生在它推之前）：算 landing，不算洞。"""
    now = datetime(2026, 12, 18, 0, 35, tzinfo=BJT)
    ctx = _replay(tmp_path, monkeypatch, now, "2026-12-18", 0.4, "completed")
    codes = {f["code"] for f in ctx["red_flags"]}
    assert "prediction_coverage_gap" not in codes, ctx["red_flags"]
    assert ops.coverage_state(ctx["daily"]) == "landing"


def test_completed_run_with_nothing_landed_is_still_the_real_hole(tmp_path, monkeypatch):
    """11-04 的回归闸：那一轮已经跑完、且过了回仓窗口而产物仍不在 = 照旧喊洞、照旧派单。"""
    now = datetime(2026, 12, 18, 0, 35, tzinfo=BJT)
    ctx = _replay(tmp_path, monkeypatch, now, "2026-12-18", 0.53, "completed")
    codes = {f["code"] for f in ctx["red_flags"]}
    assert "prediction_coverage_gap" in codes, ctx["red_flags"]
    assert ops.coverage_state(ctx["daily"]) == "hole"
    got = [c["key"] for c in _ad_48().candidates_from_flags(ctx["red_flags"])]
    assert "flag:prediction_coverage_gap" in got, got


def test_landing_window_does_not_swallow_the_hole_at_its_edge():
    """判定只在窗口内软化，边界与窗口外一律按真故障算（不许把窗口开成一整天）。"""
    base = {"predictions": False, "manifest": False, "forecast_today": True,
            "forecast_last_date": "2026-12-18", "forecast_running": False}
    inside = dict(base, forecast_age_h=ops.FORECAST_LANDING_GRACE_H - 0.01)
    at_edge = dict(base, forecast_age_h=ops.FORECAST_LANDING_GRACE_H)
    after = dict(base, forecast_age_h=ops.FORECAST_LANDING_GRACE_H + 1.0)
    assert ops.coverage_state(inside) == "landing"
    assert ops.coverage_state(at_edge) == "hole"
    assert ops.coverage_state(after) == "hole"
    assert ops.FORECAST_LANDING_GRACE_H <= 0.5, "窗口不能超过 duty 轮距，否则真拦推会被拖没"


def test_missing_run_status_keeps_the_conservative_hole():
    """没拿到状态（旧调用方、或 duty 本轮只吃到旧缓存）时不许拿「未知」当「还在跑」。"""
    legacy = {"predictions": False, "manifest": False, "forecast_today": True,
              "forecast_last_date": "2026-12-18", "forecast_age_h": 1.0}
    assert ops.coverage_state(legacy) == "hole"          # 无 forecast_running 键 = 老形状
    assert ops.coverage_state(dict(legacy, forecast_running=None)) == "hole"
    assert ops.coverage_state(dict(legacy, forecast_running=True)) == "landing"


def test_daily_products_reads_the_run_status_into_a_boolean_fact(tmp_path):
    """duty 传来的状态字符串要变成能判定的事实；空串必须是「不知道」而不是「没在跑」。"""
    d_live = ops.daily_products(tmp_path, "2026-12-18", "2026-12-18",
                                forecast_age_h=0.04, forecast_run_status="in_progress")
    d_done = ops.daily_products(tmp_path, "2026-12-18", "2026-12-18",
                                forecast_age_h=1.0, forecast_run_status="completed")
    d_none = ops.daily_products(tmp_path, "2026-12-18", "2026-12-18", forecast_age_h=1.0)
    assert d_live["forecast_running"] is True and d_live["forecast_run_status"] == "in_progress"
    assert d_done["forecast_running"] is False
    assert d_none["forecast_running"] is None, "取不到状态时不许猜成「已结束」或「还在跑」"


def test_cli_forwards_forecast_run_status(monkeypatch):
    """duty → 摘要的唯一通道是命令行；这一环漏了，判据就拿不到那个事实。"""
    seen = {}

    def cap(**kw):
        seen.update(kw)
        return {"red_flags": [], "report": ["x"]}
    monkeypatch.setattr(ops, "collect", cap)
    assert ops.main(["--quiet", "--forecast-last-date", "2026-12-18", "--forecast-age-h", "0.04",
                     "--forecast-run-status", "in_progress"]) == 0
    assert seen["forecast_run_status"] == "in_progress", seen
    ops.main(["--quiet"])
    assert seen["forecast_run_status"] == "", seen


# ---------- 休市/空盘日：daily 已经自己写明「今天没有场次」（2026-12-23、12-24 连红两天） ----------
#
# 本机原文（data/daily/2026-12-24/slate_status.json，12-23 同形状）：
#   {"date": "2026-12-24", "status": "empty_slate", "reason": "no_fixtures_for_date",
#    "source": "merged(sporttery+500wan)", "raw_fixture_count": 6,
#    "checked_at": "2026-12-24T12:36:08+08:00"}
# 而 import_manifest.json 照写（源文件拉得下来，只是没盘可开），predictions.json 本该没有。
# #167 只让 CI 侧的 engine/selfcheck.py 认这份标记，duty 摘要这条链没跟上，于是每天
# 48 轮都在喊 prediction_pending，把人叫去查一条根本没坏的路——摘要必须先看空盘标记，
# 再看 import_manifest（顺序反了空盘日永远落在 pending 那一类）。

def test_daily_products_reads_the_empty_slate_marker(tmp_path):
    day = tmp_path / "2026-12-24"
    day.mkdir()
    (day / "slate_status.json").write_text(json.dumps(
        {"status": "empty_slate", "reason": "no_fixtures_for_date"}), encoding="utf-8")
    assert ops.daily_products(day, "2026-12-24", "2026-12-24")["empty_slate"] == "no_fixtures_for_date"


def test_empty_slate_day_is_neither_pending_nor_a_data_hole():
    daily = {"predictions": False, "manifest": True, "empty_slate": "no_fixtures_for_date"}
    codes = {f["code"] for f in _zero_match_flags(daily)}
    assert not ({"prediction_pending", "prediction_coverage_gap"} & codes), codes
    assert "没有可投场次" in ops.coverage_note(daily), "结论要写进正文，人才看得见为什么没红线"


def test_empty_slate_without_manifest_stays_quiet_too():
    """空盘日连 manifest 都没写也别喊洞：当天本来就没东西可落库。"""
    codes = {f["code"] for f in _zero_match_flags(
        {"predictions": False, "manifest": False, "empty_slate": "no_fixtures_for_date"})}
    assert not ({"prediction_pending", "prediction_coverage_gap",
                 "prediction_not_generated", "prediction_status_unknown"} & codes), codes


def test_broken_or_other_slate_never_silences_the_real_red_line(tmp_path):
    """坏文件/别的 status 一律算「没有空盘标记」——宁可照旧喊，也不能拿一份脏文件闭嘴。

    两个目录都按 12-24 的形状造（import_manifest 在、predictions 不在），所以脏 slate 下
    红线必须回到 prediction_pending。
    """
    broken = tmp_path / "broken"
    broken.mkdir()
    (broken / "import_manifest.json").write_text("{}", encoding="utf-8")
    (broken / "slate_status.json").write_text("{不是 json", encoding="utf-8")
    assert ops.slate_reason(broken) == ""
    other = tmp_path / "other"
    other.mkdir()
    (other / "import_manifest.json").write_text("{}", encoding="utf-8")
    (other / "slate_status.json").write_text(json.dumps({"status": "ok", "reason": "x"}),
                                             encoding="utf-8")
    assert ops.slate_reason(other) == ""
    for day in (broken, other):
        d = ops.daily_products(day, "2026-12-24", "2026-12-24")
        assert "prediction_pending" in {f["code"] for f in _zero_match_flags(d)}, day
    assert ops.slate_reason(tmp_path / "不存在") == ""


def test_collect_on_an_empty_slate_day_reports_no_prediction_red_flag(tmp_path, monkeypatch):
    """整条 collect() 回放 12-24：有 manifest、无 predictions、slate=empty_slate → 零红线。"""
    now = datetime(2026, 12, 24, 13, 5, tzinfo=BJT)
    ctx = _replay(tmp_path, monkeypatch, now, "2026-12-24", 12.5,
                  slate={"status": "empty_slate", "reason": "no_fixtures_for_date"})
    codes = {f["code"] for f in ctx["red_flags"]}
    assert not ({"prediction_pending", "prediction_coverage_gap",
                 "prediction_status_unknown"} & codes), codes
    assert "没有可投场次" in "\n".join(ctx["report"])
    # 同一条 collect 里没有空盘标记时，红线必须回来（只多分一类，不放宽判定）
    ctx2 = _replay(tmp_path / "no_slate", monkeypatch, now, "2026-12-24", 12.5)
    assert ctx2["daily"]["empty_slate"] == ""
    assert {"prediction_pending", "prediction_coverage_gap",
            "prediction_status_unknown"} & {f["code"] for f in ctx2["red_flags"]}


# ---------- truth_snapshot_* 的口径要分成「厂商暂停」与「登录半失效」（2026-12-20 起的实况） ----------
#
# 同一条「服务端真值 0 条」有两种成因，修法正好相反，写死一句就会指错方向：
#   ① 厂商暂停挑战：全板 msgId=1 自己就 0 场并带「预测挑战功能已暂停」（12-20 起天天如此），
#      私有端点 msgId=11 跟着没数据——修法是等，**播种改不动厂商侧**；
#   ② 登录态半失效：全板照常 232 场，msgId=11 却 200 + 0 条（2026-11-08 实测）——
#      只有这种该叫人在浏览器重新登录播种。
# 12-24 的 duty.log 就是①，而红线文案仍叫人「重新登录再播种」，白跑一轮播种。

def _truth_rows():
    return rows_of(loglines(["server-snapshot: 服务端真值 0 条而本地有 60 条注单"]))


def test_truth_flag_blames_the_vendor_when_the_board_itself_is_down():
    rows = _truth_rows()
    flags = _flags(rows, truth=ops.truth_check(rows),
                   board_down={"why": "预测挑战功能已暂停"})
    hit = next(f for f in flags if f["code"] == "truth_snapshot_empty")
    assert "预测挑战功能已暂停" in hit["detail"], hit["detail"]
    assert "厂商" in hit["action"] and "不要播种" in hit["action"], hit["action"]
    assert "在浏览器重新登录" not in hit["action"], "厂商暂停时叫人重登 = 让人白跑一次播种"
    assert "别" in hit["action"] and "账本" in hit["action"], "任何成因都不许改账本"


def test_truth_flag_asks_for_relogin_only_when_the_board_is_healthy():
    rows = _truth_rows()
    hit = next(f for f in _flags(rows, truth=ops.truth_check(rows))
               if f["code"] == "truth_snapshot_empty")
    assert "重新登录" in hit["action"] and "别改账本" in hit["action"], hit["action"]
    assert "厂商" not in hit["action"], "全板正常时别把锅甩给厂商"
    assert "server-snapshot" in hit["action"], "还要留一条『JWT 没过期就去查端点降级』的下钻路径"


def test_truth_flag_waits_for_the_vendor_even_with_auth_dead_but_says_so():
    """两种证据同时在场：全板取不到已经解释完「真值 0 条」，播种这事留到厂商恢复之后说。"""
    rows = _truth_rows()
    flags = _flags(rows, truth=ops.truth_check(rows),
                   board_down={"why": "HTTP 502"},
                   session_dead={"result": "auth_dead", "at": "2026-12-24 12:05:07"})
    hit = next(f for f in flags if f["code"] == "truth_snapshot_empty")
    assert "等厂商恢复" in hit["action"], hit["action"]
    assert "auth_dead" in hit["action"], "登录态也坏了要一并说，别只报一半"


def test_truth_flag_follows_auth_dead_when_board_is_fine():
    rows = _truth_rows()
    flags = _flags(rows, truth=ops.truth_check(rows),
                   session_dead={"result": "auth_dead", "at": "2026-12-24 12:05:07"})
    hit = next(f for f in flags if f["code"] == "truth_snapshot_empty")
    assert "auth_dead" in hit["detail"], hit["detail"]
    assert "./fe-agent seed" in hit["action"], hit["action"]


def test_stale_truth_flag_shares_the_same_cause_wording():
    """断更快照与空返回是同一条链的两种形状，口径必须一起改，不能一个等厂商一个叫人重登。"""
    paused = next(f for f in _flags_with_age(556.0, board_down={"why": "预测挑战功能已暂停"})
                  if f["code"] == "truth_snapshot_stale")
    assert "厂商" in paused["action"] and "不要播种" in paused["action"], paused["action"]
    assert "判因" in paused["detail"] and "556h" in paused["detail"], paused["detail"]
    login = next(f for f in _flags_with_age(556.0) if f["code"] == "truth_snapshot_stale")
    assert "重新登录" in login["action"], login["action"]
