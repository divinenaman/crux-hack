"""After the fill, text that does not read on the painted pixels gets a palette
ink, or (busy art) a rounded card behind it."""
import numpy as np
from PIL import Image

from app.compose import backing
from app.models import Brief, CopyBlock, Placement

DUO = [{"hex": "#58CC02"}, {"hex": "#4B4B4B"}, {"hex": "#FFFFFF"}, {"hex": "#FFC800"}]


def text(role, rect, ink):
    return Placement(kind="text", role=role, rect=rect, content=role, style={"color": ink})


def make(placements):
    return Brief(job_id="j", use_case="x", copy=CopyBlock(headline="h"), placements=placements)


def bg(tmp_path, arr):
    p = tmp_path / "bg.png"
    Image.fromarray(arr.astype("uint8")).save(p)
    return str(p)


def test_text_that_reads_is_left_alone(tmp_path):
    arr = np.zeros((400, 400, 3)); arr[:] = (20, 20, 20)
    b = make([text("headline", [0.1, 0.1, 0.8, 0.2], "#FFFFFF")])
    assert backing.back_unreadable_text(bg(tmp_path, arr), b, DUO) == []
    assert len(b.placements) == 1


def test_a_flat_light_area_flips_the_ink_to_a_palette_dark(tmp_path):
    arr = np.full((400, 400, 3), 240)
    b = make([text("headline", [0.1, 0.1, 0.8, 0.2], "#FFFFFF")])
    notes = backing.back_unreadable_text(bg(tmp_path, arr), b, DUO)
    assert b.placements[0].style["color"] == "#4B4B4B" and notes


def test_busy_art_gets_one_card_behind_neighbouring_text(tmp_path):
    rng = np.random.default_rng(0)
    arr = rng.integers(0, 256, (400, 400, 3))  # noise: no single ink reads everywhere
    b = make([text("headline", [0.1, 0.42, 0.8, 0.1], "#FFFFFF"), text("sub", [0.1, 0.54, 0.6, 0.05], "#FFFFFF")])
    backing.back_unreadable_text(bg(tmp_path, arr), b, DUO)
    cards = [p for p in b.placements if p.kind == "shape"]
    assert len(cards) == 1  # mid-canvas copy: adjacent blocks share one card
    x, y, w, h = cards[0].rect
    assert x < 0.1 and y < 0.42 and x + w > 0.9 and y + h > 0.59
    assert cards[0].style["fill"] in ("#4B4B4B", "#FFFFFF") and cards[0].style["radius"] > 0


def test_busy_art_under_edge_copy_gets_a_gradient_scrim_not_a_box(tmp_path):
    rng = np.random.default_rng(2)
    arr = rng.integers(0, 256, (400, 400, 3))
    path = bg(tmp_path, arr)
    b = make([text("headline", [0.08, 0.06, 0.84, 0.12], "#FFFFFF"), text("sub", [0.08, 0.2, 0.7, 0.06], "#FFFFFF")])
    notes = backing.back_unreadable_text(path, b, DUO)
    assert not [p for p in b.placements if p.kind == "shape"]
    after = np.asarray(Image.open(path).convert("RGB"), dtype=float)
    assert after[:40].mean() < arr[:40].mean() - 40  # darkened behind white copy at the top
    assert abs(after[-40:].mean() - arr[-40:].mean()) < 2  # far side untouched
    assert any("scrim" in n for n in notes)
    assert backing._reads(backing._region(backing._lum(after.astype("float32")), b.placements[0].rect), "#FFFFFF") >= backing.READS


def test_the_logo_takes_the_colourway_that_reads_on_the_painted_pixels(tmp_path):
    from app.models import Asset

    green = Asset(id="logo_green", name="logo green", kind="logo", png="g.png", colors=["#30C000"], colorway="green", colorway_group="logo")
    white = Asset(id="logo_white", name="logo white", kind="logo", png="w.png", colors=["#F0F0F0"], colorway="white", colorway_group="logo")
    arr = np.zeros((400, 400, 3)); arr[:] = (60, 170, 30)  # painted grass under the logo
    b = make([Placement(kind="image", role="logo", rect=[0.05, 0.85, 0.3, 0.08], asset_id="logo_green")])
    from app.models import SlotFill

    b.slots = [SlotFill(role="logo", asset_id="logo_green")]
    notes = backing.fit_logo_colorway(bg(tmp_path, arr), b, [green, white])
    assert b.placements[0].asset_id == "logo_white" and notes
    assert b.slots[0].asset_id == "logo_white"  # the selected-assets sheet shows what ships


def test_text_inside_any_filled_card_is_not_measured_against_the_art(tmp_path):
    rng = np.random.default_rng(3)
    arr = rng.integers(0, 256, (400, 400, 3))
    card = Placement(kind="shape", role="body_card", rect=[0.5, 0.5, 0.45, 0.4], style={"fill": "#FFFFFF"})
    head = text("headline", [0.55, 0.55, 0.35, 0.1], "#4B4B4B")
    b = make([card, head])
    assert backing.back_unreadable_text(bg(tmp_path, arr), b, DUO) == []
    assert head.style["color"] == "#4B4B4B"  # dark ink stays: it reads on the white card


def test_a_label_on_its_own_pill_is_not_measured_against_the_art(tmp_path):
    rng = np.random.default_rng(1)
    arr = rng.integers(0, 256, (400, 400, 3))
    pill = Placement(kind="shape", role="cta_pill", rect=[0.3, 0.8, 0.4, 0.1], style={"fill": "#58CC02"})
    b = make([pill, text("cta", [0.32, 0.81, 0.36, 0.08], "#FFFFFF")])
    assert backing.back_unreadable_text(bg(tmp_path, arr), b, DUO) == []
