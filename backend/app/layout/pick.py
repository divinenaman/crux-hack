"""Pick the strongest variant the way a creative director would: by looking.

All finished composites go to the vision model in one call, numbered; it ranks
them on what drives engagement in a feed. A broken answer falls back to the
first design (never blocks delivery).
"""
from __future__ import annotations

import io
import json
import re

from PIL import Image

from .. import llm
from ..models import Variant

PICK_SYSTEM = """You are a creative director choosing which social design to publish.
You see several finished designs, numbered in order. Rank them for engagement in a feed:
1. Thumb-stop: one clear focal point that grabs attention at a glance.
2. 3-second read: the headline reads instantly; one copy block; obvious hierarchy.
3. Readability: every word reads on what is behind it; nothing cut off, overlapping or crammed.
4. CTA: obvious, high contrast, says what to do.
5. Craft: alignment, spacing, consistent type sizes, calm breathing room, nothing awkward.
6. Brand feel: colours, logo and style feel like the brand.
Reply ONLY JSON: {"ranking": [numbers, best first], "why": "one line on why the winner wins"}"""

THUMB = 640  # long side sent to the judge: enough to read, small enough to be fast


def _part(path: str) -> dict:
    im = Image.open(path).convert("RGB")
    im.thumbnail((THUMB, THUMB))
    buf = io.BytesIO()
    im.save(buf, format="JPEG", quality=85)
    import base64

    return {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()}}


def pick_winner(variants: list[Variant], use_case: str = "") -> tuple[Variant, str]:
    ok = [v for v in variants if v.image]
    if len(ok) <= 1:
        return (ok or variants)[0], "only design"
    parts: list[dict] = [{"type": "text", "text": f"Brief: {use_case}\n{len(ok)} designs follow, numbered 1..{len(ok)}."}]
    for i, v in enumerate(ok, start=1):
        parts += [{"type": "text", "text": f"Design {i}:"}, _part(v.image)]
    try:
        raw = llm.chat_vision(PICK_SYSTEM, parts, json_mode=True)
        data = json.loads(re.search(r"\{[\s\S]*\}", raw or "").group(0))
        first = int(data["ranking"][0])
        if not 1 <= first <= len(ok):
            raise ValueError(f"ranking out of range: {first}")
        return ok[first - 1], str(data.get("why") or "")
    except (AttributeError, KeyError, IndexError, TypeError, ValueError, RuntimeError) as e:
        return ok[0], f"judge unavailable ({str(e)[:60]}); first design"
