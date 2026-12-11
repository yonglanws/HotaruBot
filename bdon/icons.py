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
import re
import stat
import struct
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

from .constants import ATTRIBUTES, MEMBER_RARITIES, SUPPORT_RARITIES

ICON_DIR = Path(__file__).resolve().parents[1] / "res" / "icons"

# bdon.moe names its member-card rarity marks RarityIcon_<label> and its support
# (Snap) marks SP_CardRarityIcon_<label>; the "生日" member rarity ships as
# RarityIcon_BD and the special support rarity (10) ships as SP_CardRarityIcon_EX.
_BD_LABEL = "BD"
_EX_LABEL = "EX"
_RANK_RANGE = range(6)
_META_RANK_RE = re.compile(r"(?:^|\s|·)R([0-5])(?:\s|·|$)")

# Class prefix for the generated rules. The prefix keeps them from colliding
# with template classes.
CLASS_PREFIX = "bdon-ic-"


def _norm_kind(kind: str) -> str:
    return "support" if str(kind).strip().lower() == "support" else "card"


def _rarity_code(kind: str, label: str) -> str:
    norm = _norm_kind(kind)
    if norm == "support" and label == SUPPORT_RARITIES[10][0]:
        return _EX_LABEL
    if norm == "card" and label == MEMBER_RARITIES[20][0]:
        return _BD_LABEL
    return label


def _rarity_file(kind: str, label: str) -> str:
    code = _rarity_code(kind, label)
    if _norm_kind(kind) == "support":
        return f"SP_CardRarityIcon_{code}.png"
    return f"RarityIcon_{code}.png"


def _frame_file(kind: str, aspect: str, label: str) -> str | None:
    code = _rarity_code(kind, label)
    norm = _norm_kind(kind)
    if norm == "card":
        if aspect == "portrait":
            return f"FrameMemberThum_{code}.png"
        if aspect == "square":
            return f"FrameSquare_{code}.png"
    else:
        if aspect == "wide":
            return f"FrameSupportThum_{code}.png"
        if aspect == "square":
            return f"FrameSupportThum_1x1_{code}.png"
    return None


def _rank_file(kind: str, rank: int) -> str:
    prefix = "SupportCardRank" if _norm_kind(kind) == "support" else "CardRank"
    return f"{prefix}{rank}.png"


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
_FRAME_ASPECTS: dict[str, tuple[str, ...]] = {
    "card": ("portrait", "square"),
    "support": ("wide", "square"),
}
_RARITY_LOOKUP: dict[str, dict[str, int]] = {"card": {}, "support": {}}
for _kind, _table in (("card", MEMBER_RARITIES), ("support", SUPPORT_RARITIES)):
    for _value, (_label, _) in _table.items():
        _ICON_STEMS[f"{CLASS_PREFIX}rarity-{_kind}-{_value}"] = Path(
            _rarity_file(_kind, _label)
        ).stem
        _code = _rarity_code(_kind, _label)
        _RARITY_LOOKUP[_kind][str(_value)] = _value
        _RARITY_LOOKUP[_kind][_label.upper()] = _value
        _RARITY_LOOKUP[_kind][_code.upper()] = _value
        for _aspect in _FRAME_ASPECTS[_kind]:
            _fname = _frame_file(_kind, _aspect, _label)
            if _fname is not None:
                _ICON_STEMS[f"{CLASS_PREFIX}frame-{_kind}-{_aspect}-{_value}"] = Path(
                    _fname
                ).stem
    for _rank in _RANK_RANGE:
        _ICON_STEMS[f"{CLASS_PREFIX}rank-{_kind}-{_rank}"] = Path(
            _rank_file(_kind, _rank)
        ).stem

_ATTR_LOOKUP: dict[str, int] = {}
for _attr_id, (_cn_label, _en_label, _) in ATTRIBUTES.items():
    _ATTR_LOOKUP[str(_attr_id)] = _attr_id
    _ATTR_LOOKUP[_cn_label.lower()] = _attr_id
    _ATTR_LOOKUP[_en_label.lower()] = _attr_id

_RARITY_CLASS_RE = re.compile(rf"^{re.escape(CLASS_PREFIX)}rarity-(?:card|support)-(\d+)$")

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


@lru_cache(maxsize=128)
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


def _coerce_rarity(kind: str, rarity: int | str | None) -> int | None:
    if rarity is None or isinstance(rarity, bool):
        return None
    key = str(rarity).strip().upper()
    if not key:
        return None
    return _RARITY_LOOKUP[_norm_kind(kind)].get(key)


def rarity_icon(kind: str, rarity: int | str) -> str:
    """Data URI for one rarity mark; empty when the icon is not bundled."""
    norm = _norm_kind(kind)
    value = _coerce_rarity(norm, rarity)
    if value is None:
        return ""
    return _current_uri(f"{CLASS_PREFIX}rarity-{norm}-{value}")


def attribute_icon(card_type: int | str) -> str:
    """Data URI for one attribute icon; empty when the icon is not bundled."""
    if isinstance(card_type, bool):
        return ""
    value = _ATTR_LOOKUP.get(str(card_type).strip().lower())
    if value is None:
        return ""
    return _current_uri(f"{CLASS_PREFIX}attr-{value}")


def frame_icon(
    kind: Literal["card", "member", "support"] | str,
    aspect: Literal["portrait", "square", "wide"] | str,
    rarity: int | str,
) -> str:
    """Data URI for one card frame PNG; empty when the frame is not bundled."""
    norm = _norm_kind(kind)
    norm_aspect = str(aspect).strip().lower()
    if norm_aspect not in _FRAME_ASPECTS[norm]:
        return ""
    value = _coerce_rarity(norm, rarity)
    if value is None:
        return ""
    return _current_uri(f"{CLASS_PREFIX}frame-{norm}-{norm_aspect}-{value}")


def rank_icon(
    kind: Literal["card", "member", "support"] | str,
    rank: int | str | None,
) -> str:
    """Data URI for one CardRank0..5 / SupportCardRank0..5 mark."""
    if rank is None or isinstance(rank, bool):
        return ""
    try:
        value = int(rank)
    except (TypeError, ValueError):
        return ""
    if value not in _RANK_RANGE:
        return ""
    norm = _norm_kind(kind)
    return _current_uri(f"{CLASS_PREFIX}rank-{norm}-{value}")


def resolve_frame_icon(
    kind: str,
    aspect: str,
    *,
    frame: str = "",
    rarity: Any = None,
    rarity_label: str = "",
    rarity_icon_uri: str = "",
) -> str:
    """Resolve a frame icon from an explicit URI, rarity value, label, or rarity IconURI."""
    if frame:
        return frame
    norm = _norm_kind(kind)
    for candidate in (rarity, rarity_label):
        if candidate is not None and candidate != "":
            resolved = frame_icon(norm, aspect, candidate)
            if resolved:
                return resolved
    if rarity_icon_uri:
        cls = icon_class(rarity_icon_uri)
        match = _RARITY_CLASS_RE.match(cls)
        if match:
            return frame_icon(norm, aspect, int(match.group(1)))
    return ""


def resolve_rank_icon(
    kind: str,
    *,
    rank_uri: str = "",
    rank: Any = None,
    meta: str = "",
) -> str:
    """Resolve a rank icon from an explicit URI, integer rank, or 'R5' meta text."""
    if rank_uri:
        return rank_uri
    if rank is not None and rank != "":
        resolved = rank_icon(kind, rank)
        if resolved:
            return resolved
    if meta:
        match = _META_RANK_RE.search(str(meta))
        if match:
            return rank_icon(kind, int(match.group(1)))
    return ""


def resolve_attribute_icon(attr: Any = None, attr_icon_uri: str = "") -> str:
    """Resolve an attribute icon from an explicit URI, id, or label."""
    if attr_icon_uri:
        return attr_icon_uri
    if attr is None or attr == "":
        return ""
    return attribute_icon(attr)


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
        for aspect in _FRAME_ASPECTS[kind]:
            for rarity in table:
                result[f"frame/{kind}/{aspect}/{rarity}"] = bool(
                    frame_icon(kind, aspect, rarity)
                )
        for rank in _RANK_RANGE:
            result[f"rank/{kind}/{rank}"] = bool(rank_icon(kind, rank))
    for card_type in ATTRIBUTES:
        result[f"attr/{card_type}"] = bool(attribute_icon(card_type))
    return result
