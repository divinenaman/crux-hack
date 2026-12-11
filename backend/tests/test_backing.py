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
    b = make([text("headline", [0.1, 0.1, 0.8, 0.15], "#FFFFFF"), text("sub", [0.1, 0.27, 0.6, 0.08], "#FFFFFF")])
    backing.back_unreadable_text(bg(tmp_path, arr), b, DUO)
    cards = [p for p in b.placements if p.kind == "shape"]
    assert len(cards) == 1  # adjacent blocks share one card
    x, y, w, h = cards[0].rect
    assert x < 0.1 and y < 0.1 and x + w > 0.9 and y + h > 0.35
    assert cards[0].style["fill"] in ("#4B4B4B", "#FFFFFF") and cards[0].style["radius"] > 0


def test_a_label_on_its_own_pill_is_not_measured_against_the_art(tmp_path):
    rng = np.random.default_rng(1)
    arr = rng.integers(0, 256, (400, 400, 3))
    pill = Placement(kind="shape", role="cta_pill", rect=[0.3, 0.8, 0.4, 0.1], style={"fill": "#58CC02"})
    b = make([pill, text("cta", [0.32, 0.81, 0.36, 0.08], "#FFFFFF")])
    assert backing.back_unreadable_text(bg(tmp_path, arr), b, DUO) == []
