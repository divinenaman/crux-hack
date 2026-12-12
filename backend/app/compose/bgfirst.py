"""Background-first trajectory: the scene is painted from the strategy alone
(no reference image, so nothing can be copied and the background is clean by
construction), deliberately leaving open space where the copy will go."""
from __future__ import annotations

from ..models import Brief
from .fill import _BG_FORBID, _scene_lines, _where


def scene_prompt(brief: Brief, grammar=None) -> str:
    lines = _scene_lines(brief, grammar)
    if brief.trend:
        lines.append(f"Visual trend: {brief.trend} — commit to it, make it feel current and scroll-stopping.")
    zone = brief.copy_zone or "top"
    lines.append(
        f"Composition: this is the background of a social ad. Leave a large, calm, EMPTY area at the {zone} "
        "(about 40% of the canvas) with an even, low-detail tone where a headline will be added later. Put the "
        "focal subject on the opposite side with strong depth and light leading the eye toward that open area. "
        "Brand artwork will also be placed on top later, so keep one more small calm spot free."
    )
    for p in brief.placements or []:
        stage = str((p.style or {}).get("stage") or "").strip() if p.kind == "image" else ""
        if stage:
            lines.append(f"At the {_where(p.rect)}: paint the setting for a brand icon that is added on top later — "
                         f"{stage} — with its surface, light and a soft shadow; do not paint the icon itself.")
    lines.append(_BG_FORBID)
    return "\n".join(lines)
