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
commands = importlib.import_module("astrbot_plugin_bdon.bdon.commands")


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
        spec = commands.resolve_command_spec(command)
        assert spec is not None and spec.is_art, command
        assert spec.format_help().splitlines()[0] in results[0][1], command
        assert "用法" in results[0][1], command


def _render_help_page(groups=None, *, full_help: bool = False) -> str:
    from astrbot_plugin_bdon.bdon.render import PageRenderer

    renderer = PageRenderer(ROOT / "bdon" / "templates", None)
    renderer.font_face = ""
    context = {
        "region": constants.REGIONS["tw"],
        "script": "simplified",
        "script_label": constants.SCRIPT_LABELS["simplified"],
        "region_prefix": "",
        "command_label": "帮助",
        "accent": "#0072C2",
        "page_width": constants.LIST_WIDTH,
        "page_title": "帮助",
        "full_help": full_help,
    }
    if groups is not None:
        context["help_groups"] = groups
    return renderer.html("help.html", context)


def test_default_help_page_is_compact_and_uses_supplied_groups() -> None:
    groups = help_mod.help_groups()
    html = _render_help_page(groups)

    assert "发送指令即可" in html
    assert "默认账号" in html and "默认区服" in html
    for word in ("绑定", "查资料", "查歌曲进度", "组卡 迷星叫", "组卡 挑战", "组卡 综合力", "组卡结果", "查歌", "查卡", "查榜"):
        assert word in html, word
    assert "&lt;任务ID&gt;" not in html
    assert "帮助 全部" in html
    assert "组卡说明" in html and "&lt;指令&gt; help" in html
    assert "搜索技巧" not in html and "致谢与关联项目" not in html
    assert 'class="cmd-usage"' not in html and 'class="cmd-alias"' not in html
    assert 10 <= html.count('<article class="cmd-card') <= 12
    for irrelevant in ("MASTER / APPEND", "烤森", "PJSK Rating", "常用兼容写法"):
        assert irrelevant not in html


def test_help_template_renders_only_supplied_groups_and_escapes_content() -> None:
    custom = [{
        "title": "自定义组",
        "sub": "测试内容",
        "accent": "#0072C2",
        "items": [{
            "icon": "•", "command": "自定义指令", "aliases": ["隐藏别名"],
            "desc": "<b>仅由上下文提供</b>", "usage": "完整用法",
            "examples": ["自定义指令 示例"],
        }],
    }]
    html = _render_help_page(custom)
    assert "自定义组" in html and "自定义指令 示例" in html
    assert "&lt;b&gt;仅由上下文提供&lt;/b&gt;" in html
    assert "隐藏别名" not in html and "完整用法" not in html
    assert '<span class="cmd-name">查歌</span>' not in html
    assert html.count('<article class="cmd-card') == 1


def test_help_template_tolerates_empty_or_missing_groups() -> None:
    for html in (_render_help_page([]), _render_help_page()):
        assert "帮助 全部" in html
        assert '<article class="cmd-card' not in html


def test_full_help_page_shows_registry_usage_aliases_without_credits() -> None:
    full_groups = help_mod.help_groups(full=True)
    html = _render_help_page(full_groups, full_help=True)

    for group in full_groups:
        for item in group["items"]:
            assert f'<span class="cmd-name">{item["command"]}</span>' in html
            if item["usage"]:
                assert 'class="cmd-usage"' in html
            for alias in item["aliases"]:
                assert f'<span class="alias-chip">{alias}</span>' in html, alias
    # The full guide is command reference only: no tips/credits/footer or
    # blue-background decorative labels.
    assert "搜索技巧" not in html and "致谢与关联项目" not in html
    assert "其他查看方式" not in html and "更多帮助" not in html
    assert 'class="cmd-badge"' not in html
    assert 'class="help-format-main"' not in html
    assert "help-credit-note" not in html
    for credit in ("StarMoe / bdon.moe", "moenotes-chart-renderer", "StarMoe-org/ournotes-deck", "AstrBot", "HotaruBot"):
        assert credit not in html, credit


def test_registry_drives_default_and_full_help_groups() -> None:
    groups = help_mod.help_groups("jp ")
    items = [item for group in groups for item in group["items"]]
    by_kind = {item["kind"]: item for item in items}
    assert 10 <= len(items) <= 12
    assert len(items) == len(by_kind)
    expected_default_kinds = {
        "bind_save", "profile", "song_progress", "deck", "deck_challenge",
        "deck_power", "deck_result", "song", "card", "ranking",
    }
    assert expected_default_kinds <= set(by_kind)
    for kind, item in by_kind.items():
        assert item["command"], kind
        assert "{prefix}" not in item["usage"], kind
        assert len(item["desc"]) <= 45, kind
        assert len(item["examples"]) == 1, kind
        assert len(item["examples"][0]) <= 30, kind
        assert help_mod.help_text(kind, "jp "), kind

    assert by_kind["deck"]["examples"] == ["jp 组卡 迷星叫"]
    assert by_kind["deck_challenge"]["examples"] == ["jp 组卡 挑战"]
    assert by_kind["deck_power"]["examples"] == ["jp 组卡 综合力"]
    assert by_kind["deck_result"]["examples"] == ["jp 组卡结果"]

    full_groups = help_mod.help_groups("jp ", full=True)
    assert full_groups == commands.build_help_groups(prefix="jp ")
    all_items = [item for group in full_groups for item in group["items"]]
    assert len(all_items) > len(items)
    full_by_id = {item["id"]: item for item in all_items}
    for item in items:
        assert item["icon"] == full_by_id[item["id"]]["icon"]
    for item in all_items:
        spec = commands.COMMAND_SPECS_BY_ID[item["id"]]
        assert item["command"] == spec.primary, item["id"]
        assert item["aliases"] == list(spec.aliases), item["id"]
    assert "查曲" in full_by_id["song"]["aliases"]
    assert "组队" in full_by_id["deck"]["aliases"]


def test_help_topic_and_page_routes_skip_masterdata(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(plugin_main, "_data_dir", lambda _: tmp_path)
    plugin = plugin_main.BdonPlugin(None, {"auto_sync": False})
    contexts = []

    def explode(*args, **kwargs):  # pragma: no cover - must not be reached
        raise AssertionError("help must not load MasterData")

    async def render(template, context, **kwargs):
        assert template == "help.html"
        contexts.append(context)
        return tmp_path / "help.png"

    plugin.manager.get_dataset = explode  # type: ignore[assignment]
    plugin.manager.has_required_data = explode  # type: ignore[assignment]
    plugin.renderer.render = render  # type: ignore[assignment]

    topic = asyncio.run(_collect(plugin.on_bdon_message(_FakeEvent("jp 帮助 组卡"))))
    assert topic == [("plain", help_mod.help_text("deck", "jp "))]
    assert contexts == []

    for text, full in (("帮助", True), ("帮助 全部", True), ("帮助 常用", False)):
        replies = asyncio.run(_collect(plugin.on_bdon_message(_FakeEvent(text))))
        assert replies == [("image", str(tmp_path / "help.png"))]
        context = contexts[-1]
        assert context["full_help"] is full
        entries = [item for group in context["help_groups"] for item in group["items"]]
        assert len(entries) > 12 if full else 10 <= len(entries) <= 12
