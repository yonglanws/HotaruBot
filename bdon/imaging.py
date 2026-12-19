"""Shared limits for Pillow image decoding."""

from __future__ import annotations

from typing import Any

# 40M pixels is far above any game asset or screenshot this plugin handles,
# while keeping an attacker-supplied compressed image from expanding into
# hundreds of megabytes of RGB/RGBA buffers.
MAX_IMAGE_PIXELS = 40_000_000


def check_image_pixels(image: Any, limit: int = MAX_IMAGE_PIXELS) -> None:
    width, height = getattr(image, "size", (0, 0))
    try:
        pixels = int(width) * int(height)
    except (TypeError, ValueError):
        raise ValueError("invalid image dimensions") from None
    if pixels <= 0 or pixels > limit:
        raise ValueError(f"image dimensions exceed {limit} pixels")


def _manual_image_dimensions(data: bytes) -> tuple[int, int] | None:
    """Read common image dimensions from the header when Pillow is unavailable."""
    if not isinstance(data, (bytes, bytearray)):
        return None
    raw = bytes(data)
    if len(raw) >= 24 and raw[:8] == b"\x89PNG\r\n\x1a\n" and raw[12:16] == b"IHDR":
        width = int.from_bytes(raw[16:20], "big")
        height = int.from_bytes(raw[20:24], "big")
        return (width, height) if width > 0 and height > 0 else None
    if len(raw) >= 10 and raw[:6] in (b"GIF87a", b"GIF89a"):
        width = int.from_bytes(raw[6:8], "little")
        height = int.from_bytes(raw[8:10], "little")
        return (width, height) if width > 0 and height > 0 else None
    if len(raw) >= 30 and raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
        chunk = raw[12:16]
        if chunk == b"VP8X":
            width = 1 + int.from_bytes(raw[24:27], "little")
            height = 1 + int.from_bytes(raw[27:30], "little")
            return (width, height)
        if chunk == b"VP8L" and len(raw) >= 25 and raw[20] == 0x2F:
            bits = int.from_bytes(raw[21:25], "little")
            width = 1 + (bits & 0x3FFF)
            height = 1 + ((bits >> 14) & 0x3FFF)
            return (width, height)
        if chunk == b"VP8 " and len(raw) >= 30 and raw[23:26] == b"\x9d\x01\x2a":
            width = int.from_bytes(raw[26:28], "little") & 0x3FFF
            height = int.from_bytes(raw[28:30], "little") & 0x3FFF
            return (width, height) if width > 0 and height > 0 else None
        return None
    if len(raw) >= 4 and raw[:2] == b"\xff\xd8":
        index = 2
        size = len(raw)
        sof_markers = {
            0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7,
            0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF,
        }
        while index + 3 < size:
            if raw[index] != 0xFF:
                index += 1
                continue
            while index < size and raw[index] == 0xFF:
                index += 1
            if index >= size:
                break
            marker = raw[index]
            index += 1
            if marker in (0xD8, 0xD9) or 0xD0 <= marker <= 0xD7:
                continue
            if index + 2 > size:
                break
            segment = int.from_bytes(raw[index:index + 2], "big")
            if segment < 2 or index + segment > size:
                break
            if marker in sof_markers:
                if segment < 7 or index + 7 > size:
                    break
                height = int.from_bytes(raw[index + 3:index + 5], "big")
                width = int.from_bytes(raw[index + 5:index + 7], "big")
                return (width, height) if width > 0 and height > 0 else None
            if marker == 0xDA:
                break
            index += segment
    return None


def _manual_header_within_limit(data: bytes, limit: int) -> bool:
    dimensions = _manual_image_dimensions(data)
    if dimensions is None:
        return False
    width, height = dimensions
    return 0 < width * height <= max(0, int(limit))


def image_header_within_pixel_limit(data: bytes, limit: int = MAX_IMAGE_PIXELS) -> bool:
    """Reject oversized or unrecognised headers; fall back to manual parsing.

    When Pillow cannot be imported, common PNG/GIF/JPEG/WebP headers are still
    dimension-checked and anything that cannot be validated is rejected.
    """
    try:
        import io

        from PIL import Image
    except ImportError:
        return _manual_header_within_limit(data, limit)
    try:
        with Image.open(io.BytesIO(data)) as image:
            check_image_pixels(image, limit)
        return True
    except Exception as exc:  # noqa: BLE001 - any decode/header failure is unsafe
        if isinstance(exc, getattr(Image, "DecompressionBombError", ())):
            return False
        return False


def image_payload_is_safe(data: bytes, limit: int = MAX_IMAGE_PIXELS) -> bool:
    """Strict validation for downloaded raw images before persisting/encoding.

    Rejects oversized dimensions (including Pillow decompression bombs),
    truncated/corrupt payloads and unrecognised formats. Without Pillow the
    manual header check must accept the dimensions; unknown formats are
    rejected rather than trusted.
    """
    if not data or not image_header_within_pixel_limit(data, limit):
        return False
    try:
        import io

        from PIL import Image
    except ImportError:
        return _manual_header_within_limit(data, limit)
    try:
        with Image.open(io.BytesIO(data)) as image:
            check_image_pixels(image, limit)
            image.verify()
        return True
    except Exception as exc:  # noqa: BLE001 - any decode failure is unsafe
        if isinstance(exc, getattr(Image, "DecompressionBombError", ())):
            return False
        return False
