# Crux: from brand kit to editable creative

Crux turns a campaign brief and a brand kit into image concepts whose layout,
copy, and brand assets remain editable after generation. Its defining choice is
to plan and render the foreground **before** generating pixels.

> **Models propose; code owns fidelity.** The image model creates a scene. The
> renderer owns the exact copy, placement, selected brand assets, and final layer
> structure.

## The pipeline at a glance

```text
Brief + brand kit
  → Ingest: assets, metadata, palette, typography, rules
  → Plan: creative director LLM per variant: concept, copy, placements, scene prompt
    (chat: the user approves the proposal, then reviews and edits the plans)
  → Proof: transparent PNG of the foreground at final positions
  → Generate: background scene guided by the proof
  → Review: vision judge fixes placement and readability (≤ 2 rounds)
  → Composite: exact text + brand assets + shapes over the generated scene
  → Package: editable manifest and canvas
  → Edit: change copy, geometry, assets, or background independently
```

```mermaid
flowchart LR
    A["Brief + brand kit"] --> B["Ingest<br/>catalog · palette · rules"]
    B --> C["Plan<br/>copy · placements · contrast"]
    C --> D["Transparent proof<br/>text · assets · shapes"]
    D --> E["Image generation<br/>background scene"]
    E --> F["Deterministic composite<br/>exact foreground over scene"]
    F --> G["Layered manifest<br/>raster · image · shape · text"]
    G --> H["Canvas edit / export"]
```

## Stage inputs and outputs

| Stage | Input | Output | What stays deterministic |
|---|---|---|---|
| **Ingest** | Brand-kit images, vector marks, optional rules | Brand catalog, normalized assets, palette and metadata | Source asset identity and recorded metadata |
| **Plan** | User brief, brand catalog and rules | One or more concepts with copy, selected assets, rectangles, styles and background intent | Planned copy and layer geometry |
| **Proof** | Planned concept | Transparent PNG showing foreground at final positions | Text glyphs, font/color, asset pixels, shapes and z-order |
| **Generate** | Proof/reference plus scene prompt | Background image | The model controls generated pixels; it may echo reference details |
| **Composite** | Background plus plan | Final raster preview | Exact planned foreground is drawn by application code |
| **Package** | Plan and image paths | JSON manifest with editable layer records | Layer types, content, bounds, styles and asset references |
| **Edit** | Existing manifest and user instruction | Updated draft/manifest and preview | Supported text, image, shape and background operations are applied to their corresponding layers |

### Plan (the creative director)

One LLM call per variant, in parallel (`backend/app/brief/fastplan.py`). The
director gets the user's request verbatim, today's date, the brand kit (palette,
typography) and the pool of real brand assets, and has full creative freedom
inside the brand and what the user asked for. Words meant for the viewer (a line
the user wrote, offers, prices, codes, dates) go into the copy exactly; design
instructions (colours, fonts, style) stay instructions. An occasion in the
request (New Year, Diwali...) shows in the picture by default. Each variant gets a
different nudge (an angle) so parallel calls spread out; there are no fixed
composition templates and no rule-based fallback planner: an unusable answer is
asked again, then the variant is dropped.

The only fixed rules are the ones the machinery needs: fractional rects, real
asset ids, no text-text overlap, and no lettering in the painted scene.

### Mechanical checks (code)

- Typesetting (`layout/system.py`): the planner's position, size and weight are
  kept; text is fitted to its box (never under a phone-readable floor), kept in
  the 6% safe area, stacked without overlap; a CTA pill hugs its label; a raster
  is never blown up past its pixels.
- Collisions (`layout/judge.py`): text over text, art over lettering (even one
  letter of a long headline), art stacked on art, anything on the logo. When one
  is left the reasoning model moves pieces (`fix_collisions`).
- Logo colourway (`compose/backing.py`): the logo takes the sibling (green,
  white...) that contrasts with the pixels painted under it.

No code recolours text or paints scrims, cards or glows: readability is the
review's job.

### Review (placement and readability)

After the background is painted (both trajectories), a vision judge compares the
render with the creative plan and the asset sheet, and fixes it, up to
`MAX_JUDGE_ROUNDS` (default 2) times (`backend/app/layout/refine.py`): move,
resize or drop art; move copy blocks (copy far apart is reviewed as separate
blocks; copy is locked in layout-first designs); recolour a text's ink or a
pill's fill (preferring the brand palette); switch the logo's colourway.
The **Auto-fix placement** button on a chat card runs one more pass on that draft
(`POST /api/brands/{brand}/jobs/{job}/autofix` with `{parent, chat_id}`); the
result is a new child draft, and a repeat run is told which fixes did not fit.

## Chat: the user approves before anything is made

In the brand chat the agent never starts a run itself. Its `propose_design`
tool posts a **proposal card** (`backend/app/chat.py`, `frontend/src/components/ProposalCard.jsx`):

1. **Proposal** — the brief, number of variants (1–4) and aspect ratio
   (`1:1`, `4:5`, `9:16`, `16:9`). The user can change all three, then approves:
   `POST /api/brands/{brand}/chats/{chat}/proposals/{msg}/approve` with
   `{brief, ratio, variants}`.
2. **Plan** — the creative director plans each variant only (`flow.plan_job`,
   saved as `job.plans`; nothing is painted). The planner is told the canvas ratio.
3. **Plan review** — the full plan per variant, as the director wrote it:
   concept, insight, focal point and style; the finished image; the design
   language (mood, typography, shapes, imagery); each colour and what it does;
   the composition; a to-scale layout map (live as the user edits); every text
   piece with its font, weight, colour, alignment, position and reason; every
   brand asset with its position, what it sits on and why (swap for another kit
   asset or remove it); shapes; and the background-scene prompt. Editable: name,
   finished image, design language, composition, text, assets, scene. Then **Generate**:
   `POST …/proposals/{msg}/generate` with `{edits: [{variant, name?, image_plan?,
   bg_prompt?, composition?, design_language?: {mood|typography|shapes|imagery},
   texts: {piece: text}, assets: {piece: asset_id | ""}}]}`. The review step reads
   the design language and composition too.
   Edits are checked first (`backend/app/brief/plan_edit.py`): a wrong piece
   index or an asset not in the kit is refused (400) and nothing starts.
4. **Generate** — `run_job` paints exactly the approved plans; progress shows
   in the run card as before.

Each step runs once per card: a second approve or generate returns 409.

### Current image-model path

- **Configured default for new Fal image edits:** `fal-ai/bytedance/seedream/v5/lite/edit`
- **Configured Fal text-to-image fallback:** `fal-ai/bytedance/seedream/v5/lite/text-to-image`
- **Backend selector:** `IMAGE_BACKEND=fal`
- Model routes can be overridden with `FAL_IMAGE_MODEL` and `FAL_T2I_MODEL`.
- `IMAGE_BACKEND=openai` paints with `OPENAI_IMAGE_MODEL` (default `gpt-image-2.5-flare`);
  `OPENAI_IMAGE_MODE=direct|batch` picks direct Images API calls or one Batch API
  job per group of parallel draws (see SETUP.md). A transparent wireframe is
  flattened onto white before it is sent (its holes hide black pixels, which the
  model would paint back as a dark smudge). No mask is sent: the prompt says the
  blank canvas is empty and asks for a full-bleed scene behind the pieces.

The model is responsible for the background, not exact copy composition. For an
edit, Crux sends the transparent proof as the visual reference and asks for a
text-free scene around the mapped foreground. Since edit models can copy or
reinterpret visible reference pixels, the final compositor draws the real text
and assets again. That preserves the exact foreground but **does not guarantee**
that the model never echoes it in the background.

The clean examples below use Seedream 5.0 Lite **text-to-image** backgrounds,
then composite the planned foreground. This avoids exposing visible copy to the
image model for these demonstration images. It is intentionally distinct from
the configured **Edit** default used for new jobs.

## Example stages

These are independently created illustrative concepts, not official NASA or
Xero campaigns. The page uses curated static exports; it does not need job
records, a database, or brand catalogs at runtime.

| Example | Brand input | Transparent plan | Generated background | Final composite |
|---|---|---|---|---|
| **NASA / Artemis** | ![NASA Skylab brand reference](../frontend/public/workflow/examples/nasa-kit.jpg) | ![NASA transparent layout proof](../frontend/public/workflow/examples/nasa-layout.png) | ![NASA generated background](../frontend/public/workflow/examples/nasa-background.jpg) | ![NASA final composite](../frontend/public/workflow/examples/nasa-final.jpg) |
| **Xero / small business** | ![Xero mark](../frontend/public/workflow/examples/xero-kit.jpg) | ![Xero transparent layout proof](../frontend/public/workflow/examples/xero-layout.png) | ![Xero generated background](../frontend/public/workflow/examples/xero-background.jpg) | ![Xero final composite](../frontend/public/workflow/examples/xero-final.jpg) |

Transparent proof images are PNGs. The website places them on a CSS checkerboard
so it is clear that black is not the canvas background; it is transparent space.

## What can be produced and edited

- Multiple layout concepts from one brief, including square, portrait, story and
  landscape aspect ratios.
- Brand-oriented social ads, campaign posters, promotional tiles, and other
  image-and-copy compositions.
- Live text layers with exact strings, font styling, color, alignment and bounds.
- Separate image layers for brand assets, separate shape layers, and a
  background raster.
- Iterations that target copy, geometry, asset selection, or background rather
  than regenerating a flattened final.
- Stage artifacts for inspection: layout proof, model reference, fill prompt,
  generated background, final composition and manifest.

## Artifact structure

Generated runtime jobs are stored under:

```text
workspace/brands/<brand-id>/jobs/<job-id>/
├── <variant>_layout.png       # transparent foreground proof
├── <variant>_bg_wire.png      # recorded reference used for background fill
├── <variant>_bg.png           # generated background raster
├── <variant>_design.png       # preview composite
└── manifest.json              # background + editable layer descriptions
```

The manifest represents the final composition as a background raster plus typed
layers (`image`, `shape`, and `text`). The editor can therefore change an
individual piece without treating the whole design as one image.

The workflow page is a static React view at `/workflow`. Its images live in
`frontend/public/workflow/examples/`, so deploying the frontend does not require
copying workspace asset catalogs or job/database state.
