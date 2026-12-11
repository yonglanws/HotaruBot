"""Per-command help: coverage, plain-text answers, and the help page group."""

from __future__ import annotations

import asyncio
import importlib
import logging
import sys
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT.parent) not in sys.path:
    sys.path.insert(0, str(ROOT.parent))


def _ensure_astrbot_stubs() -> None:
    if "astrbot.api.star" in sys.modules:
        return

    astrbot = types.ModuleType("astrbot")
    api = types.ModuleType("astrbot.api")
    api.logger = logging.getLogger("test.bdon.help")
    api.AstrBotConfig = dict

    event_module = types.ModuleType("astrbot.api.event")

    class AstrMessageEvent:
        pass

    class _Filter:
        def regex(self, pattern):
            def decorator(function):
                function.__regex_pattern__ = pattern
                return function

            return decorator

    event_module.AstrMessageEvent = AstrMessageEvent
    event_module.filter = _Filter()

    star_module = types.ModuleType("astrbot.api.star")

    class Star:
        def __init__(self, context, config=None):
            self.context = context

        async def initialize(self):
            return None

        async def terminate(self):
            return None

        async def html_render(self, tmpl, data, return_url=True, options=None, umo=None):
            return ""

    class Context:
        pass

    star_module.Star = Star
    star_module.Context = Context
    sys.modules.update(
        {
            "astrbot": astrbot,
            "astrbot.api": api,
            "astrbot.api.event": event_module,
            "astrbot.api.star": star_module,
        }
    )


_ensure_astrbot_stubs()

plugin_main = importlib.import_module("astrbot_plugin_bdon.main")
constants = importlib.import_module("astrbot_plugin_bdon.bdon.constants")
help_mod = importlib.import_module("astrbot_plugin_bdon.bdon.help")


class _FakeEvent:
    def __init__(self, text: str):
        self.text = text
        self.stopped = False

    def get_message_str(self) -> str:
        return self.text

    def stop_event(self) -> None:
        self.stopped = True

    def is_admin(self) -> bool:
        return False

    def plain_result(self, text: str):
        return ("plain", text)

    def image_result(self, path: str):
        return ("image", path)


async def _collect(gen):
    return [item async for item in gen]


def test_every_kind_has_help() -> None:
    kinds = set(constants.COMMAND_ALIASES.values())
    assert help_mod.kinds_without_help() == []
    assert kinds <= set(help_mod.HELP_TEXT)
    # Every key of KIND_COMMANDS must be documented.
    assert set(constants.KIND_COMMANDS) <= set(help_mod.HELP_TEXT)
    # Nothing documented may be dead.
    assert set(help_mod.HELP_TEXT) <= kinds


def test_help_entries_are_usable() -> None:
    for kind, body in help_mod.HELP_TEXT.items():
        assert body.strip(), kind
        assert "【" in body, kind
        assert "用法" in body or kind in {"deck"}, kind
        # The prefix placeholder must be substituted, never shown raw.
        assert help_mod.help_text(kind, "jp ").count("{prefix}") == 0


def test_help_arg_detection() -> None:
    for raw in ("help", "-h", "-help", "--help", "?", "？", "帮助", "HELP"):
        assert help_mod.is_help_arg(raw), raw
    for raw in ("", "1", "help me", "1-10"):
        assert not help_mod.is_help_arg(raw), raw


def test_command_help_returns_text_before_any_data_load() -> None:
    plugin = plugin_main.BdonPlugin(None, {"auto_sync": False})

    def explode(*args, **kwargs):  # pragma: no cover - must not be reached
        raise AssertionError("help must not load MasterData")

    plugin.manager.get_dataset = explode  # type: ignore[assignment]
    plugin.manager.has_required_data = explode  # type: ignore[assignment]

    results = asyncio.run(_collect(plugin.on_bdon_message(_FakeEvent("查榜 help"))))
    assert results and results[0][0] == "plain", results
    assert "查榜" in results[0][1]
    assert "1-10" in results[0][1]
    assert "图片最多展示 40 档" in results[0][1] and "图片默认隐藏玩家名" in results[0][1]
    assert "-1/+1" in results[0][1] and "最近将开始" in results[0][1]


def test_command_help_works_for_every_kind() -> None:
    plugin = plugin_main.BdonPlugin(None, {"auto_sync": False})
    plugin.manager.get_dataset = lambda *a, **k: None  # type: ignore[assignment]
    plugin.manager.has_required_data = lambda region: True  # type: ignore[assignment]

    seen = set()
    for command, kind in constants.COMMAND_ALIASES.items():
        # A bare 图鉴 needs a region prefix by design (it collides too easily
        # with other plugins), so ask for its help the way a user has to.
        text = f"cn {command} help" if command in {"图鉴", "圖鑑"} else f"{command} help"
        results = asyncio.run(_collect(plugin.on_bdon_message(_FakeEvent(text))))
        assert results, command
        assert results[0][0] == "plain", (command, results[0][0])
        assert results[0][1].strip(), command
        seen.add(kind)
    assert seen == set(constants.COMMAND_ALIASES.values())


def test_help_respects_the_region_prefix() -> None:
    plugin = plugin_main.BdonPlugin(None, {"auto_sync": False})
    results = asyncio.run(_collect(plugin.on_bdon_message(_FakeEvent("jp 查榜 help"))))
    assert results and results[0][0] == "plain"
    assert "jp 查榜" in results[0][1]


def test_art_commands_have_help() -> None:
    plugin = plugin_main.BdonPlugin(None, {"auto_sync": False})
    for command, art_kind in constants.ART_COMMANDS.items():
        results = asyncio.run(_collect(plugin.on_bdon_message(_FakeEvent(f"{command} help"))))
        assert results and results[0][0] == "plain", command
        assert help_mod.HELP_TEXT[art_kind].splitlines()[0] in results[0][1], command


def test_help_page_lists_the_haruki_group() -> None:
    from astrbot_plugin_bdon.bdon.render import PageRenderer

    renderer = PageRenderer(ROOT / "bdon" / "templates", None)
    renderer.font_face = ""
    profile = constants.REGIONS["tw"]
    html = renderer.html(
        "help.html",
        {
            "region": profile,
            "script": "simplified",
            "script_label": constants.SCRIPT_LABELS["simplified"],
            "region_prefix": "",
            "command_label": "帮助",
            "accent": "#0072C2",
            "page_width": constants.LIST_WIDTH,
            "page_title": "帮助",
        },
    )
    assert "常用兼容写法" in html
    assert "图片最多 40 档" in html and "同步榜线活动" in html
    for word in ("个人信息", "打歌进度", "卡牌列表", "sk线", "挑战组卡", "长草组卡", "查bpm"):
        assert word in html, word
    # The page must also say which world-link features do not apply.
    for word in ("MASTER", "APPEND", "烤森", "5v5"):
        assert word in html, word
    # Group descriptions are autoescaped, so markup inside them would leak as
    # literal "&lt;b&gt;" text on the page.
    assert "&lt;b&gt;" not in html


def test_registry_drives_text_and_html_help_groups() -> None:
    groups = help_mod.help_groups("jp ")
    assert groups
    by_kind = {
        item["kind"]: item
        for group in groups
        for item in group["items"]
    }
    for kind in ("song", "card", "profile", "bind_save", "list_bindings", "switch_binding", "default_region", "deck"):
        assert kind in by_kind, kind
        assert by_kind[kind]["command"], kind
        assert "{prefix}" not in by_kind[kind]["usage"], kind
        assert help_mod.help_text(kind, "jp "), kind
