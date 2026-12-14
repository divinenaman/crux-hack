import json
import logging
import threading
import time
from pathlib import Path

from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import config, edits, flow, store
from .models import EditDraft

app = FastAPI(title="Crux Agentic Image Editor")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

app.mount("/files", StaticFiles(directory=str(config.WORKSPACE)), name="files")


class BrandReq(BaseModel):
    id: str
    name: str = ""
    typeset: str = "brand"


class IngestReq(BaseModel):
    root: str = ""


class JobReq(BaseModel):
    use_case: str
    ratio: str = "1:1"
    variants: int = 4
    folder: str = ""


class EditReq(BaseModel):
    parent: str = ""
    instruction: str


class RunReq(BaseModel):
    ratio: str = ""


@app.get("/api/health")
def health():
    store.ensure_migrated()
    brands = store.list_brands()
    image_model = (
        config.FAL_IMAGE_MODEL
        if config.IMAGE_BACKEND == "fal"
        else config.CF_I2I_MODEL
        if config.IMAGE_BACKEND == "cloudflare"
        else config.image_model_label()
    )
    return {
        "ok": True,
        "brands": [b.id for b in brands],
        "agent_thinking": "deepseek-pro",
        "agent_vision": "deepseek-flash",
        "image_model": image_model,
    }


@app.get("/api/brands")
def brands():
    out = []
    for b in store.list_brands():
        d = b.model_dump()
        d["assets"] = len(store.load_catalog(b.id))
        d["jobs"] = len(store.list_jobs(b.id))
        out.append(d)
    return out


@app.post("/api/brands")
def create_brand(req: BrandReq):
    bid = "".join(c if c.isalnum() or c in "_-" else "_" for c in req.id.lower())[:32]
    if not bid:
        raise HTTPException(400, "bad id")
    from .brief import typesets

    if req.typeset not in typesets.TYPESETS:
        raise HTTPException(400, "unknown typography preset")
    b = store.create_brand(bid, req.name or bid, typeset=req.typeset)
    return b.model_dump()


@app.get("/api/typesets")
def list_typesets():
    """The type presets a brand or a request can pick."""
    from .brief import typesets

    return typesets.options()


class BrandPatch(BaseModel):
    typeset: str


@app.patch("/api/brands/{brand_id}")
def patch_brand(brand_id: str, req: BrandPatch):
    """Change the brand's default typography preset."""
    from .brief import typesets

    b = store.get_brand(brand_id)
    if not b:
        raise HTTPException(404, "brand not found")
    if req.typeset not in typesets.TYPESETS:
        raise HTTPException(400, "unknown typography preset")
    b.typeset = req.typeset
    store.save_brand(b)
    return b.model_dump()


@app.get("/api/brands/{brand_id}")
def get_brand(brand_id: str):
    b = store.get_brand(brand_id)
    if not b:
        raise HTTPException(404, "brand not found")
    d = b.model_dump()
    d["assets"] = len(store.load_catalog(brand_id))
    d["jobs"] = store.list_jobs(brand_id)
    d["tree"] = store.folder_tree(brand_id)
    g = store.load_grammar(brand_id)
    d["rules"] = {
        "brand": g.brand,
        "palette": g.palette,
        "context_rules": [r.model_dump() for r in g.context_rules],
        "techniques": [t.model_dump() for t in g.techniques],
        "logo_rules": g.logo_rules,
        "safe_zones": g.safe_zones,
        "donts": g.donts,
    }
    return d


@app.post("/api/brands/{brand_id}/ingest")
def ingest(brand_id: str, req: IngestReq):
    if not store.get_brand(brand_id):
        store.create_brand(brand_id)
    root = req.root or store.get_brand(brand_id).source_root or str(config.ROOT / "Brand Kit")
    if _ingest_state.get(brand_id, {}).get("running"):
        return {"ok": True, "status": "already_running", "root": root}
    threading.Thread(target=_ingest_bg, args=(brand_id, root), daemon=True).start()
    return {"ok": True, "status": "running", "root": root}


_ingest_state: dict[str, dict] = {}
_ingest_log = logging.getLogger("crux.ingest")


def _ingest_bg(brand_id: str, root: str):
    st = {"running": True, "root": root, "log": [], "result": None, "error": "", "started": time.time()}
    _ingest_state[brand_id] = st

    def on_log(m):
        _ingest_log.info("[%s] %s", brand_id, m)
        st["log"].append(str(m))

    _ingest_log.info("[%s] ingest started from %s", brand_id, root)
    try:
        st["result"] = flow.ingest(brand_id, root, on_log=on_log)
        _ingest_log.info("[%s] ingest finished", brand_id)
    except Exception as e:
        _ingest_log.exception("[%s] ingest failed", brand_id)
        st["error"] = str(e)
    st["running"] = False
    st["finished"] = time.time()


@app.get("/api/brands/{brand_id}/ingest_status")
def ingest_status(brand_id: str):
    return _ingest_state.get(brand_id) or {"running": False, "log": [], "result": None}


@app.post("/api/brands/{brand_id}/upload")
async def upload_assets(brand_id: str, files: list[UploadFile] = File(...)):
    """Drop files from the UI — saved under workspace/uploads and indexed in the background."""
    if not store.get_brand(brand_id):
        store.create_brand(brand_id)
    if not files:
        raise HTTPException(400, "no files")
    dest = config.WORKSPACE / "uploads" / brand_id / str(int(time.time() * 1000))
    dest.mkdir(parents=True, exist_ok=True)
    n = 0
    for f in files:
        name = Path(f.filename or "asset.png").name
        if Path(name).suffix.lower() not in (".png", ".jpg", ".jpeg", ".webp", ".svg"):
            continue
        (dest / name).write_bytes(await f.read())
        n += 1
    if not n:
        raise HTTPException(400, "no supported image files (png/jpg/webp/svg)")
    if _ingest_state.get(brand_id, {}).get("running"):
        # chain: index after the current run finishes
        def _chain():
            while _ingest_state.get(brand_id, {}).get("running"):
                time.sleep(0.5)
            _ingest_bg(brand_id, str(dest))

        threading.Thread(target=_chain, daemon=True).start()
    else:
        threading.Thread(target=_ingest_bg, args=(brand_id, str(dest)), daemon=True).start()
    return {"ok": True, "root": str(dest), "files": n, "status": "running"}


@app.get("/api/brands/{brand_id}/tree")
def tree(brand_id: str):
    return store.folder_tree(brand_id)


@app.get("/api/brands/{brand_id}/assets")
def assets(
    brand_id: str,
    folder: str = "",
    q: str = "",
    kind: str = "",
    color: str = "",
    use_case: str = "",
    mismatch: int = 0,
):
    out = store.query_assets(brand_id, folder=folder, q=q, kind=kind, color=color, use_case=use_case, mismatch=bool(mismatch))
    return [a.model_dump() for a in out]


@app.get("/api/brands/{brand_id}/rules")
def rules(brand_id: str):
    g = store.load_grammar(brand_id)
    return g.model_dump()


@app.get("/api/brands/{brand_id}/jobs")
def jobs(brand_id: str):
    return store.list_jobs(brand_id)


def _run_safe(job_id: str, brand_id: str, ratio: str):
    try:
        flow.run_job(job_id, brand_id, ratio or None)
    except Exception as e:
        job = store.load_job(brand_id, job_id)
        if job:
            job.status = "failed"
            job.error = str(e)
            job.log.append(f"error: {e}")
            store.save_job(brand_id, job)


@app.post("/api/brands/{brand_id}/jobs")
def create_job(brand_id: str, req: JobReq):
    if not store.get_brand(brand_id):
        raise HTTPException(404, "brand not found")
    job = flow.create_job(brand_id, req.use_case, req.ratio, req.variants, req.folder)
    threading.Thread(target=_run_safe, args=(job.id, brand_id, req.ratio), daemon=True).start()
    return job.model_dump(by_alias=True)


@app.post("/api/brands/{brand_id}/jobs/{job_id}/run")
def run_job(brand_id: str, job_id: str, req: RunReq | None = None):
    if not store.load_job(brand_id, job_id):
        raise HTTPException(404, "not found")
    threading.Thread(target=_run_safe, args=(job_id, brand_id, req.ratio if req else ""), daemon=True).start()
    return {"ok": True, "id": job_id}


@app.get("/api/brands/{brand_id}/jobs/{job_id}")
def get_job(brand_id: str, job_id: str):
    job = store.load_job(brand_id, job_id)
    if not job:
        raise HTTPException(404, "not found")
    _ensure_generated(brand_id, job)
    return job.model_dump(by_alias=True)


def _manifest_path(brand_id: str, job_id: str, draft: str) -> Path:
    jdir = store.job_dir(brand_id, job_id)
    if draft in ("", "generated"):
        return jdir / "manifest.json"
    return jdir / "edits" / draft / "manifest.json"


def _ensure_generated(brand_id: str, job) -> None:
    """Backfill a 'generated' root draft on old jobs so they stay editable."""
    if job.status not in ("done", "failed"):
        return  # a run is live — never clobber its state with a stale snapshot
    if any(e.id == "generated" for e in job.edits):
        return
    mpath = _manifest_path(brand_id, job.id, "generated")
    if not mpath.exists():
        return
    sel = next((v for v in job.variants if v.id == job.selected), None)
    image = (sel.image if sel else "") or ""
    try:
        data = json.loads(mpath.read_text())
        image = data.get("design_src") or image
    except Exception:
        pass
    job.edits.insert(
        0,
        EditDraft(
            id="generated",
            parent="",
            instruction=job.use_case,
            kind="generate",
            image=image,
            manifest=str(mpath),
            status="done",
            created=time.time(),
            notes=["backfilled editable canvas"],
        ),
    )
    store.save_job(brand_id, job)


@app.get("/api/brands/{brand_id}/jobs/{job_id}/manifest")
def get_manifest(brand_id: str, job_id: str, draft: str = "generated"):
    p = _manifest_path(brand_id, job_id, draft)
    if not p.exists():
        raise HTTPException(404, "manifest not ready")
    return FileResponse(p)


@app.get("/api/brands/{brand_id}/jobs/{job_id}/edits/{edit_id}")
def get_edit(brand_id: str, job_id: str, edit_id: str):
    job = store.load_job(brand_id, job_id)
    if not job:
        raise HTTPException(404, "not found")
    for e in job.edits:
        if e.id == edit_id:
            return e.model_dump()
    raise HTTPException(404, "edit not found")


def _edit_safe(brand_id: str, job_id: str, parent: str, instruction: str, runner=None):
    try:
        if runner is not None:
            runner(brand_id, job_id, parent)
        else:
            create_edit_draft(brand_id, job_id, parent, instruction)
    except Exception as e:
        logging.getLogger("crux.edit").exception("[%s] edit on %s failed", job_id, parent)
        job = store.load_job(brand_id, job_id)
        if job:
            for e_ in job.edits:
                if e_.status == "running":
                    e_.status = "failed"
                    e_.notes = [str(e)]
            job.status = "done"
            job.error = f"edit failed: {e}"
            job.log.append(f"edit error: {e}")
            store.save_job(brand_id, job)


@app.post("/api/brands/{brand_id}/jobs/{job_id}/edits")
def post_edit(brand_id: str, job_id: str, req: EditReq):
    job = store.load_job(brand_id, job_id)
    if not job:
        raise HTTPException(404, "not found")
    if job.status != "done":
        raise HTTPException(400, "job not finished")
    threading.Thread(target=_edit_safe, args=(brand_id, job_id, req.parent, req.instruction), daemon=True).start()
    return {"ok": True}


class AutofixReq(BaseModel):
    parent: str = ""
    chat_id: str = ""


@app.post("/api/brands/{brand_id}/jobs/{job_id}/autofix")
def post_autofix(brand_id: str, job_id: str, req: AutofixReq):
    """One judge-and-refine pass on a draft's placement; the result is a new draft.
    With chat_id, the chat shows it starting and posts the result when ready."""
    from .autofix import LABEL, create_autofix_draft

    job = store.load_job(brand_id, job_id)
    if not job:
        raise HTTPException(404, "not found")
    if job.status != "done":
        raise HTTPException(409, "the job is busy; try again when it is done")
    parent = req.parent or "generated"
    if req.chat_id:
        _chat_or_404(brand_id, req.chat_id)
        n_before = sum(1 for e in job.edits if e.id.startswith("edit-"))
        chat_mod.post(brand_id, req.chat_id, "user", f"{LABEL} on {parent}")
        threading.Thread(target=chat_mod.watch_edit, args=(brand_id, req.chat_id, job_id, n_before), daemon=True).start()
    threading.Thread(
        target=_edit_safe, args=(brand_id, job_id, parent, "", create_autofix_draft), daemon=True
    ).start()
    return {"ok": True}


def create_edit_draft(brand_id: str, job_id: str, parent: str, instruction: str):
    job = store.load_job(brand_id, job_id)
    if not job:
        raise ValueError("job not found")
    parent = parent or "generated"
    _ensure_generated(brand_id, job)
    parent_draft = next((e for e in job.edits if e.id == parent), None)
    if not parent_draft:
        raise ValueError(f"parent draft '{parent}' not found")

    n = sum(1 for e in job.edits if e.id.startswith("edit-")) + 1
    edit_id = f"edit-{n}"
    edir = store.job_dir(brand_id, job_id) / "edits" / edit_id
    edir.mkdir(parents=True, exist_ok=True)

    draft = EditDraft(
        id=edit_id,
        parent=parent,
        instruction=instruction,
        status="running",
        created=time.time(),
    )
    job.edits.append(draft)
    job.status = "editing"
    store.save_job(brand_id, job)

    flow.ensure_finalized(brand_id, job_id)  # real layers ready before editing
    job = store.load_job(brand_id, job_id)
    parent_draft = next((e for e in job.edits if e.id == parent), None)
    draft = next((e for e in job.edits if e.id == edit_id), None)
    if not parent_draft or not draft:
        raise ValueError("draft state lost during finalize")

    manifest = edits.load_manifest(parent_draft.manifest)
    plan = edits.classify_edit(instruction, manifest, brand_id=brand_id)
    ops = plan.get("ops") or []
    draft.ops = ops
    draft.kind = edits.kind_of(ops)

    new_manifest = dict(manifest)
    new_manifest["layers"] = [dict(l) for l in manifest.get("layers", [])]

    image = parent_draft.image
    # 1) layer ops — edit / remove / reposition / change_text / add_text /
    #    change_asset / change_color / add_asset — mutate the manifest deterministically
    new_manifest, notes, bg_op = edits.apply_ops(new_manifest, ops, brand_id)
    draft.notes.extend(notes)
    # 2) re-fit copy after content/box changes, then persist the layer state
    new_manifest = edits.refit_text(new_manifest)
    # 3) readability judgement of the updated wireframe (label vs container)
    new_manifest, cnotes = edits.judge_wireframe_layers(new_manifest)
    draft.notes.extend(cnotes)
    if cnotes:
        new_manifest = edits.refit_text(new_manifest)
    # 4) background LAST — the wireframe reference shows the UPDATED layers
    if bg_op is not None:
        out = edir / "bg.png"
        bg, f_prompt, wire = edits.repaint_background(
            new_manifest, bg_op.get("prompt") or instruction, out, brand_id=brand_id, workdir=edir
        )
        draft.fill_prompt = f_prompt
        draft.ref_image = wire
        draft.notes.append(f"background: {(bg_op.get('prompt') or '')[:80]}")
        image = bg
    if ops:
        # fresh flattened preview of bg + layers
        image = edits.preview_of(new_manifest, edits.design_path_of(new_manifest) or image, edir / "preview.png") or image
        # 5) vision readability judgement on the composite — text/container
        #    recolours apply here; "background" flags repaint with forced fields
        #    when a new background was requested, else flip the piece's ink
        flags = edits.judge_readability(image, new_manifest)
        if flags:
            new_manifest, jnotes, overrides = edits.apply_readability(new_manifest, flags)
            draft.notes.extend(jnotes)
            if overrides and bg_op is not None:
                bg2, fp2, wire2 = edits.repaint_background(
                    new_manifest,
                    bg_op.get("prompt") or instruction,
                    edir / "bg.png",
                    brand_id=brand_id,
                    workdir=edir,
                    field_overrides=overrides,
                )
                draft.fill_prompt = (draft.fill_prompt + "\n\n[readability repaint]\n" + fp2) if draft.fill_prompt else fp2
                draft.ref_image = wire2
                image = bg2
            elif overrides:
                for role, fcol in overrides.items():
                    ink = edits._readable_ink(fcol)
                    new_manifest = edits.apply_ops(new_manifest, [{"op": "change_color", "role": role, "color": ink}], brand_id)[0]
                    draft.notes.append(f"background flag on {role} → text set {ink} (no repaint)")
            new_manifest = edits.refit_text(new_manifest)
            image = edits.preview_of(new_manifest, edits.design_path_of(new_manifest) or image, edir / "preview.png") or image

    mpath = edir / "manifest.json"
    edits.save_manifest(mpath, new_manifest)
    draft.image = image
    draft.manifest = str(mpath)
    draft.status = "done"
    job.status = "done"
    job.error = ""
    store.save_job(brand_id, job)
    return draft


@app.get("/api/brands/{brand_id}/refs/{asset_id}")
def get_asset_file(brand_id: str, asset_id: str):
    asset = store.get_asset(brand_id, asset_id)
    if not asset or not Path(asset.png).exists():
        raise HTTPException(404, "asset not found")
    return FileResponse(asset.png)



# ── brand chat: ingest, generate and edit from one conversation ─────────────
from . import chat as chat_mod  # noqa: E402


class ChatMsgReq(BaseModel):
    text: str


def _create_job(brand_id: str, brief: str, ratio: str, n: int, typeset: str = "") -> str:
    return flow.create_job(brand_id, brief, ratio, n, "", typeset=typeset).id


def _start_run(brand_id: str, job_id: str, ratio: str) -> None:
    threading.Thread(target=_run_safe, args=(job_id, brand_id, ratio), daemon=True).start()


def _start_edit(brand_id: str, job_id: str, parent: str, instruction: str) -> None:
    threading.Thread(target=_edit_safe, args=(brand_id, job_id, parent, instruction), daemon=True).start()


CHAT_STARTERS = {"create": _create_job, "plan": flow.plan_job, "run": _start_run, "edit": _start_edit}


def _chat_or_404(brand_id: str, chat_id: str) -> dict:
    c = chat_mod.load_chat(brand_id, chat_id)
    if c is None:
        raise HTTPException(404, "chat not found")
    return c


@app.get("/api/brands/{brand_id}/chats")
def list_chats(brand_id: str):
    return chat_mod.list_chats(brand_id)


@app.post("/api/brands/{brand_id}/chats")
def new_chat(brand_id: str):
    if not store.get_brand(brand_id):
        raise HTTPException(404, "brand not found")
    return chat_mod.create_chat(brand_id)


@app.get("/api/brands/{brand_id}/chats/{chat_id}")
def get_chat(brand_id: str, chat_id: str, after: int = 0):
    c = _chat_or_404(brand_id, chat_id)
    return {**c, "messages": c["messages"][max(0, after):], "total": len(c["messages"])}


@app.post("/api/brands/{brand_id}/chats/{chat_id}/messages")
def chat_message(brand_id: str, chat_id: str, req: ChatMsgReq):
    _chat_or_404(brand_id, chat_id)
    text = req.text.strip()[:4000]
    if not text:
        raise HTTPException(400, "empty message")
    chat_mod.post(brand_id, chat_id, "user", text)
    threading.Thread(target=chat_mod.reply, args=(brand_id, chat_id, CHAT_STARTERS), daemon=True).start()
    return {"ok": True}


class FocusReq(BaseModel):
    job_id: str
    draft: str


@app.post("/api/brands/{brand_id}/chats/{chat_id}/focus")
def chat_focus(brand_id: str, chat_id: str, req: FocusReq):
    """Choose the variant / draft the next edit applies to."""
    _chat_or_404(brand_id, chat_id)
    if not store.load_job(brand_id, req.job_id):
        raise HTTPException(404, "job not found")
    chat_mod.focus(brand_id, chat_id, req.job_id, req.draft)
    return {"ok": True}


@app.post("/api/brands/{brand_id}/chats/{chat_id}/upload")
async def chat_upload(brand_id: str, chat_id: str, files: list[UploadFile] = File(...)):
    """Brand kit files dropped into the chat: saved, indexed, progress posted."""
    _chat_or_404(brand_id, chat_id)
    names = [Path(f.filename or "").name for f in files]
    res = await upload_assets(brand_id, files)
    chat_mod.post(brand_id, chat_id, "user", f"Uploaded {res['files']} file(s): {', '.join(names)[:300]}")
    threading.Thread(target=chat_mod.watch_ingest,
                     args=(brand_id, chat_id, lambda: _ingest_state.get(brand_id)), daemon=True).start()
    return res


class ApproveReq(BaseModel):
    brief: str = Field("", max_length=4000)
    ratio: str = ""
    typeset: str = ""
    variants: int = Field(0, ge=0, le=chat_mod.MAX_VARIANTS)


@app.post("/api/brands/{brand_id}/chats/{chat_id}/proposals/{msg_id}/approve")
def approve_proposal(brand_id: str, chat_id: str, msg_id: str, req: ApproveReq):
    """Proposal approved (with the user's ratio / variant count): plan only."""
    _chat_or_404(brand_id, chat_id)
    if req.ratio and req.ratio not in chat_mod.RATIOS:
        raise HTTPException(400, f"ratio must be one of {', '.join(chat_mod.RATIOS)}")
    from .brief import typesets

    if req.typeset and req.typeset not in typesets.TYPESETS:
        raise HTTPException(400, "unknown typography preset")
    try:
        job_id = chat_mod.approve_proposal(brand_id, chat_id, msg_id, CHAT_STARTERS,
                                           brief=req.brief, ratio=req.ratio, variants=req.variants or None,
                                           typeset=req.typeset)
    except chat_mod.ProposalError as e:
        raise HTTPException(409, str(e)) from e
    return {"ok": True, "job_id": job_id}


class PlanEditsReq(BaseModel):
    edits: list[dict] = Field(default_factory=list, max_length=chat_mod.MAX_VARIANTS)


@app.post("/api/brands/{brand_id}/chats/{chat_id}/proposals/{msg_id}/generate")
def generate_from_plan(brand_id: str, chat_id: str, msg_id: str, req: PlanEditsReq):
    """Plan approved (with the user's edits): paint and compose it."""
    from .brief.plan_edit import PlanEditError

    _chat_or_404(brand_id, chat_id)
    try:
        job_id = chat_mod.generate_from_plan(brand_id, chat_id, msg_id, req.edits, CHAT_STARTERS)
    except PlanEditError as e:
        raise HTTPException(400, str(e)) from e
    except chat_mod.ProposalError as e:
        raise HTTPException(409, str(e)) from e
    return {"ok": True, "job_id": job_id}
