"""daily-forecast #1857 回归：降级重跑不得抹掉当天已采到的竞彩盘口。

真实事故（上游 wlrwx/football-engine run 46446326992，2026-11-30 23:05
手动 dispatch，head 78740c07），"Data integrity selfcheck" 步骤 exit 2：

    ⚠ 2026-11-30: crs_odds 全缺（0/6）——数据流可能断裂
    ⚠ 2026-11-30: ttg_odds 全缺（0/6）——数据流可能断裂
    ⚠ 2026-11-30: hafu_odds 全缺（0/6）——数据流可能断裂
    ⚠ 2026-11-30: handicap 全缺（0/6）——数据流可能断裂
    ##[error]关键字段全缺 4 条，数据流断裂，中止（no-bet）

同一次运行的 sporttery `getMatchCalculatorV1.qry` 三次全部 ReadTimeout(15s)
→ manager 降级走「体彩列表为空，使用 500 列表」分支（只有 Bet365/平博，
拿不到竞彩官方盘口）→ [8/8] 用空盘口重写整份 predictions.json。而 main 上
那一版 6/6 场这 4 个字段本来是齐的：是流水线自己把自己抹了，不是上游断供。

2026-10-10 的富化字段保全已经保住了 djyy/sina/market_fair（当天日志
"回填 10 个字段"即证），唯独漏了 selfcheck `_critical_fields` 里的这 4 个
盘口字段。下面的测试全部走真实 `engine.selfcheck.main()` 退出码。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from engine import selfcheck
from engine.main import _carry_enrich_fields

DAY = "2026-11-30"
N = 6  # selfcheck 只在单日 >=5 场时判定裂，沿用事故当天的 6 场
# 事故里被抹掉的 4 个关键字段
CRITICAL = ("crs_odds", "ttg_odds", "hafu_odds", "handicap")


def _by_mid(preds: list[dict]) -> dict:
    return {p.get("match_id"): p for p in preds}


def _pred(no: int, *, crs, ttg, hafu, handicap, market_fair) -> dict:
    """最小可用的 prediction 条目，字段形状与 engine/main.py 落盘一致。"""
    return {
        "match_id": f"{DAY}_周一{no:03d}",
        "home_team": "主队甲",
        "away_team": "客队乙",
        "competition": "欧罗巴",
        "home_win_prob": 0.44,
        "draw_prob": 0.29,
        "away_win_prob": 0.27,
        "crs_odds": crs,
        "ttg_odds": ttg,
        "hafu_odds": hafu,
        "handicap": handicap,
        "market_fair": market_fair,
        "market_fair_method": "shin",
        "sina_odds": [[1.90, 3.40, 3.60]],
        "fusion_effective_weights": {"model": 0.30, "market": 0.50, "djyy": 0.20},
        "fusion_source": "fuse_three_way",
    }


def _healthy(i: int) -> dict:
    """健康态：带全部竞彩官方盘口（= 事故前 main 上那一版）。"""
    return _pred(i, crs={"s01s00": "6.75"}, ttg={"s2": "3.10"},
                 hafu={"hh": "2.05"}, handicap=-1.0,
                 market_fair=[0.45, 0.28, 0.27])


def _degraded(i: int) -> dict:
    """降级态：sporttery 超时后 500 兜底分支产出的条目（盘口全空）。"""
    return _pred(i, crs=None, ttg=None, hafu=None, handicap=None,
                 market_fair=[0.45, 0.28, 0.27])


@pytest.fixture
def daily(tmp_path, monkeypatch):
    """selfcheck 的读写目录全指向 tmp，绝不碰仓库真实 data/state。"""
    d = tmp_path / "daily"
    state = tmp_path / "state"
    state.mkdir()
    monkeypatch.setattr(selfcheck, "DAILY", d)
    monkeypatch.setattr(selfcheck, "STATE", state)
    return d


def _save(daily: Path, preds: list[dict]) -> None:
    day_dir = daily / DAY
    day_dir.mkdir(parents=True, exist_ok=True)
    (day_dir / "predictions.json").write_text(
        json.dumps(preds, ensure_ascii=False), encoding="utf-8"
    )


def _run_selfcheck(monkeypatch, capsys) -> tuple[int, str]:
    """真跑 selfcheck.main()，返回 (退出码, 完整 stdout)。"""
    capsys.readouterr()  # 丢掉写入阶段的残留输出
    monkeypatch.setattr("sys.argv", ["selfcheck.py", "--date", DAY, "--fail-on-critical"])
    rc = selfcheck.main()
    return rc, capsys.readouterr().out


def _per_field(out: str) -> list[str]:
    """逐字段的「全缺」告警行（不含 ::error:: 汇总行）。"""
    return [ln for ln in out.splitlines() if "全缺（0/" in ln]


def _abort(out: str) -> list[str]:
    """阻断汇总行：selfcheck 决定 exit 2 时才会打出来。"""
    return [ln for ln in out.splitlines() if "关键字段全缺" in ln]


class TestIncidentIsReal:
    """先钉住事故本身，否则「修好了」无从谈起。"""

    def test_degraded_write_actually_aborts_the_pipeline(self, daily, monkeypatch, capsys):
        """盘口被写空 → selfcheck 必须 exit 2（修复前的行为，口径不许放宽）。"""
        _save(daily, [_degraded(i) for i in range(1, N + 1)])

        rc, out = _run_selfcheck(monkeypatch, capsys)

        assert rc == 2
        assert len(_per_field(out)) == 4, "crs/ttg/hafu/handicap 四条全缺告警"
        assert _abort(out) == ["::error::关键字段全缺 4 条，数据流断裂，中止（no-bet）"]

    def test_prefix_field_list_reproduces_the_incident(self, daily, monkeypatch, capsys):
        """把保全清单退回 #1857 之前 → 同样的旧文件也救不了，照样 exit 2。

        直接钉住根因就是漏了这 4 个字段，而不是别的因素。
        """
        import engine.main as m

        old = [_healthy(i) for i in range(1, N + 1)]
        degraded = [_degraded(i) for i in range(1, N + 1)]

        monkeypatch.setattr(m, "_ENRICH_FIELDS", (
            "djyy_enriched", "djyy_model_prob", "context",
            "djyy_top_scores", "sina_odds", "market_fair", "market_fair_method",
        ))
        monkeypatch.setattr(m, "_ENRICH_NULLABLE_FIELDS", ())

        _carry_enrich_fields(degraded, _by_mid(old))
        _save(daily, degraded)

        rc, out = _run_selfcheck(monkeypatch, capsys)

        assert rc == 2
        assert len(_per_field(out)) == 4


class TestFix:
    def test_same_day_carry_forward_stops_the_false_break(self, daily, monkeypatch, capsys):
        """修复后：当天旧文件里有盘口 → 回填 → selfcheck 放行（exit 0）。"""
        old = [_healthy(i) for i in range(1, N + 1)]
        degraded = [_degraded(i) for i in range(1, N + 1)]

        carried = _carry_enrich_fields(degraded, _by_mid(old))

        _save(daily, degraded)
        rc, out = _run_selfcheck(monkeypatch, capsys)

        assert carried > 0
        assert rc == 0, "同一天内被自己抹掉的盘口不该算数据流断裂"
        assert _per_field(out) == []
        assert _abort(out) == []

    @pytest.mark.parametrize("field", CRITICAL)
    def test_each_critical_field_is_carried(self, field):
        """4 个关键字段逐个都得保住——selfcheck 是按字段计数的，漏 1 个就还是 exit 2。"""
        old = [_healthy(1)]
        new = _degraded(1)

        _carry_enrich_fields([new], _by_mid(old))

        assert new[field] == old[0][field], f"{field} 没回填"


class TestGuardNotWeakened:
    """修复只消除「同一天自己抹自己」；真断供必须照样阻断。"""

    def test_first_run_of_day_with_no_history_still_blocks(self, daily, monkeypatch, capsys):
        """当天第一次跑就全缺（没有旧值可回填）→ 照常 exit 2。"""
        _save(daily, [_degraded(i) for i in range(1, N + 1)])

        rc, _ = _run_selfcheck(monkeypatch, capsys)

        assert rc == 2

    def test_carry_invents_nothing_when_history_is_also_empty(self):
        old = [_degraded(i) for i in range(1, N + 1)]
        new = [_degraded(i) for i in range(1, N + 1)]

        carried = _carry_enrich_fields(new, _by_mid(old))

        assert carried == 0
        assert all(p["crs_odds"] is None for p in new)

    def test_new_match_is_not_polluted_by_other_matches(self):
        """新场次没有历史可回填，不能被别场的盘口污染。"""
        old = [_healthy(1)]
        new = _degraded(9)

        carried = _carry_enrich_fields([new], _by_mid(old))

        assert carried == 0
        assert new["crs_odds"] is None

    def test_small_sample_day_stays_non_blocking(self, daily, monkeypatch, capsys):
        """<5 场的小样本日照旧不阻断（2026-09-21 口径，本修复没碰它）。"""
        _save(daily, [_degraded(i) for i in range(1, 3)])

        rc, _ = _run_selfcheck(monkeypatch, capsys)

        assert rc == 0


class TestInvariantKeepsCovering:
    """#1857 的病根是两份清单悄悄脱钩：selfcheck 拿来阻断的字段，保全清单却没保。

    这条把两者的包含关系钉死，防止以后往 _critical_fields 加字段时又漏一个，
    把同一个坑踩第二遍。
    """

    def test_every_selfcheck_critical_field_is_carried(self):
        import inspect
        import re

        import engine.main as m
        import engine.selfcheck as sc

        block = re.search(r"_critical_fields = \((.*?)\)",
                          inspect.getsource(sc), re.S)
        assert block, "selfcheck._critical_fields 形状变了，请同步这条守护测试"
        critical = set(re.findall(r'"([^"]+)"', block.group(1)))

        carried = set(m._ENRICH_FIELDS) | set(m._ENRICH_NULLABLE_FIELDS)

        uncovered = critical - carried
        assert not uncovered, (
            f"{sorted(uncovered)} 会被降级重跑抹空，进而被误判为数据流断裂（#1857 同款）"
        )


class TestCarrySemantics:
    def test_freshly_collected_odds_win(self):
        """只填空不覆盖：这次真采到的赔率不能被旧值顶掉（赔率是快变字段）。"""
        old = [_healthy(1)]
        fresh = _healthy(1)
        fresh["crs_odds"] = {"s01s00": "5.20"}
        fresh["handicap"] = 1.0

        carried = _carry_enrich_fields([fresh], _by_mid(old))

        assert carried == 0
        assert fresh["crs_odds"] == {"s01s00": "5.20"}
        assert fresh["handicap"] == 1.0

    def test_level_handicap_zero_is_not_treated_as_missing(self):
        """让球线 0.0 = 平手盘，是合法采集结果，不能被历史里的非零线覆盖。

        这条正是 handicap 不能并进 _ENRICH_FIELDS（空即缺）的原因。
        """
        old = [_healthy(1)]  # 旧线 -1.0
        new = _pred(1, crs={"a": "1"}, ttg={"b": "2"}, hafu={"c": "3"},
                    handicap=0.0, market_fair=[0.4, 0.3, 0.3])

        _carry_enrich_fields([new], _by_mid(old))

        assert new["handicap"] == 0.0, "平手盘被旧线覆盖了"

    def test_level_handicap_zero_backfills_from_history(self):
        """反向：这次没采到（None）而历史是平手盘 0.0，也要能回填 0.0。"""
        old = [_pred(1, crs={"a": "1"}, ttg={"b": "2"}, hafu={"c": "3"},
                     handicap=0.0, market_fair=[0.4, 0.3, 0.3])]
        new = _degraded(1)

        carried = _carry_enrich_fields([new], _by_mid(old))

        assert new["handicap"] == 0.0
        assert carried > 0

    def test_history_entries_are_not_mutated(self):
        """回填只改新条目，历史条目本身不许被就地改写。"""
        old = [_healthy(1)]
        snapshot = json.dumps(old, ensure_ascii=False, sort_keys=True)
        new = _degraded(1)

        _carry_enrich_fields([new], _by_mid(old))

        assert json.dumps(old, ensure_ascii=False, sort_keys=True) == snapshot
        assert new["crs_odds"] == {"s01s00": "6.75"}
