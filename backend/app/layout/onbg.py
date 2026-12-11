"""Layout on top of a painted background (background-first trajectory).

The painting comes first; the design is then set where the painting leaves
room for it. A busyness map (local edge energy) of the image tells where the
calm areas are:

- the copy block (text, its pills and cards) moves as ONE group — spacing
  kept — to the calmest position that fits it, preferring the zone the
  strategy reserved for copy;
- each art piece moves to the calmest spot that fits it and stays clear of
  the copy block;
- the logo is left to the design-system pass (a free corner).

Sizes are kept: the design-system pass sets type and spacing afterwards.
"""
from __future__ import annotations

import numpy as np
from PIL import Image, ImageFilter

from ..models import Brief, Placement

MARGIN = 0.06
STEP = 0.02
ZONE_BIAS = 0.25  # how much the reserved copy zone is preferred over raw calm


def busyness(bg_path: str, size: int = 160) -> np.ndarray:
    """0 (flat) .. 1 (busy) per cell, from edge energy, on a small grid."""
    im = Image.open(bg_path).convert("L")
    im = im.resize((size, max(1, round(size * im.height / im.width))))
    energy = np.asarray(im.filter(ImageFilter.FIND_EDGES).filter(ImageFilter.GaussianBlur(3)), dtype=np.float32)
    return energy / max(1e-6, float(energy.max()))


def _mean(busy: np.ndarray, rect: list[float]) -> float:
    H, W = busy.shape
    x, y, w, h = rect
    x0, y0 = int(max(0, x) * W), int(max(0, y) * H)
    x1, y1 = max(x0 + 1, int(min(1, x + w) * W)), max(y0 + 1, int(min(1, y + h) * H))
    return float(busy[y0:y1, x0:x1].mean())


def _zone_score(rect: list[float], zone: str) -> float:
    """0 inside the reserved zone direction, up to 1 far from it."""
    if not zone:
        return 0.0
    cx, cy = rect[0] + rect[2] / 2, rect[1] + rect[3] / 2
    want_x = 0.25 if "left" in zone else 0.75 if "right" in zone else cx
    want_y = 0.25 if "top" in zone else 0.75 if "bottom" in zone else cy
    return min(1.0, abs(cx - want_x) + abs(cy - want_y))


def _overlap(a: list[float], b: list[float]) -> bool:
    return a[0] < b[0] + b[2] and b[0] < a[0] + a[2] and a[1] < b[1] + b[3] and b[1] < a[1] + a[3]


def _bounds(ps: list[Placement]) -> list[float]:
    x0 = min(p.rect[0] for p in ps)
    y0 = min(p.rect[1] for p in ps)
    x1 = max(p.rect[0] + p.rect[2] for p in ps)
    y1 = max(p.rect[1] + p.rect[3] for p in ps)
    return [x0, y0, x1 - x0, y1 - y0]


def _best_spot(busy: np.ndarray, w: float, h: float, zone: str = "", avoid: list[list[float]] = ()) -> list[float]:
    best, best_score = None, 1e9
    xs = np.arange(MARGIN, max(MARGIN, 1 - MARGIN - w) + 1e-9, STEP)
    ys = np.arange(MARGIN, max(MARGIN, 1 - MARGIN - h) + 1e-9, STEP)
    for y in ys:
        for x in xs:
            r = [float(x), float(y), w, h]
            if any(_overlap(r, a) for a in avoid):
                continue
            score = _mean(busy, r) + ZONE_BIAS * _zone_score(r, zone)
            if score < best_score:
                best, best_score = r, score
    return best or [MARGIN, MARGIN, w, h]


def _is_copy(p: Placement, copy_rects: list[list[float]]) -> bool:
    if p.kind == "text":
        return True
    if p.kind == "shape":  # pills and cards that hold copy travel with it
        return any(_overlap(p.rect, r) for r in copy_rects)
    return False


def place(bg_path: str, brief: Brief) -> list[Placement]:
    busy = busyness(bg_path)
    ps = [p.model_copy(deep=True) for p in brief.placements]
    texts = [p.rect for p in ps if p.kind == "text"]
    copy = [p for p in ps if _is_copy(p, texts)]
    taken: list[list[float]] = []
    if copy:
        x, y, w, h = _bounds(copy)
        nx, ny, _, _ = _best_spot(busy, w, h, zone=brief.copy_zone)
        for p in copy:
            p.rect = [p.rect[0] + nx - x, p.rect[1] + ny - y, p.rect[2], p.rect[3]]
        taken.append([nx, ny, w, h])
    for p in ps:
        if p.kind == "image" and "logo" not in p.role:
            spot = _best_spot(busy, p.rect[2], p.rect[3], avoid=taken)
            p.rect = spot
            taken.append(spot)
    return ps
