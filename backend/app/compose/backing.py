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
    roles = {q.role for q in brief.placements if q.kind == "shape"}
    base = p.role.replace("text_", "")
    return bool({f"{base}_pill", f"{base}_bg", f"{base}_card"} & roles) or (
        base.endswith("_label") and base[: -len("_label")] in roles
    )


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
    for group in _groups(need_card):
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
