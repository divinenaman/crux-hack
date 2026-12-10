"""Cloudflare Workers AI FLUX.2 [klein] image backend (free tier).

FLUX.2 takes a multipart body: ``prompt``, ``width``, ``height`` and up to four
``input_image_N`` references. This pipeline sends at most ONE reference: the
layout wireframe for background fills, or the source image for edits. FLUX.2
has no inpainting mask, so a masked edit is drawn whole and the original is
pasted back outside the editable window in code.

Several free accounts (10k neurons/day each, reset 00:00 UTC) rotate: an
account that is rate-limited or out of its allocation rests until the next
UTC day and the call moves to the next account.
"""
from __future__ import annotations

import base64
import time
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path

import httpx
from PIL import Image, ImageFilter

from . import config

API = "https://api.cloudflare.com/client/v4/accounts/{account}/ai/run/{model}"
TIMEOUT = 120.0  # a draw takes 5-30 s; a hung request must not stall a job
MAX_PROMPT = 6000
_ROTATE = (401, 403, 429)
_QUOTA_CODE = 4006  # "daily free allocation used"
_FLAGGED_CODE = 3030  # safety filter: another account would refuse it too
_REF_LINE = (
    "Input image 0 is the layout reference: keep its composition and the positions "
    "of everything in it."
)
_rested: dict[str, str] = {}  # account -> UTC day it ran out


def _today() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def _accounts() -> list[tuple[str, str]]:
    live = [(t, a) for t, a in config.CLOUDFLARE_CREDENTIALS if _rested.get(a) != _today()]
    return live or list(config.CLOUDFLARE_CREDENTIALS)


def _snap16(v: int) -> int:
    return max(256, min(1920, round(v / 16) * 16))


def parse_size(size: str) -> tuple[int, int]:
    try:
        w, h = (int(v) for v in size.lower().split("x"))
    except ValueError:
        w, h = 1024, 1024
    return w, h


def _error(resp) -> tuple[int, str]:
    try:
        err = (resp.json().get("errors") or [{}])[0]
        return int(err.get("code") or 0), str(err.get("message") or "")[:300]
    except (ValueError, AttributeError, TypeError):
        return 0, str(getattr(resp, "text", ""))[:300]


def _image_of(resp) -> bytes:
    if "json" in resp.headers.get("content-type", ""):
        img = (resp.json().get("result") or {}).get("image") or ""
        if not img:
            raise RuntimeError("cloudflare answer carried no image")
        return base64.b64decode(img)
    return resp.content


def _draw(prompt: str, size: str, ref: Path | None) -> bytes:
    w, h = parse_size(size)
    data = {"prompt": prompt[:MAX_PROMPT], "width": str(_snap16(w)), "height": str(_snap16(h))}
    files = {"input_image_0": ("ref.png", ref.read_bytes(), "image/png")} if ref else {}
    last = "no Cloudflare account configured (CLOUDFLARE_API_TOKEN / CLOUDFLARE_ACCOUNT_ID)"
    for attempt in range(2):
        for token, account in _accounts():
            url = API.format(account=account, model=config.CF_IMAGE_MODEL)
            try:
                r = httpx.post(url, headers={"Authorization": f"Bearer {token}"}, data=data, files=files, timeout=TIMEOUT)
            except httpx.HTTPError as e:
                last = f"request failed: {e}"
                continue
            if r.status_code == 200:
                return _image_of(r)
            code, msg = _error(r)
            last = f"HTTP {r.status_code} code {code}: {msg}"
            if code == _FLAGGED_CODE or "flagged" in msg:
                raise RuntimeError(f"cloudflare image flagged by the safety filter: {msg}")
            if r.status_code in _ROTATE or code == _QUOTA_CODE:
                if code == _QUOTA_CODE or "allocation" in msg.lower():
                    _rested[account] = _today()
                continue
            if r.status_code < 500:
                raise RuntimeError(f"cloudflare image {last}")
        time.sleep(2 + attempt * 3)
    raise RuntimeError(f"cloudflare image failed on every account: {last}")


def _fit(raw: bytes, size: str) -> bytes:
    """Exact requested pixels (snapping to 16 can shift a side by a few px)."""
    w, h = parse_size(size)
    im = Image.open(BytesIO(raw))
    if im.size != (w, h):
        im = im.convert("RGB").resize((w, h), Image.LANCZOS)
    out = BytesIO()
    im.save(out, format="PNG")
    return out.getvalue()


def generate(prompt: str, size: str = "1024x1024", ref: str | Path | None = None) -> bytes:
    ref_path = Path(ref) if ref else None
    if ref_path:
        prompt = f"{prompt}\n{_REF_LINE}"
    return _fit(_draw(prompt, size, ref_path), size)


def _keep_outside(src: Path, edited: bytes, mask_path: Path) -> bytes:
    """Mask alpha 255 = keep the original; elsewhere take the edit (2 px feather)."""
    orig = Image.open(src).convert("RGBA")
    edt = Image.open(BytesIO(edited)).convert("RGBA").resize(orig.size)
    keep = Image.open(mask_path).convert("RGBA").resize(orig.size).split()[3].filter(ImageFilter.GaussianBlur(2))
    out = BytesIO()
    Image.composite(orig, edt, keep).convert("RGB").save(out, format="PNG")
    return out.getvalue()


def edit(prompt: str, src: str | Path, size: str = "1024x1024", mask_path: str | Path | None = None) -> bytes:
    src = Path(src)
    raw = generate(prompt, size=size, ref=src)
    if mask_path and Path(mask_path).exists():
        return _keep_outside(src, raw, Path(mask_path))
    return raw
