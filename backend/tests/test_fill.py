"""Background fill: the image model gets the scene, the brand's art style and a
reference that carries colour regions only (no text to copy)."""
from io import BytesIO
from pathlib import Path

import pytest
from PIL import Image

from app import config, llm
from app.compose import fill
from app.models import BgField, Brief, CopyBlock, Grammar, Placement


def brief():
    return Brief(
        job_id="j", use_case="flyer", ratio="1:1",
        copy=CopyBlock(headline="Keep your streak"),
        placements=[Placement(kind="text", role="headline", rect=[0.1, 0.05, 0.8, 0.2],
                              content="Keep your streak", style={"color": "#FFFFFF"})],
        bg_fields=[BgField(rect=[0, 0, 1, 0.3], intent="feather green band", color="#58CC02")],
        bg_story="a girl on a beanbag doing a lesson on her phone, plants around her",
    )


def test_prompt_carries_the_scene_and_the_brand_art_style():
    g = Grammar(art_style="flat vector, chunky rounded shapes, thick soft outlines")
    p = fill.bg_prompt(brief(), g)
    assert "a girl on a beanbag" in p
    assert "flat vector, chunky rounded shapes" in p


@pytest.fixture
def captured(monkeypatch, tmp_path):
    seen = {}

    def edit_image(prompt, src, size="1024x1024", **kw):
        seen["prompt"], seen["ref"] = prompt, Image.open(src).convert("RGB")
        out = BytesIO()
        Image.new("RGB", (1024, 1024), "white").save(out, format="PNG")
        return out.getvalue()

    monkeypatch.setattr(llm, "edit_image", edit_image)
    monkeypatch.setattr(config, "FILL_REFERENCE", "fieldmap")
    return seen


def test_the_guide_never_carries_text_or_colour_zone_blocks(captured, tmp_path):
    fill.fill_background(brief(), tmp_path / "bg.png", workdir=tmp_path)
    ref = captured["ref"]
    band = ref.crop((0, 0, 1024, int(0.3 * 1024) - 2))
    assert all(r == g == b for _, (r, g, b) in band.getcolors(1 << 20))  # only neutral tones: no brand colour
    from PIL import ImageFilter
    _e = band.convert('L').filter(ImageFilter.FIND_EDGES)
    assert max(_e.crop((2, 2, _e.width - 2, _e.height - 2)).getdata()) < 12  # soft haze: no letters or box edges


def test_the_painter_sees_the_placed_artwork_but_never_text_or_logo(captured, tmp_path, monkeypatch):
    from app import store
    from app.models import Asset

    flame = tmp_path / "flame.png"
    Image.new("RGBA", (64, 64), (255, 120, 0, 255)).save(flame)
    logo = tmp_path / "logo.png"
    Image.new("RGBA", (64, 32), (0, 200, 0, 255)).save(logo)
    cat = {"flame": Asset(id="flame", name="streak flame", kind="charm", png=str(flame)),
           "logo": Asset(id="logo", name="wordmark", kind="logo", png=str(logo))}
    monkeypatch.setattr(store, "load_catalog", lambda b: list(cat.values()))
    b = brief()
    b.placements += [Placement(kind="image", role="hero", rect=[0.6, 0.5, 0.3, 0.3], asset_id="flame"),
                     Placement(kind="image", role="logo", rect=[0.06, 0.88, 0.25, 0.06], asset_id="logo")]
    fill.fill_background(b, tmp_path / "bg.png", brand_id="duo", workdir=tmp_path)
    ref = captured["ref"]
    r, g_, b_ = ref.getpixel((int(0.75 * 1024), int(0.65 * 1024)))
    assert abs(r - b_) < 25  # none of the fire's colour: nothing to copy
    assert sum(ref.getpixel((int(0.75 * 1024), int(0.8 * 1024)))) < 3 * 0xD9 - 30  # its contact shadow marks the spot
    assert ref.getpixel((int(0.18 * 1024), int(0.91 * 1024))) == (0xD9, 0xD9, 0xD9)  # the logo is not
    assert "each soft shadow marks where a real piece of artwork will rest" in captured["prompt"]


def test_the_painter_is_told_what_sits_on_top_and_where(monkeypatch):
    from app import store
    from app.models import Asset

    monkeypatch.setattr(store, "get_asset", lambda b, aid: Asset(id=aid, name="streak flame", kind="charm", png="f.png"))
    b = brief()
    b.placements.append(Placement(kind="image", role="hero", rect=[0.55, 0.1, 0.4, 0.4], asset_id="flame"))
    p = fill.fieldmap_prompt(b, None, brand_id="duo")
    assert "streak flame" not in p and "top right" in p  # the spot is described, the art never named
    assert "empty, uncluttered spot" in p  # the scene leaves a setting for the placed art
    assert "copy" in p and "top" in p  # the headline zone is described too


def test_the_fieldmap_prompt_explains_the_reference(captured, tmp_path):
    fill.fill_background(brief(), tmp_path / "bg.png", workdir=tmp_path)
    assert "Input image 0 is the canvas plan" in captured["prompt"] and "dark" in captured["prompt"]  # white copy zone
