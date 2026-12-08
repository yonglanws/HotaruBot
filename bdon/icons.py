"""Rarity and attribute icons published by bdon.moe.

The site overlays these on every card thumbnail: a neon rarity mark in the
corner and a coloured attribute icon next to the card type. They are small
transparent PNGs, so the renderer embeds them as data URIs — the t2i service
renders a detached document and cannot fetch them from the plugin directory.

A list page repeats the same few icons once per row. Inlining the full base64
payload every time made the icons ~92% of a 20-card page, so the templates now
ask for a CSS class instead: :func:`icon_css` emits one rule per icon (payload
included once) and the markup only carries the class name. Templates that hold
an icon URI they cannot map keep the plain ``<img>`` fallback.
"""

from __future__ import annotations

import base64
import struct
from collections.abc import Iterable
from functools import lru_cache
from pathlib import Path

from .constants import ATTRIBUTES, MEMBER_RARITIES, SUPPORT_RARITIES

ICON_DIR = Path(__file__).resolve().parents[1] / "res" / "icons"

# bdon.moe names its member-card rarity marks RarityIcon_<label> and its support
# (Snap) marks SP_CardRarityIcon_<label>; the "生日" member rarity is the odd one
# out and ships as RarityIcon_BD.
_BD_LABEL = "BD"

# Class prefix for the generated rules. The prefix keeps them from colliding
# with template classes.
CLASS_PREFIX = "bdon-ic-"


def _rarity_file(kind: str, label: str) -> str:
    if kind == "support":
        return f"SP_CardRarityIcon_{label}.png"
    if label == MEMBER_RARITIES[20][0]:
        return f"RarityIcon_{_BD_LABEL}.png"
    return f"RarityIcon_{label}.png"


def _attribute_file(label: str) -> str:
    return f"CardType-{label}.png"


def _png_ratio(payload: bytes) -> float:
    """Width / height of a PNG or WebP image. 1.0 when unreadable."""
    if len(payload) >= 24 and payload[:8] == b"\x89PNG\r\n\x1a\n":
        width, height = struct.unpack(">II", payload[16:24])
        if width > 0 and height > 0:
            return width / height
    if len(payload) >= 30 and payload[:4] == b"RIFF" and payload[8:12] == b"WEBP":
        # VP8X (extended) keeps canvas size at byte 24; VP8/VP8L differ, so fall
        # back to 1.0 rather than guessing.
        if payload[12:16] == b"VP8X":
            width = int.from_bytes(payload[24:27], "little") + 1
            height = int.from_bytes(payload[27:30], "little") + 1
            if width > 0 and height > 0:
                return width / height
    return 1.0


def _icon_path(stem: str) -> Path | None:
    """Prefers the WebP build (``tests/build_icons.py``); falls back to PNG."""
    for suffix in (".webp", ".png"):
        candidate = ICON_DIR / f"{stem}{suffix}"
        if candidate.is_file():
            return candidate
    return None


@lru_cache(maxsize=32)
def _read_icon(path: str) -> tuple[str, float]:
    """``(data URI, width/height)`` for one icon file; empty URI when missing."""
    try:
        payload = Path(path).read_bytes()
    except OSError:
        return "", 1.0
    mime = "image/webp" if path.lower().endswith(".webp") else "image/png"
    encoded = base64.b64encode(payload).decode("ascii")
    return f"data:{mime};base64,{encoded}", _png_ratio(payload)


@lru_cache(maxsize=32)
def _data_uri(path: str) -> str:
    """Reads one icon as a ``data:image/png;base64,...`` URI (cached)."""
    return _read_icon(path)[0]


def rarity_icon(kind: str, rarity: int) -> str:
    """Data URI for one rarity mark; empty when the icon is not bundled."""
    return _icon_entry(f"rarity-{kind}-{rarity}", kind, rarity)[1]


def attribute_icon(card_type: int) -> str:
    """Data URI for one attribute icon; empty when the icon is not bundled."""
    return _icon_entry(f"attr-{card_type}", "attr", card_type)[1]


def _icon_entry(key: str, group: str, value: int) -> tuple[str, str, float]:
    """``(css class, data URI, ratio)`` for one icon; class/URI empty if absent."""
    if group == "attr":
        entry = ATTRIBUTES.get(value)
        path = _icon_path(_attribute_file(entry[1]).removesuffix(".png")) if entry else None
    else:
        table = MEMBER_RARITIES if group == "card" else SUPPORT_RARITIES
        entry = table.get(value)
        # 特殊 cards have no mark of their own; the published file is a plain R,
        # which mislabels them, so they get no corner mark at all.
        if not entry or (group == "support" and value == 10):
            return "", "", 1.0
        path = _icon_path(_rarity_file(group, entry[0]).removesuffix(".png"))
    if path is None:
        return "", "", 1.0
    uri, ratio = _read_icon(str(path))
    if not uri:
        return "", "", 1.0
    return f"{CLASS_PREFIX}{key}", uri, ratio


@lru_cache(maxsize=1)
def _icon_table() -> tuple[dict[str, tuple[str, float]], dict[str, str]]:
    """``(class -> (uri, ratio), uri -> class)`` for every bundled icon."""
    by_class: dict[str, tuple[str, float]] = {}
    by_uri: dict[str, str] = {}
    keys: list[tuple[str, str, int]] = [(f"attr-{t}", "attr", t) for t in ATTRIBUTES]
    keys += [(f"rarity-card-{r}", "card", r) for r in MEMBER_RARITIES]
    keys += [(f"rarity-support-{r}", "support", r) for r in SUPPORT_RARITIES]
    for key, group, value in keys:
        cls, uri, ratio = _icon_entry(key, group, value)
        if not cls:
            continue
        by_class[cls] = (uri, ratio)
        # Two entries can share one file; the first class wins for both.
        by_uri.setdefault(uri, cls)
    return by_class, by_uri


def icon_class(uri: str) -> str:
    """CSS class for an icon data URI; empty when the URI is not a bundled icon."""
    if not uri:
        return ""
    return _icon_table()[1].get(uri, "")


def _rule(cls: str, uri: str, ratio: float) -> str:
    return (
        f".{cls}{{background-image:url({uri});"
        f"background-size:contain;background-repeat:no-repeat;"
        f"background-position:center;aspect-ratio:{ratio:.4f}}}"
    )


def icon_css_for(classes: Iterable[str]) -> str:
    """Rules for just the named classes; unknown names are skipped.

    A page normally uses two or three of the twelve icons, so emitting only
    what the markup references keeps the style block small.
    """
    table = _icon_table()[0]
    rules = []
    for cls in sorted(set(classes)):
        entry = table.get(cls)
        if entry is not None:
            rules.append(_rule(cls, *entry))
    return "".join(rules)


def icon_css() -> str:
    """One rule per icon, so each payload appears exactly once per page.

    ``aspect-ratio`` keeps ``width:auto`` elements (the rarity corner marks)
    at the icon's real proportions, which a background image cannot do on its
    own.
    """
    return icon_css_for(_icon_table()[0])


def clear_cache() -> None:
    """Clear cached icon data URIs on plugin unload/reload."""
    _data_uri.cache_clear()
    _read_icon.cache_clear()
    _icon_table.cache_clear()


def available_icons() -> dict[str, bool]:
    """Which bundled icons resolved, for diagnostics and tests."""
    result: dict[str, bool] = {}
    for kind, table in (("card", MEMBER_RARITIES), ("support", SUPPORT_RARITIES)):
        for rarity in table:
            result[f"{kind}/{rarity}"] = bool(rarity_icon(kind, rarity))
    for card_type in ATTRIBUTES:
        result[f"attr/{card_type}"] = bool(attribute_icon(card_type))
    return result
