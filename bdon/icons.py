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
import hashlib
import stat
import struct
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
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


class IconURI(str):
    """Data URI carrying its stable CSS identity across MasterData snapshots."""

    def __new__(cls, uri: str, css_class: str) -> IconURI:
        icon = super().__new__(cls, uri)
        icon.css_class = css_class
        return icon

    def __getnewargs__(self) -> tuple[str, str]:
        return str(self), self.css_class


@dataclass(frozen=True)
class IconSnapshot:
    by_class: dict[str, tuple[IconURI, float]]
    by_uri: dict[str, str]
    version: str


_ICON_SNAPSHOT: ContextVar[IconSnapshot | None] = ContextVar(
    "bdon_icon_snapshot", default=None
)
_ICON_STEMS = {
    f"{CLASS_PREFIX}attr-{value}": Path(_attribute_file(label)).stem
    for value, (_, label, _) in ATTRIBUTES.items()
}
for _kind, _table in (("card", MEMBER_RARITIES), ("support", SUPPORT_RARITIES)):
    for _value, (_label, _) in _table.items():
        # 特殊 support cards have no correct mark of their own.
        if _kind != "support" or _value != 10:
            _ICON_STEMS[f"{CLASS_PREFIX}rarity-{_kind}-{_value}"] = Path(
                _rarity_file(_kind, _label)
            ).stem

_IconSource = tuple[Path, int, int, int, int]


def _icon_source(stem: str) -> _IconSource | None:
    for suffix in (".webp", ".png"):
        candidate = ICON_DIR / f"{stem}{suffix}"
        try:
            info = candidate.stat()
        except OSError:
            continue
        if stat.S_ISREG(info.st_mode) and info.st_size:
            return (
                candidate,
                info.st_size,
                info.st_mtime_ns,
                info.st_ctime_ns,
                info.st_ino,
            )
    return None


@lru_cache(maxsize=32)
def _read_icon(css_class: str, source: _IconSource) -> tuple[IconURI, float] | None:
    path = source[0]
    try:
        payload = path.read_bytes()
    except OSError:
        return None
    if not payload:
        return None
    mime = "image/webp" if path.suffix == ".webp" else "image/png"
    encoded = base64.b64encode(payload).decode("ascii")
    return IconURI(f"data:{mime};base64,{encoded}", css_class), _png_ratio(payload)


def _current_uri(css_class: str) -> str:
    snapshot = _ICON_SNAPSHOT.get()
    if snapshot is not None:
        entry = snapshot.by_class.get(css_class)
    else:
        stem = _ICON_STEMS.get(css_class)
        source = _icon_source(stem) if stem else None
        entry = _read_icon(css_class, source) if source else None
    return entry[0] if entry else ""


def rarity_icon(kind: str, rarity: int) -> str:
    """Data URI for one rarity mark; empty when the icon is not bundled."""
    return _current_uri(f"{CLASS_PREFIX}rarity-{kind}-{rarity}")


def attribute_icon(card_type: int) -> str:
    """Data URI for one attribute icon; empty when the icon is not bundled."""
    return _current_uri(f"{CLASS_PREFIX}attr-{card_type}")


@lru_cache(maxsize=2)
def _build_snapshot(sources: tuple[tuple[str, _IconSource], ...]) -> IconSnapshot:
    by_class: dict[str, tuple[IconURI, float]] = {}
    by_uri: dict[str, str] = {}
    version = hashlib.blake2b(digest_size=16)
    for css_class, source in sources:
        entry = _read_icon(css_class, source)
        if entry is not None:
            by_class[css_class] = entry
            uri, _ = entry
            by_uri.setdefault(uri, css_class)
            version.update(
                css_class.encode("ascii") + b"\0" + uri.encode("ascii") + b"\0"
            )
    return IconSnapshot(by_class, by_uri, version.hexdigest())


def icon_snapshot() -> IconSnapshot:
    snapshot = _ICON_SNAPSHOT.get()
    if snapshot is not None:
        return snapshot
    return _build_snapshot(
        tuple(
            (css_class, source)
            for css_class, stem in _ICON_STEMS.items()
            if (source := _icon_source(stem)) is not None
        )
    )


@contextmanager
def use_icon_snapshot(snapshot: IconSnapshot) -> Iterator[None]:
    token = _ICON_SNAPSHOT.set(snapshot)
    try:
        yield
    finally:
        _ICON_SNAPSHOT.reset(token)


def icon_class(uri: str) -> str:
    """CSS class for an icon data URI; empty when the URI is not a bundled icon."""
    if isinstance(uri, IconURI):
        # An already-built view can still carry the old URI after an asset
        # update. Resolve its current bytes by role, not by the stale URI.
        return uri.css_class
    return icon_snapshot().by_uri.get(uri, "") if uri else ""


def _rule(selectors: str, uri: str, ratio: float) -> str:
    return (
        f"{selectors}{{background-image:url({uri});"
        f"background-size:contain;background-repeat:no-repeat;"
        f"background-position:center;aspect-ratio:{ratio:.4f}}}"
    )


def icon_css_for(classes: Iterable[str]) -> str:
    """Rules for just the named classes; unknown names are skipped."""
    table = icon_snapshot().by_class
    grouped: dict[tuple[str, float], list[str]] = {}
    for css_class in sorted(set(classes)):
        entry = table.get(css_class)
        if entry is not None:
            grouped.setdefault(entry, []).append(f".{css_class}")
    return "".join(
        _rule(",".join(selectors), *entry) for entry, selectors in grouped.items()
    )


def icon_css() -> str:
    """One rule per distinct payload, with the icon's intrinsic aspect ratio."""
    snapshot = icon_snapshot()
    with use_icon_snapshot(snapshot):
        return icon_css_for(snapshot.by_class)


def clear_cache() -> None:
    """Clear cached icon data URIs on plugin unload/reload."""
    _read_icon.cache_clear()
    _build_snapshot.cache_clear()


def available_icons() -> dict[str, bool]:
    """Which bundled icons resolved, for diagnostics and tests."""
    result: dict[str, bool] = {}
    for kind, table in (("card", MEMBER_RARITIES), ("support", SUPPORT_RARITIES)):
        for rarity in table:
            result[f"{kind}/{rarity}"] = bool(rarity_icon(kind, rarity))
    for card_type in ATTRIBUTES:
        result[f"attr/{card_type}"] = bool(attribute_icon(card_type))
    return result
