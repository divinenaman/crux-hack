"""Design planning: an LLM creative director invents each variant.

`plan_cohorts_llm` makes one call per variant (in parallel). The director gets
the user's request verbatim, today's date, the brand kit (palette, typography)
and the pool of real brand assets, and has full creative freedom inside the
brand and what the user asked for. It returns the concept, the copy, every
placed piece and the painter's prompt (`list[Cohort]`).

The only fixed rules are the ones the machinery needs: fractional rects, real
asset ids, no text overlaps, and no lettering in the painted scene.
"""
import json
import logging
import random
import re
from datetime import date
from pathlib import Path

from .. import llm, store
from .typesets import type_system
from ..models import Cohort, CopyBlock, Grammar, SlotFill
from .placements import sanitize_fields, sanitize_placements

log = logging.getLogger("crux.plan")

# a nudge per variant so parallel calls (which cannot see each other) spread out;
# the director may depart from it
ANGLES = [
    "witty_pain_point",
    "aspirational_gain",
    "social_proof",
    "playful_metaphor",
    "bold_contrast",
    "warm_reassurance",
]


def _is_element(a) -> bool:
    """Placeable elements only (logos, charms, shapes, cards) — never full
    ads/scenes. Full compositions must not be stamped into a new layout."""
    if a.cls != "element" or not a.directly_usable or a.kind in ("doc", "template", "photo-scene"):
        return False
    return True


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


DESIGN_SYSTEM = """You are the creative director for this brand. Design ONE ad for the user's request on a blank canvas.
You have full creative freedom inside two limits: the brand (its palette, typography, tone and real assets) and what the user asked for. Whatever the user asks for explicitly wins over your own taste.

Today is {today}. The request is the user's own words. Words meant for the VIEWER (a headline or line they wrote, offers, prices, codes, dates, names) appear in the copy exactly as written. Instructions about the design (colours, fonts, illustration style, mascot, logo rules, layout, number of variants) are instructions to you, never copy.

If the request names an occasion or season (New Year, Diwali, Black Friday, summer), the picture shows it at a glance (e.g. fireworks, diyas, snow) unless the user says otherwise; an offer, launch or announcement stays the hero.

This is variant {k} of {n}. {direction} If the request gives a line or direction for a specific variant number, use the one for variant {k}.

How it gets made: your placed pieces (text, real brand assets, shapes) are composited in code on top of a background that an image model paints from your bg_prompt; then a vision reviewer checks placement and readability against your image_plan.

Hard limits (the machinery needs them):
- rect = fractions [x, y, w, h] of the canvas. Text stays inside the canvas and never overlaps other text. Text size comes from its box: give big type a big box.
- kind "text": role headline|sub|body|cta (or stat|stat_label|source); content = the exact final string; style.color = font colour (hex), it must read on what is under it. Text has no box unless you place a shape under it (e.g. role "cta_pill").
- Data is drawn by code, never painted: for any number worth showing as a picture use kind "shape" with style {{"shape": "chart", "chart": {{...}}}}:
  donut {{"type": "donut", "value": 0-100, "color": hex, "track": hex}} (put its number as a text piece in the ring's centre);
  progress {{"type": "progress", "value": 0-100, "color", "track"}} (a thin wide rect);
  bars {{"type": "bars", "values": [numbers], "colors": [hex], "direction": "vertical"|"horizontal"}};
  dots {{"type": "dots", "value": k, "total": n<=40, "color", "track"}} (k of n people, days...).
  The numbers are exact; labels and values are separate text pieces beside the chart, never on bars or dots. An infographic should show most of its stats as charts, not only as big numbers.
- Typography is a design tool, not a label: follow type_system. Set style.font on every text piece from it, and use its treatments (type_system.style_keys: case, tracking, stroke, highlight, rotation, stack) where they make the idea land: a stacked headline with one huge word, a two-colour line, an outlined echo, a highlighted label. Display type can be enormous; small copy stays quiet.
- kind "image": asset_id = an exact id from element_pool, each asset at most once; use an asset only when it carries the idea (few or none is fine). A mascot, logo or product the user wants is its REAL asset from the pool; if the pool has none, leave it out. Every image except the logo carries style.stage: the setting it sits in within the painted scene (what it rests on or is framed by), without naming the asset, so it never floats in empty space.
- kind "shape": style {{"shape": "rect"|"circle"|"pill", "fill": "#hex", "stroke": "#hex", "strokeWidth": n, "radius": n}}; small pieces on top of the scene (a pill, a card, a ring), never a full-canvas background.
- bg_prompt = the complete, standalone prompt for the painter: scene, art style, palette by colour name, light and mood, and where it stays calm for the copy (light behind dark text, dark behind light text), with a setting at each image's position. The painter sees ONLY bg_prompt (never image_plan), so the visual idea must be in it: name the hero subject that carries the concept (the object, metaphor or scene), how big it is and where it sits, as the first sentence. A pale wash, soft glow or empty gradient is not a picture; calm zones behind copy are fine, but the hero must be painted. Leave the hero out only when a placed brand asset is the hero. The painter cannot write: no lettering, numbers, signs, screens, labels or symbol-shaped confetti anywhere, never the brand's assets, logo or characters (the real ones go on top), and nothing already placed (a placed flame means no painted flames).

The user reads your plan and may edit it before anything is made, so disclose the whole design: the design language, what each colour does, how the pieces are arranged and why each piece is where it is.

Output ONLY JSON:
{{"name": str, "idea": str, "insight": str, "trend": str, "focal": str,
 "design_language": {{"mood": "<the feeling, in a sentence>", "typography": "<fonts, weights, scale and contrast between levels>", "shapes": "<corner radii, pills, cards, lines: the shape vocabulary>", "imagery": "<illustration or photo style, rendering, light, texture>"}},
 "composition": "<3-5 sentences: how the pieces are arranged on the canvas, the reading order, balance, alignment and where space is left open>",
 "palette_roles": [{{"hex": "#hex", "use": "<what this colour does: background, headline ink, CTA, accent>"}}],
 "copy_zone": "top"|"bottom"|"left"|"right"|"top left"|"top right"|"bottom left"|"bottom right",
 "image_plan": "<5-8 sentences: the finished image as the viewer sees it, where the eye goes, and why each asset is where it is>",
 "bg_prompt": str, "palette": ["#hex"],
 "copy": {{"headline": str, "sub": str, "body": [str], "cta": str}},
 "placements": [{{"kind": "text"|"image"|"shape", "role": str, "rect": [x, y, w, h], "content": str, "asset_id": str, "style": {{}}, "why": "<one line: why this piece, here, at this size>"}}],
 "palette_refs": [str]}}
{format}"""


def _design_one(use_case: str, elements: list[dict], refs: list[dict], angle: str, grammar: Grammar,
                k: int, n: int, layout: tuple[str, str] | None = None, today: str = "", ratio: str = "",
                typeset: str = "brand", concept: dict | None = None) -> dict:
    """One variant's concept; asked again when the answer is unusable."""
    payload = {
        "request": use_case,
        "canvas_ratio": ratio or "1:1",  # width:height — rects are fractions of this canvas
        "brand": grammar.brand,
        "palette": grammar.palette or [],
        "type_system": type_system(typeset, grammar),
        "element_pool": elements,
        "reference_pool": refs,
    }
    fmt = ""
    if layout:
        fmt = "\n" + INFOGRAPHIC_COMPOSITION.replace("{comp_name}", layout[0]).replace("{comp_desc}", layout[1])
    if concept:  # the idea round chose this concept: build it
        payload["assigned_concept"] = concept
        direction = ("Build the assigned_concept: its device, the picture and the type move. Its recipe is a craft "
                     "reference (layout, type treatment, colour strategy), not something to copy.")
    else:
        direction = (f'Variants are designed separately, so commit to your own idea; as a nudge away from the obvious, '
                     f'lean toward "{angle.replace("_", " ")}" (depart from it if the request calls for something else).')
    system = DESIGN_SYSTEM.format(today=today or date.today().isoformat(), k=k, n=n, direction=direction, format=fmt)
    for attempt in range(DESIGN_ATTEMPTS):
        raw = llm.chat_text(
            system,
            json.dumps(payload, ensure_ascii=False),
            model="pro",
            json_mode=True,
            temperature=0.85,  # creative core: brave ideas, not tidy defaults
        )
        design = _parse(raw) if raw else {}
        if _usable(design):
            return design
        log.warning("[plan] variant %d attempt %d unusable (%d chars); asking again", k, attempt + 1, len(raw or ""))
    return {}


DESIGN_ATTEMPTS = 2


def _usable(design: dict) -> bool:
    """A concept the pipeline can build: a headline and placed pieces."""
    copy = design.get("copy") if isinstance(design, dict) else None
    return bool(isinstance(copy, dict) and str(copy.get("headline") or "").strip() and design.get("placements"))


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


IDEATE_SYSTEM = """You are the creative director for this brand. Pitch ideas for the user's request before anything is designed.
Today is {today}. Canvas ratio {ratio}. The request is the user's own words: honour every fact and direction in it.
The recipes are craft from great ads and infographics: borrow their devices (a visual metaphor, a hero object doing double duty, type as image, a bold split) and adapt them to this brand and request. Never copy their content.
A strong idea is a visual twist, not a topic: the object that becomes something else (a streak flame that is a calendar, a phone that is a passport), a scale surprise, a before/after split, type that is the picture. The picture must be paintable by an image model with no lettering and without the brand's own characters (those are placed on top as real assets).
Pitch {pitch} DIFFERENT ideas, then choose the {n} strongest: brave, instantly readable, on brand, on brief, and as different from each other as possible. A safe "nice scene with the headline on top" is never the strongest.

Output ONLY JSON: {{"ideas": [{{"idea": "<one line: the concept>", "device": "<the visual idea that makes it work>",
 "picture": "<what the painted image shows; it carries the concept>", "type_move": "<how the typography works: scale, stack, treatment>",
 "recipe_id": "<id of the recipe it borrows from, or empty>"}}], "chosen": [<indices of the {n} chosen ideas, best first>]}}"""

RECIPES_PATH = Path(__file__).with_name("recipes.json")
PITCH = 8
RECIPE_SAMPLE = 14


def recipes_for(use_case: str, rng: random.Random | None = None) -> list[dict]:
    """A sample of recipes in the request's format (infographic, or ad and social)."""
    try:
        recipes = json.loads(RECIPES_PATH.read_text())
    except (OSError, ValueError) as e:
        log.warning("[plan] recipes unavailable: %s", e)
        return []
    want = ("infographic",) if is_infographic(use_case) else ("ad", "social")
    pool = [r for r in recipes if r.get("format") in want] or recipes
    return (rng or random.Random()).sample(pool, min(RECIPE_SAMPLE, len(pool)))


def ideate(use_case: str, grammar: Grammar, elements: list[dict], n: int, today: str, ratio: str = "",
           rng: random.Random | None = None) -> list[dict]:
    """The idea round: pitch PITCH concepts from matching recipes, keep the n
    strongest. Each chosen concept carries its recipe. [] when it fails (the
    variants then fall back to angle nudges)."""
    recipes = recipes_for(use_case, rng)
    payload = {"request": use_case, "brand": grammar.brand, "palette": grammar.palette or [],
               "art_style": grammar.art_style, "assets": [e["name"] for e in elements], "recipes": recipes}
    system = IDEATE_SYSTEM.format(today=today, ratio=ratio or "1:1", pitch=max(PITCH, n + 2), n=n)
    try:
        raw = llm.chat_text(system, json.dumps(payload, ensure_ascii=False), model="pro", json_mode=True, temperature=0.95)
        data = _parse(raw) if raw else {}
    except Exception as e:  # ideas are a boost, never a blocker
        log.warning("[plan] idea round failed: %s", str(e)[:120])
        return []
    ideas = [i for i in (data.get("ideas") or []) if isinstance(i, dict) and i.get("idea")]
    chosen = []
    for k in data.get("chosen") or []:
        if isinstance(k, int) and 0 <= k < len(ideas) and ideas[k] not in chosen:
            chosen.append(ideas[k])
    chosen = (chosen + [i for i in ideas if i not in chosen])[:n]
    by_id = {r.get("id"): r for r in recipes}
    out = [{**c, "recipe": by_id.get(c.get("recipe_id"))} for c in chosen]
    log.info("[plan] idea round: %d pitched, chose %s", len(ideas), [c["idea"][:50] for c in out])
    return out


DESIGN_LANGUAGE_KEYS = ("mood", "typography", "shapes", "imagery")


def _design_language(raw) -> dict[str, str]:
    """The director's design language, strings only, known keys only."""
    if not isinstance(raw, dict):
        return {}
    return {k: str(raw[k]).strip()[:600] for k in DESIGN_LANGUAGE_KEYS if isinstance(raw.get(k), str) and raw[k].strip()}


def _palette_roles(raw) -> list[dict[str, str]]:
    """[{hex, use}] with a real hex; anything else is dropped."""
    out = []
    for r in raw if isinstance(raw, list) else []:
        if isinstance(r, dict) and re.fullmatch(r"#[0-9A-Fa-f]{6}", str(r.get("hex") or "")):
            out.append({"hex": r["hex"].upper(), "use": str(r.get("use") or "")[:160]})
    return out[:8]


def plan_cohorts_llm(
    brand_id: str,
    use_case: str,
    grammar: Grammar,
    n: int = 4,
    seed: int | None = None,
    folder: str = "",
    trajectories: list[str] | None = None,
    ratio: str = "",
    typeset: str = "brand",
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
    layouts = INFOGRAPHIC_LAYOUTS[:] if is_infographic(use_case) else []
    rng = random.Random(seed)
    rng.shuffle(angles)
    rng.shuffle(layouts)
    chosen = [angles[i % len(angles)] for i in range(n)]
    chosen_layout = [layouts[i % len(layouts)] if layouts else None for i in range(n)]
    today = date.today().isoformat()
    concepts = ideate(use_case, grammar, elements, n, today, ratio)

    # one compact design call per concept — run them concurrently
    ideas: dict[int, dict] = {}
    with ThreadPoolExecutor(max_workers=max(1, n)) as ex:
        futs = {
            ex.submit(_design_one, use_case, elements, refs, chosen[i], grammar, i + 1, n, chosen_layout[i], today, ratio, typeset,
                      concepts[i] if i < len(concepts) else None): i
            for i in range(n)
        }
        for fut in as_completed(futs):
            i = futs[fut]
            try:
                ideas[i] = fut.result()
            except Exception as e:  # one failed variant must not sink the others
                log.warning("[plan] variant %d failed: %s", i + 1, str(e)[:120])
                ideas[i] = {}

    out: list[Cohort] = []
    for i in range(n):
        c = ideas.get(i) or {}
        try:
            copy = CopyBlock.model_validate(c.get("copy") or {})
        except ValueError as e:
            log.warning("[plan] variant %d: copy unreadable (%s); dropped", i + 1, str(e)[:80])
            continue
        placements, promoted_bg = sanitize_placements(c.get("placements") or [], copy, catalog)
        if not copy.headline or not any(p.kind == "text" for p in placements):
            log.warning("[plan] variant %d: no usable design after %d attempts; dropped", i + 1, DESIGN_ATTEMPTS)
            continue
        # a full-canvas band the director placed as a shape becomes a background field
        fields = sanitize_fields(promoted_bg)

        # honour per-concept colourway picks + de-dupe placed assets across concepts
        slots = [
            SlotFill(role=p.role, asset_id=p.asset_id, why=str(p.style.get("fit") or "placed"), placement=f"{p.kind} at {[round(v,2) for v in p.rect]}")
            for p in placements
            if p.kind == "image" and p.asset_id
        ]
        palette_refs = [r for r in (c.get("palette_refs") or []) if isinstance(r, str) and r in ref_ids] or grammar.palette_refs or []
        bg_prompt = str(c.get("bg_prompt") or "")
        idea = str(c.get("idea") or "")
        out.append(
            Cohort(
                id=f"idea_{i+1}",
                name=str(c.get("name") or f"design {i+1}"),
                angle=str(c.get("angle") or chosen[i]),
                story=str(c.get("insight") or ""),
                idea=idea,
                color_story=str(c.get("color_story") or ""),
                recipe_id="",
                boldness=c.get("boldness") if c.get("boldness") in ("bold", "balanced", "simple") else "balanced",
                copy=copy,
                slots=slots,
                placements=placements,
                bg_fields=fields,
                bg_story=bg_prompt,
                palette_refs=palette_refs,
                insight=str(c.get("insight") or ""),
                trend=str(c.get("trend") or ""),
                copy_zone=str(c.get("copy_zone") or ""),
                image_plan=str(c.get("image_plan") or ""),
                bg_prompt=bg_prompt,
                focal=str(c.get("focal") or ""),
                palette=[h for h in (c.get("palette") or []) if isinstance(h, str) and h.startswith("#")][:5],
                design_language=_design_language(c.get("design_language")),
                composition=str(c.get("composition") or "")[:2000],
                palette_roles=_palette_roles(c.get("palette_roles")),
                trajectory=(trajectories or ["layout"])[i % len(trajectories or ["layout"])],
                inspiration=concepts[i]["recipe"]["name"] if i < len(concepts) and concepts[i].get("recipe") else "",
            )
        )
    return out


