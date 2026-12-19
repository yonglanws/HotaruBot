"""Import and command-parsing tests that do not require a running AstrBot."""

from __future__ import annotations

import asyncio
import logging
import sys
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT.parent))


def _install_astrbot_stubs() -> None:
    astrbot = types.ModuleType("astrbot")
    api = types.ModuleType("astrbot.api")
    api.logger = logging.getLogger("test.bdon")
    api.AstrBotConfig = dict

    event_module = types.ModuleType("astrbot.api.event")

    class AstrMessageEvent:  # noqa: D401 - stub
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
            return str(Path(__file__).resolve().parent / "output" / "mock-html-render.jpg")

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


_install_astrbot_stubs()

import importlib  # noqa: E402

plugin_main = importlib.import_module("astrbot_plugin_bdon.main")


class FakeEvent:
    def __init__(self, text: str, admin: bool = False):
        self.text = text
        self.admin = admin
        self.stopped = False
        self.results = []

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


def test_public_url_filter() -> None:
    from bdon.assets import is_public_http_url

    # Public hostnames must stay usable without a separate DNS lookup: a
    # Clash/sing-box TUN answers with fake IPs (198.18/15) that the HTTP
    # client can still reach through the proxy.
    assert is_public_http_url("https://assets.bdon.moe/zh-Hans/Live/MusicScore/1.json")
    assert is_public_http_url("http://example.com/image.png")
    assert is_public_http_url("https://例え.jp/image.png")
    assert is_public_http_url("https://[2606:4700:4700::1111]/x")
    for blocked in (
        "http://127.0.0.1:8999/x",
        "http://localhost/x",
        "http://10.0.0.1/x",
        "http://[::1]/x",
        "https://198.18.0.2/x",
        "ftp://example.com/x",
        "http://127.1/x",
        "http://2130706433/x",
        "http://0x7f000001/x",
        "http://0177.0.0.1/x",
        "http://user:pass@example.com/x",
        "http://[::ffff:127.0.0.1]/x",
        "http://[::127.0.0.1]/x",
        "http://[64:ff9b::7f00:1]/x",
        "http://[64:ff9b:1::1]/x",
        "http://[2002:7f00:1::1]/x",
        "http://[2001:0:4136:e378:8000:63bf:3fff:fdd2]/x",
        "http://[::ffff:0:127.0.0.1]/x",
        "http://[::ffff:0:10.0.0.1]/x",
        "http://１２７.０.０.１/x",
        "http://１２７。０。０。１/x",
        "http://localhost。/x",
        "http://localhost%2e/x",
        "http://127.0.0.1%2e/x",
    ):
        assert not is_public_http_url(blocked), blocked


def test_data_source_order() -> None:
    import tempfile

    from astrbot_plugin_bdon.bdon.constants import (
        DEFAULT_DATA_SOURCES,
        LEGACY_DATA_SOURCES,
    )
    from astrbot_plugin_bdon.bdon.masterdata import (
        MasterDataError,
        MasterDataManager,
        source_request,
    )

    # GitHub API first, raw second, then the acceleration mirrors.
    assert DEFAULT_DATA_SOURCES[0] == (
        "https://api.github.com/repos/StarMoe-org/moenotes-masterdata"
    )
    assert DEFAULT_DATA_SOURCES[1].startswith("https://raw.githubusercontent.com/")
    assert all("jsdelivr" in source for source in DEFAULT_DATA_SOURCES[2:])

    api = DEFAULT_DATA_SOURCES[0]
    url, headers = source_request(api, "hk-tw-mo/MasterText.json")
    assert url == (
        "https://api.github.com/repos/StarMoe-org/moenotes-masterdata"
        "/contents/hk-tw-mo/MasterText.json?ref=main"
    )
    assert headers["Accept"] == "application/vnd.github.raw"

    # A ref can be pinned in the source URL, and plain mirrors stay untouched.
    url, _ = source_request(f"{api}?ref=dev", "current_version.json")
    assert url.endswith("/contents/current_version.json?ref=dev")
    raw, headers = source_request(DEFAULT_DATA_SOURCES[1], "jp/MasterLiveMusic.json")
    assert raw.endswith("/main/jp/MasterLiveMusic.json") and headers == {}

    with tempfile.TemporaryDirectory() as tmp:
        # An untouched config written by an older release is upgraded in place,
        # while a custom list keeps the administrator's order.
        legacy = MasterDataManager(tmp, "https://assets.bdon.moe", LEGACY_DATA_SOURCES)
        assert tuple(legacy.sources) == DEFAULT_DATA_SOURCES

        custom = MasterDataManager(
            tmp, "https://assets.bdon.moe", ["https://mirror.example.com/data/"]
        )
        assert custom.sources == ["https://mirror.example.com/data"]

        class _Response:
            headers = {
                "x-ratelimit-remaining": "0",
                "x-ratelimit-reset": "9999999999",
            }

        custom._note_github_quota(api, _Response())  # type: ignore[arg-type]
        assert custom._api_blocked_until > 0
        custom.sources = [api, DEFAULT_DATA_SOURCES[1]]

        async def fetch_blocked() -> str:
            try:
                await custom._fetch_source(api, "hk-tw-mo/MasterText.json")
            except MasterDataError as exc:
                return str(exc)
            return ""

        # A spent quota skips the API without spending a request.
        assert "配额" in asyncio.run(fetch_blocked())


def test_patterns() -> None:
    cases = {
        "查歌": ("", "查歌", ""),
        "cn查歌": ("cn", "查歌", ""),
        "cn查歌 迷星叫": ("cn", "查歌", "迷星叫"),
        "cn查歌迷星叫": ("cn", "查歌", "迷星叫"),
        "/jp查卡 高松燈": ("jp", "查卡", "高松燈"),
        "／cn查歌 迷星叫": ("cn", "查歌", "迷星叫"),
        "JP查卡 64": ("JP", "查卡", "64"),
        "hk查支援卡": ("hk", "查支援卡", ""),
        "tw查贴纸 -p2": ("tw", "查贴纸", "-p2"),
        "kr查漫画": ("kr", "查漫画", ""),
        "en查图鉴": ("en", "查图鉴", ""),
        "繁中查歌": ("繁中", "查歌", ""),
        "港台查歌": ("港台", "查歌", ""),
        "查活动": ("", "查活动", ""),
        "cn查活动 3": ("cn", "查活动", "3"),
        "活动一览": ("", "活动一览", ""),
        "查表情包 灯": ("", "查表情包", "灯"),
        "同步数据": ("", "同步数据", ""),
        "card 64": ("", "card", "64"),
        "scard 12": ("", "scard", "12"),
        "jpcard 64": ("jp", "card", "64"),
        "krscard 12": ("kr", "scard", "12"),
        "卡面 64": ("", "卡面", "64"),
        "cn支援卡面 12": ("cn", "支援卡面", "12"),
        "看卡面 64": ("", "看卡面", "64"),
        "cn看支援卡 12": ("cn", "看支援卡", "12"),
        "看歌曲 迷星叫": ("", "看歌曲", "迷星叫"),
        "歌曲 迷星叫": ("", "歌曲", "迷星叫"),
        "song 迷星叫": ("", "song", "迷星叫"),
        "music 迷星叫": ("", "music", "迷星叫"),
        "查牌 64": ("", "查牌", "64"),
        "活动": ("", "活动", ""),
        "event 3": ("", "event", "3"),
        "查曲绘 迷星叫": ("", "查曲绘", "迷星叫"),
        "曲绘 迷星叫": ("", "曲绘", "迷星叫"),
        "谱面 迷星叫 ex": ("", "谱面", "迷星叫 ex"),
        "谱面预览 迷星叫": ("", "谱面预览", "迷星叫"),
        "谱面查询 迷星叫": ("", "谱面查询", "迷星叫"),
        "查铺面 迷星叫": ("", "查铺面", "迷星叫"),
        "铺面查询 迷星叫": ("", "铺面查询", "迷星叫"),
        "铺面预览 迷星叫": ("", "铺面预览", "迷星叫"),
        "查卡池": ("", "查卡池", ""),
        "cn查卡池 和泉朋花": ("cn", "查卡池", "和泉朋花"),
        "招募": ("", "招募", ""),
        "gacha": ("", "gacha", ""),
        "模拟抽卡 15 10": ("", "模拟抽卡", "15 10"),
        "模拟十连": ("", "模拟十连", ""),
        "十连": ("", "十连", ""),
        "单抽": ("", "单抽", ""),
        "重置抽卡 15": ("", "重置抽卡", "15"),
        "重置招募": ("", "重置招募", ""),
        "帮助": ("", "帮助", ""),
        "cn帮助": ("cn", "帮助", ""),
        "jp帮助": ("jp", "帮助", ""),
        "help": ("", "help", ""),
        "说明": ("", "说明", ""),
    }
    for text, expected in cases.items():
        match = plugin_main.COMMAND_RE.match(text)
        assert match is not None, f"did not match {text!r}"
        actual = (
            (match.group("region") or ""),
            match.group("cmd") or "",
            (match.group("args") or "").strip(),
        )
        assert actual == expected, f"{text!r}: {actual} != {expected}"
    assert plugin_main.COMMAND_RE.match("今天天气不错") is None
    print("pattern tests passed")


def test_icons() -> None:
    from astrbot_plugin_bdon.bdon.icons import available_icons

    resolved = available_icons()
    # 特殊 support cards map to SP_CardRarityIcon_EX.png.
    assert resolved.get("support/10") is True, resolved
    assert resolved and all(resolved.values()), resolved
    print("icon tests passed")


def test_layout() -> None:
    from astrbot_plugin_bdon.bdon.constants import list_columns

    # Four columns is the cap: it keeps cards near 250px so the enlarged type
    # stays readable instead of squeezing five small cards into one row.
    assert list_columns("card", 70) == 4
    assert list_columns("song", 9) == 4
    assert list_columns("song", 6) == 3
    assert list_columns("card", 3) == 3
    assert list_columns("support", 73) == 4
    assert list_columns("support", 2) == 2
    assert list_columns("comic", 25) == 4
    assert list_columns("event", 3) == 2
    assert list_columns("event", 1) == 1
    print("layout tests passed")


def test_gacha_engine() -> None:
    from astrbot_plugin_bdon.bdon.gacha import (
        GachaStateStore,
        GachaStats,
        parse_sim_args,
        perform_draw,
    )
    from astrbot_plugin_bdon.bdon.models import Gacha, GachaDraw, GachaOption

    def draw(kind: str, resource_id: int, rarity: int, weight: float) -> GachaDraw:
        return GachaDraw(
            kind=kind,
            resource_id=resource_id,
            amount=1,
            rarity=rarity,
            weight=weight,
            pickup=False,
        )

    gacha = Gacha(
        id=15,
        name="Test",
        description="",
        banner_url="",
        banner_fallback="",
        logo_url="",
        logo_fallback="",
        start_at="",
        end_at="",
        start_dt=None,
        end_dt=None,
        is_limited=False,
        priority=0,
        member_count=3,
        support_count=1,
        item_count=0,
        pools=[],
        # The last entry of the full pool is R, while the guarantee pool's last
        # entry is SR: a "roll the last candidate" RNG proves the last draw of a
        # ten-pull comes from the guarantee subset.
        draws=[
            draw("member", 1, 4, 100),
            draw("member", 2, 3, 300),
            draw("support", 3, 3, 100),
            draw("member", 4, 2, 9500),
        ],
        pickup_characters=[],
        pickup_cards=[],
        options=[
            GachaOption(
                slot=1,
                label="招募10次",
                draw_count=10,
                currency="星钻",
                price=2000,
                first_time_price=None,
                guarantee="保底 1 张 SR 以上",
                limit_label="",
                point=10,
                guarantee_rarity=3,
            )
        ],
        bonuses=[],
    )

    class LastCandidate:
        def random(self) -> float:
            return 0.999999

    single = perform_draw(gacha, 1, LastCandidate())
    assert len(single) == 1
    assert single[0].draw.rarity == 2 and not single[0].guaranteed

    assert gacha.has_ten_guarantee
    assert gacha.ten_guarantee_rarity == 3
    ten = perform_draw(gacha, 10, LastCandidate())
    assert len(ten) == 10
    assert all(result.draw.rarity == 2 for result in ten[:9])
    assert all(not result.guaranteed for result in ten[:9])
    assert ten[-1].guaranteed and ten[-1].draw.rarity >= 3

    # A pool without a ten-pull guarantee (or with no ten-pull option at all)
    # must not invent one: every draw comes from the full weighted pool.
    from dataclasses import replace

    plain = replace(gacha, options=[])
    assert not plain.has_ten_guarantee
    ten_plain = perform_draw(plain, 10, LastCandidate())
    assert all(result.draw.rarity == 2 for result in ten_plain)
    assert not any(result.guaranteed for result in ten_plain)

    stats = GachaStats()
    stats.record(ten)
    assert stats.pulls == 10
    assert (stats.ssr_count, stats.sr_count, stats.r_count) == (0, 1, 9)
    assert stats.sr_rate_label == "10.0%"
    assert {row["label"] for row in stats.rarity_rows()} == {"R", "SR"}

    # Argument parsing: a trailing 1/10 is a count, other numbers are pool IDs.
    assert parse_sim_args("10") == ("", 10)
    assert parse_sim_args("15") == ("15", 1)
    assert parse_sim_args("#15 10") == ("15", 10)
    assert parse_sim_args("和泉朋花 10") == ("和泉朋花", 10)
    assert parse_sim_args("十连") == ("", 10)
    assert parse_sim_args("Happy Birthday 26-27") == ("Happy Birthday 26-27", 1)
    assert parse_sim_args("", default_count=10) == ("", 10)

    async def run_store() -> None:
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "gacha_state.json"
            store = GachaStateStore(path)
            saved = await store.record("user-1", 15, ten)
            assert saved.pulls == 10 and saved.sr_count == 1
            assert path.is_file()
            # A fresh store reads the counters back from disk.
            reloaded = GachaStateStore(path)
            assert (await reloaded.stats("user-1", 15)).pulls == 10
            assert await reloaded.reset("user-1", 15) is True
            assert (await reloaded.stats("user-1", 15)).pulls == 0
            assert await reloaded.reset("user-1", 15) is False

    asyncio.run(run_store())
    print("gacha engine tests passed")


def test_plugin() -> None:
    plugin = plugin_main.BdonPlugin(None, {})
    # 港台服 is the only server behind the default prefix; cn selects Simplified
    # text while tw/hk select the server's native Traditional text.
    assert plugin_main.resolve_region(None) == ("tw", "simplified")
    assert plugin_main.resolve_region("cn") == ("tw", "simplified")
    assert plugin_main.resolve_region("tw") == ("tw", "traditional")
    assert plugin_main.resolve_region("hk") == ("tw", "traditional")
    assert plugin_main.resolve_region("jp") == ("jp", "traditional")
    assert plugin_main.resolve_region("kr") == ("kr", "traditional")
    assert plugin_main.resolve_region("en") == ("en", "traditional")
    assert plugin_main._display_prefix("cn") == ""
    assert plugin_main._display_prefix("") == ""
    assert plugin_main._display_prefix("tw") == "tw "

    async def run() -> None:
        output = ROOT / "tests" / "output" / "route-test.png"
        output.parent.mkdir(parents=True, exist_ok=True)

        # A bare 图鉴 is still too collision-prone and needs a prefix.
        event = FakeEvent("图鉴")
        results = [result async for result in plugin.on_bdon_message(event)]
        assert results == [] and not event.stopped

        # Non-admin sync is rejected.
        event = FakeEvent("同步数据", admin=False)
        results = [result async for result in plugin.on_bdon_message(event)]
        assert event.stopped and results[0][0] == "plain"

        # Exercise the real query routing against the downloaded sample data.
        data_dir = ROOT / "tests" / ".data"
        if (data_dir / "masterdata" / "hk-tw-mo" / "MasterLiveMusic.json").is_file():
            from astrbot_plugin_bdon.bdon.masterdata import MasterDataManager

            manager = MasterDataManager(
                data_dir,
                plugin.manager.asset_base,
                sources=plugin.manager.sources,
            )
            dataset = await manager.get_dataset("tw", "simplified")
            traditional = await manager.get_dataset("tw", "traditional")
            from PIL import Image

            captured: list[tuple[str, dict]] = []
            widths: list[int] = []

            async def fake_get(
                region: str, script: str = "simplified", force_sync: bool = False
            ):
                return traditional if script == "traditional" else dataset

            async def fake_render(
                template: str,
                context: dict,
                width: int = 1080,
                image_type: str = "png",
                quality: int = 90,
                scale: str | None = None,
            ):
                captured.append((template, context))
                widths.append(width)
                path = output.parent / f"route-{len(captured)}.png"
                with Image.new("RGB", (4, 4)) as image:
                    image.save(path)
                return path

            plugin.manager.get_dataset = fake_get  # type: ignore[assignment]
            plugin.manager.has_required_data = lambda region: True  # type: ignore[assignment]
            plugin.renderer.render = fake_render  # type: ignore[assignment]

            # Song details ask the (cached) chart for BPM / duration. Keep the
            # test offline by answering from the bundled fixture.
            from astrbot_plugin_bdon.bdon.chart import load_score

            chart_fixture = (
                ROOT / "tests" / ".data" / "charts" / "chart_0001_0001_03.json"
            )
            chart_score = (
                load_score(chart_fixture.read_bytes())
                if chart_fixture.is_file()
                else None
            )

            async def fake_chart_score(
                region: str,
                script: str,
                chart_key: str,
                timeout: int | None = None,
            ):
                if chart_score is None:
                    raise plugin_main.RenderError("offline")
                return chart_score

            plugin._load_chart_score = fake_chart_score  # type: ignore[assignment]

            # Keep simulated pull counters out of the real plugin data dir and
            # start every run from zero.
            from astrbot_plugin_bdon.bdon.gacha import GachaStateStore

            gacha_state = output.parent / "gacha-state-test.json"
            gacha_state.unlink(missing_ok=True)
            plugin.gacha_store = GachaStateStore(gacha_state)

            cases = [
                ("查歌 迷星叫", "song_detail.html", "song"),
                ("cn查歌 迷星叫", "song_detail.html", "song"),
                ("cn查歌 MyGO", "song_list.html", None),
                ("cn查卡 64", "card_detail.html", "card"),
                ("cn查卡 #64", "card_detail.html", "card"),
                ("cn查卡 ６４", "card_detail.html", "card"),
                ("hk查卡 64", "card_detail.html", "card"),
                ("cn查支援卡", "support_list.html", None),
                ("cn查支援卡 1", "support_detail.html", "support"),
                ("看卡面 71", "card_detail.html", "card"),
                ("看支援卡 1", "support_detail.html", "support"),
                ("看歌曲 迷星叫", "song_detail.html", "song"),
                ("歌曲 迷星叫", "song_detail.html", "song"),
                ("music 迷星叫", "song_detail.html", "song"),
                ("查牌 64", "card_detail.html", "card"),
                ("活动", "event_detail.html", "event"),
                ("event 3", "event_detail.html", "event"),
                ("cn查活动", "event_detail.html", "event"),
                ("cn查活动 3", "event_detail.html", "event"),
                ("cn活动一览", "event_list.html", None),
                ("cn查贴纸", "stamp_list.html", None),
                ("tw查贴纸", "stamp_list.html", None),
                ("cn查漫画", "comic_list.html", None),
                ("cn查图鉴", "catalog.html", None),
                ("cn查图鉴 歌曲", "song_list.html", None),
                ("cn查图鉴 活动", "event_list.html", None),
                ("cn查曲绘 MyGO", "song_list.html", None),
                ("cn帮助", "help.html", None),
                ("help", "help.html", None),
            ]
            # The gacha tables are optional, so a partial local cache may not
            # have them; the engine test above still covers the simulation.
            if dataset.gachas:
                cases.extend(
                    [
                        ("查卡池", "gacha_detail.html", "gacha"),
                        ("查卡池 15", "gacha_detail.html", "gacha"),
                        # 和泉朋花 appears in more than one current pool, so the
                        # correct result is the matching-pool list, not a detail.
                        ("查卡池 和泉朋花", "gacha_search.html", None),
                        ("查卡池 Happy Birthday", "gacha_search.html", None),
                        ("查卡池 招募", "gacha_search.html", None),
                        ("模拟抽卡 15 10", "gacha_result.html", "gacha"),
                    ]
                )
            for text, template, key in cases:
                event = FakeEvent(text)
                results = [result async for result in plugin.on_bdon_message(event)]
                assert results and results[-1][0] == "image", (text, results)
                assert captured[-1][0] == template, (text, captured[-1][0])
                if key:
                    assert key in captured[-1][1], (text, captured[-1][1].keys())
                # The sticker grid keeps its original narrow canvas; event
                # pages use their own narrower canvas for larger effective text.
                expected_width = (
                    900
                    if template
                    in {"stamp_list.html", "event_detail.html", "event_list.html"}
                    else (
                        1360
                        if template == "help.html" and captured[-1][1].get("full_help")
                        else 1080
                    )
                )
                assert widths[-1] == expected_width, (text, widths[-1])
                if template.endswith("_list.html") and template != "event_list.html":
                    assert captured[-1][1]["columns"] >= 1
                assert event.stopped

            assert captured[0][1]["script"] == "simplified"
            assert captured[0][1]["region_prefix"] == ""

            # The song page fills BPM / duration from the chart; card and
            # support pages show all five skill levels plus max-build growth.
            song_metrics = captured[0][1]["metrics"]
            assert song_metrics is not None
            assert song_metrics["bpm_label"] and song_metrics["duration_label"]
            card_context = next(
                context
                for template, context in captured
                if template == "card_detail.html"
            )
            assert card_context["card"].growth is not None
            assert card_context["card"].growth.total_power > card_context["card"].total_power
            assert len(card_context["card"].skills) == 3
            assert all(
                len(skill.levels) == 5 for skill in card_context["card"].skills
            )
            support_context = next(
                context
                for template, context in captured
                if template == "support_detail.html"
            )
            assert support_context["support"].growth is not None
            assert support_context["support"].skills
            assert all(
                len(skill.levels) == 5
                for skill in support_context["support"].skills
            )
            # Every skill in the downloaded tables has five levels, and each
            # level has its real numbers rather than a placeholder.
            for item in (*dataset.cards, *dataset.supports):
                for skill in item.skills:
                    assert len(skill.levels) == 5, (item.id, skill.label)
                    assert all(level.description for level in skill.levels), (
                        item.id,
                        skill.label,
                    )

            # 卡池: the lot weights become the displayed single-pull rates, and
            # the ten-pull product carries the SR guarantee.
            if dataset.gachas:
                # The live pool list grows over time; gacha 15 stays the
                # deterministic fixture for its rates and guarantees.
                assert len(dataset.gachas) >= 15
                gacha_15 = next(
                    gacha for gacha in dataset.gachas if gacha.id == 15
                )
                assert (gacha_15.member_count, gacha_15.support_count) == (65, 64)
                assert [
                    (pool.kind_label, pool.rarity_label, pool.rate_label)
                    for pool in gacha_15.pools
                ] == [
                    ("成员卡", "生日", "3.0%"),
                    ("成员卡", "SSR", "2.0%"),
                    ("成员卡", "SR", "8.5%"),
                    ("成员卡", "R", "36.5%"),
                    ("支援卡", "SSR", "4.0%"),
                    ("支援卡", "SR", "17.0%"),
                    ("支援卡", "R", "29.0%"),
                ]
                assert abs(sum(pool.rate for pool in gacha_15.pools) - 100) < 1e-6
                assert gacha_15.pickup_characters[0].name == "和泉朋花"
                assert gacha_15.options[-1].guarantee == "保底 1 张 SR 以上"
                assert (
                    gacha_15.period_label
                    == "2026/10/24 00:00 – 2026/10/26 23:59"
                )
                assert gacha_15.currency_label == "星钻"
                assert "和泉朋花" in gacha_15.search_text
                # The ad-only pool sells no ten-pull, so it must not advertise
                # or grant a ten-pull guarantee.
                gacha_9 = next(
                    gacha for gacha in dataset.gachas if gacha.id == 9
                )
                assert not gacha_9.has_ten_option
                assert not gacha_9.has_ten_guarantee
                assert gacha_9.ten_guarantee_rarity == 0

                from astrbot_plugin_bdon.bdon.search import resolve

                # Character-name search reaches the pool's Pick Up characters.
                # A second pool can also list the same character, in which case
                # the correct answer is the matching-pool list.
                hit = resolve(dataset.gachas, "和泉朋花", kind="gacha")
                if hit.mode == "detail":
                    assert hit.item.id == 15
                else:
                    assert 15 in {item.id for item in hit.items}
                assert resolve(dataset.gachas, "15", kind="gacha").item.id == 15

                # The simulated ten-pull was recorded under the test user.
                result_context = next(
                    context
                    for template, context in captured
                    if template == "gacha_result.html"
                )
                assert result_context["count"] == 10
                assert result_context["stats"].pulls == 10
                assert result_context["stats"].rarity_rows()

                event = FakeEvent("模拟抽卡 Happy Birthday")
                results = [
                    result async for result in plugin.on_bdon_message(event)
                ]
                assert results[0][0] == "plain" and "多个卡池" in results[0][1]

                # A multi-hit lookup is a normal search-results grid over the
                # matches only; the grid is capped so a generic keyword cannot
                # overflow the image as pools accumulate.
                event = FakeEvent("查卡池 Happy Birthday")
                results = [
                    result async for result in plugin.on_bdon_message(event)
                ]
                assert results[-1][0] == "image"
                assert captured[-1][0] == "gacha_search.html"
                assert captured[-1][1]["resolved"].total >= 2
                assert captured[-1][1]["search_capped"] is False

                event = FakeEvent("查卡池 招募")
                results = [
                    result async for result in plugin.on_bdon_message(event)
                ]
                assert results[-1][0] == "image"
                assert captured[-1][0] == "gacha_search.html"
                assert captured[-1][1]["resolved"].total >= 15
                assert len(captured[-1][1]["resolved"].items) == 12
                assert captured[-1][1]["search_capped"] is True

                event = FakeEvent("重置抽卡 15")
                results = [
                    result async for result in plugin.on_bdon_message(event)
                ]
                assert results[0][0] == "plain" and "已重置" in results[0][1]

                event = FakeEvent("模拟抽卡 15")
                results = [
                    result async for result in plugin.on_bdon_message(event)
                ]
                assert results[-1][0] == "image"
                assert captured[-1][0] == "gacha_result.html"
                assert captured[-1][1]["count"] == 1
                assert captured[-1][1]["stats"].pulls == 1

                event = FakeEvent("查卡池 不存在的卡池zzz")
                results = [
                    result async for result in plugin.on_bdon_message(event)
                ]
                assert results[-1][0] == "image"
                assert captured[-1][0] == "gacha_search.html"
                assert not captured[-1][1]["resolved"].items

            # 查谱面: argument parsing and offline-safe routes (the score
            # download itself is covered by tests/test_chart.py fixtures).
            parse = plugin_main.BdonPlugin._parse_chart_args
            assert parse("1 ex") == ("1", "expert")
            assert parse("ex 1") == ("1", "expert")
            assert parse("迷星叫 ez") == ("迷星叫", "easy")
            assert parse("#12") == ("12", None)
            assert parse("3") == ("3", None)  # a lone number is a song ID
            assert parse("1 4") == ("1", "expert")  # second digit = difficulty
            assert parse("") == ("", None)

            event = FakeEvent("查谱面")
            results = [result async for result in plugin.on_bdon_message(event)]
            assert event.stopped and results[0][0] == "plain"
            assert "用法" in results[0][1]

            event = FakeEvent("查谱面 不存在的歌zzz")
            results = [result async for result in plugin.on_bdon_message(event)]
            assert results[0][0] == "plain" and "没有找到" in results[0][1]

            # Lists still fit in one image. Songs, cards and supports only browse
            # the newest 20 without a keyword; every other table stays complete.
            # Counts come from the loaded dataset: the live MasterData grows,
            # while the browse window and page size stay fixed.
            for text, shown, total in (
                ("cn查歌", 20, len(dataset.songs)),
                ("cn查卡", 20, len(dataset.cards)),
                ("cn查支援卡", 20, len(dataset.supports)),
                ("cn查贴纸", len(dataset.stamps), len(dataset.stamps)),
                ("cn查漫画", len(dataset.comics), len(dataset.comics)),
            ):
                event = FakeEvent(text)
                results = [result async for result in plugin.on_bdon_message(event)]
                assert results and results[-1][0] == "image", (text, results)
                resolved = captured[-1][1]["resolved"]
                assert resolved.pages == 1 and resolved.total == shown, (
                    text,
                    resolved.total,
                    resolved.pages,
                )
                browse = captured[-1][1].get("browse")
                if total > shown:
                    assert browse and browse["total"] == total, (text, browse)
                else:
                    assert browse is None, (text, browse)

            # A keyword still searches the whole card/song table.
            event = FakeEvent("cn查歌 MyGO")
            results = [result async for result in plugin.on_bdon_message(event)]
            assert results and results[-1][0] == "image", results
            assert captured[-1][1]["resolved"].total > 20
            assert "browse" not in captured[-1][1]

            # cn and tw/hk share one server but render different scripts from the
            # same tables; the cache keeps both variants.
            assert dataset.script == "simplified"
            assert await manager.get_dataset("tw", "simplified") is dataset
            assert traditional.script == "traditional"
            assert any("灯" in stamp.name for stamp in dataset.stamps)
            assert any("燈" in stamp.name for stamp in traditional.stamps)
            # Sticker names follow the selected script instead of leaking the
            # traditional MasterText field into the default Simplified list.
            assert dataset.stamps[0].name == "灯的表情1"
            assert dataset.stamps[0].characters[0].name == "高松灯"
            assert all("貼圖" not in stamp.name for stamp in dataset.stamps)
            # Sticker artwork itself is localised: the Simplified dataset must
            # not send the Traditional image files.
            assert "/zh-Hans/" in dataset.stamps[0].image_url
            assert "/zh-Hant/" in traditional.stamps[0].image_url

            # Event data comes from MasterEvent plus its bonus/reward tables.
            assert len(dataset.events) >= 3
            from datetime import datetime

            fixed_now = datetime(2026, 10, 20, 12, 0)
            current_events = [
                event for event in dataset.events if event.status_at(fixed_now) == "ongoing"
            ]
            assert len(current_events) == 1
            current_event = current_events[0]
            assert current_event.name == "Shake Your 魂, Baby!!"
            assert current_event.days_label_at(fixed_now) == "剩余 7 天"
            assert current_event.song is not None
            assert current_event.member_bonuses and current_event.support_bonuses
            assert current_event.point_rewards and current_event.live_rewards

            # Song live rules: per-song score thresholds (C–SS, the zero-score
            # D row is dropped) and the shared combo ladder of the hardest
            # chart, whose combo counts are ceil of the note share.
            import math

            song_100015 = next(song for song in dataset.songs if song.id == 100015)
            assert [rank.label for rank in song_100015.score_ranks] == [
                "C", "B", "A", "S", "SS",
            ]
            assert all(rank.required > 0 for rank in song_100015.score_ranks)
            assert song_100015.score_ranks[-1].reward == "星钻 ×30"
            assert song_100015.score_ranks[-1].battle > song_100015.score_ranks[-1].required
            hardest = song_100015.difficulties[-1]
            assert [tier.label for tier in song_100015.combo_tiers] == [
                "25%", "50%", "75%", "全连",
            ]
            assert song_100015.combo_tiers[0].combo == math.ceil(hardest.notes * 25 / 100)
            assert song_100015.combo_tiers[-1].combo == hardest.notes == 1777
            assert song_100015.combo_tiers[-1].reward == "星钻 ×25"

            # Card and support lists follow release order, newest first — not
            # rarity, so 特殊 cards no longer jump to the top of the list.
            for entries in (dataset.cards, dataset.supports):
                dates = [entry.start_dt for entry in entries if entry.start_dt]
                assert dates == sorted(dates, reverse=True)

            # The tw prefix must reach the traditional dataset and keep the
            # prefix in its command hints.
            tw_context = next(
                context
                for template, context in captured
                if template == "stamp_list.html"
                and context.get("script") == "traditional"
            )
            assert tw_context["region_prefix"] == "tw "
            assert any("燈" in stamp.name for stamp in tw_context["resolved"].items)

            cn_stamp_context = next(
                context
                for template, context in captured
                if template == "stamp_list.html"
                and context.get("script") == "simplified"
            )
            assert all(
                "貼圖" not in stamp.name
                for stamp in cn_stamp_context["resolved"].items
            )

            # Raw-art commands bypass the renderer and send the asset URL.
            async def fake_fetch(url: str):
                return None

            plugin._fetch_image = fake_fetch  # type: ignore[assignment]

            first_card = dataset.cards[0]
            event = FakeEvent(f"card {first_card.id}")
            results = [result async for result in plugin.on_bdon_message(event)]
            assert results == [("image", first_card.art_url)], results
            assert event.stopped

            first_support = dataset.supports[0]
            event = FakeEvent(f"scard {first_support.id}")
            results = [result async for result in plugin.on_bdon_message(event)]
            assert results == [("image", first_support.art_url)], results
            assert event.stopped

            # A single sticker is sent as its source PNG; only multi-hit queries
            # render the sticker grid.
            first_stamp = dataset.stamps[0]
            event = FakeEvent(f"cn查贴纸 {first_stamp.id}")
            results = [result async for result in plugin.on_bdon_message(event)]
            assert results == [("image", first_stamp.image_url)], results
            assert event.stopped

            named_stamp = next(
                stamp for stamp in dataset.stamps if stamp.name == "灯的表情1"
            )
            event = FakeEvent("cn查贴纸 灯的表情1")
            results = [result async for result in plugin.on_bdon_message(event)]
            assert results == [("image", named_stamp.image_url)], results
            assert event.stopped

            # 查曲绘: an ID or a single hit sends the jacket image; the usage
            # hint and a miss are plain text, several hits render the list.
            jacket_song = dataset.songs[0]
            event = FakeEvent(f"查曲绘 {jacket_song.display_id}")
            results = [result async for result in plugin.on_bdon_message(event)]
            assert results == [
                ("image", jacket_song.jacket_url or jacket_song.jacket_fallback)
            ], results
            assert event.stopped

            event = FakeEvent(f"cn查曲绘 {jacket_song.id}")
            results = [result async for result in plugin.on_bdon_message(event)]
            assert results == [
                ("image", jacket_song.jacket_url or jacket_song.jacket_fallback)
            ], results
            assert event.stopped

            named_song = next(
                song
                for song in dataset.songs
                if song.title_for_search == "迷星叫"
            )
            event = FakeEvent(f"查曲绘 {named_song.title_for_search}")
            results = [result async for result in plugin.on_bdon_message(event)]
            assert results == [
                ("image", named_song.jacket_url or named_song.jacket_fallback)
            ], results
            assert event.stopped

            event = FakeEvent("查曲绘")
            results = [result async for result in plugin.on_bdon_message(event)]
            assert results[0][0] == "plain" and "用法" in results[0][1]

            event = FakeEvent("查曲绘 不存在的歌zzz")
            results = [result async for result in plugin.on_bdon_message(event)]
            assert results[0][0] == "plain" and "没有找到" in results[0][1]

            event = FakeEvent("查曲绘 999999")
            results = [result async for result in plugin.on_bdon_message(event)]
            assert results[0][0] == "plain" and "没有找到" in results[0][1]

            # The short in-game number shown in the UI also resolves.
            first_song = dataset.songs[0]
            event = FakeEvent(f"cn查歌 {first_song.display_id}")
            results = [result async for result in plugin.on_bdon_message(event)]
            assert results and results[-1][0] == "image", (text, results)
            assert captured[-1][1]["song"].id == first_song.id

            # Community aliases and near-miss spellings reach the search.
            from astrbot_plugin_bdon.bdon.search import resolve

            alias_cases = (
                ("灯", "card"),
                ("tomori", "card"),
                ("tmr", "card"),
                ("ana", "card"),
                ("rana", "card"),
                ("soyo", "card"),
            )
            for query, kind in alias_cases:
                result = resolve(dataset.items_for(kind), query, kind=kind)
                assert result.total > 0, (query, kind)

            for query, kind, expected in (
                ("好想成为人类", "support", "detail"),
                ("human", "support", "detail"),
            ):
                result = resolve(dataset.items_for(kind), query, kind=kind)
                assert result.mode == expected, (query, result.mode, result.total)

            sticker_hits = resolve(dataset.stamps, "灯", kind="stamp")
            assert sticker_hits.total >= 2, sticker_hits.total
            assert all(
                "灯" in stamp.name or "灯" in stamp.search_text
                for stamp in sticker_hits.items
            )

            event_hits = resolve(dataset.events, "Shake", kind="event")
            assert event_hits.mode == "detail" and event_hits.item.id == 3
            assert resolve(dataset.events, "3", kind="event").item.id == 3

            # A comic detail query sends the original illustration, while the
            # bare list command still renders the grid.
            first_comic = dataset.comics[0]
            event = FakeEvent(f"cn查漫画 {first_comic.id}")
            results = [result async for result in plugin.on_bdon_message(event)]
            assert results == [("image", first_comic.image_url)], results
            assert event.stopped

            print("route tests passed:", len(captured))

        print("plugin tests passed")

    asyncio.run(run())


def test_builtin_renderer() -> None:
    from astrbot_plugin_bdon.bdon.render import AstrBotRenderService

    async def run() -> None:
        calls: list[tuple] = []

        async def fake_render(tmpl, data, return_url=True, options=None):
            calls.append((tmpl, data, return_url, options))
            return "fake-render.jpg"

        service = AstrBotRenderService(fake_render, timeout=120)
        result = await service.render(
            "<html><style>body{color:red}</style>{{title}}</html>",
            image_type="jpeg",
            quality=88,
        )
        assert result == "fake-render.jpg"
        tmpl, data, return_url, options = calls[0]
        assert return_url is False and data == {}
        assert options["type"] == "jpeg" and options["quality"] == 88
        # viewport_width/height are flat options; a nested "viewport" object is
        # silently ignored by the t2i service, which then pins the height to 720
        # and pads short pages with blank background.
        assert options["viewport_width"] == 1080
        assert options["viewport_height"] == 200
        assert "viewport" not in options
        assert options["full_page"] is True
        assert "body{color:red}" in tmpl
        assert "{{title}}" not in tmpl and "&#123;&#123;title}}" in tmpl

        calls.clear()
        await service.render("<html></html>", scale="ultra")
        assert calls[0][3]["device_scale_factor_level"] == "ultra"

        # A service build without ultra support must fall back to high.
        attempts: list[str] = []

        async def flaky_render(tmpl, data, return_url=True, options=None):
            attempts.append(options["device_scale_factor_level"])
            if options["device_scale_factor_level"] == "ultra":
                raise RuntimeError("ultra unavailable")
            return "high.jpg"

        flaky_service = AstrBotRenderService(flaky_render)
        assert await flaky_service.render("<html></html>", scale="ultra") == "high.jpg"
        assert attempts == ["ultra", "high"], attempts

        async def broken_render(*args, **kwargs):
            raise RuntimeError("renderer down")

        class Fallback:
            async def render(
                self,
                html,
                width=1080,
                image_type="png",
                quality=90,
                scale="high",
            ):
                return "fallback.jpg"

        fallback_service = AstrBotRenderService(broken_render, fallback=Fallback())
        assert await fallback_service.render("<html></html>") == "fallback.jpg"

        missing_service = AstrBotRenderService(None)
        try:
            await missing_service.render("<html></html>")
        except Exception as exc:  # noqa: BLE001
            assert "html_render" in str(exc)
        else:
            raise AssertionError("missing built-in renderer should fail")

    asyncio.run(run())
    print("builtin renderer tests passed")


def test_moenotes_data_alignment() -> None:
    from datetime import datetime
    import json

    # The sample MasterData is downloaded into tests/.data (gitignored), so this
    # alignment check can only run where the fixture is present.
    if not (ROOT / "tests" / ".data" / "masterdata" / "hk-tw-mo" / "MasterLiveMusic.json").is_file():
        import pytest

        pytest.skip("sample MasterData is not downloaded (tests/.data is gitignored)")

    from astrbot_plugin_bdon.bdon.constants import (
        ALL_TABLES,
        COMMAND_ALIASES,
        OPTIONAL_TABLES,
        REGION_ALIASES,
        REGIONS,
        REQUIRED_TABLES,
    )
    from astrbot_plugin_bdon.bdon.gacha import (
        DrawResult,
        GachaResult,
        GachaStats,
        default_gacha,
        perform_draw,
    )
    from astrbot_plugin_bdon.bdon.models import DatasetBuilder, catalog_stats

    assert REGIONS["tw"].label == "繁中服"
    assert REGION_ALIASES["繁中服"] == "tw"
    assert REGION_ALIASES["港台服"] == "tw"
    assert len(REQUIRED_TABLES) == 10
    assert len(OPTIONAL_TABLES) == 75
    assert len(ALL_TABLES) == 85
    assert COMMAND_ALIASES["10连"] == "gacha_sim"
    assert COMMAND_ALIASES["查四格漫画"] == "comic"
    assert GachaResult is DrawResult

    # Load the real sample fixture (missing the 17 new optional tables -> graceful fallback).
    sample_dir = ROOT / "tests" / ".data" / "masterdata" / "hk-tw-mo"
    sample_tables: dict[str, dict] = {}
    for table_name in ALL_TABLES:
        path = sample_dir / f"{table_name}.json"
        if path.is_file():
            sample_tables[table_name] = json.loads(path.read_text(encoding="utf-8"))
        else:
            sample_tables[table_name] = {"_allData": []}

    builder = DatasetBuilder(REGIONS["tw"], "https://example.invalid", script="simplified")
    dataset = builder.build(sample_tables)
    stats_summary = catalog_stats(dataset)
    assert stats_summary["events_count"] == len(dataset.events)
    assert stats_summary["gachas_count"] == len(dataset.gachas)
    assert len(stats_summary["latest_events"]) <= 6
    assert len(stats_summary["latest_gachas"]) <= 6
    assert "attribute_breakdown" in stats_summary and len(stats_summary["attribute_breakdown"]) == 5

    # Comic names should not duplicate character names inside Comic.name.
    for comic in dataset.comics:
        assert comic.name.startswith("四格漫画 #")
        assert comic.display_title == f"四格漫画 #{comic.id}"
        if comic.characters:
            assert comic.characters[0].name not in comic.name

    # Song & Gacha real-fixture checks.
    assert any(song.combo_tiers_by_diff for song in dataset.songs)
    assert default_gacha(dataset.gachas, now=datetime(2026, 10, 20, 12, 0)) is not None

    ssr_gachas = [g for g in dataset.gachas if any(p.pickup_count > 0 for p in g.pools)]
    assert ssr_gachas
    for pool in ssr_gachas[0].pools:
        if pool.pickup_count > 0:
            assert pool.pickup_share_pct is not None and pool.pickup_share_pct > 0
            assert "Pick Up" in pool.pickup_share_label

    if ssr_gachas[0].draws:
        draw_results = perform_draw(ssr_gachas[0], 10)
        assert len(draw_results) == 10
        first_res = draw_results[0]
        assert first_res.kind in {"member", "support", "item"}
        assert first_res.rarity_mark
        assert first_res.type_label
        g_stats = GachaStats()
        g_stats.record(draw_results)
        assert g_stats.other_rate_label.endswith("%")

    # Synthetic tables exercising every newly added optional table & scaling path.
    def txt(tid: int, s: str) -> dict:
        return {"_id": tid, "_simplifiedChinese": s, "_traditionalChinese": s}

    synth_tables: dict[str, dict] = {name: {"_allData": []} for name in ALL_TABLES}
    synth_tables["MasterText"] = {
        "_allData": [
            txt(1, "MyGO!!!!!"),
            txt(2, "高松灯"),
            txt(3, "灯"),
            txt(4, "红赤星石"),
            txt(5, "虹彩星石"),
            txt(6, "组合星光"),
            txt(7, "练习券"),
            txt(8, "好想要的声音"),
            txt(9, "抽卡台词测试"),
            txt(10, "高松灯卡牌"),
            txt(11, "激奏歌曲"),
            txt(12, "激奏歌副标"),
            txt(13, "特殊支援卡"),
            txt(14, "特殊支援卡手帐"),
            txt(15, "测试活动"),
            txt(16, "活动故事"),
            txt(17, "活动道具"),
            txt(18, "前篇剧情"),
            txt(19, "任务一描述"),
            txt(20, "宝盒币"),
            txt(21, "星钻"),
            txt(22, "必得新卡！"),
            txt(23, "双倍演出"),
            txt(24, "测试卡池"),
            txt(25, "卡池说明"),
            txt(26, "必得SSR卡池"),
            txt(27, "标签一"),
            txt(28, "演出类别"),
            txt(29, "挑战加成道具"),
            txt(30, "免费"),
        ]
    }
    synth_tables["MasterBand"] = {
        "_allData": [
            {
                "_id": 1,
                "_nameTextID": 1,
                "_mainColorCode": "#3388BB",
                "_rankUpItemIdForRaritySSR": 103,
            }
        ]
    }
    synth_tables["MasterCharacter"] = {
        "_allData": [
            {
                "_id": 1,
                "_bandID": 1,
                "_nameTextID": 2,
                "_shortNameTextID": 3,
                "_mainColorCode": "#77BBDD",
                "_subColorCode": "#99CCEE",
            }
        ]
    }
    synth_tables["MasterTag"] = {"_allData": [{"_id": 10, "_nameTextID": 27}]}
    synth_tables["MasterItem"] = {
        "_allData": [
            {"_id": 101, "_nameTextId": 4, "_imagePath": "item_101", "_type": 1},
            {"_id": 102, "_nameTextId": 5, "_imagePath": "item_102", "_type": 1},
            {"_id": 103, "_nameTextId": 6, "_imagePath": "item_103", "_type": 1},
            {"_id": 104, "_nameTextId": 7, "_imagePath": "item_104", "_type": 1},
            {"_id": 201, "_nameTextId": 17, "_imagePath": "item_201", "_type": 1},
            {"_id": 202, "_nameTextId": 20, "_imagePath": "item_202", "_type": 1},
            {"_id": 1, "_nameTextId": 21, "_imagePath": "item_star", "_type": 2},
        ]
    }
    synth_tables["MasterReward"] = {
        "_allData": [
            {"_id": 501, "_resourceType": 1, "_resourceId": 104, "_resourceCount": 3},
            {"_id": 502, "_resourceType": 1, "_resourceId": 201, "_resourceCount": 50},
        ]
    }
    synth_tables["MasterMemberCard"] = {
        "_allData": [
            {
                "_id": 1001,
                "_assetID": 1001,
                "_nameTextID": 2,
                "_subtitleTextID": 10,
                "_gachaVoiceTextId": 9,
                "_characterID": 1,
                "_rarity": 4,
                "_cardType": 1,
                "_performancePowerMax": 1000,
                "_technicPowerMax": 1200,
                "_visualPowerMax": 1400,
                "_bestMusicTagIDs": [10],
                "_memberCardLevelGroup": 1,
                "_memberCardAwakeGroup": 1,
                "_memberCardAwakeResourceGroup": 1,
                "_memberCardRankGroup": 1,
                "_rankUpItemID": 102,
                "_liveSkillLevelResourceGroup": 1,
                "_gekisouSkillLevelResourceGroup": 1,
                "_leaderSkillID": 1,
                "_liveSkillID": 1,
                "_gekisouSkillID": 1,
                "_startAt": "2026/01/01 00:00:00",
            }
        ]
    }
    synth_tables["MasterMemberCardLevel"] = {
        "_allData": [
            {
                "_group": 1,
                "_level": 50,
                "_performanceRate": 20000,
                "_technicRate": 20000,
                "_visualRate": 20000,
            }
        ]
    }
    synth_tables["MasterMemberCardLevelLimit"] = {
        "_allData": [{"_rarity": 4, "_awakeCount": 1, "_limitLevel": 50}]
    }
    synth_tables["MasterMemberCardAwake"] = {
        "_allData": [
            {
                "_group": 1,
                "_awakeCount": 1,
                "_performanceRate": 1000,
                "_technicRate": 1000,
                "_visualRate": 1000,
            }
        ]
    }
    synth_tables["MasterMemberCardAwakeResource"] = {
        "_allData": [{"_group": 1, "_awakeCount": 1, "_itemId": 101, "_count": 5}]
    }
    synth_tables["MasterMemberCardRank"] = {
        "_allData": [
            {
                "_group": 1,
                "_rank": 1,
                "_performanceRate": 500,
                "_technicRate": 500,
                "_visualRate": 500,
                "_leaderSkillLevel": 2,
                "_requiredRankUpItemCount": 2,
            }
        ]
    }
    synth_tables["MasterSkillLevelResource"] = {
        "_allData": [{"_group": 1, "_level": 2, "_itemID": 104, "_count": 4}]
    }
    synth_tables["MasterSupportCard"] = {
        "_allData": [
            {
                "_id": 2001,
                "_assetID": 2001,
                "_nameTextID": 13,
                "_descriptionTextID": 13,
                "_diaryTextID": 14,
                "_characterIDs": [1],
                "_rarity": 10,
                "_cardType": 2,
                "_performancePowerMax": 1000,
                "_technicPowerMax": 2000,
                "_visualPowerMax": 3000,
                "_supportCardLevelGroup": 1,
                "_supportCardRankGroup": 1,
                "_startAt": "2026/01/01 00:00:00",
            }
        ]
    }
    synth_tables["MasterSupportCardLevel"] = {
        "_allData": [
            {
                "_group": 1,
                "_level": 30,
                "_performanceRate": 5000,
                "_technicRate": 5000,
                "_visualRate": 5000,
            },
            {
                "_group": 1,
                "_level": 40,
                "_performanceRate": 6000,
                "_technicRate": 4000,
                "_visualRate": 3334,
            },
        ]
    }
    synth_tables["MasterSupportCardRank"] = {
        "_allData": [
            {
                "_group": 1,
                "_rank": 0,
                "_limitLevel": 30,
                "_supportSkill01Level": 1,
                "_gekisouSupportSkill01Level": 1,
                "_supportSkill02Level": 1,
                "_gekisouSupportSkill02Level": 1,
                "_cardTypeLinkBonusRate": 1500,
                "_requiredRankUpItemCount": 0,
            },
            {
                "_group": 1,
                "_rank": 4,
                "_limitLevel": 40,
                "_supportSkill01Level": 5,
                "_gekisouSupportSkill01Level": 5,
                "_supportSkill02Level": 3,
                "_gekisouSupportSkill02Level": 4,
                "_cardTypeLinkBonusRate": 5000,
                "_requiredRankUpItemCount": 4,
            },
        ]
    }
    synth_tables["MasterLiveMusic"] = {
        "_allData": [
            {
                "_id": 1,
                "_titleTextID": 11,
                "_rubyTitleTextID": 12,
                "_bandIDs": [1],
                "_musicType": 1,
                "_easyID": 11,
                "_normalID": 12,
                "_hardID": 13,
                "_expertID": 14,
                "_musicVideoIDs": [100],
                "_gekisouMission1": 1,
                "_gekisouMission2": 2,
                "_gekisouMission3": 3,
                "_scoreRankRewardGroup": 1,
                "_comboRewardGroup": 1,
                "_startAt": "2026/01/01 00:00:00",
            }
        ]
    }
    synth_tables["MasterLiveMusicScore"] = {
        "_allData": [
            {"_id": 11, "_level": 10, "_fullComboCount": 100},
            {"_id": 12, "_level": 15, "_fullComboCount": 200},
            {"_id": 13, "_level": 20, "_fullComboCount": 300},
            {"_id": 14, "_level": 26, "_fullComboCount": 400},
        ]
    }
    synth_tables["MasterLiveMusicComboReward"] = {
        "_allData": [
            {"_group": 1, "_difficulty": 0, "_comboRateType": 0, "_resourceType": 1, "_resourceId": 104, "_resourceCount": 3},
            {"_group": 1, "_difficulty": 1, "_comboRateType": 1, "_resourceType": 1, "_resourceId": 104, "_resourceCount": 3},
            {"_group": 1, "_difficulty": 2, "_comboRateType": 2, "_resourceType": 1, "_resourceId": 104, "_resourceCount": 3},
            {"_group": 1, "_difficulty": 3, "_comboRateType": 3, "_resourceType": 1, "_resourceId": 201, "_resourceCount": 50},
        ]
    }
    synth_tables["MasterLiveJudgementTiming"] = {
        "_allData": [
            {
                "_noteJudgementType": 1,
                "_noteSimulateJudgement": 1,
                "_assistLevel": 0,
                "_beforeMs": 33.3,
                "_afterMs": 33.3,
            }
        ]
    }
    synth_tables["MasterStoryChapter"] = {
        "_allData": [{"_id": 1, "_nameTextId": 16, "_descriptionTextId": 16}]
    }
    synth_tables["MasterEvent"] = {
        "_allData": [
            {
                "_id": 9,
                "_nameTextId": 15,
                "_storyChapterId": 1,
                "_eventType": 1,
                "_startAt": "2026/10/19 15:00:00",
                "_endAt": "2026/10/21 15:00:00",
                "_displayEndAt": "2026/10/25 14:59:59",
                "_eventItemId": 201,
                "_musicId": 1,
                "_isRankingDisabled": 0,
                "_isMusicRankingDisabled": 1,
                "_isTotalMusicRankingDisabled": 0,
            }
        ]
    }
    synth_tables["MasterEventEffect"] = {
        "_allData": [
            {"_id": 1, "_eventId": 9, "_bandId": 1, "_eventBonusType": 0, "_rank1EffectValue": 2000},
            {"_id": 2, "_eventId": 9, "_bandId": 1, "_eventBonusType": 2, "_rank1EffectValue": 1000},
            {"_id": 3, "_eventId": 9, "_memberCardId": 1001, "_eventBonusType": 0, "_rank1EffectValue": 5000},
            {"_id": 4, "_eventId": 9, "_supportCardId": 2001, "_eventBonusType": 2, "_rank1EffectValue": 2500},
        ]
    }
    synth_tables["MasterEventPickUpCard"] = {
        "_allData": [{"_eventId": 9, "_resourceType": 2, "_resourceId": 1001}]
    }
    synth_tables["MasterAdv"] = {
        "_allData": [{"_id": 700, "_titleTextId": 18, "_bannerId": 700}]
    }
    synth_tables["MasterStoryEpisode"] = {
        "_allData": [
            {
                "_id": 1,
                "_chapterId": 1,
                "_episodeNumber": 1,
                "_advId": 700,
                "_eventPoint": 500,
            }
        ]
    }
    synth_tables["MasterEventMission"] = {
        "_allData": [
            {
                "_id": 1,
                "_eventMissionGroupId": 9,
                "_descriptionTextId": 19,
                "_missionRewardIds": [501],
            }
        ]
    }
    synth_tables["MasterEventBoxGacha"] = {
        "_allData": [{"_id": 1, "_eventId": 9, "_eventBoxGachaType": 1, "_eventItemCost": 10}]
    }
    synth_tables["MasterEventBoxGachaReward"] = {
        "_allData": [
            {
                "_eventBoxGachaId": 1,
                "_eventBoxGachaTier": 1,
                "_eventBoxGachaRewardCount": 3,
                "_eventBoxGachaRewardProbability": 10000,
                "_rewardIds": [501],
            }
        ]
    }
    synth_tables["MasterEventRankingReward"] = {
        "_allData": [{"_id": 1, "_eventId": 9, "_rankStart": 1, "_rankEnd": 100, "_rewardIds": [502]}]
    }
    synth_tables["MasterChallengeMusic"] = {
        "_allData": [{"_id": 1, "_eventId": 9, "_liveMusicId": 1, "_musicType": 1}]
    }
    synth_tables["MasterChallengeMusicBoostBonus"] = {
        "_allData": [
            {
                "_id": 1,
                "_eventId": 9,
                "_consumedChallengePointCount": 100,
                "_eventPointRate": 120,
                "_liveMusicRewardRate": 150,
            }
        ]
    }
    synth_tables["MasterGacha"] = {
        "_allData": [
            {
                "_id": 50,
                "_nameTextId": 24,
                "_descriptionTextId": 25,
                "_startAt": "2026/10/19 15:00:00",
                "_endAt": "2026/10/28 14:59:59",
                "_isLimited": 1,
                "_lotGroupId": 1,
                "_productId1": 1,
                "_gachaBonusIds1": [1],
                "_viewLabelId": 1,
                "_stepUpId": 1,
                "_gimmickGroupId": 1,
            }
        ]
    }
    synth_tables["MasterGachaViewLabel"] = {
        "_allData": [{"_id": 1, "_labelTextId": 26}]
    }
    synth_tables["MasterGachaStepUp"] = {
        "_allData": [
            {
                "_id": 1,
                "_nameTextId": 26,
                "_steps": [
                    {
                        "_step": 1,
                        "_cost": 1500,
                        "_drawCount": 10,
                        "_ensuredCount": 1,
                        "_ensuredRarity": 4,
                    }
                ],
            }
        ]
    }
    synth_tables["MasterGachaGimmick"] = {
        "_allData": [
            {
                "_id": 1,
                "_groupId": 1,
                "_branchName": "双倍演出",
                "_branchEntry": 1,
                "_normalWeight": 970,
                "_ssrWeight": 30,
            }
        ]
    }
    synth_tables["MasterGachaLot"] = {
        "_allData": [
            {
                "_lotGroupId": 1,
                "_prizeGroupId": 1,
                "_rarityConstraint": 4,
                "_resourceTypeConstraint": 2,
                "_weight": 300,
            }
        ]
    }
    synth_tables["MasterGachaPrize"] = {
        "_allData": [
            {
                "_groupId": 1,
                "_resourceType": 2,
                "_resourceId": 1001,
                "_amount": 1,
                "_pickUpType": 2,
                "_pickUpFixedRate": 50,
            },
            {
                "_groupId": 1,
                "_resourceType": 2,
                "_resourceId": 1001,
                "_amount": 1,
                "_pickUpType": 0,
            },
        ]
    }
    synth_tables["MasterGachaProduct"] = {
        "_allData": [
            {
                "_id": 1,
                "_drawCount": 10,
                "_itemType": 12,
                "_price": 2500,
                "_isEnsuredNew": 1,
                "_limitConsumeCount": 1,
                "_resetType": 2,
                "_monthlyPassIds": [1],
            }
        ]
    }
    synth_tables["MasterGachaBonus"] = {
        "_allData": [{"_id": 1, "_requiredGachaDrawCount": 10}]
    }
    synth_tables["MasterGachaBonusLot"] = {
        "_allData": [
            {
                "_gachaBonusId": 1,
                "_bonusPrizeType": 1,
                "_bonusPrizeId": 104,
                "_bonusPrizeCount": 3,
                "_weight": 100,
            }
        ]
    }

    synth = builder.build(synth_tables)
    assert len(synth.cards) == 1
    card = synth.cards[0]
    assert card.gacha_voice == "抽卡台词测试"
    assert card.best_music_tags == ["标签一"]
    assert card.character_color == "#77BBDD"
    assert card.character_sub_color == "#99CCEE"
    assert any(g.kind == "training" for g in card.materials)
    assert any(
        g.kind == "awaken" and g.alternative and g.alternative.count == 2
        for g in card.materials
    )
    assert any(g.kind == "live_skill" for g in card.materials)
    assert any(g.kind == "gekisou_skill" and g.label == "激奏技能" for g in card.materials)

    assert len(synth.supports) == 1
    sup = synth.supports[0]
    assert sup.is_special is True
    assert sup.rarity_label == "特殊"
    assert sup.performance == 600 and sup.technic == 800 and sup.visual == 1000
    assert sup.growth is not None
    assert sup.growth.link_bonus_rate == 50.0
    assert sup.growth.link_bonus_label == "+15% → +50%"
    assert sup.growth.duplicate_copies == 4
    assert sup.growth.support_skill02_level == 3
    assert sup.growth.gekisou_skill02_level == 4
    assert sup.materials and sup.materials[0].kind == "limit_break" and sup.materials[0].label == "上限解锁"

    song = synth.songs[0]
    assert song.has_mv is True
    assert song.ruby_title == "激奏歌副标"
    assert set(song.combo_tiers_by_diff.keys()) == {"easy", "normal", "hard", "expert"}
    assert len(song.gekisou_segments) == 3
    assert [seg.mission_label for seg in song.gekisou_segments] == ["连击", "幸运", "Just 数"]

    ev = synth.events[0]
    assert ev.ranking_score is True
    assert ev.ranking_music is False
    assert ev.ranking_total_music is True
    assert ev.ranking_labels == ["分数排名", "乐曲总排名"]
    assert ev.display_end_label == "2026-10-25"
    assert ev.member_bonuses[0].parameter_values[0] == 50.0
    assert ev.support_bonuses[0].item_values[0] == 25.0
    assert ev.characters and ev.characters[0].id == 1
    assert ev.event_cards and ev.event_cards[0].id == 1001
    assert ev.story_episodes and ev.story_episodes[0].title == "前篇剧情"
    assert ev.story_episodes[0].adv_id == 700
    assert ev.missions and ev.missions[0].description == "任务一描述"
    assert ev.box_gacha is not None and ev.box_gacha.cost == 10
    assert ev.ranking_rewards and ev.ranking_rewards[0].rank_end == 100
    assert ev.challenge_songs and ev.challenge_songs[0].song.id == 1
    assert ev.challenge_boosts and ev.challenge_boosts[0].challenge_point == 100
    assert ev.related_gachas and ev.related_gachas[0].id == 50
    assert ev.status_at(datetime(2026, 10, 18, 0, 0)) == "upcoming"
    assert ev.days_label_at(datetime(2026, 10, 20, 12, 0)) == "剩余 27 小时"

    g = synth.gachas[0]
    assert g.view_label == "必得SSR卡池"
    assert g.step_up is not None and g.step_up.steps[0].guarantee_label == "保底 1 张 SSR 以上"
    assert g.gimmicks and g.gimmicks[0].branch_name == "双倍演出"
    assert g.bonuses and g.bonuses[0].item_name == "练习券"
    assert g.options and g.options[0].is_new_guarantee is True
    assert "每日" in g.options[0].limit_reset_label
    assert "星钻" in g.gacha_types and "月卡" in g.gacha_types
    assert g.status_at(datetime(2026, 10, 20, 12, 0)) == "ongoing"
    assert g.pools[0].pickup_share_pct == 50.0
    assert g.pools[0].pickup_share_label == "Pick Up 1 张，合计占该档 50%"


def _minimal_table_payloads(event_name: str = "活动一") -> dict[str, dict]:
    from astrbot_plugin_bdon.bdon.constants import ALL_TABLES

    tables: dict[str, dict] = {table: {"_allData": []} for table in ALL_TABLES}
    tables["MasterText"] = {
        "_allData": [
            {"_id": 1, "_simplifiedChinese": event_name, "_traditionalChinese": event_name},
            {"_id": 2, "_simplifiedChinese": "测试曲", "_traditionalChinese": "测试曲"},
            {"_id": 3, "_simplifiedChinese": "测试乐队", "_traditionalChinese": "测试乐队"},
            {"_id": 4, "_simplifiedChinese": "测试角色", "_traditionalChinese": "测试角色"},
        ]
    }
    tables["MasterBand"] = {"_allData": [{"_id": 1, "_nameTextId": 3, "_color": "#336699"}]}
    tables["MasterCharacter"] = {"_allData": [{"_id": 1, "_bandId": 1, "_nameTextId": 4, "_color": "#336699"}]}
    tables["MasterLiveMusic"] = {"_allData": [{"_id": 100001, "_titleTextID": 2, "_bandIDs": [1]}]}
    tables["MasterLiveMusicScore"] = {"_allData": []}
    tables["MasterEvent"] = {
        "_allData": [
            {
                "_id": 1,
                "_nameTextId": 1,
                "_eventType": 1,
                "_startAt": "2026/10/19 15:00:00",
                "_endAt": "2026/10/25 15:00:00",
            }
        ]
    }
    return tables


def test_masterdata_github_304_and_tree_diff() -> None:
    import json
    import tempfile

    from astrbot_plugin_bdon.bdon.constants import ALL_TABLES
    from astrbot_plugin_bdon.bdon.masterdata import MasterDataManager

    with tempfile.TemporaryDirectory() as tmp:
        manager = MasterDataManager(
            Path(tmp),
            "https://assets.bdon.moe",
            [
                "https://api.github.com/repos/StarMoe-org/moenotes-masterdata",
                "https://raw.githubusercontent.com/StarMoe-org/moenotes-masterdata/main",
            ],
        )
        tables = _minimal_table_payloads("初始活动")
        state = {"commit": "sha-1", "etag": '"etag-1"', "event_sha": "ev-sha-1", "rv": "rv-1"}
        calls: list[tuple[str, dict[str, str]]] = []

        def tree_items() -> list[dict[str, str]]:
            items = []
            for t in ALL_TABLES:
                sha = state["event_sha"] if t == "MasterEvent" else f"sha-{t}"
                items.append({"path": f"hk-tw-mo/{t}.json", "type": "blob", "sha": sha})
            return items

        async def fake_request(url: str, extra_headers: dict[str, str] | None = None):
            hdrs = dict(extra_headers or {})
            calls.append((url, hdrs))
            if url.endswith("/commits/main"):
                if hdrs.get("If-None-Match") == state["etag"]:
                    return 304, {"ETag": state["etag"]}, b""
                return 200, {"ETag": state["etag"]}, json.dumps({"sha": state["commit"]}).encode()
            if "/git/trees/" in url:
                return 200, {}, json.dumps({"tree": tree_items()}).encode()
            if "current_version.json" in url:
                manifest = {
                    "regions": {
                        "hk-tw-mo": {
                            "version": "1.0.0",
                            "manifest_sha256": "m1",
                            "client_version": "1.0",
                            "resource_version": state["rv"],
                        }
                    }
                }
                return 200, {"ETag": '"ver-1"'}, json.dumps(manifest).encode()
            for t in ALL_TABLES:
                if f"/{t}.json" in url:
                    return 200, {"ETag": f'"{t}"'}, json.dumps(tables[t]).encode()
            raise AssertionError(f"unexpected URL: {url}")

        manager._request_bytes = fake_request  # type: ignore[method-assign]

        async def run() -> None:
            # 1. Initial sync downloads all tables and writes _repo_meta.json + _meta.json.
            res1 = await manager.check_and_sync_changes(["tw"])
            assert res1["changed_regions"] == ["tw"]
            assert len(res1["updated_tables"]["tw"]) == len(ALL_TABLES)
            assert manager.local_repo_meta()["commit_sha"] == "sha-1"
            assert manager.local_meta("tw")["commit_sha"] == "sha-1"

            ds1 = await manager.get_dataset("tw", "simplified")
            assert ds1.events[0].name == "初始活动"

            # 2. Second check returns 304 Not Modified: 0 tree calls, 0 table downloads.
            calls.clear()
            res2 = await manager.check_and_sync_changes(["tw"])
            assert res2["changed_regions"] == []
            assert len(calls) == 1
            assert calls[0][0].endswith("/commits/main")
            assert calls[0][1].get("If-None-Match") == '"etag-1"'

            # 3. New commit changing ONLY MasterEvent.json downloads ONLY that 1 table
            # and automatically refreshes the warm ("tw", "simplified") dataset!
            state.update({"commit": "sha-2", "etag": '"etag-2"', "event_sha": "ev-sha-2", "rv": "rv-2"})
            tables["MasterText"]["_allData"][0]["_simplifiedChinese"] = "更新后活动"
            tables["MasterEvent"]["_allData"][0]["_nameTextId"] = 1
            # MasterText sha didn't change in tree, so update MasterEvent nameTextId or MasterText:
            # verify MasterEvent-only table download by updating _id/_eventType on MasterEvent.
            tables["MasterEvent"]["_allData"][0]["_id"] = 2
            calls.clear()
            res3 = await manager.check_and_sync_changes(["tw"])
            assert res3["changed_regions"] == ["tw"]
            assert res3["updated_tables"]["tw"] == ["MasterEvent"]
            assert res3["resource_changed_regions"] == ["tw"]
            table_fetches = [u for u, _ in calls if "/hk-tw-mo/" in u]
            assert len(table_fetches) == 1 and "MasterEvent.json" in table_fetches[0]
            ds2 = await manager.get_dataset("tw", "simplified")
            assert ds2 is not ds1
            assert ds2.events[0].id == 2

        asyncio.run(run())


def test_masterdata_tier2_manifest_cache_and_staging() -> None:
    import json
    import tempfile

    from astrbot_plugin_bdon.bdon.constants import ALL_TABLES
    from astrbot_plugin_bdon.bdon.masterdata import MasterDataError, MasterDataManager

    with tempfile.TemporaryDirectory() as tmp:
        manager = MasterDataManager(
            Path(tmp),
            "https://assets.bdon.moe",
            ["https://mirror.example.com/data"],
        )
        tables = _minimal_table_payloads("镜像活动")
        mode = {"fail_version": True, "fail_required": False, "version": "1.0", "rv": "r1"}

        async def fake_request(url: str, extra_headers: dict[str, str] | None = None):
            if url.endswith("/current_version.json"):
                if mode["fail_version"]:
                    raise MasterDataError("timeout")
                manifest = {
                    "regions": {
                        "hk-tw-mo": {
                            "version": mode["version"],
                            "manifest_sha256": f"sha-{mode['version']}",
                            "client_version": "1.0",
                            "resource_version": mode["rv"],
                        }
                    }
                }
                return 200, {}, json.dumps(manifest).encode()
            for t in ALL_TABLES:
                if url.endswith(f"/hk-tw-mo/{t}.json"):
                    if mode["fail_required"] and t == "MasterEvent":
                        raise MasterDataError("HTTP 500")
                    payload = tables[t]
                    if t == "MasterText" and mode["version"] == "2.0":
                        payload = json.loads(json.dumps(payload))
                        payload["_allData"][0]["_simplifiedChinese"] = "撕裂测试"
                    return 200, {}, json.dumps(payload).encode()
            raise AssertionError(f"unexpected URL: {url}")

        manager._request_bytes = fake_request  # type: ignore[method-assign]

        async def run() -> None:
            # 1. Failed current_version.json must NOT be cached as {}.
            assert await manager._remote_version("hk-tw-mo") == {}
            assert manager._version_cache is None

            # Immediate recovery succeeds without waiting for TTL.
            mode["fail_version"] = False
            v1 = await manager._remote_version("hk-tw-mo")
            assert v1["version"] == "1.0"

            # 2. bypass_cache=True ignores the 20s cache.
            mode["version"] = "1.1"
            assert (await manager._remote_version("hk-tw-mo"))["version"] == "1.0"
            assert (await manager._remote_version("hk-tw-mo", bypass_cache=True))["version"] == "1.1"

            # 3. Initial sync succeeds, then a partial failure on MasterEvent in v2.0
            # aborts before promote so live MasterText.json stays at v1.1 ("镜像活动").
            mode["version"] = "1.1"
            manager._version_cache = None
            await manager.sync_region("tw")
            assert manager.local_meta("tw")["version"] == "1.1"

            mode["version"] = "2.0"
            mode["fail_required"] = True
            manager._version_cache = None
            try:
                await manager.sync_region("tw")
                raise AssertionError("expected MasterDataError")
            except MasterDataError:
                pass
            assert not (manager.region_dir("tw") / ".staging").exists()
            assert manager.local_meta("tw")["version"] == "1.1"
            live_text = json.loads(manager.table_path("tw", "MasterText").read_text(encoding="utf-8"))
            assert live_text["_allData"][0]["_simplifiedChinese"] == "镜像活动"

        asyncio.run(run())


def test_models_timezone_and_fixes() -> None:
    from datetime import datetime, timezone

    from astrbot_plugin_bdon.bdon.constants import BROWSE_KINDS, REGIONS
    from astrbot_plugin_bdon.bdon.gacha import GachaStats
    from astrbot_plugin_bdon.bdon.models import (
        DatasetBuilder,
        Event,
        EventBonus,
        _SkillDefinition,
        _SkillLibrary,
    )
    from astrbot_plugin_bdon.bdon.skills import SkillTextContext

    assert "support" in BROWSE_KINDS
    assert REGIONS["jp"].timezone == "Asia/Tokyo"
    assert REGIONS["tw"].timezone == "Asia/Shanghai"

    # EventBonus uniform range formats as "+20%", not "+20% → +20%".
    bonus = EventBonus(kind="band", name="MyGO", sub="", values=[20.0, 20.0, 20.0, 20.0, 20.0])
    assert bonus.rate_label == "+20%"

    # Timezone-aware status: 15:00 JST is 06:00 UTC.
    jp_event = Event(
        id=1, name="JP", event_type=1, type_label="活动",
        start_at="2026-10-19", end_at="2026-10-21", display_end_at="2026-10-25",
        start_dt=datetime(2026, 10, 19, 15, 0), end_dt=datetime(2026, 10, 21, 15, 0),
        display_end_dt=None, logo_url="", logo_fallback="", background_url="",
        background_fallback="", banner_url="", banner_fallback="", item_name="",
        item_icon="", song=None, story_name="", story_text="", member_bonuses=[],
        support_bonuses=[], rule_bonuses=[], point_rewards=[], loop_label="",
        live_rewards=[], challenge_rewards=[], timezone="Asia/Tokyo",
    )
    assert jp_event.status_at(datetime(2026, 10, 19, 5, 59, tzinfo=timezone.utc)) == "upcoming"
    assert jp_event.status_at(datetime(2026, 10, 19, 6, 1, tzinfo=timezone.utc)) == "ongoing"

    # Empty formatted skill levels fall back to fallback_description.
    lib = _SkillLibrary(
        definitions={
            "live": {
                1: _SkillDefinition(
                    id=1,
                    name="测试技能",
                    template="{effects[0].unknownField}",
                    fallback_description="保底描述",
                )
            }
        },
        effects={"live": {1: [{"_level": 1}]}},
        context=SkillTextContext(
            condition_sets={},
            conditions={},
            cumulative={},
            targets={},
            band_names={},
            character_names={},
        ),
    )
    skill = lib.build("Live 技能", "live", 1)
    assert skill is not None
    assert skill.levels == []
    assert skill.description == "保底描述"

    # GachaStats.rarity_rows() includes unexpected extra rarity keys.
    stats = GachaStats(pulls=3, counts={"member:4": 1, "member:99": 2})
    rows = stats.rarity_rows()
    assert [row["label"] for row in rows] == ["SSR", "R99"]
    assert rows[1]["count"] == 2

    # DatasetBuilder sets region timezone on built models.
    ds = DatasetBuilder(REGIONS["jp"], "https://assets.bdon.moe", "simplified").build(
        _minimal_table_payloads("JP")
    )
    assert ds.events[0].timezone == "Asia/Tokyo"
    assert ds.songs[0].timezone == "Asia/Tokyo"


if __name__ == "__main__":
    test_patterns()
    test_builtin_renderer()
    test_icons()
    test_layout()
    test_gacha_engine()
    test_plugin()
    test_moenotes_data_alignment()
