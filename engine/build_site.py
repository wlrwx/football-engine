from __future__ import annotations
"""静态报告生成器 - 专业体育分析仪表盘

展示: 预测概率/赔率对比/价值检测/xG/置信度/冷门风险/三票方案/熔断状态/决策链完整性
交互式: 点击展开比赛详情, 多Tab分析面板, 响应式布局
"""
import hashlib
import os
import json
import sys
from pathlib import Path

ROOT = Path(__file__).parent.parent
# 以脚本方式运行时 sys.path[0] 是 engine/ 目录，补上仓库根，保证 import engine.* 可用
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engine.beijing_time import beijing_now, beijing_today
from engine.site import template_fingerprint, write_site_assets

# ---- 2026-12 拆分：下列函数已迁到 engine/site/*，此处再导出以保持 `engine.build_site._xxx` 兼容 ----
from engine.site.common import (  # noqa: F401
    _breaker_tier, _extract_fixture, _extract_team_key, _health_badge,
    _is_value, _jc_no, _load_all_results, _load_json,
    _load_ledger, _match_results_to_predictions, _pipeline_desc, _prob3,
    _settle_badge, _settle_index, _site_build_stamp, _slug,
    _tk_key,
)
from engine.site.match_view import (  # noqa: F401
    _best_match_ev, _brief_handicap, _collect_match_risks, _context_chip,
    _direction_view, _divergence_chip, _effective_weight_text, _format_direction_view,
    _format_handicap_label, _format_handicap_tip, _format_play_outcome, _fusion_trace_row, _handicap_pick, _handicap_probs,
    _market_follow_summary, _market_reading, _model_row, _model_row_empty,
    _odds_movement_chip, _odds_series_chip, _pred_pick, _pred_score,
    _prediction_provenance, _prediction_provenance_html,
)
from engine.site.match_card import (  # noqa: F401
    _match_card, _tab_distribution, _tab_model, _tab_odds,
)
from engine.site.home_sections import (  # noqa: F401
    _battle_board, _news_section, _results_section, _sporttery_focus_bar,
    _system_panel, _ticket_section,
)
from engine.site.parlay_section import (  # noqa: F401
    _parlay_section, _parlay_settle_section, _score_parlay_section, _site_spf_status,
)
from engine.site.track_record import (  # noqa: F401
    _accuracy_trend_section, _ev_section, _evo_dashboard, _evo_state,
    _hcr_section, _league_layers_section, _league_matrix_section, _load_league_matrix,
    _recent10_cell, _recent_cell, _render_track_record, _score_and_signal_section,
    _verdict_cell, _weekly_backtest_section,
)
from engine.site.daily_brief import (  # noqa: F401
    _build_daily_brief,
)
from engine.site.daily_page import (  # noqa: F401
    _render_html,
)










_VOLATILE_JSON_KEYS = frozenset({
    "generated_at",
    "built_at",
    "checked_at",
    "audited_at",
    "snapshot_updated_at",
    "at",
    "at_epoch",
})

_BUILD_SITE_STATE_OUTPUTS = frozenset({
    "ev_report.json",
    "score_prior.json",
    "handicap_report.json",
    "plays_report.json",
    "league_report.json",
    "parlay_report.json",
    "parlay_settle.json",
    "accuracy_trend.json",
})


def _canonicalize_digest_json(obj, rel_path: str = ""):
    if isinstance(obj, dict):
        is_review = rel_path.endswith("/review.json") or rel_path == "review.json"
        has_gen = "generated_at" in obj
        out = {}
        for k in sorted(obj.keys()):
            if k in _VOLATILE_JSON_KEYS:
                continue
            if is_review and has_gen and k == "sha256":
                continue
            out[k] = _canonicalize_digest_json(obj[k], rel_path)
        return out
    if isinstance(obj, list):
        return [_canonicalize_digest_json(item, rel_path) for item in obj]
    return obj


def _hash_path_into(h, path: Path, rel_path: str, strip_json_volatile: bool = False) -> None:
    h.update(rel_path.encode("utf-8"))
    h.update(b"\x00")
    raw = path.read_bytes()
    if strip_json_volatile and path.suffix == ".json":
        try:
            parsed = json.loads(raw.decode("utf-8"))
            canon = _canonicalize_digest_json(parsed, rel_path)
            h.update(json.dumps(canon, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
            h.update(b"\x00")
            return
        except Exception:
            pass
    h.update(raw)
    h.update(b"\x00")


def _site_inputs_digest(root: Path, cur_tpl_hash: str) -> str:
    """计算影响静态站点输出全部输入的确定性摘要（排除纯时间戳字段）。"""
    h = hashlib.sha256()
    h.update(f"tpl:{cur_tpl_hash}\x00".encode("utf-8"))

    # 渲染代码已拆到 engine/site/*.py（2026-12），摘要必须覆盖它们，否则改模板后"输入未变跳过构建"会误判。
    # 同时纳入产出 HTML 片段的 review 模块与前瞻追踪模块。
    fixed_rels = ["engine/build_site.py", "docs/EXPERIMENTS.md"]
    site_dir = root / "engine" / "site"
    if site_dir.is_dir():
        fixed_rels += sorted(p.relative_to(root).as_posix() for p in site_dir.glob("*.py"))
    for extra in ("hit_layers", "parlay_stats", "experiments_prospective"):
        if (root / "engine" / "review" / f"{extra}.py").is_file():
            fixed_rels.append(f"engine/review/{extra}.py")
    for fixed_rel in fixed_rels:
        p = root / fixed_rel
        if p.is_file():
            _hash_path_into(h, p, fixed_rel, strip_json_volatile=False)

    cfg_dir = root / "config"
    if cfg_dir.is_dir():
        for p in sorted(cfg_dir.glob("*.json")):
            if p.is_file():
                _hash_path_into(h, p, p.relative_to(root).as_posix(), strip_json_volatile=True)

    for data_rel in (
        "data/league_matrix.json",
        "data/djyy_matches.json",
        "data/djyy_status.json",
        "data/djyy_snapshot_status.json",
    ):
        p = root / data_rel
        if p.is_file():
            _hash_path_into(h, p, data_rel, strip_json_volatile=True)

    daily_dir = root / "data" / "daily"
    if daily_dir.is_dir():
        for d in sorted(p for p in daily_dir.iterdir() if p.is_dir()):
            for f in sorted(p for p in d.glob("*.json") if p.is_file()):
                _hash_path_into(h, f, f.relative_to(root).as_posix(), strip_json_volatile=True)

    state_dir = root / "data" / "state"
    if state_dir.is_dir():
        for f in sorted(p for p in state_dir.iterdir() if p.is_file()):
            if f.suffix not in (".json", ".jsonl"):
                continue
            if f.name in _BUILD_SITE_STATE_OUTPUTS:
                continue
            _hash_path_into(h, f, f.relative_to(root).as_posix(), strip_json_volatile=(f.suffix == ".json"))
        site_odds_dir = state_dir / "njstats" / "site_odds"
        if site_odds_dir.is_dir():
            for f in sorted(p for p in site_odds_dir.glob("*.json") if p.is_file()):
                _hash_path_into(h, f, f.relative_to(root).as_posix(), strip_json_volatile=True)

    return h.hexdigest()[:32]


def _can_skip_unchanged_site(web_dir: Path, prev_status: dict, cur_tpl_hash: str, cur_inputs_digest: str) -> bool:
    if not prev_status:
        return False
    if prev_status.get("template_hash") != cur_tpl_hash:
        return False
    if prev_status.get("inputs_digest") != cur_inputs_digest:
        return False
    if not (web_dir / "index.html").is_file() or not (web_dir / "track-record.html").is_file():
        return False
    assets = prev_status.get("assets")
    if not isinstance(assets, dict) or not assets:
        return False
    for rel in assets.values():
        if not isinstance(rel, str) or not (web_dir / rel).is_file():
            return False
    return True


def build_site(recent_days: int | None = 7, force_all: bool = False, skip_if_unchanged: bool = False):
    """生成静态 HTML 报告（多日期 · 支持外置哈希资产与近 N 天增量构建）"""
    web_dir = ROOT / "web"
    cur_tpl_hash = template_fingerprint()
    prev_status = _load_json(web_dir / "report-status.json", {})
    cur_inputs_digest = _site_inputs_digest(ROOT, cur_tpl_hash)
    if skip_if_unchanged and not force_all and _can_skip_unchanged_site(
        web_dir, prev_status, cur_tpl_hash, cur_inputs_digest
    ):
        print("[build_site] ⏭ 输入与模板均无变化，跳过静态站点与状态报告重建")
        return {"skipped": True, "inputs_digest": cur_inputs_digest}

    web_dir.mkdir(parents=True, exist_ok=True)
    asset_paths = write_site_assets(web_dir)
    tpl_changed = (prev_status.get("template_hash") != cur_tpl_hash)
    rebuild_all = bool(force_all or tpl_changed or recent_days is None)

    daily_root = ROOT / "data" / "daily"
    today = beijing_today()

    # 收集所有有预测数据的日期
    all_dates = []
    if daily_root.exists():
        all_dates = sorted(
            [d.name for d in daily_root.iterdir() if d.is_dir() and (d / "predictions.json").exists()],
            reverse=True,
        )

    if not all_dates:
        all_dates = [today]

    # 构建全局结果索引（扫描所有日期目录的 results.json，按队名索引）
    all_results = _load_all_results(daily_root, all_dates)

    # 缓存 league_matrix 到本地（从 DJYY 获取）。加 TTL：超过 48 小时强制刷新，
    # 避免页面长期显示旧数据（曾出现 8/9 的数据挂在 8/14 页面上）。
    league_matrix_path = ROOT / "data" / "league_matrix.json"
    _need_refresh = not league_matrix_path.exists()
    if not _need_refresh:
        try:
            from datetime import datetime as _dtm
            _age_hours = (_dtm.now() - _dtm.fromtimestamp(league_matrix_path.stat().st_mtime)).total_seconds() / 3600
            if _age_hours > 48:
                _need_refresh = True
        except Exception:
            pass
    if _need_refresh:
        try:
            import urllib.request
            # 空串（CI 未配 secret 时展开为空）必须当未配置，否则拼出
            # "/data/league-matrix.json" 这种无 scheme 的 URL → ValueError，
            # 被 except Exception 吞掉，联赛矩阵静默不刷新。
            # 口径同 engine/sources/djyy.py:_resolve_djyy_base。
            _djyy_base = (os.environ.get("DJYY_PROXY") or "").strip()
            if not _djyy_base or "://" not in _djyy_base:
                _djyy_base = "https://djyylive.com"
            req = urllib.request.Request(
                _djyy_base + "/data/league-matrix.json",
                headers={"User-Agent": "football-engine/1.0"}
            )
            with urllib.request.urlopen(req, timeout=15) as resp:
                data = resp.read()
                league_matrix_path.parent.mkdir(parents=True, exist_ok=True)
                league_matrix_path.write_bytes(data)
        except Exception:
            pass

    # 为每个日期生成页面（近 recent_days 天或模板变更/产物缺失时重建，历史归档增量跳过）
    rebuilt_count = 0
    skipped_count = 0
    for idx_date, target_date in enumerate(all_dates):
        daily_dir = daily_root / target_date
        out_html = web_dir / f"{target_date}.html"
        is_recent = rebuild_all or (recent_days is not None and idx_date < recent_days)
        if not is_recent and out_html.exists():
            try:
                out_mtime = out_html.stat().st_mtime
                src_files = [
                    daily_dir / "predictions.json",
                    daily_dir / "results.json",
                    daily_dir / "ticket_plan.json",
                ]
                latest_src = max((p.stat().st_mtime for p in src_files if p.exists()), default=0.0)
                if latest_src <= out_mtime:
                    skipped_count += 1
                    continue
            except OSError:
                pass

        predictions = _load_json(daily_dir / "predictions.json", [])
        bundle = _load_json(daily_dir / f"decision_bundle_{target_date}.json", {})
        if not bundle:
            bundle = _load_json(daily_dir / f"decision_bundle_{target_date}_v1.json", {})
        ticket = _load_json(daily_dir / "ticket_plan.json", {})
        breaker = _load_json(ROOT / "data" / "state" / "circuit_breaker.json", {})
        health = _load_json(web_dir / "health-status.json", {"healthy": True})
        results = _load_json(daily_dir / "results.json", [])
        # 如果当日 results.json 为空，用全局索引匹配（仅对"已过去"的日期）。
        # 未来/当天未结算的日期绝不 fallback，否则会拿历史赛果伪造"实际比分"
        # （2026-08-14 页面事故根因）。用北京时间判断"过去"。
        if not results and predictions:
            try:
                if target_date < beijing_today():
                    results = _match_results_to_predictions(predictions, all_results)
            except Exception:
                pass
        review_ledger = _load_ledger(ROOT / "data" / "state" / "review_ledger.jsonl", target_date)
        results_html_preds = predictions

        html = _render_html(
            target_date, predictions, bundle, ticket, breaker, health,
            results, results_html_preds, all_dates, review_ledger,
            asset_paths=asset_paths,
        )

        # 最新日期写index.html, 所有日期写dated页面
        if target_date == all_dates[0]:
            (web_dir / "index.html").write_text(html, encoding="utf-8")
        out_html.write_text(html, encoding="utf-8")
        rebuilt_count += 1

    # 全局清理旧版决策包（所有日期保留最新3个，历史日期也清理）
    try:
        from engine.integrity.decision_bundle import DecisionBundle
        _pruned = DecisionBundle.prune_all_dates(daily_root, keep=3)
        if _pruned:
            print(f"[build_site] 🧹 已清理 {_pruned} 个旧决策包版本")
    except Exception as _e:
        print(f"[build_site] ⚠ 决策包清理跳过: {_e}")

    status = {
        "date": all_dates[0] if all_dates else today,
        "generated_at": beijing_now().isoformat(),
        "prediction_count": len(_load_json(daily_root / all_dates[0] / "predictions.json", [])) if all_dates else 0,
        "available_dates": all_dates,
        "template_hash": cur_tpl_hash,
        "inputs_digest": cur_inputs_digest,
        "assets": asset_paths,
        "rebuilt_pages": rebuilt_count,
        "skipped_pages": skipped_count,
        "healthy": True,
    }
    (web_dir / "report-status.json").write_text(json.dumps(status, indent=2), encoding="utf-8")
    # EV 价值区报告（全量复盘分层 ROI，供页面与 Kelly 参考）
    try:
        from engine.review.ev_report import build_report
        build_report(daily_root, ROOT / "data" / "state" / "ev_report.json")
    except Exception as e:
        print(f"[build_site] ⚠ EV 报告生成跳过: {e}")
    # 比分/总进球经验先验（2026-08-14：校准模型比分矩阵的低比分偏差，
    # 供 multi_play_ev / score_parlay 的波胆/总进球 EV 使用）
    try:
        from engine.learning.score_calibration import build_score_prior
        _sp = build_score_prior(daily_root, ROOT / "data" / "state" / "score_prior.json")
        print(f"[build_site] 📊 比分经验先验已重建: {_sp.get('n_matches', 0)} 场")
    except Exception as e:
        print(f"[build_site] ⚠ 比分经验先验重建跳过: {e}")
    # 让球玩法回测报告（验证让球 EV 历史表现，从有让球赔率的场次积累）
    try:
        from engine.strategy.handicap_ev import build_handicap_report
        build_handicap_report(daily_root, ROOT / "data" / "state" / "handicap_report.json")
    except Exception as e:
        print(f"[build_site] ⚠ 让球回测报告生成跳过: {e}")
    # 多玩法回测报告（总进球/波胆/半全场 ROI 积累）
    try:
        from engine.strategy.multi_play_ev import build_plays_report
        build_plays_report(daily_root, ROOT / "data" / "state" / "plays_report.json")
    except Exception as e:
        print(f"[build_site] ⚠ 多玩法回测报告生成跳过: {e}")
    # 联赛分层价值报告（送钱区禁投依据）
    league_report = {}
    try:
        from engine.review.league_report import build_league_report
        # 老系统联赛复盘样本（世界杯积累的另一预测域不能搬参数，但同域联赛样本可合并）
        _legacy = []
        _legacy_path = ROOT / "data" / "state" / "legacy_league_samples.json"
        if _legacy_path.exists():
            _legacy = json.loads(_legacy_path.read_text(encoding="utf-8"))
        league_report = build_league_report(daily_root, ROOT / "data" / "state" / "league_report.json", _legacy)
        if _legacy:
            print(f"[build_site] 🧬 联赛分层已合并 {len(_legacy)} 场老系统历史复盘")
    except Exception as e:
        print(f"[build_site] ⚠ 联赛分层报告生成跳过: {e}")
    # 串关回测报告（2串1 能不能玩的实证）
    parlay_report = {}
    try:
        from engine.review.parlay_report import build_parlay_report
        parlay_report = build_parlay_report(daily_root, ROOT / "data" / "state" / "parlay_report.json")
    except Exception as e:
        print(f"[build_site] ⚠ 串关回测报告生成跳过: {e}")
    # 串关/波胆真实复盘（2026-08-10 新增：真实出票的结算，非回测）
    try:
        from engine.review.settle_parlays import build_settle_report
        build_settle_report(daily_root, ROOT / "data" / "state" / "parlay_settle.json")
    except Exception as e:
        print(f"[build_site] ⚠ 串关真实复盘生成跳过: {e}")
    # 准确率趋势报告（回答"是否每天在提升"）
    try:
        from engine.review.accuracy_trend import build_accuracy_trend
        trend_report = build_accuracy_trend(ROOT / "data" / "state" / "review_ledger.jsonl", ROOT / "data" / "state" / "accuracy_trend.json")
    except Exception as e:
        print(f"[build_site] ⚠ 准确率趋势报告生成跳过: {e}")
        trend_report = {}
    # 每日简报（最新日期）
    try:
        if all_dates:
            _latest = all_dates[0]
            _lp = _load_json(daily_root / _latest / "predictions.json", [])
            _tp = _load_json(daily_root / _latest / "ticket_plan.json", {})
            _rv = _load_json(daily_root / _latest / "review.json", None)
            _brief = _build_daily_brief(web_dir, _latest, _lp, _tp, _rv, league_report, parlay_report, trend_report)
            print(f"[build_site] 📋 每日简报已生成: {_brief.name}")
    except Exception as e:
        print(f"[build_site] ⚠ 每日简报生成跳过: {e}")
    print(f"[build_site] 仪表盘已生成: 重建 {rebuilt_count} 页 / 增量跳过 {skipped_count} 页（总 {len(all_dates)} 日期）")

    # 公开 Track Record 页（2026-08-12 P2：历史表现透明可查，随构建自动更新）
    try:
        _tr = _render_track_record(ROOT / "data" / "state", web_dir, asset_paths=asset_paths)
        print(f"[build_site] 📈 Track Record 页已生成: {_tr}")
        try:
            from engine.site.common import _site_build_stamp as _stamp
            from engine.site.selfcheck import write_selfcheck

            print(f"[build_site] 🩺 自检页已生成: {write_selfcheck(ROOT, web_dir, _stamp())}")
        except Exception as _e:
            print(f"[build_site] ⚠ 自检页跳过: {_e}")
    except Exception as e:
        print(f"[build_site] ⚠ Track Record 生成跳过: {e}")



































































































































if __name__ == "__main__":
    import argparse

    _ap = argparse.ArgumentParser(description="生成竞彩足球分析静态站点")
    _ap.add_argument("--recent-days", type=int, default=7, help="增量模式重刷最近 N 天（默认 7）")
    _ap.add_argument("--full", action="store_true", help="强制全量重刷全部历史日期页面")
    _ap.add_argument("--skip-if-unchanged", action="store_true", help="输入与模板摘要未变时跳过重建（防空转）")
    _args = _ap.parse_args()
    build_site(
        recent_days=None if _args.full else _args.recent_days,
        force_all=_args.full,
        skip_if_unchanged=_args.skip_if_unchanged,
    )
