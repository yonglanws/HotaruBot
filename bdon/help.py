"""Per-command help text and structured help-page data, driven by bdon/commands.py.

``帮助`` renders the full guide as an image; ``<指令> help`` answers in plain
text so it works in any chat client and is cheap to read. Every command kind
has an entry here — the test suite asserts that, so a new kind cannot ship
without help.
"""

from __future__ import annotations

from typing import Any

from .commands import (
    COMMAND_ALIASES,
    EVENT_SELECTORS_HELP,
    KIND_COMMANDS,
    KIND_LABELS,
    build_help_groups,
    build_help_text_map,
)

# Words that ask for a command's own help instead of running it.
HELP_ARGS: frozenset[str] = frozenset(
    {"help", "-h", "-help", "--help", "?", "？", "帮助", "說明", "说明"}
)

RANKING_SYNC_USAGE = (
    "用法：同步榜线活动（全部区服）；jp 同步榜线活动（只同步日服）。\n"
    "区服写在指令前，不接受其他参数。"
)

# kind -> help body. {prefix} is replaced with the region prefix in use.
HELP_TEXT: dict[str, str] = build_help_text_map()

# Kinds that exist as commands but have no help entry. Empty on purpose: every
# kind must be documented. The test suite fails if this is non-empty without a
# matching HELP_TEXT entry.
HELP_EXEMPT: frozenset[str] = frozenset()


def is_help_arg(args: str) -> bool:
    """True when the argument asks for this command's help."""
    return (args or "").strip().lower() in HELP_ARGS


def help_text(kind: str, prefix: str = "") -> str | None:
    """The help body for ``kind``, or None when it has none."""
    body = HELP_TEXT.get(kind)
    if body is None:
        return None
    return body.replace("{prefix}", prefix)


def help_groups(prefix: str = "") -> list[dict[str, Any]]:
    """Structured help groups for rendering ``help.html``."""
    return build_help_groups(prefix=prefix)


def kinds_without_help() -> list[str]:
    """Command kinds that neither have help nor an explicit exemption."""
    kinds = set(COMMAND_ALIASES.values())
    return sorted(kinds - set(HELP_TEXT) - HELP_EXEMPT)


def kind_command(kind: str) -> str:
    """The canonical command word for a kind, for messages and tests."""
    return KIND_COMMANDS.get(kind, KIND_LABELS.get(kind, kind))
