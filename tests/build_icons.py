"""Regenerates res/icons/*.webp from the bundled PNG sources.

The icons are inlined into every rendered page (as CSS ``background-image``
data URIs), so their size is paid on every render. WebP at q95 with full alpha
quality is visually identical at the 17-46 px sizes the templates use and is
about half the bytes; ``bdon/icons.py`` prefers the ``.webp`` file when present.

Usage (from the plugin directory):

    python tests/build_icons.py
"""

from __future__ import annotations

import sys
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
ICON_DIR = ROOT / "res" / "icons"

# Icons are downscaled to well under 50 px on the page, so a high-quality lossy
# encode is indistinguishable from the PNG source while halving the payload.
QUALITY = 95
ALPHA_QUALITY = 100


def main() -> int:
    sources = sorted(ICON_DIR.glob("*.png"))
    if not sources:
        print(f"no PNG icons under {ICON_DIR}", file=sys.stderr)
        return 1
    total_png = 0
    total_webp = 0
    for source in sources:
        target = source.with_suffix(".webp")
        with Image.open(source) as image:
            image.convert("RGBA").save(
                target,
                "WEBP",
                quality=QUALITY,
                alpha_quality=ALPHA_QUALITY,
                method=6,
            )
        total_png += source.stat().st_size
        total_webp += target.stat().st_size
        print(
            f"{source.name:28} {source.stat().st_size:6} -> "
            f"{target.name:28} {target.stat().st_size:6}"
        )
    saved = total_png - total_webp
    print(f"total {total_png} -> {total_webp} bytes ({saved} saved)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
