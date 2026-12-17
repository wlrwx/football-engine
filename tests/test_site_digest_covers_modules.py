"""拆分 build_site.py 之后，"输入未变则跳过构建"的摘要必须覆盖 engine/site/*.py。"""
from pathlib import Path

from engine.build_site import _site_inputs_digest


def _mk(root: Path):
    (root / "engine" / "site").mkdir(parents=True)
    (root / "engine" / "build_site.py").write_text("x = 1\n", encoding="utf-8")
    (root / "engine" / "site" / "match_card.py").write_text("y = 1\n", encoding="utf-8")


def test_digest_changes_when_site_module_changes(tmp_path: Path):
    _mk(tmp_path)
    d1 = _site_inputs_digest(tmp_path, "tpl")
    (tmp_path / "engine" / "site" / "match_card.py").write_text("y = 2\n", encoding="utf-8")
    assert _site_inputs_digest(tmp_path, "tpl") != d1


def test_digest_stable_when_nothing_changes(tmp_path: Path):
    _mk(tmp_path)
    assert _site_inputs_digest(tmp_path, "tpl") == _site_inputs_digest(tmp_path, "tpl")
