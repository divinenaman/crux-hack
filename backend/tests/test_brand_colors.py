from app import brand_colors as bc
from app import edits
from app.models import BgField, Brief, CopyBlock, Placement

DUO = [{"name": "Feather Green", "hex": "#58CC02"}, {"name": "Bee", "hex": "#FFC800"},
       {"name": "Eel", "hex": "#4B4B4B"}, {"name": "Snow", "hex": "#FFFFFF"}]


def test_inks_come_from_the_brand_palette():
    assert bc.dark_ink(DUO) == "#4B4B4B"
    assert bc.light_ink(DUO) == "#FFFFFF"
    assert bc.readable_ink("#FFC800", DUO) == "#4B4B4B"
    assert bc.dark_ink([]) == bc.NEUTRAL_DARK


def brief(ink, field):
    return Brief(job_id="j", use_case="x", copy=CopyBlock(headline="Hi"),
                 placements=[Placement(kind="text", role="headline", rect=[0.1, 0.1, 0.5, 0.2], content="Hi", style={"color": ink})],
                 bg_fields=[BgField(rect=[0, 0, 1, 0.4], color=field)])


def test_failing_text_gets_a_palette_ink_and_keeps_the_planned_field():
    b = brief("#FFFFFF", "#58CC02")  # white on Feather Green: 2.1:1
    notes = edits.judge_wireframe(b, palette=DUO)
    assert b.placements[0].style["color"] == "#4B4B4B"
    assert b.bg_fields[0].color == "#58CC02"
    assert notes and "#000856" not in " ".join(notes)


def test_no_fix_leaves_another_brands_colour():
    b = brief("#FFC800", "#FFFFFF")  # yellow on white
    edits.judge_wireframe(b, palette=DUO)
    assert b.placements[0].style["color"] in bc.palette_hexes(DUO)


def test_white_text_inside_a_white_card_gets_a_dark_palette_ink():
    b = Brief(job_id="j", use_case="x", copy=CopyBlock(headline="Hi"), placements=[
        Placement(kind="shape", role="body_card", rect=[0.5, 0.5, 0.45, 0.4], style={"fill": "#FFFFFF"}),
        Placement(kind="text", role="sub", rect=[0.55, 0.6, 0.35, 0.05], content="One lesson keeps it alive.",
                  style={"color": "#FFFFFF"})])
    edits.judge_wireframe(b, palette=DUO)
    assert b.placements[1].style["color"] == "#4B4B4B"
