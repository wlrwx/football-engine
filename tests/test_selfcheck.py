from pathlib import Path

from engine.site.selfcheck import render_selfcheck_html, run_checks

ROOT = Path(__file__).resolve().parents[1]


def test_all_probes_pass_on_current_tree():
    bad = [r for r in run_checks(ROOT) if not r["ok"]]
    assert not bad, bad


def test_broken_probe_is_reported_not_raised():
    def boom():
        raise ImportError("nope")

    res = run_checks(ROOT, [("某项", "x-patch", boom)])
    assert res[0]["ok"] is False
    html = render_selfcheck_html(res, "v0")
    assert "❌" in html and "x-patch.patch" in html and "有 1 项未生效" in html
