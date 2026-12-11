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


def test_the_fieldmap_reference_has_no_text_only_the_field_colour(captured, tmp_path):
    fill.fill_background(brief(), tmp_path / "bg.png", workdir=tmp_path)
    ref = captured["ref"]
    band = ref.crop((0, 0, 1024, int(0.3 * 1024) - 2))
    colours = {c for _, c in band.getcolors(1 << 20)}
    assert colours == {(0x58, 0xCC, 0x02)}  # the headline was not drawn into it
    assert ref.getpixel((512, 900)) != (0x58, 0xCC, 0x02)  # the open area is not the field


def test_the_painter_is_told_what_sits_on_top_and_where(monkeypatch):
    from app import store
    from app.models import Asset

    monkeypatch.setattr(store, "get_asset", lambda b, aid: Asset(id=aid, name="streak flame", kind="charm", png="f.png"))
    b = brief()
    b.placements.append(Placement(kind="image", role="hero", rect=[0.55, 0.1, 0.4, 0.4], asset_id="flame"))
    p = fill.fieldmap_prompt(b, None, brand_id="duo")
    assert "streak flame" in p and "top right" in p
    assert "relate" in p  # the scene supports the placed art instead of ignoring it
    assert "copy" in p and "top" in p  # the headline zone is described too


def test_the_fieldmap_prompt_explains_the_reference(captured, tmp_path):
    fill.fill_background(brief(), tmp_path / "bg.png", workdir=tmp_path)
    assert "colour regions" in captured["prompt"]
