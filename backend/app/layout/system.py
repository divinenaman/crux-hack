"""Design-system pass: turns a free-form plan into a designed layout.

Planners (LLMs) decide WHAT goes on the canvas, roughly where and how important
it is. A designer then sets it on a system; this module is that designer:

- safe margins: nothing readable or the logo touches the canvas edge;
- a 12-column grid: text and cards start and end on column edges;
- shared edges: blocks that almost align, align exactly;
- a modular type scale: one size per role, a clear hierarchy (headline at
  least 2x body), sizes snapped to the scale instead of 'whatever fits';
- vertical rhythm: a copy block is stacked with consistent gaps, no overlaps,
  boxes hug their text;
- containers: text sits inside its card with an inset; a CTA pill hugs its
  label;
- honest element sizes: a raster is never blown up past its pixels.

Every token is a fraction of the canvas, so it works for any brand and ratio.
"""
from __future__ import annotations

from pathlib import Path

from ..fidelity.typo import as_int, as_line_gap, as_weight, fit_text_block, load_font
from ..models import Brief, Placement
from .canvas import _font_path, canvas_size

MARGIN = 0.06  # safe area on every side
COLS, GUTTER = 12, 0.02
CARD_INSET = 0.03
PILL_PAD_X, PILL_PAD_Y = 0.035, 0.016
GAP = 0.014  # rhythm unit between stacked blocks
STACK_BREAK = 0.12  # blocks further apart than this are separate groups
COPY_BREAK = 0.3  # ...except the copy itself (headline/sub/body/cta): one block unless far apart
COPY_ROLES = {"headline", "sub", "body", "cta"}
SCALE = 1.25  # major-third type scale
MIN_PX = 14
GROW = 1.25  # a text may grow to this much of its planned box height for the hierarchy
# typographic characters fonts often lack -> plain equivalents (else they draw as boxes)
GLYPH_FALLBACK = {"\u2011": "-", "\u2010": "-", "\u2012": "-", "\u2013": "-", "\u2014": "-", "\u2212": "-",
                  "\u00a0": " ", "\u2009": " ", "\u202f": " ", "\u200b": "", "\u2018": "'", "\u2019": "'",
                  "\u201c": '"', "\u201d": '"', "\u2026": "...", "\u00d7": "x"}
MIN_FRAC = 0.022  # reading copy at least this share of the short side (~22 px on 1024): readable on a phone
WEIGHT_FLOOR = {"headline": 700, "stat": 700, "cta": 600, "sub": 500, "stat_label": 500, "body": 400, "source": 400}
MAX_UPSCALE = 1.25  # a raster element may be drawn at most this much larger than its pixels

# importance levels; a higher level must be clearly larger than a lower one
LEVEL = {"headline": 5, "stat": 4, "sub": 3, "cta": 3, "stat_label": 2, "body": 1, "source": 0}
GAP_AFTER = {"headline": 1.4, "stat": 0.6, "sub": 2.0, "stat_label": 1.5, "body": 2.0}


def _base(role: str) -> str:
    return role.replace("text_", "")


# ── grid ───────────────────────────────────────────────────────────────────
def _cols() -> tuple[list[float], list[float]]:
    cw = (1 - 2 * MARGIN - (COLS - 1) * GUTTER) / COLS
    starts = [MARGIN + i * (cw + GUTTER) for i in range(COLS)]
    return starts, [s + cw for s in starts]


def _snap(v: float, edges: list[float]) -> float:
    return min(edges, key=lambda e: abs(e - v))


def _snap_x(x0: float, x1: float) -> tuple[float, float]:
    starts, ends = _cols()
    a = _snap(max(MARGIN, x0), starts)
    b = _snap(min(1 - MARGIN, x1), [e for e in ends if e > a] or [ends[-1]])
    return a, b


def _inside(inner: list[float], outer: list[float], frac: float = 0.6) -> bool:
    ix, iy, iw, ih = inner
    ox, oy, ow, oh = outer
    inter = max(0.0, min(ix + iw, ox + ow) - max(ix, ox)) * max(0.0, min(iy + ih, oy + oh) - max(iy, oy))
    return inter >= frac * max(1e-9, iw * ih)


# ── type ───────────────────────────────────────────────────────────────────
def _fit(brief: Brief, p: Placement, W: int, H: int, size: int = 0) -> dict:
    st = p.style or {}
    return fit_text_block(_font_path(brief, st), p.content, p.rect[2] * W, max(1.0, p.rect[3] * H),
                          multiline=True, weight=as_weight(st.get("weight")),
                          line_gap=as_line_gap(st.get("lineHeight")), force_size=size or None)


def _block_h(fit: dict) -> float:
    n = max(1, len(fit["lines"]))
    return (n - 1) * fit["size"] * fit["line_gap"] + fit["size"] * 1.05


def _ink_w(brief: Brief, p: Placement, fit: dict) -> float:
    st = p.style or {}
    f = load_font(_font_path(brief, st), fit["size"], as_weight(st.get("weight")))
    return max(f.getlength(ln) for ln in (fit["lines"] or [p.content]))


def _steps(S: int) -> list[int]:
    out, v = [], S * 0.012
    while v < S * 0.45:
        out.append(int(round(v)))
        v *= SCALE
    return out


def _snap_down(px: float, steps: list[int]) -> int:
    below = [s for s in steps if s <= px]
    return below[-1] if below else steps[0]


def _snap_up(px: float, steps: list[int]) -> int:
    above = [s for s in steps if s >= px]
    return above[0] if above else steps[-1]


def _height_cap(brief: Brief, p: Placement, W: int, H: int) -> int:
    """Largest size whose wrapped block stays within GROW of the planned box
    height: the planner allotted that space; growing past it lands on other pieces."""
    tall = p.model_copy(update={"rect": [p.rect[0], p.rect[1], p.rect[2], p.rect[3] * GROW]})
    return int(_fit(brief, tall, W, H)["size"])


def _word_cap(brief: Brief, p: Placement, W: int) -> int:
    """Largest size at which the longest word still fits the box width."""
    st = p.style or {}
    word = max((p.content or "x").split(), key=len)
    lo, hi = MIN_PX, 600
    while lo < hi:
        mid = (lo + hi + 1) // 2
        f = load_font(_font_path(brief, st), mid, as_weight(st.get("weight")))
        if f.getlength(word) <= p.rect[2] * W:
            lo = mid
        else:
            hi = mid - 1
    return lo


# (higher role, lower role, minimum ratio) — what makes a hierarchy read
HIERARCHY = [
    ("sub", "body", 1.2),
    ("stat", "stat_label", 1.6),
    ("headline", "stat_label", 1.6),
    ("headline", "sub", 1.5),
    ("headline", "body", 2.0),
]


def _type_sizes(brief: Brief, texts: list[Placement], W: int, H: int) -> dict[str, int]:
    S = min(W, H)
    steps = _steps(S)
    floor = max(MIN_PX, round(S * MIN_FRAC))
    fitted: dict[str, float] = {}
    given: dict[str, int] = {}
    cap: dict[str, int] = {}
    for p in texts:
        r = _base(p.role)
        # a size already set (by an earlier pass, or the planner) is the intent and
        # is kept exactly: re-fitting a box tightened to its text, or re-snapping a
        # capped size, would drift the type on every pass
        g = as_int((p.style or {}).get("size"), 0)
        if g:
            given[r] = min(given.get(r, 10**6), g)
        else:
            fitted[r] = min(fitted.get(r, 1e9), _fit(brief, p, W, H)["size"])
        cap[r] = min(cap.get(r, 10**6), _word_cap(brief, p, W), _height_cap(brief, p, W, H))
    size = {r: max(floor if r != "source" else MIN_PX, _snap_down(v, steps)) for r, v in fitted.items()}
    for r, g in given.items():
        size[r] = max(floor if r != "source" else MIN_PX, min(g, size.get(r, g)))
    # hierarchy: grow the higher role when its words still fit, else shrink the
    # lower one (never under the phone-readable floor)
    for _ in range(2):
        for hi, lo, k in HIERARCHY:
            if hi not in size or lo not in size or size[hi] >= k * size[lo]:
                continue
            size[hi] = max(size[hi], min(cap.get(hi, size[hi]), _snap_up(k * size[lo], steps)))
            if size[hi] < k * size[lo]:
                size[lo] = max(floor, _snap_down(size[hi] / k, steps))
    return size


def _drawable(text: str, font_path: str | None) -> str:
    """Replace characters the font has no glyph for (they render as tofu boxes)."""
    f = load_font(font_path, 40, 400)
    try:
        tofu = f.getmask("\U0010fffd").getbbox(), bytes(f.getmask("\U0010fffd"))
    except Exception:
        tofu = None
    out = []
    for ch in text:
        if ch.isascii() or ch == "\n":
            out.append(ch)
            continue
        missing = False
        if tofu is not None:
            try:
                m = f.getmask(ch)
                missing = (m.getbbox(), bytes(m)) == tofu
            except Exception:
                missing = True
        if missing or ch in GLYPH_FALLBACK and missing:
            out.append(GLYPH_FALLBACK.get(ch, ""))
        else:
            out.append(ch)
    return "".join(out)


# ── assets ─────────────────────────────────────────────────────────────────
def _asset_png(brand_id: str, asset_id: str) -> str | None:
    """Raster file of a placed asset; None for vectors (they scale cleanly)."""
    if not brand_id:
        return None
    from .. import store

    a = store.get_asset(brand_id, asset_id)
    if not a or not a.png or a.kind == "vector" or str(a.source or "").lower().endswith(".svg"):
        return None
    return a.png


def _cap_element(p: Placement, png: str, W: int, H: int) -> list[float]:
    from PIL import Image

    try:
        sw, sh = Image.open(png).size
    except OSError:
        return p.rect
    x, y, w, h = p.rect
    max_w, max_h = sw * MAX_UPSCALE / W, sh * MAX_UPSCALE / H
    k = min(1.0, max_w / max(w, 1e-9), max_h / max(h, 1e-9))
    if k >= 1.0:
        return p.rect
    nw, nh = w * k, h * k
    return [x + (w - nw) / 2, y + (h - nh) / 2, nw, nh]


# ── the pass ───────────────────────────────────────────────────────────────
MAX_STEPDOWN = 4  # type steps a role may give up to clear a collision


def apply(brief: Brief, brand_id: str = "") -> Brief:
    """Set the plan on the system; where lettering still collides, step the
    roles involved down the type scale and set it again (code only, bounded)."""
    from . import judge

    shrink: dict[str, int] = {}
    best = _apply_once(brief, brand_id, shrink)
    best_n = _failure_score(judge.hard_failures(best))
    for _ in range(MAX_STEPDOWN):
        roles = {_base(r) for r in judge.failing_text_roles(best)}
        movable = {r for r in roles if shrink.get(r, 0) < MAX_STEPDOWN}
        if not movable or best_n == 0:
            break
        trial = {**shrink, **{r: shrink.get(r, 0) + 1 for r in movable}}
        cand = _apply_once(brief, brand_id, trial)
        n = _failure_score(judge.hard_failures(cand))
        if n >= best_n - 1e-9:
            break  # smaller type does not clear it: keep the readable sizes
        best, best_n, shrink = cand, n, trial
    return best


def _failure_score(fails: list[str]) -> float:
    """How bad the failures are: a covered share counts as that share, any
    other failure as 1 — so a step that shrinks an overlap counts as progress."""
    import re

    score = 0.0
    for f in fails:
        m = re.search(r"covers (\d+)%", f)
        score += int(m.group(1)) / 100 if m else 1.0
    return score


def _seat_cta_labels(ps: list[Placement]) -> None:
    """A CTA pill with no label inside takes the nearest CTA text planned beside
    it (an empty button next to floating words reads as two broken pieces)."""
    labels = [p for p in ps if p.kind == "text" and _base(p.role) == "cta"]
    for pill in [p for p in ps if p.kind == "shape" and _is_pill(p)]:
        if any(_inside(t.rect, pill.rect) for t in labels):
            continue
        px, py, pw, ph = pill.rect
        free = [t for t in labels if not any(_inside(t.rect, q.rect) for q in ps if q.kind == "shape" and _is_pill(q))]
        if not free:
            continue
        t = min(free, key=lambda t: abs(t.rect[0] + t.rect[2] / 2 - px - pw / 2) + abs(t.rect[1] + t.rect[3] / 2 - py - ph / 2))
        t.rect = [px + PILL_PAD_X, py + PILL_PAD_Y, max(0.05, pw - 2 * PILL_PAD_X), max(0.02, ph - 2 * PILL_PAD_Y)]


CARD_JOIN = 0.03  # cards of one copy block closer than this become one card


def _union(a: list[float], b: list[float]) -> list[float]:
    x0, y0 = min(a[0], b[0]), min(a[1], b[1])
    x1, y1 = max(a[0] + a[2], b[0] + b[2]), max(a[1] + a[3], b[1] + b[3])
    return [x0, y0, x1 - x0, y1 - y0]


def _overlap_share(inner: list[float], outer: list[float]) -> float:
    ix, iy, iw, ih = inner
    ox, oy, ow, oh = outer
    inter = max(0.0, min(ix + iw, ox + ow) - max(ix, ox)) * max(0.0, min(iy + ih, oy + oh) - max(iy, oy))
    return inter / max(1e-9, iw * ih)


def _tidy_holders(ps: list[Placement]) -> list[Placement]:
    """Cards are for holding things:
    - text sitting half on a card goes fully inside it (white copy half on a
      white card vanished);
    - cards of one copy block that touch become one card;
    - a filled shape that ends up holding nothing (an empty 'calendar card'
      the planner had no asset for, a button without its label) is dropped."""
    from .judge import is_solid

    cards = [p for p in ps if p.kind == "shape" and is_solid(p) and not _is_pill(p)]
    for t in [p for p in ps if p.kind == "text" and (p.content or "").strip()]:
        if any(_inside(t.rect, c.rect, 0.95) for c in cards):
            continue
        host = max(cards, key=lambda c: _overlap_share(t.rect, c.rect), default=None)
        if host is not None and _overlap_share(t.rect, host.rect) >= 0.15:
            padded = [t.rect[0] - CARD_INSET, t.rect[1] - CARD_INSET / 2, t.rect[2] + 2 * CARD_INSET, t.rect[3] + CARD_INSET]
            host.rect = _union(host.rect, padded)
    merged = True
    while merged:
        merged = False
        for i, a in enumerate(cards):
            for b in cards[i + 1:]:
                near = _union(a.rect, b.rect)
                gap_y = max(a.rect[1], b.rect[1]) - min(a.rect[1] + a.rect[3], b.rect[1] + b.rect[3])
                same_col = min(a.rect[0] + a.rect[2], b.rect[0] + b.rect[2]) - max(a.rect[0], b.rect[0]) > 0
                if same_col and gap_y < CARD_JOIN:
                    a.rect = near
                    cards.remove(b)
                    ps.remove(b)
                    merged = True
                    break
            if merged:
                break
    content = [p for p in ps if p.kind in ("text", "image") and (p.kind == "image" or (p.content or "").strip())]
    keep = []
    for p in ps:
        if p.kind == "shape" and is_solid(p) and not any(_inside(c.rect, p.rect, 0.6) for c in content):
            continue  # holds nothing
        keep.append(p)
    return keep


def _apply_once(brief: Brief, brand_id: str, shrink: dict[str, int]) -> Brief:
    W, H = canvas_size(brief.ratio)
    ps = [p.model_copy(deep=True) for p in brief.placements]
    _seat_cta_labels(ps)
    ps = _tidy_holders(ps)
    texts = [p for p in ps if p.kind == "text" and (p.content or "").strip()]
    shapes = [p for p in ps if p.kind == "shape"]
    container: dict[int, Placement] = {}
    from .judge import is_solid

    for t in texts:
        for s in shapes:
            if is_solid(s) and _inside(t.rect, s.rect):
                container[id(t)] = s
                break
    holders = {id(s) for s in container.values()}

    # 1. containers onto the grid (pills hug their label later)
    for s in shapes:
        if id(s) not in holders or _is_pill(s):
            continue
        x0, x1 = _snap_x(s.rect[0], s.rect[0] + s.rect[2])
        s.rect = [x0, max(MARGIN, s.rect[1]), x1 - x0, s.rect[3]]

    # 2. horizontal: free text on the grid with shared edges; contained text inset
    free = [t for t in texts if id(t) not in container]
    _share_edges(free)  # on the planned positions, before snapping splits near-equal edges
    for t in free:
        x0, x1 = _snap_x(t.rect[0], t.rect[0] + t.rect[2])
        t.rect = [x0, t.rect[1], x1 - x0, t.rect[3]]
    icon_w = _icon_slots(ps, shapes)
    for t in texts:
        s = container.get(id(t))
        if s is not None and not _is_pill(s):
            room = icon_w.get(id(s), 0.0)
            t.rect = [s.rect[0] + CARD_INSET, t.rect[1], s.rect[2] - 2 * CARD_INSET - room, t.rect[3]]

    # 0. characters the font cannot draw become plain equivalents
    for t in texts:
        t.content = _drawable(t.content, _font_path(brief, t.style or {}))

    # 3. type: display weight floors, then one size per role with a clear hierarchy
    for t in texts:
        st = t.style or {}
        floor = WEIGHT_FLOOR.get(_base(t.role), 400)
        if as_weight(st.get("weight")) < floor:
            t.style = {**st, "weight": floor}
    sizes = _type_sizes(brief, texts, W, H)
    steps = _steps(min(W, H))
    floor = max(MIN_PX, round(min(W, H) * MIN_FRAC))
    for r, n in shrink.items():
        if r in sizes:
            for _ in range(n):
                sizes[r] = max(floor if r != "source" else MIN_PX, _snap_down(sizes[r] - 1, steps))
    fits = {}
    for t in texts:
        t.style = {**(t.style or {}), "size": sizes[_base(t.role)]}
        fits[id(t)] = _fit(brief, t, W, H, size=sizes[_base(t.role)])
        t.rect = [t.rect[0], t.rect[1], t.rect[2], _block_h(fits[id(t)]) / H]

    # 4. pills hug their label
    for t in texts:
        s = container.get(id(t))
        if s is not None and _is_pill(s):
            iw = _ink_w(brief, t, fits[id(t)]) / W
            s.rect = [t.rect[0] - PILL_PAD_X, t.rect[1] - PILL_PAD_Y, iw + 2 * PILL_PAD_X, t.rect[3] + 2 * PILL_PAD_Y]
            t.rect = [t.rect[0], t.rect[1], iw, t.rect[3]]
            t.style = {**t.style, "align": "left"}

    # 5. vertical rhythm: free copy blocks, then the inside of each card
    units = [(t, container.get(id(t)) if _is_pill(container.get(id(t))) else None) for t in free]
    units += [(t, s) for t in texts for s in [container.get(id(t))] if s is not None and _is_pill(s)]
    _stack(units)
    for s in shapes:
        inner = [t for t in texts if container.get(id(t)) is s]
        if inner and not _is_pill(s):
            _stack_in_card(inner, s)

    # 6. honest element sizes; logos inside the safe area
    for p in ps:
        if p.kind != "image":
            continue
        png = _asset_png(brand_id, p.asset_id)
        if png:
            p.rect = _cap_element(p, png, W, H)
        if "logo" in p.role:
            p.rect = _clamp(p.rect)
            p.rect = _free_corner(p, ps)
    return brief.model_copy(update={"placements": ps})


def _overlaps_any(rect: list[float], others: list[Placement]) -> float:
    x, y, w, h = rect
    total = 0.0
    for o in others:
        ox, oy, ow, oh = o.rect
        total += max(0.0, min(x + w, ox + ow) - max(x, ox)) * max(0.0, min(y + h, oy + oh) - max(y, oy))
    return total


def _free_corner(logo: Placement, ps: list[Placement]) -> list[float]:
    """Keep the logo where it is if it is clear; else the nearest clear corner
    of the safe area at the same size (least-covered corner if none is clear)."""
    others = [p for p in ps if p is not logo]
    if _overlaps_any(logo.rect, others) <= 1e-6:
        return logo.rect
    _, _, w, h = logo.rect
    corners = [[MARGIN, MARGIN, w, h], [1 - MARGIN - w, MARGIN, w, h],
               [MARGIN, 1 - MARGIN - h, w, h], [1 - MARGIN - w, 1 - MARGIN - h, w, h]]
    cx, cy = logo.rect[0] + w / 2, logo.rect[1] + h / 2
    return min(corners, key=lambda r: (_overlaps_any(r, others), abs(r[0] + w / 2 - cx) + abs(r[1] + h / 2 - cy)))


ICON_MAX = 0.28  # an icon takes at most this share of its card's width


def _icon_slots(ps: list[Placement], shapes: list[Placement]) -> dict[int, float]:
    """Icons inside a filled card go to one slot: the top-right corner, inset,
    the same size in every card. Returns the width each card gives up for it."""
    from .judge import is_solid

    pairs = []
    for p in ps:
        if p.kind != "image" or "logo" in p.role:
            continue
        for s in shapes:
            if is_solid(s) and not _is_pill(s) and _inside(p.rect, s.rect):
                pairs.append((p, s))
                break
    if not pairs:
        return {}
    side = min(min(p.rect[2], p.rect[3], ICON_MAX * s.rect[2]) for p, s in pairs)
    room = {}
    for p, s in pairs:
        p.rect = [s.rect[0] + s.rect[2] - CARD_INSET - side, s.rect[1] + CARD_INSET, side, side]
        room[id(s)] = side + GUTTER
    return room


def _is_pill(s: Placement | None) -> bool:
    if s is None:
        return False
    st = s.style or {}
    return st.get("shape") == "pill" or s.role.endswith("_pill") or "cta" in s.role


def _share_edges(items: list[Placement], tol: float = 0.05) -> None:
    lefts = sorted((t for t in items if (t.style or {}).get("align", "left") == "left"), key=lambda t: t.rect[0])
    group: list[Placement] = []
    for t in lefts + [None]:
        if t is not None and group and t.rect[0] - group[0].rect[0] <= tol:
            group.append(t)
            continue
        if len(group) > 1:
            edge = min(g.rect[0] for g in group)
            for g in group:
                right = g.rect[0] + g.rect[2]
                g.rect = [edge, g.rect[1], right - edge, g.rect[3]]
        group = [t] if t is not None else []


def _unit_rect(u: tuple[Placement, Placement | None]) -> list[float]:
    t, pill = u
    return pill.rect if pill is not None else t.rect


def _move_unit(u: tuple[Placement, Placement | None], dy: float) -> None:
    for p in u:
        if p is not None:
            p.rect = [p.rect[0], p.rect[1] + dy, p.rect[2], p.rect[3]]


def _stack(units: list[tuple[Placement, Placement | None]]) -> None:
    """Units that share a column and sit close together form one copy block:
    restack them top-down with the rhythm gap after each role."""
    units = sorted(units, key=lambda u: _unit_rect(u)[1])
    blocks: list[list] = []
    for u in units:
        r = _unit_rect(u)
        for blk in blocks:
            last = _unit_rect(blk[-1])
            same_col = r[0] < last[0] + last[2] and last[0] < r[0] + r[2]
            copy = _base(u[0].role) in COPY_ROLES and _base(blk[-1][0].role) in COPY_ROLES
            if same_col and r[1] - (last[1] + last[3]) < (COPY_BREAK if copy else STACK_BREAK):
                blk.append(u)
                break
        else:
            blocks.append([u])
    for blk in blocks:
        _one_alignment(blk)
        y = max(MARGIN, _unit_rect(blk[0])[1])
        for u in blk:
            _move_unit(u, y - _unit_rect(u)[1])
            r = _unit_rect(u)
            y = r[1] + r[3] + GAP * GAP_AFTER.get(_base(u[0].role), 2.0)
        bottom = max(_unit_rect(u)[1] + _unit_rect(u)[3] for u in blk)
        if bottom > 1 - MARGIN:
            for u in blk:
                _move_unit(u, (1 - MARGIN) - bottom)
        # the whole block inside the safe area (a hugging pill can push it out)
        left = min(_unit_rect(u)[0] for u in blk)
        right = max(_unit_rect(u)[0] + _unit_rect(u)[2] for u in blk)
        dx = (1 - MARGIN) - right if right > 1 - MARGIN else MARGIN - left if left < MARGIN else 0.0
        if dx:
            for u in blk:
                for p in u:
                    if p is not None:
                        p.rect = [p.rect[0] + dx, p.rect[1], p.rect[2], p.rect[3]]


def _one_alignment(blk: list) -> None:
    """A copy block reads as one shape: every text takes the lead's alignment
    and its edge (left edge, centre axis or right edge)."""
    lead = blk[0][0]
    align = (lead.style or {}).get("align", "left")
    lx, _, lw, _ = lead.rect
    for t, pill in blk[1:]:
        if pill is not None:
            continue
        x, y, w, h = t.rect
        w = min(w, lw)
        x = lx if align == "left" else lx + lw - w if align == "right" else lx + (lw - w) / 2
        t.rect = [x, y, w, h]
        t.style = {**(t.style or {}), "align": align}
    for t, pill in blk[1:]:
        if pill is None:
            continue
        dx = (lx - pill.rect[0]) if align == "left" else (lx + lw - pill.rect[0] - pill.rect[2]) if align == "right" \
            else (lx + lw / 2 - pill.rect[0] - pill.rect[2] / 2)
        for p in (t, pill):
            p.rect = [p.rect[0] + dx, p.rect[1], p.rect[2], p.rect[3]]


def _stack_in_card(inner: list[Placement], card: Placement) -> None:
    inner = sorted(inner, key=lambda t: t.rect[1])
    gaps = [GAP * GAP_AFTER.get(_base(t.role), 1.5) for t in inner[:-1]]
    content = sum(t.rect[3] for t in inner) + sum(gaps)
    need = content + 2 * CARD_INSET
    if card.rect[3] < need:
        card.rect = [card.rect[0], card.rect[1], card.rect[2], need]
    y = card.rect[1] + (card.rect[3] - content) / 2  # optically centred in the card
    for t, g in zip(inner, gaps + [0.0]):
        t.rect = [t.rect[0], y, t.rect[2], t.rect[3]]
        y += t.rect[3] + g


def _clamp(rect: list[float]) -> list[float]:
    x, y, w, h = rect
    w, h = min(w, 1 - 2 * MARGIN), min(h, 1 - 2 * MARGIN)
    x = min(max(x, MARGIN), 1 - MARGIN - w)
    y = min(max(y, MARGIN), 1 - MARGIN - h)
    return [x, y, w, h]


__all__ = ["apply", "MARGIN", "CARD_INSET", "MAX_UPSCALE", "Path"]
