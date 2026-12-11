"""Art and copy must not merge with the painted background."""
import numpy as np
from PIL import Image

from app import store
from app.compose import backing, fill
from app.models import Asset, BgField, Brief, CopyBlock, Placement


def brief(*ps):
    return Brief(job_id="j", use_case="x", copy=CopyBlock(headline="h"), placements=list(ps))


def test_the_painter_hears_each_pieces_colours_and_each_copy_ink(monkeypatch):
    monkeypatch.setattr(store, "get_asset", lambda b, aid: Asset(id=aid, name="streak flame", kind="charm", png="f.png",
                                                                  colors=["#FF7A00", "#C8F000"]))
    b = brief(Placement(kind="image", role="hero", rect=[0.6, 0.1, 0.3, 0.3], asset_id="flame"),
              Placement(kind="text", role="headline", rect=[0.06, 0.1, 0.5, 0.15], content="Hi", style={"color": "#FFFFFF"}))
    p = fill.fieldmap_prompt(b, None, brand_id="duo")
    assert "#FF7A00" in p and "contrast" in p
    assert "white" in p.lower() and "dark" in p.lower()  # white copy needs a dark area


def art(tmp_path, color):
    p = tmp_path / "art.png"
    im = Image.new("RGBA", (100, 100), (0, 0, 0, 0))
    for x in range(20, 80):
        for y in range(20, 80):
            im.putpixel((x, y), color)
    im.save(p)
    return str(p)


def bg(tmp_path, color):
    p = tmp_path / "bg.png"
    Image.new("RGB", (400, 400), color).save(p)
    return str(p)


def test_art_that_merges_with_the_painted_background_gets_a_soft_contrast_glow(tmp_path, monkeypatch):
    flame = Asset(id="flame", name="flame", kind="charm", png=art(tmp_path, (255, 122, 0, 255)), colors=["#FF7A00"])
    monkeypatch.setattr(store, "load_catalog", lambda b: [flame])
    path = bg(tmp_path, (250, 120, 10))  # an orange sunset behind an orange flame
    b = brief(Placement(kind="image", role="hero", rect=[0.3, 0.3, 0.4, 0.4], asset_id="flame"))
    notes = backing.separate_art("duo", path, b, [flame])
    after = np.asarray(Image.open(path).convert("RGB"), dtype=float)
    assert notes and "glow" in notes[0]
    centre = after[200, 200]
    assert abs(centre[2] - 10) > 40 or abs(centre[0] - 250) > 40  # the area under the flame changed tone
    assert np.allclose(after[5, 5], [250, 120, 10], atol=2)  # far away untouched


def test_art_that_already_stands_out_is_left_alone(tmp_path, monkeypatch):
    flame = Asset(id="flame", name="flame", kind="charm", png=art(tmp_path, (255, 122, 0, 255)), colors=["#FF7A00"])
    path = bg(tmp_path, (20, 40, 90))  # navy night
    b = brief(Placement(kind="image", role="hero", rect=[0.3, 0.3, 0.4, 0.4], asset_id="flame"))
    assert backing.separate_art("duo", path, b, [flame]) == []
