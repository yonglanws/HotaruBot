"""Regression tests for the sixth audit round (templates, timestamps, hints)."""

from __future__ import annotations

import importlib
import types
from pathlib import Path

from test_commands import _ensure_astrbot_stubs

_ensure_astrbot_stubs()

ROOT = Path(__file__).resolve().parents[1]
profile_mod = importlib.import_module("astrbot_plugin_bdon.bdon.profile")
render_mod = importlib.import_module("astrbot_plugin_bdon.bdon.render")


def test_format_timestamp_handles_out_of_range_values() -> None:
    assert profile_mod.format_timestamp(10**15) == "—"
    assert profile_mod.format_timestamp(10**15, "Asia/Shanghai") == "—"
    assert profile_mod.format_timestamp(-1, "UTC") == "—"
    assert profile_mod.format_timestamp(0, "UTC") == "—"
    assert profile_mod.format_timestamp(1_800_000_000, "UTC") != "—"


def test_event_detail_story_hints_include_region_prefix() -> None:
    env = render_mod.build_environment(ROOT / "bdon" / "templates")
    episode = types.SimpleNamespace(
        banner_url="",
        banner_fallback="",
        title="第一话",
        kind="main",
        episode_number=1,
        event_point=0,
        adv_id=10001,
    )
    event = types.SimpleNamespace(
        id=7,
        name="测试活动",
        background_url="",
        background_fallback="",
        status="ongoing",
        status_label="进行中",
        days_label="剩余 3 天",
        logo_url="",
        logo_fallback="",
        type_label="活动",
        period_label="12/10 ~ 12/20",
        item_name="",
        start_at="2026-12-10",
        end_at="2026-12-20",
        display_end_label="",
        display_end_at="",
        item_icon="",
        ranking_flags=[],
        story_name="",
        story_text="",
        song=None,
        member_bonuses=[],
        support_bonuses=[],
        rule_bonuses=[],
        related_gachas=[],
        story_episodes=[episode],
        missions=[],
        point_rewards=[],
        loop_label="",
    )
    template = env.get_template("event_detail.html")
    base = dict(
        region=types.SimpleNamespace(label="日服"),
        page_title="活动详情",
        page_width=600,
        accent="#3388BB",
        event=event,
    )
    prefixed = template.render(region_prefix="jp ", **base)
    assert "发送「jp 剧情总结 7」查看 AI 剧情总结" in prefixed
    assert "单话可发送「jp 剧情总结 #10001」" in prefixed
    unprefixed = template.render(region_prefix="", **base)
    assert "发送「剧情总结 7」查看 AI 剧情总结" in unprefixed
