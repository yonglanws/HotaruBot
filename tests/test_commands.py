"""Unit tests for command parsing, subkinds, regions, copy, metadata, and config schema."""

from __future__ import annotations

import asyncio
import importlib
import json
import logging
import re
import sys
import types
from datetime import datetime, timezone
from pathlib import Path

import pytest
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT.parent) not in sys.path:
    sys.path.insert(0, str(ROOT.parent))


def _ensure_astrbot_stubs() -> None:
    if "astrbot.api.star" in sys.modules:
        return

    astrbot = types.ModuleType("astrbot")
    api = types.ModuleType("astrbot.api")
    api.logger = logging.getLogger("test.bdon.commands")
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


class _FakeEvent:
    def __init__(self, text: str, admin: bool = False):
        self.text = text
        self.admin = admin
        self.stopped = False
        self.sent = []

    def get_message_str(self) -> str:
        return self.text

    def stop_event(self) -> None:
        self.stopped = True

    def is_admin(self) -> bool:
        return self.admin

    async def send(self, message) -> None:
        self.sent.append(message)

    def plain_result(self, text: str):
        return ("plain", text)

    def image_result(self, path: str):
        return ("image", path)


def test_command_re_covers_all_aliases() -> None:
    for cmd in list(constants.COMMAND_ALIASES) + list(constants.ART_COMMANDS) + list(constants.SYNC_COMMANDS):
        match = plugin_main.COMMAND_RE.match(cmd)
        assert match is not None, f"COMMAND_RE failed to match bare command {cmd!r}"
        assert (match.group("cmd") or "").lower() == cmd.lower()

        prefixed = plugin_main.COMMAND_RE.match(f"/繁中服 {cmd} 15")
        assert prefixed is not None, f"COMMAND_RE failed to match prefixed {cmd!r}"
        assert prefixed.group("region") == "繁中服"
        assert (prefixed.group("cmd") or "").lower() == cmd.lower()
        assert (prefixed.group("args") or "").strip() == "15"

    # Common new aliases and punctuation prefixes.
    cases = {
        "！查曲绘 迷星叫": ("", "查曲绘", "迷星叫"),
        "／查转蛋 15": ("", "查转蛋", "15"),
        "繁中服查歌 迷星叫": ("繁中服", "查歌", "迷星叫"),
        "港台服查卡 64": ("港台服", "查卡", "64"),
        "10连": ("", "10连", ""),
        "10連": ("", "10連", ""),
        "查四格漫画 1": ("", "查四格漫画", "1"),
        "查图鉴 表情包": ("", "查图鉴", "表情包"),
        "查图鉴 四格": ("", "查图鉴", "四格"),
        "查图鉴 卡池": ("", "查图鉴", "卡池"),
        "查图鉴 招募": ("", "查图鉴", "招募"),
    }
    for raw, expected in cases.items():
        match = plugin_main.COMMAND_RE.match(raw)
        assert match is not None, raw
        actual = (
            match.group("region") or "",
            match.group("cmd") or "",
            (match.group("args") or "").strip(),
        )
        assert actual == expected, (raw, actual, expected)

    assert plugin_main.COMMAND_RE.match("今天天气真不错") is None
    for non_cmd in ("helpful", "cardboard", "eventually", "songs", "jp songs", "cn helpful"):
        assert plugin_main.COMMAND_RE.match(non_cmd) is None, f"should not match {non_cmd!r}"

    # Verify on_bdon_message ignores non-command English words without stopping the event.
    plugin = plugin_main.BdonPlugin(None, {})
    for non_cmd in ("helpful", "cardboard", "eventually", "songs"):
        ev = _FakeEvent(non_cmd)
        res = asyncio.run(_collect(plugin.on_bdon_message(ev)))
        assert res == [] and not ev.stopped, non_cmd


def test_haruki_compat_aliases() -> None:
    """Haruki's alias-only commands route to the pages we already have."""
    new_aliases = {
        "查bpm": "song",
        "卡牌列表": "card",
        "cards": "card",
        "card-list": "card",
        "个人信息": "profile",
        "個人信息": "profile",
        "个人中心": "profile",
        "個人中心": "profile",
        "打歌进度": "song_progress",
        "打歌進度": "song_progress",
        "打歌信息": "song_progress",
        "progress": "song_progress",
    }
    for alias, kind in new_aliases.items():
        assert constants.COMMAND_ALIASES.get(alias) == kind, alias
        # Every alias reuses a registered page; no new handler was added.
        assert kind in constants.KIND_COMMANDS, kind

    cases = {
        "查bpm 迷星叫": ("查bpm", "迷星叫", "song"),
        # The handler falls back to the lowercased command for ASCII letters.
        "查BPM 迷星叫": ("查BPM", "迷星叫", "song"),
        "卡牌列表": ("卡牌列表", "", "card"),
        "cards": ("cards", "", "card"),
        "card-list 64": ("card-list", "64", "card"),
        "个人信息": ("个人信息", "", "profile"),
        "jp 个人信息 123456789": ("个人信息", "123456789", "profile"),
        "个人中心": ("个人中心", "", "profile"),
        "打歌进度": ("打歌进度", "", "song_progress"),
        "progress": ("progress", "", "song_progress"),
    }
    for raw, expected in cases.items():
        match = plugin_main.COMMAND_RE.match(raw)
        assert match is not None, raw
        cmd = match.group("cmd") or ""
        kind = constants.COMMAND_ALIASES.get(cmd) or constants.COMMAND_ALIASES.get(
            cmd.lower()
        )
        actual = (cmd, (match.group("args") or "").strip(), kind)
        assert actual == expected, (raw, actual, expected)

    # Longer existing commands still win over the new prefixes.
    for raw, expected in {
        "查个人信息 21119987976": "查个人信息",
        "查卡牌 64": "查卡牌",
        "查歌曲进度": "查歌曲进度",
    }.items():
        match = plugin_main.COMMAND_RE.match(raw)
        assert match is not None, raw
        assert match.group("cmd") == expected, raw


def test_haruki_aliases_round_two() -> None:
    """sk线 plus the two deck variants that needed a default goal."""
    new_aliases = {
        "sk线": "ranking",
        "sk線": "ranking",
        "挑战组卡": "deck_challenge",
        "挑戰組卡": "deck_challenge",
        "deck-challenge": "deck_challenge",
        "长草组卡": "deck_power",
        "長草組卡": "deck_power",
        "综合力组卡": "deck_power",
        "deck-power": "deck_power",
    }
    for alias, kind in new_aliases.items():
        assert constants.COMMAND_ALIASES.get(alias) == kind, alias
        assert kind in constants.KIND_LABELS, kind
        assert kind in constants.KIND_COMMANDS, kind

    cases = {
        "sk线 4": ("sk线", "4", "ranking"),
        "SK线 4 1-10": ("SK线", "4 1-10", "ranking"),
        "挑战组卡": ("挑战组卡", "", "deck_challenge"),
        "挑战组卡 当前 100109 ex": ("挑战组卡", "当前 100109 ex", "deck_challenge"),
        "长草组卡": ("长草组卡", "", "deck_power"),
        "jp 长草组卡 无支援": ("长草组卡", "无支援", "deck_power"),
    }
    for raw, expected in cases.items():
        match = plugin_main.COMMAND_RE.match(raw)
        assert match is not None, raw
        cmd = match.group("cmd") or ""
        kind = constants.COMMAND_ALIASES.get(cmd) or constants.COMMAND_ALIASES.get(
            cmd.lower()
        )
        actual = (cmd, (match.group("args") or "").strip(), kind)
        assert actual == expected, (raw, actual, expected)

    # The shorter 组卡 must not steal the longer variant, and a bare "sk" must
    # not match at all.
    match = plugin_main.COMMAND_RE.match("组卡 当前 迷星叫 ex")
    assert match is not None and match.group("cmd") == "组卡"
    for non_cmd in ("sk", "skl", "sk 4", "今天sk线真不错".replace("sk线", "sk")):
        assert plugin_main.COMMAND_RE.match(non_cmd) is None, non_cmd


def test_catalog_subkinds() -> None:
    expected = {
        "歌": "song",
        "曲": "song",
        "歌曲": "song",
        "曲目": "song",
        "song": "song",
        "music": "song",
        "卡": "card",
        "卡牌": "card",
        "卡面": "card",
        "成员": "card",
        "成员卡": "card",
        "card": "card",
        "支援": "support",
        "支援卡": "support",
        "支援卡面": "support",
        "snap": "support",
        "scard": "support",
        "贴纸": "stamp",
        "貼紙": "stamp",
        "贴图": "stamp",
        "表情": "stamp",
        "表情包": "stamp",
        "漫画": "comic",
        "漫畫": "comic",
        "四格": "comic",
        "四格漫画": "comic",
        "活动": "event",
        "活動": "event",
        "活动一览": "event",
        "活动列表": "event",
        "卡池": "gacha",
        "招募": "gacha",
        "转蛋": "gacha",
        "轉蛋": "gacha",
        "扭蛋": "gacha",
        "gacha": "gacha",
    }
    for key, target in expected.items():
        assert plugin_main.CATALOG_SUBKINDS.get(key) == target, key
    valid_targets = {"song", "card", "support", "stamp", "comic", "event", "gacha"}
    assert set(plugin_main.CATALOG_SUBKINDS.values()) <= valid_targets


def test_region_aliases_and_labels() -> None:
    assert constants.REGIONS["tw"].label == "繁中服"
    assert constants.REGIONS["jp"].label == "日服"
    assert constants.REGIONS["kr"].label == "韩服"
    assert constants.REGIONS["en"].label == "国际服"

    for alias in ("cn", "tw", "hk", "港台", "港台服", "繁中", "繁中服", "台服", "港服", "港澳台"):
        assert constants.REGION_ALIASES.get(alias.lower()) == "tw", alias
        region, script = constants.resolve_region(alias)
        assert region == "tw"
        assert script == ("simplified" if alias == "cn" else "traditional")

    assert constants.resolve_region("日服") == ("jp", "traditional")
    assert constants.resolve_region("韩服") == ("kr", "traditional")
    assert constants.resolve_region("国际服") == ("en", "traditional")
    assert constants.resolve_region(None) == ("tw", "simplified")


def test_art_commands() -> None:
    assert constants.ART_COMMANDS == {
        "card": "card",
        "scard": "support",
        "卡面": "card",
        "支援卡面": "support",
    }


def test_metadata_yaml_valid() -> None:
    meta_path = ROOT / "metadata.yaml"
    assert meta_path.is_file()
    raw = meta_path.read_text(encoding="utf-8")
    try:
        import yaml

        data = yaml.safe_load(raw)
    except ImportError:
        data = {}
        for line in raw.splitlines():
            if ":" in line:
                k, v = line.split(":", 1)
                data[k.strip()] = v.strip().strip('"')

    assert data["name"] == constants.PLUGIN_NAME
    assert data["display_name"]
    assert data["short_desc"]
    assert data["version"].startswith("v")
    assert data["author"]
    assert data["astrbot_version"]
    desc = data["desc"]
    for keyword in (
        "查歌",
        "查曲绘",
        "查谱面",
        "查卡",
        "查支援卡",
        "查贴纸",
        "查漫画",
        "查活动",
        "查卡池",
        "转蛋",
        "查图鉴",
        "模拟抽卡",
        "帮助",
        "card",
        "scard",
        "繁中",
    ):
        assert keyword in desc, f"metadata.yaml desc missing {keyword!r}"


def test_conf_schema_json_valid() -> None:
    schema_path = ROOT / "_conf_schema.json"
    assert schema_path.is_file()
    schema = json.loads(schema_path.read_text(encoding="utf-8"))
    expected_keys = {
        "auto_sync",
        "sync_on_startup",
        "sync_check_interval_minutes",
        "sync_hour",
        "render_endpoint",
        "render_timeout",
        "image_timeout",
        "sync_timeout",
        "asset_base",
        "data_source_bases",
    }
    assert expected_keys <= set(schema.keys())
    for key, entry in schema.items():
        assert isinstance(entry, dict), key
        assert isinstance(entry.get("description"), str) and entry["description"].strip(), key
        assert entry.get("type") in {"bool", "int", "string", "list"}, key

    assert schema["sync_on_startup"]["type"] == "bool"
    assert schema["sync_on_startup"]["default"] is True
    assert schema["sync_check_interval_minutes"]["type"] == "int"
    assert schema["sync_check_interval_minutes"]["default"] == 30
    assert schema["sync_check_interval_minutes"]["slider"] == {"min": 0, "max": 1440, "step": 5}
    assert "192.168.31.54:8999" in schema["render_endpoint"]["hint"]
    assert schema["data_source_bases"]["default"][0].startswith(
        "https://api.github.com/repos/"
    )
    assert "繁中服" in schema["sync_hour"]["hint"]


def test_captions_hints_and_catalog_gacha_route(tmp_path) -> None:
    plugin = plugin_main.BdonPlugin(None, {})
    ctx = plugin._base_context("tw", "simplified", "", "查歌", "#4C9DF0")
    assert ctx["page_title"].startswith("繁中服 · 查歌")

    # Bare 图鉴 must stay ignored without a region prefix; cn图鉴 is accepted.
    bare = _FakeEvent("图鉴")
    res_bare = asyncio.run(_collect(plugin.on_bdon_message(bare)))
    assert res_bare == [] and not bare.stopped

    # Mock minimal dataset for copy/route checks without requiring disk masterdata.
    from astrbot_plugin_bdon.bdon.models import Gacha

    dummy_gachas = [
        Gacha(
            id=15,
            name="和泉朋花 Happy Birthday",
            description="",
            banner_url="",
            banner_fallback="",
            logo_url="",
            logo_fallback="",
            start_at="",
            end_at="",
            start_dt=None,
            end_dt=None,
            is_limited=True,
            priority=1,
            member_count=10,
            support_count=5,
            item_count=0,
            pools=[],
            draws=[],
            pickup_characters=[],
            pickup_cards=[],
            options=[],
            bonuses=[],
        ),
        Gacha(
            id=16,
            name="千早爱音 Happy Birthday",
            description="",
            banner_url="",
            banner_fallback="",
            logo_url="",
            logo_fallback="",
            start_at="",
            end_at="",
            start_dt=None,
            end_dt=None,
            is_limited=True,
            priority=1,
            member_count=10,
            support_count=5,
            item_count=0,
            pools=[],
            draws=[],
            pickup_characters=[],
            pickup_cards=[],
            options=[],
            bonuses=[],
        ),
    ]

    class _DummyDataset:
        songs = []
        cards = []
        supports = []
        stamps = []
        comics = []
        events = []
        gachas = dummy_gachas
        perfect_timings = {}
        just_types = set()

        def items_for(self, kind: str):
            return getattr(self, f"{kind}s", []) if kind != "gacha" else self.gachas

    captured: list[tuple[str, dict]] = []

    async def fake_get(region: str, script: str = "simplified", force_sync: bool = False):
        return _DummyDataset()

    async def fake_render(template: str, context: dict, **kwargs):
        captured.append((template, context))
        out = tmp_path / f"out-{len(captured)}.jpg"
        out.write_bytes(b"ok")
        return out

    plugin.manager.has_required_data = lambda region: True  # type: ignore[assignment]
    plugin.manager.get_dataset = fake_get  # type: ignore[assignment]
    plugin.renderer.render = fake_render  # type: ignore[assignment]

    # 查图鉴 卡池 -> gacha_search.html with empty query and total=2.
    ev_cat = _FakeEvent("查图鉴 卡池")
    res_cat = asyncio.run(_collect(plugin.on_bdon_message(ev_cat)))
    assert res_cat and res_cat[-1][0] == "image"
    assert captured[-1][0] == "gacha_search.html"
    assert captured[-1][1]["resolved"].query == ""
    assert captured[-1][1]["resolved"].total == 2

    # 重置抽卡 disambiguation should mention 重置抽卡 rather than 模拟抽卡.
    ev_reset = _FakeEvent("重置抽卡 Happy Birthday")
    res_reset = asyncio.run(_collect(plugin.on_bdon_message(ev_reset)))
    assert res_reset[0][0] == "plain"
    assert "重置抽卡" in res_reset[0][1]

    # Empty usage hints for 查谱面 / 查曲绘 / card.
    for cmd_text in ("查谱面", "查曲绘", "card"):
        ev = _FakeEvent(cmd_text)
        res = asyncio.run(_collect(plugin.on_bdon_message(ev)))
        assert res[0][0] == "plain" and "用法" in res[0][1], (cmd_text, res)


def test_parse_chart_args_explicit_hash_and_digits() -> None:
    parse = plugin_main.BdonPlugin._parse_chart_args
    assert parse("#15 4") == ("15", "expert")
    assert parse("4 #15") == ("15", "expert")
    assert parse("＃15 2") == ("15", "normal")
    assert parse("#15 ex") == ("15", "expert")
    assert parse("#4") == ("4", None)
    assert parse("15 4") == ("15", "expert")
    assert parse("3") == ("3", None)


def test_cleanup_images_skips_part_and_stamp_fallback(tmp_path) -> None:
    plugin = plugin_main.BdonPlugin(None, {"auto_sync": False})
    plugin.image_dir = tmp_path / "images"
    plugin.image_dir.mkdir(parents=True, exist_ok=True)
    part_file = plugin.image_dir / "active.png.part"
    part_file.write_bytes(b"partial")
    for idx in range(305):
        (plugin.image_dir / f"img_{idx:03d}.png").write_bytes(b"ok")
    plugin._cleanup_images()
    assert part_file.is_file()

    # Stamp/comic fallback URL should be returned if image_url is empty and download fails.
    from astrbot_plugin_bdon.bdon.models import Stamp

    stamp = Stamp(
        id=1,
        name="测试贴纸",
        characters=[],
        band_id=0,
        band_name="",
        band_color="",
        image_url="",
        image_fallback="https://assets.bdon.moe/fallback.png",
        category=1,
        start_at="",
        start_dt=None,
    )

    class _StampDataset:
        def items_for(self, kind: str):
            return [stamp] if kind == "stamp" else []

    async def fake_fetch_image(url: str):
        return None

    plugin._fetch_image = fake_fetch_image  # type: ignore[assignment]
    res = asyncio.run(
        plugin._render_query("tw", "simplified", "", _StampDataset(), "stamp", "1")
    )
    assert res == "https://assets.bdon.moe/fallback.png"


def test_sync_lifecycle_gating_and_chart_cache_clear(tmp_path) -> None:
    async def run() -> None:
        # auto_sync=False disables startup, polling, and daily tasks.
        p_off = plugin_main.BdonPlugin(
            None, {"auto_sync": False, "sync_on_startup": True, "sync_check_interval_minutes": 30}
        )
        await p_off.initialize()
        assert p_off._startup_task is None
        assert p_off._poll_task is None
        assert p_off._daily_task is None
        await p_off.terminate()

        # sync_on_startup=False & interval=0 disables startup & poll, keeps daily.
        p_daily = plugin_main.BdonPlugin(
            None, {"auto_sync": True, "sync_on_startup": False, "sync_check_interval_minutes": 0}
        )
        await p_daily.initialize()
        assert p_daily._startup_task is None
        assert p_daily._poll_task is None
        assert p_daily._daily_task is not None
        await p_daily.terminate()

        # Default enabled starts startup, poll, and daily tasks; terminate cancels all.
        p_on = plugin_main.BdonPlugin(
            None, {"auto_sync": True, "sync_on_startup": True, "sync_check_interval_minutes": 15}
        )
        p_on.chart_dir = tmp_path / "charts"
        p_on.chart_dir.mkdir(parents=True, exist_ok=True)
        chart_file = p_on.chart_dir / "abc.json"
        chart_file.write_text("{}", encoding="utf-8")

        calls: list[tuple[bool, bool]] = []

        async def fake_check(regions=None, force: bool = False, parallel: bool = False):
            calls.append((force, parallel))
            return {
                "checked_at": "2026-11-27T00:00:00",
                "changed_regions": ["tw"],
                "resource_changed_regions": ["tw"],
                "updated_tables": {"tw": ["MasterLiveMusic"]},
                "errors": {},
                "results": {r: (True, "已更新") for r in (regions or [])},
            }

        p_on.manager.check_and_sync_changes = fake_check  # type: ignore[assignment]
        await p_on.initialize()
        assert p_on._startup_task is not None
        assert p_on._poll_task is not None
        assert p_on._daily_task is not None
        await p_on.terminate()

        await p_on._run_change_check()
        assert calls[-1] == (False, True)
        assert not chart_file.exists()

        # Manual 同步数据 clears chart cache and passes force=True, parallel=True.
        chart_file.write_text("{}", encoding="utf-8")
        ev = _FakeEvent("同步数据", admin=True)
        res = await _collect(p_on._handle_sync(ev))
        assert calls[-1] == (True, True)
        assert not chart_file.exists()
        assert ev.sent and "开始同步" in ev.sent[0][1]
        assert "同步完成" in res[-1][1]

    asyncio.run(run())


def test_gacha_single_sync_and_chart_jacket_error_guards(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(plugin_main, "_data_dir", lambda _: tmp_path)
    plugin = plugin_main.BdonPlugin(None, {"auto_sync": False})

    # _handle_gacha should not call sync_region before get_dataset(..., force_sync=True).
    sync_region_calls = 0
    get_dataset_forces: list[bool] = []

    async def fake_sync_region(region: str, force: bool = False) -> bool:
        nonlocal sync_region_calls
        sync_region_calls += 1
        return True

    class _EmptyDataset:
        songs = []
        cards = []
        supports = []
        stamps = []
        comics = []
        events = []
        gachas = []

        def items_for(self, kind: str):
            return []

    async def fake_get_dataset(region: str, script: str = "simplified", force_sync: bool = False):
        get_dataset_forces.append(force_sync)
        return _EmptyDataset()

    plugin.manager.sync_region = fake_sync_region  # type: ignore[assignment]
    plugin.manager.get_dataset = fake_get_dataset  # type: ignore[assignment]
    ev = _FakeEvent("查卡池")
    res = asyncio.run(_collect(plugin._handle_gacha(ev, "tw", "simplified", "", _EmptyDataset(), "gacha", "查卡池", "")))
    assert sync_region_calls == 0
    assert get_dataset_forces == [True]
    assert res and res[0][0] == "plain" and "暂不可用" in res[0][1]

    # _handle_jacket catches render exceptions cleanly.
    class _FakeSong:
        id = 1
        display_id = 1
        title = "迷星叫"
        title_for_search = "迷星叫"
        band_name = "MyGO!!!!!"
        jacket_url = ""
        jacket_fallback = ""
        search_text = "迷星叫"
        difficulties = []

    class _TwoSongsDataset(_EmptyDataset):
        songs = [_FakeSong(), _FakeSong()]

    async def boom_render(*args, **kwargs):
        raise RuntimeError("boom")

    plugin._render_query = boom_render  # type: ignore[assignment]
    j_res = asyncio.run(_collect(plugin._handle_jacket(ev, "tw", "simplified", "", _TwoSongsDataset(), "迷星叫")))
    assert j_res and j_res[0][0] == "plain" and "失败" in j_res[0][1]

    # _handle_chart catches ChartError raised by build_sheet cleanly.
    from astrbot_plugin_bdon.bdon.chart import ChartError

    class _FakeDiff:
        key = "expert"
        label = "EX"
        chart_key = "0001_0001_03"
        color = "#D9536F"

    class _FakeChartSong(_FakeSong):
        lyricist = ""
        composer = ""
        arranger = ""
        difficulties = [_FakeDiff()]

    class _ChartDataset(_EmptyDataset):
        songs = [_FakeChartSong()]

        def items_for(self, kind: str):
            return self.songs if kind == "song" else []

    class _DummyScore:
        notes = [object()]

    async def fake_score(*args, **kwargs):
        return _DummyScore()

    orig_build_sheet = plugin_main.build_sheet

    def boom_sheet(score):
        raise ChartError("bad anchor")

    plugin._load_chart_score = fake_score  # type: ignore[assignment]
    plugin_main.build_sheet = boom_sheet  # type: ignore[assignment]
    try:
        c_res = asyncio.run(_collect(plugin._handle_chart(ev, "tw", "simplified", "", _ChartDataset(), "1 ex")))
        assert c_res and c_res[0][0] == "plain" and "谱面排版失败" in c_res[0][1]
    finally:
        plugin_main.build_sheet = orig_build_sheet  # type: ignore[assignment]


def test_support_list_browse_flag(tmp_path) -> None:
    plugin = plugin_main.BdonPlugin(None, {"auto_sync": False})
    captured: list[tuple[str, dict]] = []

    async def fake_render(template: str, context: dict, **kwargs):
        captured.append((template, context))
        out = tmp_path / "support.jpg"
        out.write_bytes(b"ok")
        return out

    plugin.renderer.render = fake_render  # type: ignore[assignment]

    class _DummySupport:
        def __init__(self, idx: int) -> None:
            self.id = idx
            self.display_id = idx
            self.title = f"支援卡{idx}"
            self.name = f"角色{idx}"
            self.search_text = f"支援卡{idx}"
            self.start_dt = None

        @property
        def title_for_search(self) -> str:
            return self.title

    class _SupportDataset:
        def items_for(self, kind: str):
            return [_DummySupport(i) for i in range(1, 26)] if kind == "support" else []

    path = asyncio.run(plugin._render_query("tw", "simplified", "", _SupportDataset(), "support", ""))
    assert path.name == "support.jpg"
    assert captured[-1][0] == "support_list.html"
    assert captured[-1][1]["browse"] == {"shown": 20, "total": 25, "limit": 20}
    assert len(captured[-1][1]["resolved"].items) == 20


async def _collect(gen):
    return [item async for item in gen]


_PUBLIC_SEARCH_COMMANDS = [
    ("card", "卡牌列表"), ("support", "看支援卡"), ("song", "查bpm"), ("event", "活動"),
]
_PUBLIC_LIST_COMMANDS = [
    ("card", "查图鉴 卡牌"), ("support", "查图鉴 支援卡"), ("song", "查图鉴 歌曲"),
    ("event", "查图鉴 活动"), ("event", "活动一览"),
]
_SEARCH_TABLES = {
    "card": ("MasterMemberCard", "_subtitleTextID"),
    "support": ("MasterSupportCard", "_descriptionTextID"),
    "song": ("MasterLiveMusic", "_titleTextID"),
    "event": ("MasterEvent", "_nameTextId"),
    "stamp": ("MasterStamp", "_nameTextId"),
    "comic": ("MasterLoadingComics", "_nameTextId"),
}


def _search_dataset(kind, entries, region="jp"):
    from astrbot_plugin_bdon.bdon.models import DatasetBuilder

    table, name_field = _SEARCH_TABLES[kind]
    # Include repeated raw rows as separate model objects; share an asset ID
    # even across distinct cards so the search cannot use it as row identity.
    texts = [{"_id": str(item_id), "_japanese": name} for item_id, name in entries]
    rows = [
        {"_id": item_id, name_field: str(item_id), "_rarity": 4, "_assetID": 9001,
         "_jacketAssetName": "fixture", "_stampAsset": "fixture", "_imageAsset": "fixture"}
        for item_id, _ in entries
    ]
    return DatasetBuilder(constants.REGIONS[region], "https://assets.invalid", "traditional").build(
        {"MasterText": texts, table: rows}
    )


@pytest.fixture
def public_query(tmp_path, monkeypatch):
    monkeypatch.setattr(plugin_main, "_data_dir", lambda _: tmp_path / "plugin")
    plugin = plugin_main.BdonPlugin(None, {"render_endpoint": "https://render.invalid/text2img"})
    plugin.renderer.font_face = ""
    active = None
    screenshots = []
    capture = tmp_path / "capture.png"
    with Image.new("RGB", (4, 4)) as image:
        image.save(capture)

    async def get_dataset(region, script):
        assert (region, script) == (active.region.key, active.script)
        return active

    async def capture_html(html, data, **_):
        screenshots.append(html)
        return capture

    async def unexpected_render_post(_):
        raise AssertionError("configure a synthetic direct response before using this backend")

    monkeypatch.setattr(plugin.manager, "has_required_data", lambda _: True)
    monkeypatch.setattr(plugin.manager, "get_dataset", get_dataset)
    monkeypatch.setattr(plugin.renderer.service, "render_func", capture_html)
    monkeypatch.setattr(plugin.renderer.service.fallback, "_post", unexpected_render_post)

    def send(command, dataset):
        nonlocal active
        active = dataset
        event = _FakeEvent(command)
        reply, = asyncio.run(_collect(plugin.on_bdon_message(event)))
        assert event.stopped
        return reply

    return plugin, send, screenshots


def _candidate_ids(html):
    return re.findall(r'class="(?:id-tag|event-id)">(#[^<]+)</span>', html)


def _detail_id(html, kind, display_id):
    if kind == "event":
        return f'<b>#{display_id}</b><span>活动 ID</span>' in html
    return f'class="chip mono id-chip">#{display_id}</span>' in html


@pytest.mark.parametrize("kind, alias", _PUBLIC_SEARCH_COMMANDS)
@pytest.mark.parametrize("matches", [0, 1, 2], ids=["no-hit", "detail", "same-name-tie"])
def test_public_keyword_dispatch(public_query, kind, alias, matches):
    _, send, screenshots = public_query
    dataset = _search_dataset(kind, [(137, "编号陷阱")] + [(200 + i, "合成标题") for i in range(matches)])
    result, body = send(f"jp {alias} 合成标题", dataset)

    if matches == 0:
        assert result == "plain" and "没有找到" in body
        assert "合成标题" in body and f"jp {constants.KIND_COMMANDS[kind]} #ID" in body
        assert "关键词" in body and "同步" not in body
        assert not screenshots
    elif matches == 1:
        assert result == "image" and _detail_id(screenshots[-1], kind, 200)
        assert "合成标题" in screenshots[-1]
    else:
        assert result == "image" and _candidate_ids(screenshots[-1]) == ["#200", "#201"]
        assert "Designed by yonglanws" in screenshots[-1]


@pytest.mark.parametrize("kind, alias", _PUBLIC_SEARCH_COMMANDS)
def test_public_fullwidth_hash_miss_never_matches_prefix(public_query, kind, alias):
    _, send, screenshots = public_query
    dataset = _search_dataset(kind, [(137, "编号陷阱")])
    result, body = send(f"jp {alias} ＃１３", dataset)
    assert result == "plain" and "#13" in body and "没有找到" in body
    assert "137" not in body and not screenshots


@pytest.mark.parametrize("kind, alias", _PUBLIC_SEARCH_COMMANDS)
@pytest.mark.parametrize("query", ["１３", "＃１３７"], ids=["bare-prefix", "exact-hash"])
def test_public_compatible_numeric_forms(public_query, kind, alias, query):
    _, send, screenshots = public_query
    dataset = _search_dataset(kind, [(137, "合成标题")])
    assert send(f"jp {alias} {query}", dataset)[0] == "image"
    assert _detail_id(screenshots[-1], kind, 137)


@pytest.mark.parametrize("kind, alias", _PUBLIC_SEARCH_COMMANDS)
def test_public_repeated_source_row_is_one_entity(public_query, kind, alias):
    _, send, screenshots = public_query
    dataset = _search_dataset(kind, [(137, "合成标题"), (137, "合成标题")])
    first, repeated = dataset.items_for(kind)
    assert first is not repeated and first.id == repeated.id
    assert send(f"jp {alias} 合成标题", dataset)[0] == "image"
    assert _detail_id(screenshots[-1], kind, 137)


@pytest.mark.parametrize("kind, alias", _PUBLIC_SEARCH_COMMANDS[:3])
@pytest.mark.parametrize("query, expected", [
    ("7", {"#raw:7": "短号行", "#raw:100007": "中间行"}),
    ("＃１００００７", {"#raw:100007": "中间行", "#200007": "长号行"}),
])
def test_public_colliding_numeric_labels_resolve_to_each_original_row(public_query, kind, alias, query, expected):
    _, send, screenshots = public_query
    dataset = _search_dataset(kind, [(7, "短号行"), (100007, "中间行"), (200007, "长号行")])
    assert send(f"jp {alias} {query}", dataset)[0] == "image"
    labels = _candidate_ids(screenshots[-1])
    assert set(labels) == expected.keys() and len(labels) == len(expected)
    for label in labels:
        assert send(f"jp {alias} {label}", dataset)[0] == "image"
        assert expected[label] in screenshots[-1] and not _candidate_ids(screenshots[-1])


@pytest.mark.parametrize("kind, alias", _PUBLIC_SEARCH_COMMANDS)
def test_public_empty_region_is_not_a_search_miss(public_query, kind, alias):
    _, send, screenshots = public_query
    result, body = send(f"jp {alias} 合成标题", _search_dataset(kind, []))
    assert result == "plain" and constants.REGIONS["jp"].label in body
    assert "数据" in body and "同步" in body and "没有找到" not in body
    assert not screenshots


@pytest.mark.parametrize("kind, command", [
    ("card", "查卡"), ("support", "查支援卡"), ("song", "查歌"),
    ("event", "活动一览"), ("event", "查图鉴 活动"), ("song", "查图鉴 歌曲"),
])
def test_public_single_row_browse_and_explicit_list_stay_lists(public_query, kind, command):
    _, send, screenshots = public_query
    dataset = _search_dataset(kind, [(137, "合成标题")])
    assert send(f"jp {command}", dataset)[0] == "image"
    assert _candidate_ids(screenshots[-1]) == ["#137"]
    assert not _detail_id(screenshots[-1], kind, 137)


@pytest.mark.parametrize("kind, alias", _PUBLIC_SEARCH_COMMANDS[:3])
def test_public_browse_keeps_twenty_unique_rows_but_searches_all(public_query, kind, alias):
    _, send, screenshots = public_query
    dataset = _search_dataset(kind, [(1, "最早收录")] + [(i, "合成标题") for i in range(2, 26)] + [(25, "合成标题")])
    assert send(f"jp {alias}", dataset)[0] == "image"
    assert _candidate_ids(screenshots[-1]) == [f"#{i}" for i in range(25, 5, -1)]
    assert "共 25" in screenshots[-1] and "20" in screenshots[-1]
    assert send(f"jp {alias} 最早收录", dataset)[0] == "image"
    assert _detail_id(screenshots[-1], kind, 1)


@pytest.mark.parametrize("kind, alias", _PUBLIC_SEARCH_COMMANDS)
def test_public_cap_keeps_true_match_count_in_jinja(public_query, kind, alias):
    _, send, screenshots = public_query
    dataset = _search_dataset(kind, [(i, "合成标题") for i in range(1, 46)])
    assert send(f"jp {alias} 合成标题", dataset)[0] == "image"
    assert _candidate_ids(screenshots[-1]) == [f"#{i}" for i in range(1, 41)]
    assert "共匹配 <b>45</b> 条，仅展示前 <b>40</b> 条" in screenshots[-1]


def test_public_candidate_is_not_detail_when_cap_is_one(public_query, monkeypatch):
    _, send, screenshots = public_query
    monkeypatch.setattr(plugin_main, "LIST_ITEM_LIMIT", 1)
    dataset = _search_dataset("event", [(1, "合成标题"), (2, "合成标题")])
    assert send("jp 查活动 合成标题", dataset)[0] == "image"
    assert _candidate_ids(screenshots[-1]) == ["#1"]
    assert "共匹配 <b>2</b> 条，仅展示前 <b>1</b> 条" in screenshots[-1]


def test_public_event_template_distinguishes_empty_calendar_from_no_matches(public_query):
    plugin, _, _ = public_query
    context = plugin._base_context("jp", "traditional", "jp", "查活动", "#123456", 900)
    empty = plugin.renderer.html("event_list.html", {**context, "resolved": plugin_main.Resolved(mode="list")})
    miss = plugin.renderer.html("event_list.html", {
        **context, "resolved": plugin_main.Resolved(mode="list", query="<合成标题>"),
    })
    assert "暂无活动" in empty and "同步 MasterData" in empty
    assert "没有找到" in miss and "jp 查活动 #ID" in miss and "同步 MasterData" not in miss
    assert "&lt;合成标题&gt;" in miss and "<合成标题>" not in miss


@pytest.mark.parametrize("selector, expected", [("", 1), ("當期", 1), ("＋１", 2), ("上期", 137), ("137", 137)])
def test_public_event_calendar_preserves_relative_and_numeric_selectors(public_query, monkeypatch, selector, expected):
    _, send, screenshots = public_query
    calendar = importlib.import_module("astrbot_plugin_bdon.bdon.calendar")
    monkeypatch.setattr(calendar, "_utc_now", lambda: datetime(2026, 12, 9, tzinfo=timezone.utc))
    dataset = _search_dataset("event", [(137, "旧期"), (1, "本期"), (1, "本期"), (2, "新期")])
    for item in dataset.events:
        start_day = {137: 1, 1: 8, 2: 15}[item.id]
        item.start_dt = datetime(2026, 12, start_day, tzinfo=timezone.utc)
        item.end_dt = datetime(2026, 12, start_day + 3, tzinfo=timezone.utc)
    assert send(f"jp 活動 {selector}", dataset)[0] == "image"
    assert _detail_id(screenshots[-1], "event", expected)


@pytest.mark.parametrize("kind, alias, asset_field", [
    ("card", "card", "art_url"), ("support", "scard", "art_url"),
    ("song", "查曲绘", "jacket_url"), ("stamp", "查贴纸", "image_url"),
    ("comic", "查漫画", "image_url"),
])
def test_public_original_asset_routes_stay_direct(public_query, monkeypatch, tmp_path, kind, alias, asset_field):
    plugin, send, screenshots = public_query
    dataset = _search_dataset(kind, [(137, "合成标题")])
    asset = getattr(dataset.items_for(kind)[0], asset_field)
    assert asset.startswith("https://assets.invalid/")
    calls = []
    output = tmp_path / "capture.png"

    async def fetch(url):
        calls.append(url)
        return output

    monkeypatch.setattr(plugin, "_fetch_image", fetch)
    assert send(f"jp {alias} #137", dataset) == ("image", str(output))
    assert calls == [asset] and not screenshots


@pytest.mark.parametrize("kind, alias", _PUBLIC_SEARCH_COMMANDS)
def test_public_exact_title_with_prefix_match_stays_candidates_before_cap(public_query, monkeypatch, kind, alias):
    _, send, screenshots = public_query
    dataset = _search_dataset(kind, [(1, "Orbit"), (2, "Orbital")])
    command = f"jp {alias} Orbit"
    assert send(command, dataset)[0] == "image"
    assert _candidate_ids(screenshots[-1]) == ["#1", "#2"]
    monkeypatch.setattr(plugin_main, "LIST_ITEM_LIMIT", 1)
    assert send(command, dataset)[0] == "image"
    assert _candidate_ids(screenshots[-1]) == ["#1"]
    assert "共匹配 <b>2</b> 条，仅展示前 <b>1</b> 条" in screenshots[-1]


@pytest.mark.parametrize("kind, alias, field", [
    ("card", "card", "art_url"), ("support", "scard", "art_url"), ("song", "查曲绘", "jacket_url"),
])
def test_public_original_asset_keeps_nearest_first_on_exact_title(public_query, monkeypatch, kind, alias, field):
    plugin, send, screenshots = public_query
    dataset = _search_dataset(kind, [(1, "Orbit"), (2, "Orbital")])
    for item in dataset.items_for(kind):
        setattr(item, field, f"https://assets.invalid/{item.id}.webp")

    async def fetch(url):
        return url

    monkeypatch.setattr(plugin, "_fetch_image", fetch)
    assert send(f"jp {alias} Orbit", dataset) == ("image", "https://assets.invalid/1.webp")
    assert not screenshots


@pytest.mark.parametrize("selector", [
    "＃＃１３７", "# 137", "#raw: 137", "#137x", "#137 -p2", "#p2", "#-1",
    pytest.param("#137 -p" + "9" * 5000, id="excessive-page-digits"),
])
def test_public_malformed_hash_selectors_cannot_open_detail_or_browse(public_query, selector):
    _, send, screenshots = public_query
    dataset = _search_dataset("card", [(137, "合成标题")])
    result, body = send(f"jp 查卡 {selector}", dataset)
    assert result == "plain" and "没有找到" in body and not screenshots


@pytest.mark.parametrize("kind, command", _PUBLIC_LIST_COMMANDS)
@pytest.mark.parametrize("failure", ["bad-image", "exception"])
def test_public_explicit_list_has_one_actionable_fallback(public_query, monkeypatch, tmp_path, kind, command, failure):
    plugin, send, _ = public_query
    dataset = _search_dataset(kind, [(137, "合成标题")])
    invalid = tmp_path / "invalid.png"
    invalid.write_bytes(b"backend did not return an image")

    async def render(*args, **kwargs):
        if failure == "exception":
            raise RuntimeError("synthetic internal failure")
        return invalid

    monkeypatch.setattr(plugin.renderer, "render", render)
    result, body = send(f"jp {command}", dataset)
    assert result == "plain" and "图片渲染失败" in body and "合成标题" in body
    assert f"jp {constants.KIND_COMMANDS[kind]} #137" in body
    assert "synthetic internal failure" not in body


@pytest.mark.parametrize("kind, command", _PUBLIC_LIST_COMMANDS[:3])
def test_public_explicit_catalog_dedups_and_round_trips_both_ids(public_query, monkeypatch, kind, command):
    _, send, screenshots = public_query
    dataset = _search_dataset(kind, [(7, "Orbit"), (100007, "Orbital"), (100007, "Orbital")])
    assert send(f"jp {command}", dataset)[0] == "image"
    labels = _candidate_ids(screenshots[-1])
    assert sorted(labels) == ["#100007", "#raw:7"]
    for label, title in [("#raw:7", "Orbit"), ("#100007", "Orbital")]:
        assert send(f"jp {constants.KIND_COMMANDS[kind]} {label}", dataset)[0] == "image"
        assert f">{title}</h1>" in screenshots[-1] and not _candidate_ids(screenshots[-1])
    # A collision outside the visible rows must still get a usable alias.
    monkeypatch.setattr(plugin_main, "LIST_ITEM_LIMIT", 1)
    assert send(f"jp {command}", dataset)[0] == "image"
    assert _candidate_ids(screenshots[-1]) == labels[:1]


@pytest.mark.parametrize("kind, command", _PUBLIC_LIST_COMMANDS[3:])
def test_public_explicit_event_list_dedups_but_stays_a_list(public_query, kind, command):
    _, send, screenshots = public_query
    dataset = _search_dataset(kind, [(137, "合成标题"), (137, "合成标题")])
    assert send(f"jp {command}", dataset)[0] == "image"
    assert _candidate_ids(screenshots[-1]) == ["#137"]
    assert not _detail_id(screenshots[-1], kind, 137)


@pytest.mark.parametrize("kind, alias", _PUBLIC_SEARCH_COMMANDS)
@pytest.mark.parametrize("count", [1, 2], ids=["detail", "candidates"])
@pytest.mark.parametrize("failure", ["both-fail", "invalid-images"])
def test_public_screenshot_failure_delivers_one_actionable_public_reply(
    public_query, monkeypatch, tmp_path, kind, alias, count, failure,
):
    plugin, send, _ = public_query
    dataset = _search_dataset(kind, [(i, f"合成标题 {i}") for i in range(1, count + 1)])
    for item in dataset.items_for(kind):
        item.private_note = "PRIVATE_FIXTURE_FIELD"
    service = plugin.renderer.service
    calls = []
    corrupt = tmp_path / "not-image.png"
    corrupt.write_bytes(b"not a screenshot")

    async def builtin(html, data, **_):
        calls.append("builtin")
        assert "合成标题" in html
        if failure == "both-fail":
            raise RuntimeError("PRIVATE_BUILTIN_FAILURE")
        return corrupt

    async def direct(payload):
        calls.append("direct")
        assert "合成标题" in payload["html"]
        if failure == "both-fail":
            raise plugin_main.RenderError("PRIVATE_DIRECT_FAILURE")
        # A WebP signature by itself is not proof of a usable screenshot.
        return b"RIFF\x08\x00\x00\x00WEBPnot-a-picture", "image/webp"

    monkeypatch.setattr(service, "render_func", builtin)
    monkeypatch.setattr(service.fallback, "_post", direct)
    result, body = send(f"jp {alias} 合成标题", dataset)
    assert calls == ["builtin", "direct"]
    assert result == "plain" and "图片渲染失败" in body
    assert "PRIVATE_" not in body and str(tmp_path) not in body
    for i in range(1, count + 1):
        assert f"合成标题 {i}" in body and f"#{i}" in body
    assert f"jp {constants.KIND_COMMANDS[kind]} #1" in body


def test_command_registry_prevents_prefix_preemption() -> None:
    commands_mod = importlib.import_module("astrbot_plugin_bdon.bdon.commands")

    cases = {
        "查卡池 招募": ("查卡池", "gacha", "招募"),
        "查卡组 4 player1": ("查卡组", "event_deck", "4 player1"),
        "查卡牌 64": ("查卡牌", "card", "64"),
        "查卡 64": ("查卡", "card", "64"),
        "查歌曲进度 u2": ("查歌曲进度", "song_progress", "u2"),
        "查歌曲 迷星叫": ("查歌曲", "song", "迷星叫"),
        "查歌 u2": ("查歌", "song", "u2"),
        "绑定存档 21119987976": ("绑定存档", "bind_save", "21119987976"),
        "绑定列表": ("绑定列表", "list_bindings", ""),
        "绑定 21119987976": ("绑定", "bind_save", "21119987976"),
        "解绑存档 u2": ("解绑存档", "unbind_save", "u2"),
        "解绑": ("解绑", "unbind_save", ""),
        "切换账号 u2": ("切换账号", "switch_binding", "u2"),
        "默认区服 jp": ("默认区服", "default_region", "jp"),
        "组卡歌曲 迷星叫": ("组卡歌曲", "deck_songs", "迷星叫"),
        "组卡活动": ("组卡活动", "deck_events", ""),
        "组卡结果 job-1": ("组卡结果", "deck_result", "job-1"),
        "挑战组卡 当前": ("挑战组卡", "deck_challenge", "当前"),
        "长草组卡": ("长草组卡", "deck_power", ""),
        "组卡 u2 当前 迷星叫 ex": ("组卡", "deck", "u2 当前 迷星叫 ex"),
        "查线历史 42 100 1h": ("查线历史", "ranking", "42 100 1h"),
        "查线 42": ("查线", "ranking", "42"),
        "deck-challenge": ("deck-challenge", "deck_challenge", ""),
        "card-list 64": ("card-list", "card", "64"),
    }
    for raw, (expected_cmd, expected_kind, expected_args) in cases.items():
        match = commands_mod.COMMAND_RE.match(raw)
        assert match is not None, raw
        assert match.group("cmd") == expected_cmd, (raw, match.group("cmd"))
        spec = commands_mod.resolve_command_spec(match.group("cmd"))
        assert spec is not None and spec.kind == expected_kind, (raw, spec)
        assert (match.group("args") or "").strip() == expected_args, raw


def test_account_slot_preparse_pipeline() -> None:
    commands_mod = importlib.import_module("astrbot_plugin_bdon.bdon.commands")
    help_mod = importlib.import_module("astrbot_plugin_bdon.bdon.help")

    assert commands_mod.extract_account_slot("u1") == (1, "")
    assert commands_mod.extract_account_slot("Ｕ２ 2") == (2, "2")
    assert commands_mod.extract_account_slot("u10 当前 迷星叫 ex") == (10, "当前 迷星叫 ex")
    # Ordinary English words and numeric tokens must never be stripped.
    assert commands_mod.extract_account_slot("yuri unit1 u2024 mu1 u0") == (None, "yuri unit1 u2024 mu1 u0")

    with pytest.raises(commands_mod.SlotArgumentError):
        commands_mod.extract_account_slot("u1 u2")

    # Multi-account command strips u2; song search keeps u2 intact.
    parsed_profile = commands_mod.parse_command("jp 查资料 u2", help_checker=help_mod.is_help_arg)
    assert parsed_profile is not None
    assert parsed_profile.region_prefix == "jp"
    assert parsed_profile.kind == "profile"
    assert parsed_profile.account_slot == 2
    assert parsed_profile.args == ""

    parsed_song = commands_mod.parse_command("查歌 u2", help_checker=help_mod.is_help_arg)
    assert parsed_song is not None
    assert parsed_song.kind == "song"
    assert parsed_song.account_slot is None
    assert parsed_song.args == "u2"

    parsed_help = commands_mod.parse_command("默认区服 help", help_checker=help_mod.is_help_arg)
    assert parsed_help is not None and parsed_help.is_help and parsed_help.kind == "default_region"


@pytest.mark.parametrize(
    "text, expected_region, expected_args, expected_raw_args, expected_slot, expected_mode, expected_support, expected_ids",
    [
        ("未持有", "", "未持有", "", None, "missing", False, [102]),
        ("未持有 4星", "", "未持有 4星", "4星", None, "missing", False, [102]),
        ("jp 未持有 4星", "jp", "未持有 4星", "4星", None, "missing", False, [102]),
        ("未持有 u2 4星", "", "未持有 4星", "u2 4星", 2, "missing", False, [102]),
        ("未持有 支援卡", "", "未持有 支援卡", "支援卡", None, "missing", True, [102, 101]),
        ("查箱 支援卡", "", "支援卡", "支援卡", None, "owned", True, []),
        ("查箱 未持有", "", "未持有", "未持有", None, "missing", False, [102]),
        ("查箱 已持有", "", "已持有", "已持有", None, "owned", False, [101]),
        ("查箱 全部", "", "全部", "全部", None, "all", False, [102, 101]),
    ],
)
def test_card_box_parser_to_builder_preserves_filter_semantics(
    text: str,
    expected_region: str,
    expected_args: str,
    expected_raw_args: str,
    expected_slot: int | None,
    expected_mode: str,
    expected_support: bool,
    expected_ids: list[int],
) -> None:
    commands_mod = importlib.import_module("astrbot_plugin_bdon.bdon.commands")
    catalog_pages = importlib.import_module("astrbot_plugin_bdon.bdon.catalog_pages")
    help_mod = importlib.import_module("astrbot_plugin_bdon.bdon.help")

    owned_card = types.SimpleNamespace(
        id=101,
        display_id=101,
        rarity=4,
        type_label="力量",
        search_text="",
        title="已持有测试卡",
        character_name="测试角色一",
        band_name="测试乐队",
        total_power=100,
    )
    missing_card = types.SimpleNamespace(
        id=102,
        display_id=102,
        rarity=4,
        type_label="力量",
        search_text="",
        title="未持有测试卡",
        character_name="测试角色二",
        band_name="测试乐队",
        total_power=90,
    )
    dataset = types.SimpleNamespace(
        cards=[owned_card, missing_card],
        supports=[owned_card, missing_card],
    )
    summary = types.SimpleNamespace(
        member_cards=[types.SimpleNamespace(card_id=101)],
        support_cards=[],
    )

    parsed = commands_mod.parse_command(text, help_checker=help_mod.is_help_arg)
    assert parsed is not None

    box = catalog_pages.build_card_box_context(dataset, summary, parsed.args)
    assert box["mode"] == expected_mode
    assert box["is_support"] is expected_support
    assert box["query"] == expected_args
    assert [item["card"].id for item in box["items"]] == expected_ids

    assert parsed.kind == "card_box"
    assert parsed.region_prefix == expected_region
    assert parsed.args == expected_args
    assert parsed.raw_args == expected_raw_args
    assert parsed.account_slot == expected_slot
    assert not parsed.is_help


def test_card_box_standalone_missing_alias_does_not_rewrite_help_arguments() -> None:
    commands_mod = importlib.import_module("astrbot_plugin_bdon.bdon.commands")
    help_mod = importlib.import_module("astrbot_plugin_bdon.bdon.help")

    parsed = commands_mod.parse_command("未持有 help", help_checker=help_mod.is_help_arg)
    assert parsed is not None
    assert parsed.kind == "card_box"
    assert parsed.args == "help"
    assert parsed.raw_args == "help"
    assert parsed.account_slot is None
    assert parsed.is_help


def test_account_slot_with_help_is_recognized_as_help() -> None:
    commands_mod = importlib.import_module("astrbot_plugin_bdon.bdon.commands")
    help_mod = importlib.import_module("astrbot_plugin_bdon.bdon.help")

    for text in ("查资料 u1 help", "查资料 help u1", "查箱 u1 help", "未持有 help u1"):
        parsed = commands_mod.parse_command(text, help_checker=help_mod.is_help_arg)
        assert parsed is not None, text
        assert parsed.is_help, (text, parsed)
        assert parsed.args == "help", (text, parsed)


def test_deck_shortcuts_accept_fullwidth_spaces() -> None:
    commands_mod = importlib.import_module("astrbot_plugin_bdon.bdon.commands")

    cases = {
        "组卡　歌曲　迷星叫": ("deck_songs", "迷星叫"),
        "组卡　结果　job-1": ("deck_result", "job-1"),
        "组卡　说明": ("deck_guide", ""),
        "组卡　活动": ("deck_events", ""),
    }
    for raw, (expected_kind, expected_args) in cases.items():
        parsed = commands_mod.parse_command(raw)
        assert parsed is not None, raw
        assert parsed.raw_command == "组卡", raw
        assert parsed.spec.kind == expected_kind, (raw, parsed.spec.kind)
        assert parsed.args == expected_args, (raw, parsed.args)

    with_remainder = commands_mod.parse_command("组卡　活动　7")
    assert with_remainder is not None
    assert with_remainder.spec.kind == "deck"
    assert "7" in with_remainder.args
