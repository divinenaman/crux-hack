"""The design-system pass turns a free-form plan into a designed layout:
safe margins, grid, shared edges, a type scale, vertical rhythm, honest
element sizes. Brand-agnostic."""
from PIL import Image

from app.layout import system
from app.models import Brief, CopyBlock, Placement


def T(role, rect, content, **st):
    return Placement(kind="text", role=role, rect=rect, content=content, style={"color": "#111111", **st})


def mk(*ps, ratio="4:5"):
    return Brief(job_id="j", use_case="x", ratio=ratio, copy=CopyBlock(headline="h"), placements=list(ps))


def test_text_stays_inside_the_safe_margins():
    b = system.apply(mk(T("headline", [0.0, 0.0, 1.0, 0.15], "Keep your streak")))
    x, y, w, h = b.placements[0].rect
    assert x >= system.MARGIN - 1e-6 and y >= system.MARGIN - 1e-6 and x + w <= 1 - system.MARGIN + 1e-6


def test_near_aligned_left_edges_share_one_edge():
    b = system.apply(mk(T("headline", [0.08, 0.1, 0.8, 0.12], "Keep your streak"),
                        T("sub", [0.11, 0.3, 0.7, 0.06], "All August long"),
                        T("body", [0.09, 0.45, 0.6, 0.06], "One lesson a day")))
    lefts = {round(p.rect[0], 4) for p in b.placements}
    assert len(lefts) == 1


def test_one_size_per_role_and_a_clear_hierarchy():
    b = system.apply(mk(T("headline", [0.1, 0.1, 0.8, 0.15], "Duolingo by the numbers"),
                        T("stat", [0.1, 0.4, 0.35, 0.12], "100M+"), T("stat", [0.55, 0.4, 0.2, 0.08], "40+"),
                        T("body", [0.1, 0.8, 0.8, 0.06], "Illustrative figures for a monthly report")))
    size = {}
    for p in b.placements:
        size.setdefault(p.role, set()).add(p.style["size"])
    assert len(size["stat"]) == 1
    assert max(size["headline"]) >= 2 * max(size["body"])


def test_display_type_is_set_heavy_enough_to_read_at_thumbnail_size():
    b = system.apply(mk(T("headline", [0.1, 0.1, 0.8, 0.15], "Keep your streak", weight=300),
                        T("cta", [0.1, 0.8, 0.3, 0.06], "Start", weight=200),
                        T("body", [0.1, 0.5, 0.8, 0.06], "One lesson a day", weight=300)))
    w = {p.role: p.style["weight"] for p in b.placements}
    assert w["headline"] >= 700 and w["cta"] >= 600 and w["body"] >= 400


def test_body_never_drops_below_phone_readable_size():
    b = system.apply(mk(T("headline", [0.1, 0.1, 0.5, 0.05], "Keep your streak going all summer long"),
                        T("body", [0.1, 0.5, 0.8, 0.2], "One lesson a day")), )
    W, H = 1024, 1280
    body = next(p for p in b.placements if p.role == "body")
    head = next(p for p in b.placements if p.role == "headline")
    assert body.style["size"] >= system.MIN_FRAC * min(W, H) - 1
    # the headline was given too little room to reach 2x: readable body copy wins,
    # and the headline is still the largest
    assert head.style["size"] > body.style["size"]


def test_stacked_text_gets_even_rhythm_and_never_overlaps():
    b = system.apply(mk(T("headline", [0.1, 0.1, 0.8, 0.2], "Keep your streak"),
                        T("sub", [0.1, 0.22, 0.8, 0.1], "All August long"),
                        T("body", [0.1, 0.36, 0.8, 0.06], "One lesson a day")))
    h, s, body = b.placements
    gap1 = s.rect[1] - (h.rect[1] + h.rect[3])
    gap2 = body.rect[1] - (s.rect[1] + s.rect[3])
    assert gap1 > 0 and gap2 > 0
    assert gap1 <= 0.05 and gap2 <= 0.06  # one block of copy, not scattered


def test_a_far_away_block_stays_its_own_group():
    b = system.apply(mk(T("headline", [0.1, 0.1, 0.8, 0.15], "Keep your streak"),
                        T("body", [0.1, 0.75, 0.8, 0.06], "One lesson a day")))
    assert b.placements[1].rect[1] > 0.6


def test_text_in_a_card_is_inset():
    card = Placement(kind="shape", role="stat_card", rect=[0.06, 0.4, 0.4, 0.3], style={"fill": "#EEEEEE", "shape": "rect"})
    b = system.apply(mk(card, T("stat", [0.06, 0.42, 0.4, 0.12], "5 min"), T("stat_label", [0.06, 0.55, 0.4, 0.06], "a day")))
    cx = b.placements[0].rect[0]
    for p in b.placements[1:]:
        assert p.rect[0] >= cx + system.CARD_INSET - 1e-6


def test_small_raster_elements_are_not_blown_up(tmp_path, monkeypatch):
    icon = tmp_path / "icon.png"
    Image.new("RGBA", (120, 120), (255, 0, 0, 255)).save(icon)
    from app.models import Asset

    monkeypatch.setattr(system, "_asset_png", lambda bid, aid: str(icon))
    p = Placement(kind="image", role="charm", rect=[0.2, 0.2, 0.6, 0.6], asset_id="icon")
    b = system.apply(mk(p, ratio="1:1"), brand_id="duo")
    w_px = b.placements[0].rect[2] * 1024
    assert w_px <= 120 * system.MAX_UPSCALE + 1
