"""构建自检页 web/selfcheck.html：每次构建时实际探测各项修复是否在当前代码里生效。

不靠人工登记"打过哪些补丁"：每一项都调用对应功能看行为（少数看源码/文件是否存在）。
任何探测出错都只显示为"未生效"，不影响构建。
"""
from __future__ import annotations

import inspect
from html import escape as _esc
from pathlib import Path


def _dedup() -> bool:
    from engine.site.home_sections import _results_section

    pred = {"match_id": "x_1", "home_team": "甲", "away_team": "乙",
            "home_win_prob": 0.5, "draw_prob": 0.3, "away_win_prob": 0.2}
    r = {"home_team": "甲", "away_team": "乙", "home_score": 0, "away_score": 1}
    return "(0/1)" in _results_section([{**r, "match_id": "x_1"}, {**r, "match_id": "x_2"}], [pred])


def _synthetic_ev() -> bool:
    from engine.site.match_view import _best_match_ev

    p = {"home_win_prob": 0.74, "draw_prob": 0.14, "away_win_prob": 0.12, "home_odds": 1.18,
         "draw_odds": 8.38, "away_odds": 13.69, "odds_synthetic": True}
    return "胜平负" not in str(_best_match_ev(p))


def _badge() -> bool:
    from engine.site.svg_charts import _experiment_badge

    return _experiment_badge("**前瞻累积中**。否则永久关闭")[1] == "进行中"


def _stale_matrix() -> bool:
    from engine.site.track_record import _league_matrix_section

    lm = {"generated_at": "2026-08-13", "leagues": [{"name_zh": "英超", "matches": 10}]}
    return _league_matrix_section(lm, [], ref_date="2026-12-29") == ""


def _quarantine() -> bool:
    from engine.review import hit_layers
    from engine.site import track_record

    return ("clean_records" in inspect.getsource(hit_layers._valid)
            and "clean_records(ledger) if r.get" in inspect.getsource(track_record))


def _handicap() -> bool:
    from engine.site.match_view import _handicap_probs

    p = {"handicap_away_prob": 0.83, "handicap_home_prob": 0.07, "handicap_draw_prob": 0.1,
         "handicap_ev": {"probs": {"home": 0.35, "draw": 0.22, "away": 0.43}}}
    return _handicap_probs(p)[2] == 0.43


def _exists(root: Path, rel: str, needle: str = "") -> bool:
    f = root / rel
    return f.is_file() and (not needle or needle in f.read_text(encoding="utf-8"))


def checks(root: Path) -> list[tuple[str, str, object]]:
    """(项目, 缺失时应打的补丁, 探测函数)。"""
    return [
        ("让球标签与赔率格一致", "football-engine-upgrade", _handicap),
        ("实验看板状态判定", "fix-20261223", _badge),
        ("过期联赛矩阵撤下", "decisions-20261223", _stale_matrix),
        ("统计剔除已隔离样本（含校准曲线）", "review-20261224", _quarantine),
        ("合成赔率不进首页 EV 卡片", "ev-synthetic-20261224", _synthetic_ev),
        ("赛果复盘按场次去重", "results-dedup-20261228", _dedup),
        ("E18 冷门正 EV 周度统计", "e18-longshot-20261228",
         lambda: _exists(root, "scripts/longshot_ev_scan.py")
         and _exists(root, ".github/workflows/weekly-deep-check.yml", "longshot_ev_scan.py")),
        ("E8 终判脚本", "decisions-20261223", lambda: _exists(root, "scripts/eval_e8_verdict.py")),
    ]


def run_checks(root: Path, items=None) -> list[dict]:
    out = []
    for name, patch, fn in (checks(root) if items is None else items):
        try:
            ok, err = bool(fn()), ""
        except Exception as e:  # 探测失败 = 未生效，不影响构建
            ok, err = False, f"{type(e).__name__}: {e}"[:120]
        out.append({"name": name, "patch": patch, "ok": ok, "error": err})
    return out


def render_selfcheck_html(results: list[dict], stamp: str) -> str:
    missing = [r for r in results if not r["ok"]]
    head = "全部生效" if not missing else f"有 {len(missing)} 项未生效"
    rows = "".join(
        f"<tr><td>{'✅' if r['ok'] else '❌'}</td><td>{_esc(r['name'])}</td>"
        f"<td>{'' if r['ok'] else '需打 ' + _esc(r['patch']) + '.patch'}"
        f"{'<br><small>' + _esc(r['error']) + '</small>' if r['error'] else ''}</td></tr>"
        for r in results)
    return f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>构建自检</title>
<style>:root{{color-scheme:light dark}}body{{font-family:system-ui,sans-serif;max-width:640px;margin:0 auto;padding:16px}}
table{{width:100%;border-collapse:collapse}}td{{padding:8px 6px;border-bottom:1px solid #8884;vertical-align:top}}</style>
</head><body>
<h2>构建自检：{head}</h2>
<p>本页由这次构建生成。构建版本 {_esc(stamp)}（北京时间）</p>
<table>{rows}</table>
<p><a href="index.html">← 返回首页</a></p>
</body></html>
"""


def write_selfcheck(root: Path, web_dir: Path, stamp: str) -> Path:
    out = web_dir / "selfcheck.html"
    out.write_text(render_selfcheck_html(run_checks(root), stamp), encoding="utf-8")
    return out
