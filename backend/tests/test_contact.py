from PIL import Image

from app import store
from app.brief.contact import build_contact_sheet
from app.models import Asset, Brief, CopyBlock, SlotFill


def test_a_white_logo_gets_a_dark_cell_so_it_shows(tmp_path, monkeypatch):
    white = tmp_path / "w.png"
    im = Image.new("RGBA", (200, 60), (0, 0, 0, 0))
    for x in range(20, 180):
        for y in range(20, 40):
            im.putpixel((x, y), (250, 250, 250, 255))
    im.save(white)
    monkeypatch.setattr(store, "get_asset", lambda b, aid: Asset(id=aid, name="wordmark white", kind="logo", png=str(white)))
    b = Brief(job_id="j", use_case="x", copy=CopyBlock(headline="h"), slots=[SlotFill(role="logo", asset_id="w")])
    out = tmp_path / "sheet.png"
    build_contact_sheet("duo", b, out)
    sheet = Image.open(out).convert("RGB")
    corner = sheet.getpixel((12, 12))  # cell background, away from the logo
    assert sum(corner) < 300  # dark backdrop behind a light asset
