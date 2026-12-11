"""Readability on the PAINTED background, enforced in code.

The fill model is asked to keep calm colour fields under copy, but small image
models often paint straight through them. After the fill, every text piece is
measured against the real pixels under it:

1. it reads (enough of its area clears the contrast bar) -> untouched;
2. one palette ink would read there -> the ink changes (the art stays clean);
3. busy art no single ink can beat -> a rounded card in a palette colour goes
   behind it. Neighbouring blocks that all need one share a single card.

Labels that sit on their own container shape (cta on cta_pill) are judged by
the wireframe check against that shape, not here.
"""
from __future__ import annotations

import numpy as np
from PIL import Image

from .. import brand_colors
from ..models import Brief, Placement

READS = 0.85  # share of the block's pixels that must clear the contrast bar
MIN_CONTRAST = 3.0
PAD = 0.025  # card padding, fraction of the canvas
JOIN_GAP = 0.04  # blocks closer than this share one card
CARD_RADIUS = 28


def _lum(rgb: np.ndarray) -> np.ndarray:
    c = rgb / 255.0
    c = np.where(c <= 0.03928, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)
    return 0.2126 * c[..., 0] + 0.7152 * c[..., 1] + 0.0722 * c[..., 2]


def _reads(lum: np.ndarray, ink: str) -> float:
    li = brand_colors.luminance(ink)
    hi, lo = np.maximum(lum, li), np.minimum(lum, li)
    return float(((hi + 0.05) / (lo + 0.05) >= MIN_CONTRAST).mean()) if lum.size else 1.0


def _region(lum: np.ndarray, rect: list[float]) -> np.ndarray:
    H, W = lum.shape
    x, y, w, h = rect
    x0, y0 = max(0, int(x * W)), max(0, int(y * H))
    x1, y1 = min(W, int((x + w) * W)), min(H, int((y + h) * H))
    return lum[y0:y1, x0:x1]


def _has_container(p: Placement, brief: Brief) -> bool:
    """Text sitting on a filled shape reads against that shape, not the art:
    judged by geometry (any card or pill covering it), not by role names."""
    from ..layout.judge import is_solid

    for q in brief.placements:
        if q is p or not is_solid(q):
            continue
        qx, qy, qw, qh = q.rect
        x, y, w, h = p.rect
        inter = max(0.0, min(x + w, qx + qw) - max(x, qx)) * max(0.0, min(y + h, qy + qh) - max(y, qy))
        if inter >= 0.85 * max(1e-9, w * h):
            return True
    return False


def _near(a: list[float], b: list[float], gap: float = JOIN_GAP) -> bool:
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    return ax - gap < bx + bw and bx - gap < ax + aw and ay - gap < by + bh and by - gap < ay + ah


def _groups(items: list[Placement]) -> list[list[Placement]]:
    groups: list[list[Placement]] = []
    for p in items:
        hit = [g for g in groups if any(_near(p.rect, q.rect) for q in g)]
        merged = [p] + [q for g in hit for q in g]
        groups = [g for g in groups if g not in hit] + [merged]
    return groups


def _card_rect(group: list[Placement]) -> list[float]:
    x0 = min(p.rect[0] for p in group) - PAD
    y0 = min(p.rect[1] for p in group) - PAD
    x1 = max(p.rect[0] + p.rect[2] for p in group) + PAD
    y1 = max(p.rect[1] + p.rect[3] for p in group) + PAD
    x0, y0, x1, y1 = max(0.0, x0), max(0.0, y0), min(1.0, x1), min(1.0, y1)
    return [round(x0, 4), round(y0, 4), round(x1 - x0, 4), round(y1 - y0, 4)]


EDGE_ZONE = 0.4  # copy within this share of the top/bottom can ride a scrim
SCRIM_MIN_W = 0.45  # narrower copy gets a card: a wide gradient for a small label looks odd
SCRIM_ALPHA = 0.88


def _edge_of(rect: list[float]) -> str:
    x, y, w, h = rect
    if w < SCRIM_MIN_W:
        return ""
    if y + h <= EDGE_ZONE:
        return "top"
    if y >= 1 - EDGE_ZONE:
        return "bottom"
    return ""


def _scrim(bg_path: str, rect: list[float], edge: str, tone: str, ink: str) -> bool:
    """Bake a gradient (tone, opaque at the edge, fading past the copy) into the
    background; keep it only if the copy then reads."""
    im = Image.open(bg_path).convert("RGB")
    W, H = im.size
    x, y, w, h = rect
    reach = (y + h + 0.08) if edge == "top" else (1 - y + 0.08)  # past the copy, then fade out
    reach_px = max(1, int(min(1.0, reach) * H))
    solid = int(reach_px * 0.55)  # fully covered behind the copy, then the fade
    ramp = np.ones(reach_px, dtype=np.float32) * SCRIM_ALPHA
    ramp[solid:] = SCRIM_ALPHA * (1 - np.linspace(0, 1, reach_px - solid)) ** 1.6
    alpha = np.zeros(H, dtype=np.float32)
    if edge == "top":
        alpha[:reach_px] = ramp
    else:
        alpha[H - reach_px:] = ramp[::-1]
    rgb = np.asarray(im, dtype=np.float32)
    col = np.array(brand_colors._rgb(tone) or (0, 0, 0), dtype=np.float32)
    out = rgb * (1 - alpha[:, None, None]) + col * alpha[:, None, None]
    if _reads(_region(_lum(out), rect), ink) < READS:
        return False
    Image.fromarray(out.clip(0, 255).astype("uint8")).save(bg_path)
    return True


GLOW_ALPHA = 0.35  # subtle: a local lift or dip of the painting, never a grey blob
ART_SEPARATION = 1.6  # luminance contrast between art and what is right behind it


def _art_lum(png: str) -> float | None:
    """Median luminance of an asset's opaque pixels."""
    im = Image.open(png).convert("RGBA")
    a = np.asarray(im, dtype=np.float32)
    mask = a[..., 3] > 128
    if not mask.any():
        return None
    return float(np.median(_lum(a[..., :3])[mask]))


def separate_art(brand_id: str, bg_path: str, brief: Brief, catalog: list) -> list[str]:
    """Art the same tone as the paint behind it disappears (an orange flame on an
    orange sunset). Measure each placed piece against the ring of background
    around it; when it merges, bake a soft glow of the opposite tone into the
    background under it. The art layer itself is untouched."""
    by_id = {a.id: a for a in catalog}
    im = Image.open(bg_path).convert("RGB")
    rgb = np.asarray(im, dtype=np.float32)
    lum = _lum(rgb)
    H, W = lum.shape
    notes = []
    for p in brief.placements:
        a = by_id.get(p.asset_id)
        if p.kind != "image" or "logo" in p.role or not a or not a.png:
            continue
        al = _art_lum(a.png)
        if al is None:
            continue
        x, y, w, h = p.rect
        x0, y0 = max(0, int(x * W)), max(0, int(y * H))
        x1, y1 = min(W, int((x + w) * W)), min(H, int((y + h) * H))
        under = lum[y0:y1, x0:x1]
        if not under.size:
            continue
        bl = float(np.median(under))
        if (max(al, bl) + 0.05) / (min(al, bl) + 0.05) >= ART_SEPARATION:
            continue
        dark_art = al <= 0.35
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        rx, ry = max(1.0, (x1 - x0) * 0.62), max(1.0, (y1 - y0) * 0.62)
        yy, xx = np.mgrid[0:H, 0:W]
        d = ((xx - cx) / rx) ** 2 + ((yy - cy) / ry) ** 2
        alpha = (np.clip(1.0 - d, 0.0, 1.0) ** 2 * GLOW_ALPHA)[..., None]
        # the painting's own colours lifted (behind dark art) or deepened
        # (behind light art): same hue, so it reads as light in the scene
        target = rgb + (255 - rgb) * 0.7 if dark_art else rgb * 0.45
        rgb = rgb * (1 - alpha) + target * alpha
        tone = np.array([255, 255, 255] if dark_art else [0, 0, 0], dtype=np.float32)
        lum = _lum(rgb)
        notes.append(f"contrast: {a.name} merged with the paint behind it → soft {'dark' if tone[0] < 128 else 'light'} glow under it")
    if notes:
        Image.fromarray(rgb.clip(0, 255).astype("uint8")).save(bg_path)
    return notes


def fit_logo_colorway(bg_path: str, brief: Brief, catalog: list) -> list[str]:
    """Each placed logo takes the colourway variant that contrasts most with
    the pixels actually painted under it (a green logo on green grass vanishes)."""
    from ..ingest.groups import colorway_siblings

    rgb = np.asarray(Image.open(bg_path).convert("RGB"), dtype=np.float32)
    lum = _lum(rgb)
    by_id = {a.id: a for a in catalog}
    notes = []
    for p in brief.placements:
        a = by_id.get(p.asset_id)
        if p.kind != "image" or "logo" not in p.role or a is None:
            continue
        sibs = [s for s in colorway_siblings(catalog, a) if s.colors]
        if len(sibs) < 2:
            continue
        under = float(np.median(_region(lum, p.rect))) if _region(lum, p.rect).size else 0.5

        def score(s) -> float:
            ls = brand_colors.luminance(s.colors[0])
            return (max(ls, under) + 0.05) / (min(ls, under) + 0.05)

        best = max(sibs, key=score)
        if best.id != a.id and score(best) > score(a) * 1.2:
            for s in brief.slots:  # the selected-assets sheet shows what actually ships
                if s.asset_id == a.id:
                    s.asset_id = best.id
            p.asset_id = best.id
            notes.append(f"logo: {a.colorway or a.id} → {best.colorway or best.id} for the painted background")
    return notes


def back_unreadable_text(bg_path: str, brief: Brief, palette=None) -> list[str]:
    """Fix inks / add cards on `brief` in place; returns human-readable notes."""
    lum = _lum(np.asarray(Image.open(bg_path).convert("RGB"), dtype=np.float32))
    notes: list[str] = []
    need_card: list[Placement] = []
    for p in brief.placements:
        if p.kind != "text" or not (p.content or "").strip() or _has_container(p, brief):
            continue
        area = _region(lum, p.rect)
        ink = (p.style or {}).get("color") or brand_colors.dark_ink(palette)
        if _reads(area, ink) >= READS:
            continue
        best = max(brand_colors.palette_hexes(palette) + [brand_colors.dark_ink(palette), brand_colors.light_ink(palette)],
                   key=lambda c: _reads(area, c))
        if _reads(area, best) >= READS:
            p.style = {**(p.style or {}), "color": best}
            notes.append(f"readability: {p.role} ink {ink} → {best} on the painted background")
        else:
            need_card.append(p)
    carded = []
    for group in _groups(need_card):
        edge = _edge_of(_card_rect(group))
        ink = (group[0].style or {}).get("color") or brand_colors.dark_ink(palette)
        tone = brand_colors.field_for(ink, palette)
        if edge and _scrim(bg_path, _card_rect(group), edge, tone, ink):
            notes.append(f"readability: busy art under {', '.join(p.role for p in group)} → {tone} scrim from the {edge} edge")
        else:
            carded.append(group)
    for group in carded:
        inks = [(p.style or {}).get("color") or brand_colors.dark_ink(palette) for p in group]
        fill = brand_colors.field_for(inks[0], palette)
        for p, ink in zip(group, inks):
            if brand_colors.contrast(ink, fill) < MIN_CONTRAST:  # mixed inks: settle on the card's best
                p.style = {**(p.style or {}), "color": brand_colors.readable_ink(fill, palette)}
        role = f"{group[0].role.replace('text_', '')}_card"
        brief.placements.insert(0, Placement(kind="shape", role=role, rect=_card_rect(group),
                                             style={"shape": "rect", "fill": fill, "radius": CARD_RADIUS}))
        notes.append(f"readability: busy art under {', '.join(p.role for p in group)} → {fill} card behind")
    return notes
