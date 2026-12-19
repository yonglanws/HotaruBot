"""Font subsets must include help text supplied by the command registry."""

from __future__ import annotations

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("bdon_build_font", ROOT / "tests" / "build_font.py")
assert _spec is not None and _spec.loader is not None
build_font = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(build_font)


def test_font_collection_includes_dynamic_help_without_masterdata(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(build_font, "TEMPLATE_DIR", tmp_path)
    monkeypatch.setattr(build_font, "ALIAS_FILE", tmp_path / "absent.json")
    monkeypatch.setattr(build_font, "MASTERDATA_DIRS", [])

    characters = build_font.collect_characters()

    assert set("私聊配对默认账号浏览轴铺") <= characters
    ai_characters = build_font.collect_ai_characters()
    assert characters <= ai_characters
    assert set("昧踉跄") <= ai_characters
