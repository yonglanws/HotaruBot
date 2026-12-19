"""Rebuilds the Noto Sans SC subset embedded into rendered pages.

The t2i service renders a detached HTML document, so the plugin cannot point it
at a font file on disk; the font has to travel inside the page. Shipping the
full 17 MB variable face would bloat every render request, so this script keeps
only the glyphs the plugin can actually display:

* every literal character in the Jinja2 templates,
* command registry text supplied to the quick and complete help pages,
* every string that can reach a page from masterdata (titles, names, skill text),
* the character alias table,
* the punctuation, symbols and full-width forms the UI draws itself.

The source is the Noto Sans SC variable font (wght 100-900), which is the face
the original profile-card mockup rendered with. Keep the ``wght`` axis and the
``gvar`` table so 600-800 weights stay true instead of synthetic.

Usage (from the plugin directory):
    python tests/build_font.py
    python tests/build_font.py --region jp          # deployment-specific subset
    python tests/build_font.py --region jp --static-weight 400
    python tests/build_font.py --out-dir /tmp/fonts # measure without committing

``--region`` restricts the masterdata sweep to that server (``tw`` reads
``hk-tw-mo``) and writes ``noto-subset.<region>.b64.txt``, which
``PageRenderer.font_face_for`` prefers for pages of that region. ``--static-weight``
instantiates a single weight (drops ``gvar``); it is smaller but makes 600-800
headings synthetic, so the shipped default stays variable. The separate
``noto-ai.b64.txt`` (story summary pages only) always adds the GB2312 common
character set and defaults to static weight 400 so it fits the 2 MiB render
request budget without fontTools on production hosts.

The source is looked up in ``$NOTO_SANS_SC``, ``res/NotoSansSC-VF.ttf``, the
Windows font directory, and the usual Linux font directories. Download it from
https://github.com/notofonts/noto-cjk (Sans/Variable/TTF/Subset) if missing.

Writes res/noto-subset.woff2 and res/noto-subset.b64.txt (or the regional /
static variants described above).
"""

from __future__ import annotations

import argparse
import ast
import base64
import json
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from bdon.help import help_groups

DEFAULT_OUT_DIR = ROOT / "res"

SOURCE_CANDIDATES = [
    Path(os.environ.get("NOTO_SANS_SC", "")) if os.environ.get("NOTO_SANS_SC") else None,
    ROOT / "res" / "NotoSansSC-VF.ttf",
    Path("C:/Windows/Fonts/NotoSansSC-VF.ttf"),
    Path.home() / ".fonts" / "NotoSansSC-VF.ttf",
    Path("/usr/share/fonts/truetype/noto/NotoSansSC-VF.ttf"),
    Path("/usr/share/fonts/opentype/noto/NotoSansSC-VF.ttf"),
    Path("/usr/local/share/fonts/NotoSansSC-VF.ttf"),
]

TEMPLATE_DIR = ROOT / "bdon" / "templates"
ALIAS_FILE = ROOT / "res" / "character_aliases.json"
# render_samples.py caches masterdata here; the live plugin uses AstrBot's data
# directory, but both carry the same set of localised strings.
MASTERDATA_DIRS = [
    ROOT / "tests" / ".data" / "masterdata",
    ROOT / "data" / "masterdata",
]

# Public region key -> directory name under the masterdata roots.
REGION_DIRS = {"tw": "hk-tw-mo", "jp": "jp", "kr": "kr", "en": "en"}

# Characters the UI renders itself: digits, latin, ASCII punctuation, the
# symbol glyphs the templates and CSS use, and the CJK/kana/hangul blocks a
# future data update may introduce. Omitting a block here only means a future
# masterdata row falls back to the generic sans font until this is rerun.
BASE_CHARACTERS = (
    "0123456789"
    "abcdefghijklmnopqrstuvwxyz"
    "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    " .,:;!?'\"()[]{}/\\|-_=+*&%$#@~`^<>"
    "★☆♪♫♬♯✦✧✶✷▣▤◆◈◉○◎●※☰⌖↺⇄→←↑↓❖⚠✓✗•·…–—−×÷≤≥"
    "†‡§¶©®™°±āīūēō‘’“”"
)


def _walk(value: object, into: set[str]) -> None:
    if isinstance(value, str):
        into.update(value)
    elif isinstance(value, dict):
        for item in value.values():
            _walk(item, into)
    elif isinstance(value, list):
        for item in value:
            _walk(item, into)


def _collect_python_strings(into: set[str]) -> None:
    """Adds every string literal from user-facing plugin modules.

    Help specs, constants, prompt builders and main.py messages all carry
    display text that never appears in a template; missing a glyph renders it
    as tofu in the detached t2i page.
    """
    sources = [ROOT / "main.py", *sorted((ROOT / "bdon").rglob("*.py"))]
    for path in sources:
        if not path.is_file():
            continue
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except (OSError, SyntaxError, ValueError):
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                into.update(node.value)


def collect_characters(regions: list[str] | None = None) -> set[str]:
    characters: set[str] = set(BASE_CHARACTERS)
    for full in (False, True):
        _walk(help_groups(full=full), characters)
    _collect_python_strings(characters)

    for template in TEMPLATE_DIR.glob("*.html"):
        source = template.read_text(encoding="utf-8")
        # Keep Jinja expressions too: they can contain display literals such as
        # labels in conditionals, and their ASCII syntax is already covered.
        characters.update(source)

    if ALIAS_FILE.is_file():
        characters.update(ALIAS_FILE.read_text(encoding="utf-8"))

    wanted = {REGION_DIRS.get(region, region) for region in regions or []}
    for directory in MASTERDATA_DIRS:
        if not directory.is_dir():
            continue
        for path in directory.rglob("*.json"):
            if wanted and path.relative_to(directory).parts[0] not in wanted:
                continue
            try:
                payload = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            _walk(payload, characters)

    # Any character a game string could still introduce that the sweep above
    # missed: the common CJK punctuation and kana ranges stay in the subset.
    characters.update(chr(code) for code in range(0x3000, 0x303F))
    characters.update(chr(code) for code in range(0x3040, 0x30FF))
    characters.update(chr(code) for code in range(0xFF00, 0xFF5F))
    return characters


def ai_common_characters() -> set[str]:
    """Common Simplified Chinese characters not derivable from local fixtures.

    Story summaries contain model-generated text. Their page uses a separate
    ``noto-ai.b64.txt`` face that layers the full GB2312 character set over
    the normal template/masterdata subset, so uncommon words such as 暧昧 /
    踉跄 do not render as tofu while regular pages keep the compact subset.
    """
    characters: set[str] = set()
    for first in range(0xA1, 0xF8):
        for second in range(0xA1, 0xFF):
            try:
                character = bytes((first, second)).decode("gb2312")
            except UnicodeDecodeError:
                continue
            if len(character) == 1:
                characters.add(character)
    return characters


def collect_ai_characters() -> set[str]:
    return collect_characters() | ai_common_characters()


def find_source_font() -> Path | None:
    for candidate in SOURCE_CANDIDATES:
        if candidate is not None and candidate.is_file():
            return candidate
    return None


def _output_paths(out_dir: Path, regions: list[str] | None, static_weight: int | None) -> tuple[Path, Path]:
    if regions and len(regions) == 1:
        stem = f"noto-subset.{regions[0]}"
    elif regions:
        stem = "noto-subset." + "-".join(regions)
    elif static_weight is not None:
        stem = f"noto-subset.static{static_weight}"
    else:
        stem = "noto-subset"
    return out_dir / f"{stem}.woff2", out_dir / f"{stem}.b64.txt"


def build(
    source: Path,
    out_dir: Path = DEFAULT_OUT_DIR,
    regions: list[str] | None = None,
    static_weight: int | None = None,
    *,
    characters: set[str] | None = None,
    stem: str | None = None,
) -> tuple[int, int, Path]:
    from fontTools import subset
    from fontTools.subset import Options, Subsetter

    if characters is None:
        characters = collect_characters(regions)
    text = "".join(sorted(characters))

    options = Options()
    options.layout_features = ["*"]
    options.name_IDs = ["*"]
    options.notdef_outline = True
    options.recalc_bounds = True
    options.recalc_timestamp = False
    options.drop_tables = ["DSIG"]

    font = subset.load_font(str(source), options)
    subsetter = Subsetter(options=options)
    subsetter.populate(text=text)
    subsetter.subset(font)
    if static_weight is not None:
        # Drop the variable axis: the browser synthesises bold instead of using
        # the real 600-800 instances. Smaller, but visually a downgrade.
        from fontTools.varLib.instancer import instantiateVariableFont

        font = instantiateVariableFont(font, {"wght": int(static_weight)})
    # ``subset.save_font`` ignores the flavor set on the TTFont, so save the
    # WOFF2 (Brotli) directly: it is ~2.3x smaller than the raw TTF subset.
    font.flavor = "woff2"
    out_dir.mkdir(parents=True, exist_ok=True)
    if stem is not None:
        output_font, output_b64 = out_dir / f"{stem}.woff2", out_dir / f"{stem}.b64.txt"
    else:
        output_font, output_b64 = _output_paths(out_dir, regions, static_weight)
    font.save(str(output_font))

    encoded = base64.b64encode(output_font.read_bytes()).decode("ascii")
    output_b64.write_text(encoded, encoding="ascii")
    return len(text), len(encoded), output_font


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--region",
        action="append",
        choices=sorted(REGION_DIRS),
        help="restrict masterdata to this server; repeat for several",
    )
    parser.add_argument(
        "--static-weight",
        type=int,
        help="instantiate a single weight (drops the variable axis)",
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=DEFAULT_OUT_DIR,
        help="output directory (default: res/)",
    )
    args = parser.parse_args()
    source = find_source_font()
    if source is None:
        print(
            "missing Noto Sans SC variable font; set NOTO_SANS_SC or put "
            f"NotoSansSC-VF.ttf in {ROOT / 'res'}",
            file=sys.stderr,
        )
        return 1
    glyphs, encoded, output = build(
        source,
        out_dir=args.out_dir,
        regions=args.region,
        static_weight=args.static_weight,
    )
    print(f"source: {source}")
    print(f"{glyphs} characters -> {output.name} ({output.stat().st_size:,} bytes)")
    print(f"base64 payload: {encoded:,} chars (~{encoded // 1024} KB per render)")
    # The AI page uses a static 400 face so the full GB2312 common set stays
    # under the 2 MiB render request budget; browsers synthesize heavier
    # weights for the few heading elements while body text stays true.
    ai_weight = args.static_weight if args.static_weight is not None else 400
    ai_glyphs, ai_encoded, ai_output = build(
        source,
        out_dir=args.out_dir,
        characters=collect_ai_characters(),
        static_weight=ai_weight,
        stem="noto-ai",
    )
    print(
        f"{ai_glyphs} AI characters -> {ai_output.name} "
        f"({ai_output.stat().st_size:,} bytes)"
    )
    print(f"AI base64 payload: {ai_encoded:,} chars (~{ai_encoded // 1024} KB per story summary render)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
