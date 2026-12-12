"""Design planning — decides what a composition wants and how to get it.

Two planners, same contract (`list[Cohort]` with the layout-first spec:
placements + bg colour fields + bg story each):

- `plan_cohorts_llm`  — the design stage: an LLM invents distinct concepts as a
  LAYOUT of placed elements (text/logo/shape/brand assets) on a blank canvas +
  the colour-control contract for the background fill. Retrieval fetches any
  missing wants. Falls back to…
- `plan_cohorts_fast` — deterministic local fill from grammar recipes, composed
  through rotating archetype skeletons (never one template).

The old long-thinking planner stays behind DEEP_PLAN=1 (archived semantics).
"""
import json
import random
import re

from .. import config, llm, store
from ..models import Cohort, CopyBlock, Grammar, Placement, SlotFill
from .placements import (
    element_zones,
    fallback_placements,
    place_element_rects,
    sanitize_fields,
    sanitize_placements,
)
from .shortlist import candidates_for_role

ANGLES = [
    "witty_pain_point",
    "aspirational_gain",
    "social_proof",
    "playful_metaphor",
    "bold_contrast",
    "warm_reassurance",
]

# Composition archetypes — the skeleton a design is composed on. Rotated per
# concept so every variant is a DIFFERENT design idea, not one template with
# new words. (name, directive)
COMPOSITIONS = [
    (
        "diagonal_tension",
        "DIAGONAL TENSION — the hero sits large in one corner (it may bleed off the edge); the copy block sits in the opposite corner; the eye travels the diagonal from hero to headline to CTA; the middle stays open.",
    ),
    (
        "editorial_rag",
        "EDITORIAL — magazine cover: a huge headline set as the image across the top or down one side, a tall hero beside it, the sub and CTA in one narrow column under the headline; generous margins.",
    ),
    (
        "poster_center",
        "POSTER CENTER — one giant centred statement (headline huge and tight) IS the show; everything else tiny satellites tucked asymmetrically near the edges; one element huge at a side or tiny as a stamp; an ocean of calm around the statement.",
    ),
    (
        "collage_scatter",
        "COLLAGE — a playful cluster of 2-3 brand elements, slightly tilted and overlapping each other (never the text), in one third of the canvas; the copy block beside it in a calm area; one big void.",
    ),
    (
        "split_world",
        "SPLIT WORLD — hard split of the canvas (vertical, horizontal or diagonal band) in UNEQUAL halves (35/65 or 40/60, NEVER 50/50); type lives on one side, element mass on the other; exactly ONE piece deliberately crosses the seam.",
    ),
    (
        "negative_space_hero",
        "NEGATIVE-SPACE HERO — extreme minimalism: one huge piece in a quarter of the canvas, everything else tiny and far away; at least half the canvas is untouched calm; luxury spacing.",
    ),
]

# nearest deterministic skeleton per archetype (fallback + fast path)
_SKELETON_FOR = {
    "diagonal_tension": "diagonal_tension",
    "editorial_rag": "diagonal_tension",
    "collage_scatter": "diagonal_tension",
    "poster_center": "poster_center",
    "negative_space_hero": "poster_center",
    "split_world": "split_world",
}

_SUB = {
    "witty_pain_point": "The admin pile loses. Every time.",
    "aspirational_gain": "Grow without the busywork.",
    "social_proof": "Loved by millions of small businesses.",
    "playful_metaphor": "Give your books a day off.",
    "bold_contrast": "Before the chaos. After the calm.",
    "warm_reassurance": "We've got your back.",
}
_CTA = {
    "witty_pain_point": "Fix it free",
    "aspirational_gain": "Start free",
    "social_proof": "Join them",
    "playful_metaphor": "Try it free",
    "bold_contrast": "See the difference",
    "warm_reassurance": "Get started",
}
_STORY = {
    "witty_pain_point": "name the pain, then land the punchline",
    "aspirational_gain": "show the win on the other side",
    "social_proof": "crowd energy and trust",
    "playful_metaphor": "unexpected visual metaphor",
    "bold_contrast": "stark before/after contrast",
    "warm_reassurance": "calm, human, safe hands",
}

_DEFAULT_RECIPES = [
    ("hero_photo", "photo-led hero", "lead with a photo moment", ["bg", "photo", "charm", "logo"], "balanced"),
    ("ui_moment", "product moment", "show the product in action", ["bg", "ui", "accent", "logo"], "simple"),
    ("charm_stack", "playful collage", "stack brand charms with energy", ["bg", "charm", "bloom", "accent", "logo"], "bold"),
]


def _is_element(a) -> bool:
    """Placeable elements only (logos, charms, shapes, cards) — never full
    ads/scenes. Full compositions must not be stamped into a new layout."""
    if a.cls != "element" or not a.directly_usable or a.kind in ("doc", "template", "photo-scene"):
        return False
    return True


_META_HEADLINE = re.compile(
    r"^\s*(create|make|generate|design|build|give\s+me|please|now|do|produce|render"
    r"|(an?\s+)?(flyer|poster|infographic|banner|ad|post|social\s+post|brochure|leaflet)s?\b)\b",
    re.I,
)
_GENERIC_HEADLINES = ["Get ahead", "Made for your business", "Do more with less", "Grow with confidence"]


def _headline(use_case: str) -> str:
    core = re.split(r"[—–\-|:]", use_case, maxsplit=1)[0].strip() or use_case.strip()
    if _META_HEADLINE.search(core):
        # meta-instruction ("create 2 variations…") is NOT ad copy
        return _GENERIC_HEADLINES[len(core) % len(_GENERIC_HEADLINES)]
    words = core.replace("Get a ", "").split()
    return " ".join(words[:8]) or "Get ahead"


def _parse(text: str) -> dict:
    text = re.sub(r"^```(?:json)?|```$", "", (text or "").strip(), flags=re.M).strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        m = re.search(r"\{[\s\S]*\}", text)
        try:
            return json.loads(m.group(0)) if m else {}
        except json.JSONDecodeError:
            return {}


def _layout(copy: CopyBlock, grammar: Grammar, catalog: list) -> tuple[list, list]:
    return fallback_placements(copy, grammar, catalog)


def _pad_slots(slots: list[SlotFill], brand_id: str, in_cohort: set[str], used: set[str], n: int) -> list[SlotFill]:
    """(archived) fixed-count padding — the layout-first spec places exactly what
    the design needs. Kept for the legacy deep planner only."""
    slots = slots[:n]
    while len(slots) < n:
        extra = [a for a in store.load_catalog(brand_id) if a.id not in in_cohort and a.id not in used and _is_element(a)]
        if not extra:
            break
        pick = extra[0]
        in_cohort.add(pick.id)
        used.add(pick.id)
        slots.append(SlotFill(role="accent", asset_id=pick.id, why="fills the fixed asset count", placement="supporting element"))
    return slots


DESIGN_SYSTEM = """You are a creative director designing on a BLANK canvas. Your design is a LAYOUT of placed pieces — text, brand elements, shapes — and a brief for the background an image model will paint in the empty space AROUND them.
Output ONLY JSON:
{"insight": str, "hook": str, "trend": str, "focal": str, "copy_zone": "top"|"bottom"|"left"|"right"|"top left"|"top right"|"bottom left"|"bottom right",
 "image_plan": str, "bg_prompt": str, "palette": ["#hex"],
 "name": str, "angle": str, "story": str, "idea": str, "color_story": str,
 "archetype": str,
 "boldness": "bold"|"balanced"|"simple",
 "copy": {"headline": str, "sub": str, "body": [str], "cta": str},
 "placements": [{"kind": "text"|"image"|"shape", "role": str, "rect": [x,y,w,h], "content": str, "asset_id": str, "style": {}}],
 "bg_story": str,
 "bg_fields": [{"rect": [x,y,w,h], "intent": str, "color": "#hex", "why": str}],
 "palette_refs": [str]}

STRATEGY FIRST — think like a top creative director before placing anything:
- insight = the human truth this audience feels right now about the use case (specific, a little funny or tense — what makes them stop scrolling).
- hook = the one-line idea that turns the insight into the message; the headline delivers it.
- trend = the current visual trend you commit to, chosen to fit the brand's art style and audience (e.g. claymation 3D, risograph print, Y2K chrome, editorial photo collage, paper cut-out, bold flat vector with grain, retro 70s poster, Swiss grid minimalism, isometric 3D, neo-brutalism, cinematic soft light). Name it precisely.
- focal = the single thing the eye lands on first.
- copy_zone = where the scene leaves open, calm space for the copy block; the bg_story must keep that area open and the copy placements sit there.
- Be truly creative: a story told through one image, never a generic ordered arrangement. Use a brand asset only when it carries the idea — using few or none is fine.
- image_plan = the director's treatment of the finished image, 5-8 sentences, as the viewer will see it: the story it tells, the composition from foreground to background, where the eye travels (focal point, then headline, then CTA), palette and light, and for EACH brand asset you use: where it lives in the scene, why, and how much of the canvas it takes. It is shown to the user and guides every later step (layout, painting, placement).
- bg_prompt = the complete, standalone prompt for the image model that paints the background (it may be painted before the layout exists): subject and scene, art style and trend, palette by colour name, light and mood, and composition — where the open calm area for the copy is and its tone (light behind dark text, dark behind light text), and for each placed asset the SETTING at its position with the empty space it needs (e.g. "an empty sunlit spot at the right end of the desk, about a fifth of the canvas wide"). Never name or describe the assets, the logo, or any text; no lettering anywhere in the scene.
- palette = 3-5 hex colours from the brand palette this design uses, dominant first.

RULES:
1. placements = EVERY piece of the final canvas, positioned exactly. Rects are fractions [x,y,w,h] of the canvas. No text-text overlaps; text stays fully inside the canvas (one non-text piece may bleed past an edge — see rule 7).
   - Each image placement must use a DIFFERENT asset_id — never stamp the same asset twice in one design. If the pool runs out of distinct assets, place fewer images (a clean layout beats a repeated sticker).
   - kind "text": role headline|sub|body|cta. content = EXACT final string (FRESH ad copy marketing the brand/product; headline <= 8 words; NEVER quote the user's request). style.color = the FONT COLOUR (hex) — text has NO box/pill behind it, only font colour, so it must read on the background under it.
   - kind "image" (not the logo): every art placement MUST carry style.stage — the SETTING where it lives in the painted scene, described WITHOUT naming or describing the asset itself (the painter paints whatever is named): what it sits on, hangs from or is framed by (e.g. "on the desk beside the laptop", "on the windowsill in morning light", "on the cork board", "in the open sky above the rooftops"). An asset never floats in empty space. The bg_story must never depict the brand's assets or logo — the real ones are placed on top.
   - kind "image": a PLACEABLE element from the provided element_pool ONLY (use its exact "id" in asset_id). role logo|charm|ui|accent|bloom…. Prefer the colourway (see "colorway" in the pool) that will read on the background field it sits on.
   - kind "shape": deliberate geometry (pill, card, band, circle). style: {"shape":"rect"|"circle"|"pill","fill":"#hex","stroke":"#hex","strokeWidth":n,"radius":n}. A CTA pill under the CTA text is a shape — give the text a font colour that reads on the shape's fill. EVERY shape must CARRY MEANING (label plate, accent ring, colour band, photo frame) — name its role accordingly (accent_ring, cta_pill, band…); never a filler blob. Stroke-only ring: fill "none" + stroke "#hex". NEVER put a full-canvas background rectangle here — any shape that covers ≥35% of canvas area while spanning the full height or full width (e.g. a left/right split panel, a full-height spine) is a BACKGROUND ZONE, not a piece — it belongs in bg_fields only, where the image model paints it alive. placements shapes are small deliberate accents (pill, ring, card, badge) that sit ON TOP of the background.
2. bg_fields = the COLOUR-CONTROL contract for the background fill. Every text placement must sit in a field whose colour carries its contrast (declare "color" as a concrete hex from the brand palette when possible). intent = what the image model paints there ("deep navy field", "warm cream calm area", "soft brand-blue gradient"). why = one line (e.g. "white headline sits here").
3. bg_story = the DRAWN WORLD around your placed pieces — a full scene the image model paints in the empty space: people (two friends laughing on a park bench, someone on a sofa with a phone), devices in use, rooms, nature, food, plants, light, floating abstract accents. Be vivid and specific, like describing a picture. The image model gets lettering wrong, so the scene must hold NOTHING that carries writing: no signs, shop fronts, food carts, menus, posters, book covers, screens with content, jerseys, number plates or labels — and no letter- or symbol-shaped confetti. Do NOT repeat anything already placed (if a flame or trophy element is placed, the scene has no flames or trophies — it shows the world around them). Never name the brand's mascot or any characters; people are generic. All real copy and brand artwork stay on your placed pieces.
4. palette_refs = pick up to 4 ids from reference_pool whose colour world best fits this concept — they are the brand's palette-in-use examples.
5. Assigned angle: {angle} — commit to it. color_story must match bg_fields colours and the chosen element colourways.
6. This IS the design: say what each piece is and how it carries the story. Exact asset ids from the pools only.

{composition}"""

AD_COMPOSITION = """COMPOSITION — assigned archetype: {comp_name}. {comp_desc}
7. DESIGN FOR THE FEED — it must stop the thumb and read in 3 seconds:
   - ONE FOCAL POINT: the hero (a person, the product, a big brand element, or a giant headline) owns 35-60% of the canvas. Everything else is clearly secondary.
   - ONE COPY BLOCK: headline, sub and body sit together as ONE group — same column, same alignment edge, stacked top-down — on a calm area away from the hero's detail. The CTA sits directly under that block (or at the bottom of the same column). Never scatter copy into several corners.
   - HIERARCHY: the headline is 2-3x the size of every other text; at most 3 text levels; body is optional (<= 18 words). Headline <= 7 words with a hook: a benefit, a number, a challenge or a tension.
   - EYE PATH: hero -> headline -> CTA, along the archetype's route (Z, diagonal or top-down).
   - CTA: the highest-contrast small element — a filled pill (shape role "cta_pill") with a short verb label on it.
   - BREATHING ROOM: >= 30% calm space; nothing readable touches the edges (6% margin).
   - LOGO: small (12-20% of the width), in a corner or at the end of the eye path, on a calm area.
   - SHAPES: at most 2, and only to frame, point at or back the content (a pill, a card, a band). Never a ring, line or blob across text.
   - PEOPLE in the painted scene face or look toward the copy block.
   - ENERGY: one optional rule-break — the hero bleeding past an edge, or a non-text element tilted (-10..10 deg) — never at the cost of readability.
8. The archetype is your skeleton — commit to it. Set "archetype" to its name. Every design must be a different idea, not one template with new words."""


# Infographic layouts: the data is the hero, so clarity replaces rule-breaking.
INFOGRAPHIC_LAYOUTS = [
    (
        "stat_grid",
        "STAT GRID — title band on top; a 2x2 (or 3-row) grid of stat cards below, each card = rounded shape + icon + huge numeral + short label; logo and source line in a footer band.",
    ),
    (
        "big_number_hero",
        "BIG NUMBER HERO — one giant headline stat fills 40-55% of the canvas width with its label beneath; 2-3 supporting stats in a row underneath, each with an icon; title above, logo footer.",
    ),
    (
        "vertical_steps",
        "VERTICAL STEPS — a numbered path running top to bottom (or a zig-zag): 3-5 steps, each = icon + numeral/step number + one-line label, joined by a connector band or dots; title at the top, logo at the end of the path.",
    ),
    (
        "comparison_split",
        "COMPARISON SPLIT — two unequal columns (before/after, without/with, you/everyone): matching stats face each other across a divider band; the winning side is louder (brand colour); title on top, logo footer.",
    ),
]

INFOGRAPHIC_COMPOSITION = """FORMAT — INFOGRAPHIC. Assigned layout: {comp_name}. {comp_desc}
7. INFOGRAPHIC RULES (they replace ad composition rules):
   - 3-5 stats, no more. Each stat = a text piece role "stat" (content = the numeral or short figure ONLY, e.g. "34M", "5 min", "92%") + a text piece role "stat_label" (<= 7 words) directly under or beside it + ideally one icon image from element_pool beside it.
   - The numbers come from the use_case. If it gives none, use clearly plausible, rounded, brand-typical figures and add a text piece role "source" (tiny, bottom) saying "Illustrative figures".
   - Title = the headline (<= 8 words, what the numbers mean). Optional "sub" one line. A CTA only if the use_case asks for one.
   - Stats read in a clear order (rows left-to-right, or top-to-bottom); align them on a grid: equal card sizes, shared baselines, consistent gaps. No tilt, no bleed on text, no overlaps.
   - Stat numerals are the biggest type after the title (or bigger for BIG NUMBER HERO); labels 3-4x smaller.
   - Cards: rounded shapes (radius 24+) in light tints or brand colours; each stat's text colour must read on its card. Text and icons sit INSIDE their card with >= 0.03 inset from every card edge; an icon never overlaps a numeral or label (give it its own spot: top-right corner or left of the figure).
   - The painted background stays simple: a soft brand-colour scene or gentle illustration around the edges; the stat area stays calm.
8. Set "archetype" to the layout name."""


def is_infographic(use_case: str) -> bool:
    return bool(re.search(r"\b(infographic|info-graphic|stats?|statistics|data viz|by the numbers|facts and figures)\b", use_case, re.I))


def _design_one(use_case: str, elements: list[dict], refs: list[dict], angle: str, brand: str, grammar: Grammar, comp: tuple[str, str]) -> dict:
    palette = grammar.palette or []
    payload = {
        "use_case": use_case,
        "brand": brand,
        "palette": palette,
        "typography": grammar.typography or {},
        "element_pool": elements,
        "reference_pool": refs,
    }
    composition = INFOGRAPHIC_COMPOSITION if is_infographic(use_case) else AD_COMPOSITION
    system = DESIGN_SYSTEM.replace("{composition}", composition)
    system = system.replace("{angle}", angle).replace("{comp_name}", comp[0]).replace("{comp_desc}", comp[1])
    for attempt in range(DESIGN_ATTEMPTS):
        raw = llm.chat_text(
            system,
            json.dumps(payload, ensure_ascii=False),
            model="pro",
            json_mode=True,
            temperature=0.85,  # creative core — brave compositions, not tidy defaults
        )
        design = _parse(raw) if raw else {}
        if _usable(design):
            return design
        print(f"[plan] concept {comp[0]} attempt {attempt + 1} unusable ({len(raw or '')} chars); asking again", flush=True)
    return {}


DESIGN_ATTEMPTS = 3


def _usable(design: dict) -> bool:
    """A concept the pipeline can build: a headline and placed pieces."""
    copy = design.get("copy") if isinstance(design, dict) else None
    return bool(isinstance(copy, dict) and str(copy.get("headline") or "").strip() and design.get("placements"))


def plan_cohorts_llm(
    brand_id: str,
    use_case: str,
    grammar: Grammar,
    n: int = 4,
    seed: int | None = None,
    folder: str = "",
    trajectories: list[str] | None = None,
) -> list[Cohort]:
    from concurrent.futures import ThreadPoolExecutor, as_completed

    catalog = [a for a in store.query_assets(brand_id, folder=folder) if a.kind != "doc"]
    if not catalog:
        return []
    # placeable pool: true elements first; thin catalogs fall back to whatever
    # is stampable (same pool as the deterministic planner) instead of bailing
    placeable = [a for a in catalog if _is_element(a)] or [a for a in catalog if a.kind != "doc"]
    elements = [
        {
            "id": a.id,
            "name": a.name,
            "kind": a.kind,
            "semantic": a.semantic,
            "tags": a.tags[:5],
            "colors": a.colors[:3],
            "colorway": a.colorway,
            "colorway_group": a.colorway_group,
        }
        for a in sorted(placeable, key=lambda a: (a.kind != "logo", a.id))[:28]
    ]
    ref_ids = set(grammar.palette_refs or [])
    refs = [
        {"id": a.id, "name": a.name, "semantic": a.semantic, "colors": a.colors[:4]}
        for a in catalog
        if a.cls == "reference" and (a.id in ref_ids or not ref_ids)
    ][:8]
    if not elements:
        return []
    angles = ANGLES[:]
    comps = INFOGRAPHIC_LAYOUTS[:] if is_infographic(use_case) else COMPOSITIONS[:]
    rng = random.Random(seed)
    rng.shuffle(angles)
    rng.shuffle(comps)
    chosen = [angles[i % len(angles)] for i in range(n)]
    chosen_comp = [comps[i % len(comps)] for i in range(n)]

    # one compact design call per concept — run them concurrently
    ideas: dict[int, dict] = {}
    with ThreadPoolExecutor(max_workers=max(1, n)) as ex:
        futs = {
            ex.submit(_design_one, use_case, elements, refs, chosen[i], grammar.brand, grammar, chosen_comp[i]): i
            for i in range(n)
        }
        for fut in as_completed(futs):
            i = futs[fut]
            try:
                ideas[i] = fut.result()
            except Exception:
                ideas[i] = {}

    used: set[str] = set()
    out: list[Cohort] = []
    for i in range(n):
        c = ideas.get(i) or {}
        try:
            copy = CopyBlock.model_validate(c.get("copy") or {})
            if not copy.headline:
                raise ValueError("no headline")
        except Exception:
            copy = CopyBlock(headline=_headline(use_case), sub=_SUB["warm_reassurance"], body=["Set up in minutes."], cta="Get started")

        placements, promoted_bg = sanitize_placements(c.get("placements") or [], copy, catalog)
        fields = sanitize_fields(c.get("bg_fields") or [])
        # merge any bg-band shapes the LLM put in placements into the field list
        if promoted_bg:
            fields = sanitize_fields((c.get("bg_fields") or []) + promoted_bg)
        if not any(p.kind == "text" and p.role.replace("text_", "") == "headline" for p in placements):
            placements, fields = fallback_placements(copy, grammar, catalog, _SKELETON_FOR.get(chosen_comp[i][0], "poster_center"))
        # coordinate() removed — judge_readability sees the real composite and
        # fixes ink/contrast on the actual painted image, which is more accurate

        # honour per-concept colourway picks + de-dupe placed assets across concepts
        slots = [
            SlotFill(role=p.role, asset_id=p.asset_id, why=str(p.style.get("fit") or "placed"), placement=f"{p.kind} at {[round(v,2) for v in p.rect]}")
            for p in placements
            if p.kind == "image" and p.asset_id
        ]
        palette_refs = [r for r in (c.get("palette_refs") or []) if isinstance(r, str) and r in ref_ids] or grammar.palette_refs or []
        bg_story = str(c.get("bg_story") or f"{c.get('idea') or ''} — atmospheric background only, no text or logos.")
        idea = str(c.get("idea") or "")
        if chosen_comp[i][0]:
            idea = f"{chosen_comp[i][0]} — {idea}" if idea else chosen_comp[i][0]
        out.append(
            Cohort(
                id=f"idea_{i+1}",
                name=str(c.get("name") or f"design {i+1}"),
                angle=str(c.get("angle") or chosen[i]),
                story=str(c.get("story") or ""),
                idea=idea,
                color_story=str(c.get("color_story") or ""),
                recipe_id="",
                boldness=c.get("boldness") if c.get("boldness") in ("bold", "balanced", "simple") else "balanced",
                copy=copy,
                slots=slots,
                placements=placements,
                bg_fields=fields,
                bg_story=bg_story,
                palette_refs=palette_refs,
                insight=str(c.get("insight") or ""),
                trend=str(c.get("trend") or ""),
                copy_zone=str(c.get("copy_zone") or ""),
                image_plan=str(c.get("image_plan") or ""),
                bg_prompt=str(c.get("bg_prompt") or ""),
                focal=str(c.get("focal") or ""),
                palette=[h for h in (c.get("palette") or []) if isinstance(h, str) and h.startswith("#")][:5],
                trajectory=(trajectories or ["layout"])[i % len(trajectories or ["layout"])],
            )
        )
    return out


def plan_cohorts_fast(
    brand_id: str,
    use_case: str,
    grammar: Grammar,
    n: int = 4,
    seed: int | None = None,
    folder: str = "",
) -> list[Cohort]:
    rng = random.Random(seed)
    catalog = store.query_assets(brand_id, folder=folder)
    assets = [a for a in catalog if _is_element(a)] or [a for a in catalog if a.kind != "doc"]
    if not assets:
        return []

    recipes = grammar.recipes or []
    if not recipes:
        from ..models import Recipe, RecipeSlot

        recipes = [
            Recipe(id=i, name=nm, intent=intent, slots=[RecipeSlot(role=r, description=r) for r in roles], boldness=b)
            for i, nm, intent, roles, b in _DEFAULT_RECIPES
        ]

    angles = ANGLES[:]
    rng.shuffle(angles)
    comps = ["diagonal_tension", "poster_center", "split_world"]
    rng.shuffle(comps)
    used: set[str] = set()
    out: list[Cohort] = []

    for i in range(n):
        angle = angles[i % len(angles)]
        arch = comps[i % len(comps)]
        recipe = recipes[i % len(recipes)]
        slots: list[SlotFill] = []
        in_cohort: set[str] = set()
        for s in recipe.slots:
            role = s.role
            if role.startswith("text") or role in ("headline", "sub", "body", "cta", "logo_footer"):
                continue
            cands = candidates_for_role(role, assets, grammar)
            fresh = [a for a in cands if a.id not in used and a.id not in in_cohort]
            if not fresh:
                # prefer variety across concepts — but NEVER stamp the same asset
                # twice in one cohort; reuse an asset from another cohort first,
                # and place fewer pieces when nothing unused is left
                fresh = [a for a in assets if a.id not in in_cohort]
            pool = fresh
            if not pool:
                continue
            pick = pool[(i + 1) % len(pool)]
            if "logo" not in role:
                used.add(pick.id)
            in_cohort.add(pick.id)
            slots.append(
                SlotFill(
                    role=role,
                    asset_id=pick.id,
                    why=f"{pick.semantic or pick.name} — {pick.tags[0] if pick.tags else pick.kind} fits this angle",
                    placement=f"{role} layer, per recipe '{recipe.name}'",
                )
            )

        headline = _headline(use_case)
        copy = CopyBlock(
            headline=headline,
            sub=_SUB[angle],
            body=[f"{use_case.split('—')[0].strip()[:60]} — made simple.", "Set up in minutes."],
            cta=_CTA[angle],
        )
        # deterministic layout: composed archetype skeleton, then stamp the
        # recipe's elements into overlap-free zones against the pieces placed
        placements, fields = fallback_placements(copy, grammar, catalog, arch)
        taken = [p.rect for p in placements if p.kind in ("text", "shape", "image")]
        rects = place_element_rects(len(slots), taken, zones=element_zones(arch))
        for s, rect in zip(slots, rects):
            placements.append(
                Placement(kind="image", role=s.role, rect=rect, asset_id=s.asset_id, style={"fit": "contain"})
            )
        # coordinate() removed — judge_readability handles contrast on the real image

        lead = next((a for a in assets if any(s.asset_id == a.id for s in slots)), assets[0])
        color_story = ", ".join((lead.colors or ["brand navy"])[:2]) + f" — {_STORY[angle]}"
        out.append(
            Cohort(
                id=f"idea_{i + 1}",
                name=f"{recipe.name} · {angle.replace('_', ' ')} · {arch.replace('_', ' ')}",
                angle=angle,
                story=_STORY[angle],
                idea=f"{headline}: {_STORY[angle]} ({recipe.intent}) — composed as {arch.replace('_', ' ')}",
                color_story=color_story,
                recipe_id=recipe.id,
                boldness=recipe.boldness,
                copy=copy,
                slots=slots,
                placements=placements,
                bg_fields=fields,
                bg_story=f"{_STORY[angle]} — {recipe.intent}: a full scene with people, products and illustration elements around the pieces; smooth brand-colour fields under the copy; no text, no logos.",
                palette_refs=grammar.palette_refs or [],
            )
        )
    return out
