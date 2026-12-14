"""The logo's colourway on the PAINTED background (a brand rule, in code).

A brand ships its logo in colourways (green on light, white on dark); after the
painting exists, each placed logo takes the sibling that contrasts most with the
pixels under it. Readability of text is judged by the review pass
(layout/refine.py), not here.
"""
from __future__ import annotations

import numpy as np
from PIL import Image

from .. import brand_colors
from ..models import Brief


def _lum(rgb: np.ndarray) -> np.ndarray:
    c = rgb / 255.0
    c = np.where(c <= 0.03928, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)
    return 0.2126 * c[..., 0] + 0.7152 * c[..., 1] + 0.0722 * c[..., 2]


def _region(lum: np.ndarray, rect: list[float]) -> np.ndarray:
    H, W = lum.shape
    x, y, w, h = rect
    x0, y0 = max(0, int(x * W)), max(0, int(y * H))
    x1, y1 = min(W, int((x + w) * W)), min(H, int((y + h) * H))
    return lum[y0:y1, x0:x1]


LOGO_MIN_CONTRAST = 1.6  # below this the planned logo colour vanishes into the paint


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
        # the planned colourway is what the user approved: it changes only when it
        # cannot be seen on the painting (a brand-green mark on white is ~2:1, and fine)
        if best.id != a.id and score(a) < LOGO_MIN_CONTRAST and score(best) > score(a) * 1.2:
            for s in brief.slots:  # the selected-assets sheet shows what actually ships
                if s.asset_id == a.id:
                    s.asset_id = best.id
            p.asset_id = best.id
            notes.append(f"logo: {a.colorway or a.id} → {best.colorway or best.id} for the painted background")
    return notes
