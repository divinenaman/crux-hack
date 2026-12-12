"""Background fill — the ONLY job the image model gets.

The transparent layout reference (real pieces — assets, logos, text, and shapes
in their final positions and colours) goes to the image model. The prompt describes
the background scene to paint around those pieces. The
returned image is the finished background: the real pieces are pasted on top
in code at their recorded positions (canvas size == image size). Nothing to
strip, nothing to measure.
"""
from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from .. import config, llm
from ..brief.placements import _intent_hex, is_dark
from ..layout.canvas import DEFAULT_TEXT_COLOR
from ..models import Brief

_BG_FORBID = (
    "ABSOLUTE RULE — NO TEXT OF ANY KIND: zero letters, zero digits, zero words, zero brand names, "
    "zero logos, zero watermarks, zero signatures, zero UI labels, zero captions — not even one "
    "character anywhere in the image. The real copy is composited on top in code; any text you "
    "paint will collide with it and ruin the ad. Render ONLY pure visual scene — people, objects, "
    "textures, light, colour, abstract shapes. Never draw any brand's mascot or trademarked "
    "character (the real brand artwork is placed separately); invent generic people and objects. "
    "Leave out anything that normally carries writing — signs, shop fronts, carts, posters, book "
    "covers, screens, jerseys, plates — and never scatter letter- or symbol-shaped confetti."
)


def _size_str(ratio: str) -> str:
    from .. import config

    base = {"1:1": (1024, 1024), "4:5": (1024, 1280), "9:16": (1024, 1536), "16:9": (1536, 1024)}.get(ratio or "1:1", (1024, 1024))
    s = config._res_scale()
    w, h = round(base[0] * s / 16) * 16, round(base[1] * s / 16) * 16
    return f"{w}x{h}"


FIELDMAP_BASE = "#D9D9D9"  # neutral open area: the model paints the scene here


def field_map(brief: Brief, out_path: Path | str, brand_id: str = "") -> str:
    """Opaque reference for a single-reference painter: a neutral grey base
    (paint the scene here), each bg field as a flat block in its colour (keep
    it calm), and the placed ARTWORK (illustrations, icons) at its spot so the
    scene can be painted around and in tune with it. Never text, never the
    logo: those are what a small image model copies as garbled lettering."""
    from PIL import Image, ImageDraw

    from ..layout.canvas import _brief_size, _rect_px

    from ..layout.canvas import _draw_shape, _paint_color, _paste_asset
    from ..fidelity.typo import as_int

    W, H = _brief_size(brief)
    # the artwork where it will sit. Text, logo, cards and buttons stay out: a
    # small model copies text as garbled letters and repaints flat shapes as
    # scenery (a framed picture in a card, a dark slab under a button); they
    # are described in the prompt and composited on top as their own layers
    layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    catalog = {}
    if brand_id:
        from .. import store

        catalog = {a.id: a for a in store.load_catalog(brand_id)}
    for p in sorted(brief.placements or [], key=lambda p: {"shape": 0, "image": 1}.get(p.kind, 2)):
        st = p.style or {}
        if p.kind == "image" and "logo" not in p.role:
            a = catalog.get(p.asset_id)
            if a and a.png and a.kind != "logo":
                _paste_asset(layer, p, a.png, W, H)
    # where each art piece rests: a soft contact shadow under it — nothing of the
    # art's own shape or colours (shown crisp it was copied as a second flame,
    # shown as a colour glow it was painted as flames); its stage is in the prompt
    from PIL import ImageDraw as _Draw, ImageFilter

    shadow = Image.new("L", (W, H), 0)
    d = _Draw.Draw(shadow)
    for p in brief.placements or []:
        if p.kind == "image" and "logo" not in p.role:
            x, y, w, h = p.rect
            cx, base = (x + w / 2) * W, (y + h) * H
            d.ellipse([cx - w * W * 0.42, base - h * H * 0.07, cx + w * W * 0.42, base + h * H * 0.07], fill=110)
    shadow = shadow.filter(ImageFilter.GaussianBlur(max(4, round(min(W, H) * 0.012))))
    im = Image.composite(Image.new("RGB", (W, H), (120, 120, 120)), Image.new("RGB", (W, H), FIELDMAP_BASE), shadow)
    im = _copy_haze(im, brief)
    im.save(out_path)
    return str(out_path)


COPY_HAZE_LIGHT = (248, 248, 248)  # where dark copy sits: keep it light and calm
COPY_HAZE_DARK = (92, 92, 92)  # where light copy sits: keep it dark and calm


def _copy_haze(im, brief: Brief):
    """Each copy block as a soft tonal haze: light behind dark ink, dark behind
    light ink. Heavily blurred, so there are no letters or box edges to copy -
    the painter only sees where the scene must stay calm, and in which tone."""
    from PIL import Image, ImageDraw, ImageFilter

    from ..brand_colors import luminance

    W, H = im.size
    masks = {COPY_HAZE_LIGHT: Image.new("L", (W, H), 0), COPY_HAZE_DARK: Image.new("L", (W, H), 0)}
    pad = 0.025
    for p in brief.placements or []:
        if p.kind != "text" or not (p.content or "").strip():
            continue
        try:
            light_ink = luminance(str((p.style or {}).get("color") or "#111111")) > 0.5
        except Exception:  # an unreadable colour string: treat as dark ink
            light_ink = False
        x, y, w, h = p.rect
        ImageDraw.Draw(masks[COPY_HAZE_DARK if light_ink else COPY_HAZE_LIGHT]).rectangle(
            [(x - pad) * W, (y - pad) * H, (x + w + pad) * W, (y + h + pad) * H], fill=255)
    blur = max(8, round(min(W, H) * 0.05))
    for tone, mask in masks.items():
        m = mask.filter(ImageFilter.GaussianBlur(blur)).point(lambda v: int(v * 0.85))
        im = Image.composite(Image.new("RGB", (W, H), tone), im, m)
    return im


# words that name a colour or a generic idea, never one specific asset
_COMMON_WORDS = {"green", "white", "blue", "yellow", "red", "orange", "purple", "pink", "black", "dark", "light",
                 "gold", "grey", "gray", "brand", "icon", "illustration", "celebration", "happy", "small", "large"}


def asset_words(brief: Brief, brand_id: str = "") -> set[str]:
    """Words that name a placed asset (its catalog name and role), for scrubbing prompts."""
    import re

    from .. import store

    words: set[str] = set()
    for p in brief.placements or []:
        if p.kind != "image":
            continue
        a = store.get_asset(brand_id, p.asset_id) if brand_id and p.asset_id else None
        for src in ((a.name if a else ""), p.role.replace("_", " ")):
            words |= {w for w in re.findall(r"[a-z]+", src.lower()) if len(w) > 3}
    words.discard("logo")  # "logo" is a role word; the wordmark's own name still counts
    return (words - _COMMON_WORDS) | ({"logo", "wordmark"} if any("logo" in p.role for p in brief.placements or []) else set())


def scrub_story(story: str, words: set[str]) -> str:
    """Drop every clause of the scene text that mentions a placed asset: the
    painter paints what the prompt names ("a glow where the streak flame sits"
    became a second, painted flame)."""
    import re

    if not words:
        return story
    alts = "|".join(sorted(map(re.escape, words), key=len, reverse=True))
    colours = "|".join(c for c in _COMMON_WORDS)
    story = re.sub(rf"\b(?:{alts})\s+(?=(?:{colours})\b)", "", story, flags=re.I)  # "Duolingo green" is a colour
    pattern = re.compile(r"\b(" + alts + r")s?\b", re.I)
    keep = [c for c in re.split(r"(?<=[.;:,])\s+", story) if not pattern.search(c)]
    return re.sub(r"[,;:]\s*$", ".", " ".join(keep).strip())


def _scene_lines(brief: Brief, grammar=None, brand_id: str = "") -> list[str]:
    if brief.bg_prompt:  # the planner wrote the painting's prompt itself
        lines = [scrub_story(brief.bg_prompt, asset_words(brief, brand_id))]
        if brief.palette:
            lines.append(f"Main colours: {', '.join(brief.palette)}.")
        return lines
    lines = []
    style = getattr(grammar, "art_style", "") if grammar else ""
    if style:
        lines.append(f"Art style: {style}.")
    story = scrub_story(brief.bg_story or "", asset_words(brief, brand_id))
    if story:
        lines.append(f"Scene: {story}")
    return lines


def _where(rect: list[float]) -> str:
    x, y, w, h = rect
    cx, cy = x + w / 2, y + h / 2
    v = "top" if cy < 0.36 else "bottom" if cy > 0.64 else "middle"
    hz = "left" if cx < 0.36 else "right" if cx > 0.64 else "centre"
    return "centre" if v == "middle" and hz == "centre" else f"{v} {hz}" if v != "middle" else f"middle {hz}"


def _foreground_lines(brief: Brief, brand_id: str = "") -> list[str]:
    """What is composited on top and where, so the scene can support it:
    calm under each piece, light and mood that relate to it."""
    from .. import store

    lines = []
    for p in brief.placements or []:
        if p.kind != "image" or "logo" in p.role:
            continue
        a = store.get_asset(brand_id, p.asset_id) if brand_id else None
        name = (a.name if a else p.role).replace("_", " ")
        size = round(p.rect[2] * p.rect[3] * 100)
        cols = ", ".join((a.colors or [])[:3]) if a else ""
        contrast = (f" Keep the colours right around that spot in strong contrast with {cols} (never the same hue).") if cols else ""
        lines.append(f"At the {_where(p.rect)} (about {size}% of the canvas): {stage_setting(p, name)}; the scene's "
                     f"light and mood lead toward it.{contrast}")
    for p in brief.placements or []:
        if p.kind == "shape" and str((p.style or {}).get("fill") or "none").lower() not in ("none", "transparent", ""):
            # never name the card or button: told 'a white card sits here', the model paints one
            lines.append(f"Keep the {_where(p.rect)} plain, soft and low-detail.")
    zones: dict[str, set[str]] = {}
    for p in brief.placements or []:
        if p.kind == "text":
            ink = str((p.style or {}).get("color") or "")
            need = "dark" if ink and is_dark(ink) is False else "light" if ink else "calm"
            zones.setdefault(need, set()).add(_where(p.rect))
    for need, where in sorted(zones.items()):
        what = {"dark": "white or light copy sits there: keep those areas dark, even and uncluttered",
                "light": "dark copy sits there: keep those areas light, even and uncluttered",
                "calm": "copy sits there: keep those areas calm, even and uncluttered"}[need]
        lines.append(f"At the {', '.join(sorted(where))}: {what}.")
    return lines


_GLOW_WORDS = ("glowing", "glows", "glow", "radiating", "burning", "blazing", "flaming")


def stage_setting(p, asset_name: str = "") -> str:
    """The stage as an empty setting for an object added later. The asset is
    never named or described: diffusion models paint what a prompt names, even
    under 'never paint' (a named flame was painted as a second flame)."""
    import re

    stage = str((p.style or {}).get("stage") or "").strip()
    banned = {w for w in re.findall(r"[a-z]+", asset_name.lower()) if len(w) > 2} | set(_GLOW_WORDS)
    for w in sorted(banned, key=len, reverse=True):
        stage = re.sub(rf"\b{w}\b", "", stage, flags=re.I)
    stage = re.sub(r"\s{2,}", " ", stage).strip(" ,.-—")
    where = f"{stage} — " if stage else ""
    return (f"{where}an empty, uncluttered spot with a plain surface and soft even light, where a separate object is "
            "added later; leave the spot itself bare")


def fieldmap_prompt(brief: Brief, grammar=None, brand_id: str = "") -> str:
    """Prompt for the fieldmap reference: short, concrete, no coordinates."""
    lines = _scene_lines(brief, grammar, brand_id) + _foreground_lines(brief, brand_id)
    lines.append(
        "Input image 0 is the canvas plan: each soft shadow marks where a real piece of artwork will rest on top "
        "of your painting (its setting is described above). Build those settings so every piece looks like it "
        "belongs in the scene, and keep the spots themselves simple. Each soft light haze is where dark copy "
        "will sit: paint that area light, calm and even, with no people or detail in it; each soft dark haze is "
        "where light copy will sit: paint it dark, calm and even. Paint the scene over all the grey and do not keep any grey."
    )
    if grammar and getattr(grammar, "palette", None):
        hexes = ", ".join(f"{p.get('name', '')} {p.get('hex', '')}".strip() for p in grammar.palette[:6])
        lines.append(f"Use the brand palette: {hexes}.")
    lines.append(_BG_FORBID)
    return "\n".join(lines)


def bg_prompt(brief: Brief, grammar=None, brand_id: str = "") -> str:
    lines = _scene_lines(brief, grammar, brand_id) + [
        "BACKGROUND ONLY. Use the attached transparent layout image as a spatial and visual guide. "
        "Create one coherent, polished campaign scene that complements the visible brand imagery. "
        "The application will composite the exact foreground over your result.",
        "Paint the transparent areas only. Keep all foreground placement areas clear; never create "
        "a second copy of any visible element. Preserve calm, uncluttered negative space where copy sits.",
    ]
    for p in brief.placements or []:
        x, y, w, h = [round(float(v), 3) for v in p.rect]
        st = p.style or {}
        if p.kind == "text":
            ink = st.get("color") or DEFAULT_TEXT_COLOR
            if ink.upper() != "#FFFFFF":
                lines.append(
                    f"Keep the copy-safe area at x={x}, y={y}, w={w}, h={h} and a small margin "
                    "bright, smooth, and warm ivory. This is mandatory for legibility; no dark "
                    "imagery, shadows, stars, objects, or strong texture in this area."
                )
            else:
                lines.append(
                    f"Keep the area at x={x}, y={y}, w={w}, h={h} dark and visually quiet for "
                    "the white foreground copy."
                )
        elif p.kind == "image":
            lines.append(
                f"Leave the mapped image area at x={x}, y={y}, w={w}, h={h} visually quiet; "
                "the exact image is composited by the application."
            )
    for i, f in enumerate(brief.bg_fields or []):
        x, y, w, h = [round(float(v), 2) for v in f.rect]
        col = f.color or _intent_hex(f.intent, "") or ""
        tone = "deep navy" if col and is_dark(col) else "light warm neutral"
        lines.append(
            f"Backing field at x={x}, y={y}, w={w}, h={h}: keep it {tone} and low-detail."
        )
    lines += [
        "Contrast is mandatory: dark foreground copy always needs a light background; white copy "
        "needs a dark one. Prioritize readability over dramatic lighting. Keep one scene, avoid "
        "lettering and logos, and let the mapped foreground remain dominant.",
    ]
    if grammar and getattr(grammar, "palette", None):
        pal = ", ".join(p.get("name", "") for p in grammar.palette[:8] if p.get("name"))
        if pal:
            lines.append(f"Coordinate with these brand palette names: {pal}.")
    lines.append(_BG_FORBID)
    return "\n".join(lines)


def fill_background(
    brief: Brief,
    out_path: Path | str,
    brand_id: str = "",
    workdir: Path | None = None,
    on_prepared: Callable[[str, str], None] | None = None,
) -> tuple[str, str, str]:
    """Send the complete transparent layout reference; paint the background around it.

    Returns (bg_path, fill_prompt, wireframe_path)."""
    from ..layout.canvas import render_layout

    workdir = Path(workdir) if workdir else Path(out_path).parent
    workdir.mkdir(parents=True, exist_ok=True)
    guide = config.FILL_REFERENCE == "fieldmap"  # models that copy what they see get a guide, not the layout
    wire = workdir / f"{Path(out_path).stem}_{'guide' if guide else 'wire'}.png"
    if guide:
        field_map(brief, wire, brand_id)
    else:
        render_layout(brief, wire, brand_id=brand_id, mode="proof")
    grammar = None
    try:
        from .. import store

        grammar = store.load_grammar(brand_id) if brand_id else None
    except Exception:
        pass
    prompt = fieldmap_prompt(brief, grammar, brand_id) if config.FILL_REFERENCE == "fieldmap" else bg_prompt(brief, grammar, brand_id)
    if on_prepared:
        on_prepared(prompt, str(wire))
    raw = llm.edit_image(prompt, wire, size=_size_str(getattr(brief, "ratio", "1:1")), strength=0.8)
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(raw)
    return str(out), prompt, str(wire)


def composite_back(src_path: Path | str, edited_png: bytes, mask_path: Path | str, out_path: Path | str) -> None:
    """Enforce 'everything outside the edit window pixel-identical' in code.

    The image model drifts whole-canvas even with a perfect mask — so we keep the
    original everywhere except inside the masked windows (2px feather)."""
    from io import BytesIO

    from PIL import Image, ImageFilter

    src = Image.open(src_path).convert("RGBA")
    edt = Image.open(BytesIO(edited_png)).convert("RGBA")
    if edt.size != src.size:
        edt = edt.resize(src.size)
    mask = Image.open(mask_path).convert("RGBA")
    keep = mask.split()[3].filter(ImageFilter.GaussianBlur(2))  # 255 = keep original
    out = Image.composite(src, edt, keep)
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out.convert("RGB").save(out_path)
