"""Auto-fix placement on demand: one judge-and-refine pass over a draft's layers.

The result is a new edit draft (child of the draft it ran on), so earlier hand
edits are kept and the change can be undone by going back to the parent.
"""
from __future__ import annotations

import logging
import time
from pathlib import Path

from . import edits, store
from .layout.refine import refine_manifest
from .models import EditDraft, Job, Variant

log = logging.getLogger("crux.autofix")

LABEL = "Auto-fix placement (1 pass)"
REFUSED = "refine: refused "


def variant_of(job: Job, draft_id: str) -> Variant | None:
    """The generated variant a draft descends from (its plan is the judge's context)."""
    by_id = {e.id: e for e in job.edits}
    seen: set[str] = set()
    cur = draft_id
    while cur and cur not in seen:
        seen.add(cur)
        if cur == "generated":
            return next((v for v in job.variants if v.id == job.selected), None)
        v = next((v for v in job.variants if v.id == f"{job.id}_{cur}"), None)
        if v:
            return v
        cur = by_id[cur].parent if cur in by_id else ""
    return None


def create_autofix_draft(brand_id: str, job_id: str, parent: str) -> EditDraft:
    from .flow import ensure_finalized, ensure_variant_drafts

    ensure_variant_drafts(brand_id, job_id)
    ensure_finalized(brand_id, job_id)
    job = store.load_job(brand_id, job_id)
    if not job:
        raise ValueError("job not found")
    parent = parent or "generated"
    parent_draft = next((e for e in job.edits if e.id == parent), None)
    if not parent_draft or not parent_draft.manifest:
        raise ValueError(f"draft '{parent}' not found")

    n = sum(1 for e in job.edits if e.id.startswith("edit-")) + 1
    draft = EditDraft(id=f"edit-{n}", parent=parent, instruction=LABEL, kind="autofix",
                      status="running", created=time.time())
    edir = store.job_dir(brand_id, job_id) / "edits" / draft.id
    edir.mkdir(parents=True, exist_ok=True)
    job.edits.append(draft)
    job.status = "editing"
    store.save_job(brand_id, job)

    manifest = edits.load_manifest(parent_draft.manifest)
    variant = variant_of(job, parent)
    plan = variant.brief if variant else None
    trajectory = (variant.trajectory if variant else "") or "layout"
    sheet = store.job_dir(brand_id, job_id) / f"{variant.id}_contact.png" if variant else None
    bg = edits.design_path_of(manifest)
    log.info("[%s] auto-fix %s from %s (%s-first)", job_id, draft.id, parent, trajectory)

    new_manifest, notes = refine_manifest(
        manifest, plan, store.load_catalog(brand_id), bg, edir, draft.id, trajectory,
        render=lambda m, b, out: edits.preview_of(m, b, Path(out)),
        sheet=str(sheet) if sheet else None, rounds=1,
        # a repeat auto-fix learns which of the last pass's fixes did not fit
        refused_before=[n[len(REFUSED):] for n in parent_draft.notes if n.startswith(REFUSED)],
    )
    new_manifest = edits.refit_text(new_manifest)
    mpath = edir / "manifest.json"
    edits.save_manifest(mpath, new_manifest)
    image = edits.preview_of(new_manifest, bg, edir / "preview.png") or parent_draft.image

    job = store.load_job(brand_id, job_id)
    draft = next(e for e in job.edits if e.id == draft.id)
    draft.notes = notes or ["no change needed"]
    draft.manifest, draft.image, draft.status = str(mpath), image, "done"
    job.status, job.error = "done", ""
    store.save_job(brand_id, job)
    return draft
