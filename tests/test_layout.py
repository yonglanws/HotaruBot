"""Offline layout checks using synthetic data and optional local Chromium."""

from __future__ import annotations

import base64
import io
from contextlib import contextmanager
from dataclasses import replace
from types import SimpleNamespace

import pytest
from PIL import Image

from test_render_budget import ROOT, _cards, _renderer, constants, models, search

from astrbot_plugin_bdon.bdon.chart import parse_score  # noqa: E402
from astrbot_plugin_bdon.bdon.chartsheet import build_sheet  # noqa: E402
from astrbot_plugin_bdon.bdon.deck import build_deck_view, index_catalog  # noqa: E402
from astrbot_plugin_bdon.bdon.render import _inject_font_face, _inject_icons, screenshot_options  # noqa: E402

LONG_LABEL = "UnbrokenLabel" * 15
MULTILINGUAL_TITLE = "简体星光・繁體舞臺・きらめく夜・반짝이는 별・Starlight"
MISSING_ART = "https://example.invalid/missing-art.webp"
SYNTHETIC_ART = "data:image/svg+xml;base64," + base64.b64encode(
    b'<svg xmlns="http://www.w3.org/2000/svg" width="160" height="90">'
    b'<rect width="160" height="90" fill="#26897c"/></svg>'
).decode("ascii")


@pytest.mark.parametrize("kind", ["card", "song", "support", "comic"])
def test_ordinary_width_uses_visible_columns(kind: str) -> None:
    visible_counts = (1, 2, 3, 7)
    columns = [constants.list_columns(kind, count) for count in visible_counts]
    assert columns == [1, 2, 3, 4]
    assert [constants.list_width(kind, n) for n in columns] == [560, 560, 820, 1080]


def test_activity_and_stickers_use_their_own_widths() -> None:
    assert [constants.list_width("event", n) for n in (0, 1, 2, 40)] == [900, 560, 900, 900]
    assert constants.list_width("stamp", 1) == constants.STAMP_LIST_WIDTH == 900


@pytest.fixture(scope="module")
def chromium():
    playwright = pytest.importorskip("playwright.sync_api")
    with playwright.sync_playwright() as p:
        try:
            browser = p.chromium.launch(args=["--disable-background-networking"])
        except playwright.Error as exc:
            if "Executable doesn't exist" in str(exc):
                pytest.skip("Playwright's local Chromium is not installed")
            raise
        try:
            yield browser
        finally:
            browser.close()


@pytest.fixture(scope="module")
def render_markup():
    renderer = _renderer()
    font = (ROOT / "res" / "noto-subset.b64.txt").read_text(encoding="ascii").strip()

    def html(template: str, **context) -> str:
        return _inject_font_face(_inject_icons(renderer.html(template, context)), font)

    return html


def _context(width: int, *, region: str = "tw", label: str = "合成查询") -> dict:
    return dict(region=constants.REGIONS[region], region_prefix="", command_label=label,
                page_title=label, accent="#4C9DF0", page_width=width)


@contextmanager
def _offline_page(browser, html: str, options: dict, *, dpr: float = 1):
    context = browser.new_context(
        viewport={"width": options["viewport_width"], "height": options["viewport_height"]},
        device_scale_factor=dpr, service_workers="block", offline=True,
    )
    context.route("**/*", lambda route: route.abort())
    try:
        page = context.new_page()
        page.set_content(html, wait_until="load")
        page.evaluate("document.fonts.ready")
        yield page
    finally:
        context.close()


def _box(page, selector: str) -> dict:
    box = page.locator(selector).first.bounding_box()
    assert box is not None, selector
    return box


def _raster(page, options: dict) -> Image.Image:
    raster = page.screenshot(
        full_page=options["full_page"], type=options["type"],
        quality=options.get("quality"), animations="disabled",
    )
    with Image.open(io.BytesIO(raster)) as image:
        return image.copy()


def _no_horizontal_overflow(page, selector: str = ".page") -> None:
    canvas = _box(page, selector)
    assert page.evaluate("document.documentElement.scrollWidth") == canvas["width"]


def _text_stays_in_its_box(page, selector: str) -> None:
    assert page.locator(selector).first.evaluate("""el => {
        const box = el.getBoundingClientRect();
        const range = document.createRange();
        range.selectNodeContents(el);
        return [...range.getClientRects()].every(r => r.left >= box.left - 1 && r.right <= box.right + 1);
    }"""), selector


@pytest.mark.parametrize(("count", "columns", "width"), [(1, 1, 560), (2, 2, 560), (3, 3, 820), (7, 4, 1080), (40, 4, 1080)])
def test_card_list_viewport_and_raster(chromium, render_markup, count, columns, width) -> None:
    cards = _cards(count)
    cards[0] = replace(cards[0], title=f"{MULTILINGUAL_TITLE} {LONG_LABEL}",
                       thumb_url=MISSING_ART, thumb_fallback="")
    cards[1:] = [replace(card, thumb_url=SYNTHETIC_ART, thumb_fallback="") for card in cards[1:]]
    resolved = search.Resolved(mode="list", items=cards, total=count, query=LONG_LABEL)
    html = render_markup("card_list.html", **_context(width, label=LONG_LABEL),
                         resolved=resolved, columns=columns)
    assert f"--page-width:{width}px" in html  # authored CSS, not the viewport
    options = screenshot_options(width, "jpeg", 90, "normal", 120)
    assert options["viewport_width"] == width
    with _offline_page(chromium, html, options, dpr=1.3) as page:
        assert page.viewport_size["width"] == width
        _no_horizontal_overflow(page)
        boxes = [item.bounding_box() for item in page.locator(".item-card").all()]
        first_row = [box for box in boxes if box["y"] == boxes[0]["y"]]
        assert len(first_row) == columns and len(boxes) == count
        assert first_row[-1]["x"] + first_row[-1]["width"] - first_row[0]["x"] >= width - 60
        cover = _box(page, ".item-cover")
        assert cover["width"] / cover["height"] == pytest.approx(1)
        assert page.locator(".item-cover .pic-fallback").first.is_visible()
        assert not page.locator(".item-cover img.pic-img").first.is_visible()
        if count > 1:
            assert page.locator(".item-card:nth-child(2) img.pic-img").evaluate("el => el.naturalWidth") == 160
        assert page.locator(".item-title").first.text_content() == f"{MULTILINGUAL_TITLE} {LONG_LABEL}"
        _text_stays_in_its_box(page, ".page-title")
        _text_stays_in_its_box(page, ".item-title")
        raster = _raster(page, options)
        assert raster.width == round(width * 1.3)
        assert raster.height == pytest.approx(_box(page, ".page")["height"] * 1.3, abs=2)
        assert raster.width != options["viewport_width"]


def _detail_fixture(kind: str):
    label = LONG_LABEL
    cost = models.MaterialCost(1, label, count=2)
    card = replace(
        _cards(1)[0], title=f"{MULTILINGUAL_TITLE} {label}", type_label=label,
        band_name=label, character_name="测试身份", gacha_voice=label,
        skills=[models.Skill("测试技能", label, label)],
        materials=[models.MaterialGroup("training", label, totals=[cost])],
        growth=models.CardGrowth(60, 5, 4, 4, 17000, 18000, 19000, 54000),
    )
    if kind == "card":
        return {"card": card}, 3 / 4, "满觉醒综合力", ["技能详情", "养成材料"]
    if kind == "support":
        values = vars(card) | dict(name="支援身份", characters=[], diary=label,
                                   growth=models.SupportGrowth(60, 4, 1, 1, duplicate_copies=2, total_power=54000))
        return {"support": SimpleNamespace(**values, display_id=1, is_new=False)}, 16 / 9, "满级综合力", ["支援技能", "上限解锁消耗"]
    song = models.Song(
        1, card.title, label + "（日本語）", "", 1, label, "#4C9DF0", [], label,
        "#4C9DF0", [label], [], [models.Difficulty("expert", label, "#e7486c", 29, "29", 600)],
        "", "", label, label, label, "", None, 0, score_ranks=[models.ScoreRank("S", 1000, 0, label)],
    )
    metrics = dict(bpm_label="177", duration_label="2:00", bars=44, nps=5,
                   difficulty_label=label, skill_coverage_label="29%")
    return {"song": song, "metrics": metrics}, 1, "BPM", ["难度", "得分评级"]


@pytest.mark.parametrize(("kind", "region"), [("card", "tw"), ("card", "jp"), ("support", "kr"), ("song", "en")])
def test_detail_identity_metrics_and_long_labels(chromium, render_markup, kind, region) -> None:
    data, aspect, metric, sections = _detail_fixture(kind)
    width = constants.DETAIL_WIDTH
    html = render_markup(f"{kind}_detail.html", **_context(width, region=region), **data)
    options = screenshot_options(width, "png", 90, "normal", 120)
    with _offline_page(chromium, html, options) as page:
        _no_horizontal_overflow(page)
        assert _box(page, ".title")["y"] < _box(page, ".detail-primary")["y"]
        assert metric in page.locator(".detail-primary").inner_text()
        headings = page.locator("h2").all_text_contents()
        assert [text for text in headings if text in sections] == sections
        assert page.locator('.meta-row .attr-chip').count() == page.locator('.attr-chip').count() == 1
        _text_stays_in_its_box(page, ".title")
        _text_stays_in_its_box(page, ".meta-row .attr-chip")
        assert page.locator(".pic-fallback").first.is_visible()
        cover = _box(page, ".art-card .pic")
        assert cover["width"] / cover["height"] == pytest.approx(aspect, rel=0.001)
        if kind in {"card", "support"}:
            _text_stays_in_its_box(page, ".mat-pill")
        if kind == "card":
            detail = page.locator(".page").inner_text()
            assert detail.count("54,000") == detail.count("测试身份") == 1
            assert "33,000" in detail
        if kind == "support":
            assert page.locator(".mat-pill b").inner_text() == "×2"
            assert "共需 2 张同名卡" not in page.locator(".page").inner_text()
        raster = _raster(page, options)
        assert raster.width == width


@pytest.mark.parametrize("count", [1, 2])
def test_activity_list_promotes_a_single_card(chromium, render_markup, count) -> None:
    width = 560 if count == 1 else 900
    events = [SimpleNamespace(id=i + 1, name=MULTILINGUAL_TITLE + LONG_LABEL,
                              banner_url="", banner_fallback="", status="ongoing",
                              status_label="进行中", days_label="还剩 3 天", period_label="12/1 – 12/15",
                              type_label=LONG_LABEL, item_name="测试道具", characters=[],
                              song=SimpleNamespace(title=LONG_LABEL, band_name="Band")) for i in range(count)]
    resolved = search.Resolved(mode="list", items=events, total=count)
    html = render_markup("event_list.html", **_context(width), resolved=resolved)
    options = screenshot_options(width, "jpeg", 90, "normal", 120)
    with _offline_page(chromium, html, options) as page:
        _no_horizontal_overflow(page)
        card, cover = _box(page, ".event-card"), _box(page, ".event-cover")
        assert cover["width"] / cover["height"] == pytest.approx(2, rel=0.01)
        if count == 1:
            assert card["width"] == width - 40
            assert page.locator(".event-body .schedule-badge").is_visible()
            assert page.locator(".event-body .event-id").inner_text() == "#1"
            assert _box(page, ".event-name")["height"] > 100  # full long heading, not two clipped lines
            _text_stays_in_its_box(page, ".event-name")
        else:
            assert len({box["y"] for box in [item.bounding_box() for item in page.locator(".event-card").all()]}) == 1
            assert page.locator(".event-cover .schedule-badge").count() == 2
        assert _raster(page, options).width == width


def _profile_fixture() -> dict:
    song_totals = dict(total=400, cleared=320, fc=240, ap=160, cleared_pct=80, fc_pct=60, ap_pct=40)
    songs = [dict(song_totals, key=key, short=short, total=100, cleared=80, fc=60, ap=40)
             for key, short in zip(("easy", "normal", "hard", "expert"), ("EZ", "NM", "HD", "EX"))]
    bands = [dict(name=f"测试乐队 {i}", color="#3388BB", characters=[
        dict(face=SYNTHETIC_ART, full_name=f"测试角色 {i}-{j}", rank=50) for j in range(5)
    ]) for i in range(2)]
    return dict(
        page_title="合成资料卡", player=SimpleNamespace(name="版式测试", profile_id="20000000000", rank_exp=12345),
        region_label="繁中服", level=50, avatar_face=SYNTHETIC_ART,
        background=SYNTHETIC_ART,
        profile_card_name="Set1",
        profile_card_pages=9,
        profile_cards=[dict(page=p, src=SYNTHETIC_ART) for p in range(1, 10)],
        deck=dict(name="测试编队", slots=[dict(
            member_art=SYNTHETIC_ART, member_rarity=4, member_attr="翡翠", member_rank=5,
            support_art=SYNTHETIC_ART, support_rarity=4, support_attr="翡翠", support_rank=5,
        )] * 5),
        overview=dict(hsr=250000, hsr_label="黄金", stage_points=200, deck_power=1626421),
        band_rows=[dict(name=band["name"], color=band["color"], rating=512345, rank_label="C1",
                        hsr=30000, hsr_label="白银", hsr_grade="silver", ap=7, arena="新手")
                   for band in bands],
        bands=bands, song_rows=songs, song_totals=song_totals, has_save=True,
    )


def test_fixed_profile_raster_keeps_key_fields(chromium, render_markup) -> None:
    html = render_markup("profile.html", **_profile_fixture())
    options = screenshot_options(constants.PROFILE_WIDTH, "jpeg", 92, "high", 120)
    with _offline_page(chromium, html, options, dpr=1.3) as page:
        canvas = _box(page, ".canvas")
        assert (canvas["width"], canvas["height"]) == (1160, 688)
        assert page.evaluate("[document.documentElement.scrollWidth, document.documentElement.scrollHeight]") == [1160, 688]
        for selector in (".name", ".level-badge", ".deck-wrap", ".cards-wrap", ".card-featured", ".card-mini:last-child", ".band-row", ".rank-tile", ".song-trow:last-child"):
            field = _box(page, selector)
            assert field["x"] >= 0 and field["x"] + field["width"] <= 1160, selector
            assert field["y"] >= 0 and field["y"] + field["height"] <= 688, selector
        assert page.locator(".deck .member-thumb .thumb-frame").count() == 5
        assert page.locator(".deck .support-thumb .thumb-frame").count() == 5
        raster = _raster(page, options)
        assert (raster.width, raster.height) == (1508, 894)


@pytest.mark.parametrize("band_count", [5, 10])
def test_profile_with_many_bands_stays_inside_the_fixed_canvas(chromium, render_markup, band_count: int) -> None:
    fixture = _profile_fixture()
    bands = []
    band_rows = []
    for index in range(band_count):
        band = {
            "name": f"测试乐队 {index}",
            "color": "#3388BB",
            "characters": [
                dict(face=SYNTHETIC_ART, full_name=f"测试角色 {index}-{j}", rank=50 + j)
                for j in range(5)
            ],
        }
        bands.append(band)
        band_rows.append(
            dict(
                name=band["name"], color=band["color"], rating=512345, rank_label="SS1",
                hsr=30000, hsr_label="白银 III", hsr_grade="silver", ap=7, arena="新手",
            )
        )
    fixture["bands"] = bands
    fixture["band_rows"] = band_rows
    fixture["has_save"] = True
    fixture["save_note"] = "MasterCharacterRank 数据表未同步，角色 Rank 暂不可用"
    html = render_markup("profile.html", **fixture)
    options = screenshot_options(constants.PROFILE_WIDTH, "jpeg", 92, "high", 120)
    with _offline_page(chromium, html, options, dpr=1.3) as page:
        canvas = _box(page, ".canvas")
        assert (canvas["width"], canvas["height"]) == (1160, 688)
        assert page.evaluate("[document.documentElement.scrollWidth, document.documentElement.scrollHeight]") == [1160, 688]
        assert page.locator(".band-row").count() == band_count
        assert page.locator(".rank-row").count() == band_count
        if band_count > 5:
            assert page.locator(".band-table.many .band-row").count() == band_count
            assert page.locator(".rank-grid.many .rank-row").count() == band_count
        assert page.locator(".right").evaluate("el => el.scrollHeight <= el.clientHeight + 1")
        for selector in (".band-row", ".rank-row", ".song-trow:last-child"):
            boxes = [item.bounding_box() for item in page.locator(selector).all()]
            assert boxes
            for box in boxes:
                assert box["y"] >= 0 and box["y"] + box["height"] <= 688, selector
        assert "MasterCharacterRank 数据表未同步" in page.locator(".save-note").inner_text()
        _text_stays_in_its_box(page, ".band-name")
        _text_stays_in_its_box(page, ".panel-head h2")


@pytest.mark.parametrize("card_pages", [1, 2, 3, 4, 5, 9])
def test_profile_namecards_adapt_to_count_with_balanced_stage(chromium, render_markup, card_pages: int) -> None:
    fixture = _profile_fixture()
    fixture["profile_card_pages"] = card_pages
    fixture["profile_cards"] = [dict(page=p, src=SYNTHETIC_ART) for p in range(1, card_pages + 1)]
    html = render_markup("profile.html", **fixture)
    options = screenshot_options(constants.PROFILE_WIDTH, "jpeg", 92, "high", 120)
    with _offline_page(chromium, html, options, dpr=1.3) as page:
        level_box = _box(page, ".level-row")
        deck_box = _box(page, ".deck-wrap")
        stage_box = _box(page, ".cards-stage")
        featured_box = _box(page, ".card-featured")
        assert deck_box["y"] > level_box["y"] + level_box["height"] + 24
        assert stage_box["width"] == pytest.approx(394.0, abs=1.0)
        assert stage_box["y"] + stage_box["height"] <= 688
        assert featured_box["height"] == pytest.approx(stage_box["height"], abs=1.0)
        mini_boxes = [item.bounding_box() for item in page.locator(".card-mini").all()]
        assert len(mini_boxes) == min(card_pages, 5) - 1
        if mini_boxes:
            if card_pages == 2:
                assert mini_boxes[0]["width"] == pytest.approx(featured_box["width"], abs=0.5)
                assert mini_boxes[0]["height"] == pytest.approx(featured_box["height"], abs=0.5)
            rightmost = max(box["x"] + box["width"] for box in mini_boxes)
            bottommost = max(box["y"] + box["height"] for box in mini_boxes)
            assert rightmost == pytest.approx(stage_box["x"] + stage_box["width"], abs=1.0)
            assert bottommost == pytest.approx(stage_box["y"] + stage_box["height"], abs=1.0)


def test_deck_result_honours_configured_page_width(chromium, render_markup) -> None:
    team = dict(rank=1, power=10000, score=20000, payoff=42,
                layout=dict(members=[1, 2, 3, 4, 5], snaps=[None] * 5))
    catalog = index_catalog({
        "memberCards": [
            {"id": i, "characterId": 100 + i, "cardType": 1, "rarity": 4}
            for i in range(1, 6)
        ],
        "characters": [
            {"id": 100 + i, "name": {"zh-Hans": f"测试角色{i}"}}
            for i in range(1, 6)
        ],
    })
    view = build_deck_view({"result": {"status": "ok", "result": {"teams": [team]}}}, catalog)
    view["page_width"] = 960
    html = render_markup("deck_result.html", **view)
    options = screenshot_options(960, "webp", 90, "normal", 120)
    with _offline_page(chromium, html, options) as page:
        assert _box(page, ".page")["width"] == 960
        assert page.evaluate("document.documentElement.scrollWidth") == 960
        assert page.locator(".best-deck .member-card").count() == 5


@pytest.mark.parametrize("viewport", [960, 1200, 1440])
def test_deck_canvas_is_not_its_configured_viewport(chromium, render_markup, viewport) -> None:
    team = dict(rank=1, power=10000, score=20000, payoff=42,
                layout=dict(members=[1, 2, 3, 4, 5], snaps=[None] * 5))
    catalog = index_catalog({
        "memberCards": [
            {"id": i, "characterId": 100 + i, "cardType": 1, "rarity": 4}
            for i in range(1, 6)
        ],
        "characters": [
            {"id": 100 + i, "name": {"zh-Hans": f"测试角色{i}"}}
            for i in range(1, 6)
        ],
    })
    view = build_deck_view({"result": {"status": "ok", "result": {"teams": [team]}}}, catalog)
    html = render_markup("deck_result.html", **view)
    options = screenshot_options(viewport, "webp", 90, constants.DECK_SCALE, 120)
    with _offline_page(chromium, html, options) as page:
        assert _box(page, ".page")["width"] == 1200
        assert page.viewport_size["width"] == viewport
        assert page.locator(".best-deck .member-card").count() == 5
        assert page.locator(".best-deck .attr-icon").count() == 5
        assert page.locator(".best-deck .member-thumb .thumb-frame").count() == 5
        credit = page.locator(".footer .attr")
        assert credit.is_visible()
        assert credit.inner_text() == "Deck search by ournotes-deck — https://github.com/StarMoe-org/ournotes-deck"
        assert _raster(page, options).width == max(1200, viewport)


def test_wide_score_keeps_its_last_column_in_the_raster(chromium, render_markup) -> None:
    score = parse_score({"events": {"bpm": [{"t": 0, "bpm": 150}]}, "notes": [
        {"t": i * 1920, "pos": i % 20, "size": 2} for i in range(100)
    ]})
    sheet = build_sheet(score)
    width = sheet["page_width"]
    data, _, _, _ = _detail_fixture("song")
    song = replace(data["song"], title="Synthetic score", title_ja="", band_name="Test band", categories=[], type_label="")
    difficulty = replace(song.difficulties[0], label="EX")
    html = render_markup("chart_preview.html", **_context(width), song=song, difficulty=difficulty,
                         sheet=sheet, difficulty_name="Expert", prefix="", credit_line="")
    options = screenshot_options(4096, "png", 90, "normal", 120)
    with _offline_page(chromium, html, options) as page:
        assert width > options["viewport_width"] == page.viewport_size["width"]
        assert _box(page, ".page")["width"] == width
        labels = page.locator(".chart-svg .col-label")
        assert labels.count() == sheet["columns"]
        last = labels.last.bounding_box()
        assert last["x"] > options["viewport_width"] and last["x"] + last["width"] < width
        raster = _raster(page, options)
        assert raster.width == width
        pixels = raster.crop((int(last["x"]), int(last["y"]), int(last["x"] + last["width"]), int(last["y"] + last["height"])))
        assert min(pixels.convert("L").getextrema()) < 100  # the last column's dark caption was captured


def test_story_summary_wraps_long_text_without_overflow(chromium, render_markup) -> None:
    width = constants.EVENT_WIDTH
    long_text = ("这是一段很长的剧情总结，包含日本語・English・한국어与连续无空格文本"
                 + "A" * 180 + "以及更多内容。") * 2
    summary = {
        "title": f"{MULTILINGUAL_TITLE} {LONG_LABEL}",
        "story_name": LONG_LABEL,
        "story_text": long_text,
        "outline": long_text,
        "summary": long_text,
        "episodes": [
            {"number": i + 1, "adv_id": 10990 + i, "kind": "main", "title": f"第 {i + 1} 话 {MULTILINGUAL_TITLE}",
             "summary": long_text if i != 1 else "", "available": i != 1}
            for i in range(3)
        ],
        "model": "fixture-provider · fixture-model",
        "generated_at": 1766000000,
    }
    context = _context(width, label="剧情总结")
    context.update(
        story_event=None,
        story_mode="event",
        story_summary=summary,
        episode_rows=[{**item, "kind_label": "Another" if i == 0 else "",
                       "banner_url": SYNTHETIC_ART if i == 0 else "", "banner_fallback": ""}
                      for i, item in enumerate(summary["episodes"])],
        outline=summary["outline"],
        overall_summary=summary["summary"],
        story_title=summary["title"],
        story_name=summary["story_name"],
        story_text=summary["story_text"],
        summary_model=summary["model"],
        generated_label="2026-12-18 10:00",
        refresh_command="剧情总结 7 刷新",
        episode_count=3,
        available_count=2,
    )
    html = render_markup("story_summary.html", **context)
    options = screenshot_options(width, "webp", 90, "normal", 120)
    with _offline_page(chromium, html, options) as page:
        _no_horizontal_overflow(page)
        assert page.locator(".ss-spoiler").is_visible()
        assert page.locator(".ss-episode").count() == 3
        assert page.locator(".ss-episode.is-missing").count() == 1
        assert page.locator(".ss-ep-banner img").first.evaluate("el => el.naturalWidth") > 0
        for selector in (".ss-title", ".ss-outline", ".ss-ep-body", ".ss-overall", ".ss-note"):
            _text_stays_in_its_box(page, selector)
        raster = _raster(page, options)
        assert raster.width == width
