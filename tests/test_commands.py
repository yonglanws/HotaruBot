"""Unit tests for command parsing, subkinds, regions, copy, metadata, and config schema."""

from __future__ import annotations

import asyncio
import importlib
import json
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

    def get_message_str(self) -> str:
        return self.text

    def stop_event(self) -> None:
        self.stopped = True

    def is_admin(self) -> bool:
        return self.admin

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
        "查个人信息 21111111111": "查个人信息",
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
        assert "同步完成" in res[-1][1]

    asyncio.run(run())


def test_gacha_single_sync_and_chart_jacket_error_guards() -> None:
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
