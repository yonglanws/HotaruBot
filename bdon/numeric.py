"""Bounded numeric coercion helpers for user and upstream data.

Python's int() accepts arbitrarily long decimal strings (and raises
ValueError past the interpreter digit limit), so untrusted chat arguments,
MasterData rows and upstream JSON must be length-checked before conversion.
"""

from __future__ import annotations

import json
import math
import re
from typing import Any

MAX_DECIMAL_DIGITS = 19
_INT64_MIN = -(2**63)
_INT64_MAX = 2**63 - 1
_DIGITS_RE = re.compile(r"[0-9]+")
_SIGNED_RE = re.compile(r"[+-]?[0-9]+")
_FLOAT_RE = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?")


def parse_digits(text: Any, *, max_digits: int = MAX_DECIMAL_DIGITS, signed: bool = False) -> int | None:
    """Parse an ASCII decimal integer with a digit-count bound; None on failure."""
    if not isinstance(text, str):
        return None
    value = text.strip()
    if not value:
        return None
    limit = max(1, int(max_digits)) + (1 if signed else 0)
    if len(value) > limit:
        return None
    pattern = _SIGNED_RE if signed else _DIGITS_RE
    if pattern.fullmatch(value) is None:
        return None
    try:
        return int(value)
    except (ValueError, TypeError):
        return None


def coerce_int(
    value: Any,
    default: int = 0,
    *,
    min_value: int | None = None,
    max_value: int | None = None,
) -> int:
    """Best-effort finite int64 coercion; malformed/overflowing values use default."""
    number: int | None
    if isinstance(value, bool):
        number = int(value)
    elif isinstance(value, int):
        number = value
    elif isinstance(value, float):
        if not math.isfinite(value):
            number = None
        else:
            try:
                number = int(value)
            except (OverflowError, ValueError):
                number = None
    elif isinstance(value, str):
        stripped = value.strip()
        if len(stripped) <= 20 and _SIGNED_RE.fullmatch(stripped) is not None:
            # Parse integer strings digit-by-digit: routing them through
            # float() loses precision above 2**53 and overflows int64.
            number = parse_digits(stripped, signed=True)
        elif len(stripped) <= 40 and _FLOAT_RE.fullmatch(stripped) is not None:
            try:
                number = int(float(stripped))
            except (OverflowError, ValueError):
                number = None
        else:
            number = None
    else:
        number = None
    if number is None or number < _INT64_MIN or number > _INT64_MAX:
        return default
    if min_value is not None and number < min_value:
        return default
    if max_value is not None and number > max_value:
        return default
    return number


def _reject_json_constant(_value: str) -> Any:
    raise ValueError("non-finite JSON number")


def _finite_json_float(value: str) -> float:
    number = float(value)
    if not math.isfinite(number):
        raise ValueError("non-finite JSON number")
    return number


def strict_json_loads(text: str) -> Any:
    """json.loads that rejects NaN/Infinity and overflowing float literals."""
    return json.loads(
        text,
        parse_constant=_reject_json_constant,
        parse_float=_finite_json_float,
    )


def bounded_text(value: Any, limit: int) -> str:
    """Return bounded display text for a scalar without stringifying containers.

    Containers and arbitrary objects are rejected before ``str()`` so a
    hostile mapping/list cannot allocate an unbounded string; 0/False stay
    meaningful scalars instead of being turned into an empty string.
    """
    limit = max(0, int(limit))
    if limit == 0 or value is None:
        return ""
    if isinstance(value, bool):
        text = "True" if value else "False"
    elif isinstance(value, str):
        text = value
    elif isinstance(value, int):
        # Avoid Python's int->str digit limit / huge allocation for values
        # far longer than the requested bound.
        if value != 0 and value.bit_length() > max(64, limit * 4):
            return ""
        text = str(value)
    elif isinstance(value, float):
        if not math.isfinite(value):
            return ""
        text = str(value)
    else:
        return ""
    text = text.strip()
    return text[:limit] if len(text) > limit else text


def coerce_float(value: Any, default: float = 0.0) -> float:
    """Best-effort finite float coercion for untrusted data."""
    number: float
    if isinstance(value, bool):
        number = float(value)
    elif isinstance(value, (int, float)):
        try:
            number = float(value)
        except (OverflowError, ValueError):
            return default
    elif isinstance(value, str):
        stripped = value.strip()
        if not stripped or len(stripped) > 40 or _FLOAT_RE.fullmatch(stripped) is None:
            return default
        try:
            number = float(stripped)
        except (OverflowError, ValueError):
            return default
    else:
        return default
    if not math.isfinite(number):
        return default
    return number
