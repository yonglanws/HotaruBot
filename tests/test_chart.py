"""Parser and sheet tests for the ported moenotes-chart-renderer preview.

The timeline / geometry expectations mirror the upstream
moenotes-chart-renderer's own unit tests so the port stays drop-in compatible.
"""

from __future__ import annotations

import sys
from fractions import Fraction
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from bdon.chart import (  # noqa: E402
    OP_FLICK,
    OP_GUIDE_BEGIN_NORMAL,
    OP_HIDDEN,
    OP_NORMAL,
    OP_SLIDE_BEGIN,
    OP_SLIDE_CONNECTION,
    OP_SLIDE_END,
    ChartError,
    Score,
    bar_ticks,
    load_score,
    parse_score,
)
from bdon.chartsheet import (  # noqa: E402
    build_layout,
    build_sheet,
    note_value_label,
    rhythm_ticks,
    snap_note_value,
    song_chart_metrics,
)

FIXTURES = ROOT / "tests" / ".data" / "charts"


def test_timeline_defaults_and_eases() -> None:
    score = parse_score(
        {
            "events": {},
            "notes": [
                {
                    "type": "long",
                    "node": [
                        {"t": 0, "pos": 0, "size": 6, "ease": ["out", "in"]},
                        {"t": 240, "pos": "auto"},
                        {"t": 480, "pos": 0, "size": 12},
                    ],
                }
            ],
        }
    )
    # Default timeline: 120 BPM at tick 0, so tick 480 is 500 ms in.
    assert score.position(480)[2] == 500
    auto = next(note for note in score.notes if note.pos_auto)
    # Out-eased left stays put; the in-eased right edge reaches 6 + 0.25 * 6.
    assert abs(auto.left - 0.0) < 1e-6
    assert abs(auto.width - 7.5) < 1e-6
    assert [note.op for note in score.notes] == [
        OP_SLIDE_BEGIN,
        OP_SLIDE_CONNECTION,
        OP_SLIDE_END,
    ]


def test_meter_changes_drive_bar_lines() -> None:
    score = parse_score(
        {
            "events": {
                "sig": [{"t": 0, "sig": [3, 4]}, {"t": 2880, "sig": [4, 4]}]
            },
            "notes": [{"t": 4800}],
        }
    )
    ticks = [tick for tick, _, _ in bar_ticks(score, 5)]
    assert ticks == [0, 1440, 2880, 4800, 6720]
    # 5/8 mid-chart keeps its own bar length; a note on that boundary starts bar 3.
    mixed = parse_score(
        {
            "events": {"sig": [{"t": 0, "sig": [3, 4]}, {"t": 1440, "sig": [5, 8]}]},
            "notes": [{"t": 2640}],
        }
    )
    bar, progress, _ = mixed.position(2640)
    assert (bar, round(progress, 6)) == (2, 0.0)


def test_hidden_anchors_and_guide_consumption() -> None:
    score = parse_score(
        {
            "events": {},
            "notes": [
                {
                    "type": "long",
                    "node": [
                        {"t": 0, "pos": 0, "size": 4},
                        {"t": 480, "pos": 0, "size": 4, "visible": False},
                        {"t": 480, "pos": 12, "size": 4, "visible": False},
                        {"t": 960, "pos": 12, "size": 4},
                    ],
                }
            ],
        }
    )
    assert [note.op for note in score.notes] == [
        OP_SLIDE_BEGIN,
        OP_HIDDEN,
        OP_HIDDEN,
        OP_SLIDE_END,
    ]
    visible = [note.role() for note in score.visible_notes()]
    assert visible == ["slide", "slide_end"]

    guide = parse_score(
        {
            "events": {},
            "notes": [
                {
                    "type": "guide",
                    "node": [{"t": 0, "pos": 0, "size": 0}, {"t": 1920, "pos": 0, "size": 8}],
                },
                {"t": 0, "pos": 0, "size": 0},
            ],
        }
    )
    head = guide.notes[0]
    assert head.op == OP_GUIDE_BEGIN_NORMAL
    assert guide.aliases == {2}  # the standalone tap was consumed


def test_events_parse() -> None:
    score = parse_score(
        {
            "events": {
                "bpm": [{"t": 0, "bpm": 190.0}, {"t": 3840, "bpm": 171.0}],
                "sig": [{"t": 0, "sig": [4, 4]}],
                "skill": [1920],
                "fever": [[1920, 5760], [960, 1440]],
                "call": [{"t": 0, "timing": [1, 0, 1, 1]}],
            },
            "notes": [],
        }
    )
    assert score.bpm_range() == (171.0, 190.0)
    assert score.skill == [1920]
    assert score.fever == [(960, 1440), (1920, 5760)]  # sorted by start
    assert score.calls == [(0, [0.25, 0.75, 1.0])]
    # Cumulative BPM clock: 4 beats at 190 then a switch to 171 exactly on bar 3.
    assert score.position(1920)[2] == 1263
    assert score.position(3840)[2] == 2526
    assert score.position(4320)[2] == 2526 + 480 / 480 * 60000 // 171


def test_real_chart_fixture() -> None:
    path = FIXTURES / "chart_0002_0002_03.json"
    if not path.is_file():
        return
    score = load_score(path.read_bytes())
    assert len(score.notes) == 750
    assert score.bar_count() == 77
    assert score.bpm_range() == (204.0, 204.0)
    roles = {note.role() for note in score.visible_notes()}
    assert {"tap", "slide", "slide_end", "flick"} <= roles
    assert score.pairs  # same-time judgement pairs were linked

    layout = build_layout(score, bar_ticks(score, score.bar_count() + 1))
    # Upstream geometry: ~24 beats per column, fixed track height, wide sheet.
    # The 68 px left gutter (bar number + note value) makes each column 380 px.
    assert len(layout.columns) == 13
    assert layout.width == 4952
    assert layout.height < 1800
    # Every visible note lands inside a column.
    for note in score.visible_notes():
        assert layout.owner(note.tick) is not None

    sheet = build_sheet(score)
    assert sheet["svg"].startswith("<svg")
    assert "polygon" in sheet["svg"]
    assert 'class="tick-num"' in sheet["svg"]
    assert 'class="tick-line"' in sheet["svg"]
    assert sheet["bars_count"] == 77
    assert sheet["svg_width"] == 4952
    assert sheet["page_width"] == 5026


def test_note_value_labels() -> None:
    score = parse_score(
        {
            "events": {"sig": [{"t": 0, "sig": [4, 4]}]},
            "notes": [
                {"t": 0},
                {"t": 0},     # chord member: one label for the onset
                {"t": 480},   # quarter note later
                {"t": 720},   # eighth note later
                {"t": 840},   # sixteenth note later
                {"t": 1920},  # next bar line
            ],
        }
    )
    assert rhythm_ticks(score) == [0, 480, 720, 840, 1920]
    assert note_value_label(score, 0, 480) == "/4"
    assert note_value_label(score, 480, 720) == "/8"
    assert note_value_label(score, 720, 840) == "/16"
    # 840 -> 1920 crosses the bar line by more than half a bar, so the label
    # stops at the bar end: 1080 ticks = 9/16 of a whole note.
    assert note_value_label(score, 840, 1920) == "9/16"
    # The last onset has no successor; its bar holds a whole note.
    assert note_value_label(score, 1920, None) == "/1"
    # Humanised odd ticks snap to standard note values.
    assert snap_note_value(79 / 1920) == Fraction(1, 24)
    assert snap_note_value(401 / 1920) == Fraction(5, 24)


def test_invalid_score_rejected() -> None:
    for payload in ('{"events":{},"notes":[{"t":0,"type":"mystery"}]}',
                    '{"events":{"bpm":[{"t":0,"bpm":"fast"}]},"notes":[]}',
                    "legacy sus"):
        try:
            load_score(payload)
        except ChartError:
            continue
        raise AssertionError(f"payload accepted: {payload[:40]}")


def test_layout_spreads_columns() -> None:
    if not (FIXTURES / "chart_0050_0050_03.json").is_file():
        return
    score = load_score((FIXTURES / "chart_0050_0050_03.json").read_bytes())
    layout = build_layout(score, bar_ticks(score, score.bar_count() + 1))
    assert len(layout.columns) >= 10  # the long chart spreads out, never paginates
    assert layout.width > 4000
    assert layout.height < 2000
    starts = [column.start for column in layout.columns]
    assert starts == sorted(starts)
    for column in layout.columns:
        assert column.end > column.start


def _css_rule(source: str, selector: str) -> str:
    """Returns one template rule's declarations, comments and whitespace removed."""
    block = source.split(selector + "{", 1)[1].split("}", 1)[0]
    while "/*" in block:
        head, _, tail = block.partition("/*")
        block = head + tail.partition("*/")[2]
    return "".join(block.split())


def test_wide_sheet_page_is_never_clipped() -> None:
    """The screenshot service clamps its CSS viewport (MAX_VIEWPORT_WIDTH, 4096 by
    default) while full-page capture still spans the document, so the page has to
    keep its intrinsic width. Letting it shrink to the viewport (or hiding the
    panel's horizontal overflow) silently cut the chart's right-hand columns.
    """
    base = (ROOT / "bdon" / "templates" / "base.html").read_text(encoding="utf-8")
    page = _css_rule(base, ".page")
    assert "max-width:100%" not in page
    assert "max-width:none" in page
    chart = (ROOT / "bdon" / "templates" / "chart_preview.html").read_text(encoding="utf-8")
    assert "overflow:hidden" not in _css_rule(chart, ".chart-panel")


def test_dense_chart_raises_spacing_instead_of_truncating() -> None:
    if not (FIXTURES / "chart_0114_0114_03.json").is_file():
        return
    score = load_score((FIXTURES / "chart_0114_0114_03.json").read_bytes())
    bars = bar_ticks(score, score.position(score.max_tick())[0] + 2)
    layout = build_layout(score, bars)
    # Overlapping-lane notes force a higher px/beat, exactly like upstream;
    # the sheet gets taller for this chart but never drops notes or pages.
    assert layout.ppb > 64
    assert len(layout.columns) == 8
    assert layout.width == 3052
    assert layout.height < 4100


def test_chart_breakdown_skill_coverage_and_gekiso() -> None:
    score = parse_score(
        {
            "events": {
                "bpm": [{"t": 0, "bpm": 120}],
                "skill": [0, 1440],
                "fever": [[0, 1920]],
            },
            "notes": [
                {"t": 24, "pos": 1, "size": 2},
                {"t": 24, "pos": 4, "size": 2, "crit": True},
                {"t": 240, "pos": 2, "size": 2, "type": "flick"},
                {
                    "type": "long",
                    "node": [{"t": 480, "pos": 0, "size": 2}, {"t": 720, "pos": 0, "size": 2}],
                },
                {
                    "type": "long",
                    "node": [
                        {"t": 960, "pos": 1, "size": 2},
                        {"t": 1200, "pos": 2, "size": 2},
                        {"t": 1440, "pos": 3, "size": 2},
                    ],
                },
                {"t": 1680, "pos": 5, "size": 2, "type": "trace"},
                {"t": 1920, "pos": 6, "size": 2},
            ],
        }
    )
    breakdown = score.note_breakdown()
    assert breakdown["total"] == len(score.visible_notes())
    assert breakdown["tap"] >= 3
    assert breakdown["flick"] >= 1
    assert breakdown["hold"] == 2
    assert breakdown["slide"] == 3
    assert breakdown["trace"] >= 1
    assert breakdown["critical"] >= 1

    cov = score.skill_coverage()
    assert cov is not None and 0.0 < cov <= 1.0

    # Fever window [0ms, 2000ms]:
    # - tick 24 at 120bpm = 25ms (frame=2, next_ms=floor(3*1000/60)=50, late_ms=25ms).
    # - tick 1920 at 120bpm = 2000ms (ending tap note at end_ms).
    perfect_timings = {1: (30.0, 30.0), 10: (30.0, 30.0), 2: (30.0, 30.0), 3: (30.0, 30.0)}
    segs = score.gekiso_timing(perfect_timings=perfect_timings, just_types={10, 11, 13})
    assert len(segs) == 1
    assert segs[0]["notes"] == 10
    assert segs[0]["max_just"] == 4
    assert segs[0]["opening"] is not None
    assert segs[0]["opening"]["notes"] == 2
    assert segs[0]["opening"]["late_ms"] == 25.0
    assert segs[0]["ending"] is not None
    assert segs[0]["ending"]["notes"] == 1
    assert segs[0]["ending"]["early_ms"] == 30.0

    sheet = build_sheet(score)
    assert sheet["note_breakdown"] == breakdown
    assert sheet["skill_count"] == 2
    assert sheet["skill_coverage"] == cov
    assert sheet["skill_coverage_label"].endswith("%")

    class _FakeDiff:
        key = "expert"
        label = "EX"
        display_level = "26"
        notes = breakdown["total"]

    class _FakeSong:
        gekisou_mission_codes = [1]

    metrics = song_chart_metrics(
        _FakeSong(),
        _FakeDiff(),
        score,
        perfect_timings=perfect_timings,
        just_types={10, 11, 13},
    )
    assert metrics["difficulty_key"] == "expert"
    assert metrics["note_breakdown"] == breakdown
    assert metrics["bars"] >= 1
    assert metrics["nps"] is not None
    assert metrics["skill_coverage"] == cov
    assert len(metrics["gekisou_segments"]) == 1
    assert metrics["gekisou_segments"][0]["mission_label"] == "连击"
    assert metrics["gekisou_segments"][0]["opening"] is not None
    assert metrics["gekisou_segments"][0]["ending"] is not None


def test_malformed_chart_raises_chart_error() -> None:
    import math

    for bad_payload in (
        {"events": {}, "notes": [{"type": "long", "node": ["not-a-dict", {"t": 100}]}]},
        {"events": {}, "notes": [{"t": math.nan}]},
        {"events": {}, "notes": [{"t": math.inf}]},
    ):
        try:
            parse_score(bad_payload)
        except ChartError:
            continue
        raise AssertionError(f"malformed payload accepted: {bad_payload!r}")


def test_svg_annotation_label_escaped() -> None:
    from bdon import chartsheet

    score = parse_score({"events": {"bpm": [{"t": 0, "bpm": 120}]}, "notes": [{"t": 0}]})
    bars = bar_ticks(score, 2)
    layout = build_layout(score, bars)
    original = chartsheet._display_events
    try:
        chartsheet._display_events = lambda s, l, c: (
            [chartsheet.Annotation(0, '<script>alert("x")</script>&', "bpm")]
            if c.index == 0
            else []
        )
        svg = chartsheet.SheetSvg(score, layout).build()
    finally:
        chartsheet._display_events = original
    assert "<script>" not in svg
    assert "&lt;script&gt;alert(&quot;x&quot;)&lt;/script&gt;&amp;" in svg


if __name__ == "__main__":
    for name, function in sorted(list(globals().items())):
        if name.startswith("test_") and callable(function):
            function()
            print(f"{name} passed")
    print("all chart tests passed")
