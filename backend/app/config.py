import os
from pathlib import Path
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[2]
load_dotenv(ROOT / "backend" / ".env")

WORKSPACE = Path(os.getenv("WORKSPACE_DIR", ROOT / "workspace"))
BRANDS_DIR = WORKSPACE / "brands"
ASSETS_DIR = WORKSPACE / "assets"
LEGACY_JOBS_DIR = WORKSPACE / "jobs"
OUT_DIR = WORKSPACE / "out"
GRAMMAR_PATH = WORKSPACE / "grammar" / "grammar.json"
CATALOG_PATH = WORKSPACE / "catalog.json"

for d in (BRANDS_DIR, ASSETS_DIR):
    d.mkdir(parents=True, exist_ok=True)


def brand_dir(brand_id: str) -> Path:
    d = BRANDS_DIR / brand_id
    for sub in ("assets", "jobs", "out", "grammar"):
        (d / sub).mkdir(parents=True, exist_ok=True)
    return d


def brand_assets_dir(brand_id: str) -> Path:
    return brand_dir(brand_id) / "assets"


def brand_jobs_dir(brand_id: str) -> Path:
    return brand_dir(brand_id) / "jobs"


def brand_out_dir(brand_id: str) -> Path:
    return brand_dir(brand_id) / "out"


def brand_catalog_path(brand_id: str) -> Path:
    return brand_dir(brand_id) / "catalog.json"


def brand_grammar_path(brand_id: str) -> Path:
    return brand_dir(brand_id) / "grammar" / "grammar.json"


DEEPSEEK_PRO_KEY = os.getenv("DEEPSEEK_PRO_KEY", "")
DEEPSEEK_FLASH_KEY = os.getenv("DEEPSEEK_FLASH_KEY", "")
DEEPSEEK_PRO_BASE = os.getenv("DEEPSEEK_PRO_BASE", "https://crux-hackathon-swe.openai.azure.com/openai/v1/")
DEEPSEEK_FLASH_BASE = os.getenv("DEEPSEEK_FLASH_BASE", "https://crux-hackathon-eus2.openai.azure.com/openai/v1/")
DEEPSEEK_PRO_MODEL = os.getenv("DEEPSEEK_PRO_MODEL", "DeepSeek-V4-Pro")
DEEPSEEK_FLASH_MODEL = os.getenv("DEEPSEEK_FLASH_MODEL", "DeepSeek-V4.1-Flash")
OPENAI_IMAGE_KEY = os.getenv("OPENAI_IMAGE_KEY", "")

# LiteLLM gateway (single endpoint for text/vision + image gen)
LITELLM_KEY = os.getenv("LITELLM_KEY", "")
LLM_BASE = os.getenv("LLM_BASE", "https://grid.ai.juspay.net").rstrip("/")
LLM_MODEL = os.getenv("LLM_MODEL", "open-fast")  # text + vision
IMAGE_MODEL = os.getenv("IMAGE_MODEL", "gemini-3.1-pro")  # via litellm chat (fallback)

# Image backend: "fal" | "cloudflare" | "openai" | "litellm"
IMAGE_BACKEND = os.getenv("IMAGE_BACKEND", "fal")

# OpenAI GPT image (IMAGE_BACKEND=openai). gpt-image-2.5-flare is the cheapest.
# OPENAI_IMAGE_MODE: "direct" (one Images API call per draw) or "batch" (draws
# arriving within OPENAI_BATCH_WINDOW_S go out as one Batch API job: ~half the
# price, but results can take up to OpenAI's 24 h completion window).
OPENAI_IMAGE_MODEL = os.getenv("OPENAI_IMAGE_MODEL", "gpt-image-2.5-flare")
OPENAI_IMAGE_BASE = os.getenv("OPENAI_IMAGE_BASE", "")
OPENAI_IMAGE_MODE = os.getenv("OPENAI_IMAGE_MODE", "direct").strip().lower()
OPENAI_BATCH_WINDOW_S = float(os.getenv("OPENAI_BATCH_WINDOW_S", "3"))
OPENAI_BATCH_POLL_S = float(os.getenv("OPENAI_BATCH_POLL_S", "15"))
OPENAI_BATCH_TIMEOUT_S = float(os.getenv("OPENAI_BATCH_TIMEOUT_S", "86400"))

# fal.ai (queue API) — edit model paints the background from the wireframe
FAL_KEY = os.getenv("FAL_KEY", "")
FAL_IMAGE_MODEL = os.getenv("FAL_IMAGE_MODEL", "fal-ai/bytedance/seedream/v5/lite/edit")  # edit (i2i) endpoint
FAL_T2I_MODEL = os.getenv("FAL_T2I_MODEL", "fal-ai/bytedance/seedream/v5/lite/text-to-image")  # t2i fallback
# Generation resolution tier for the fill stage: "1k" (default) | "2k" | "4k"
# Scales the base ratio sizes (1:1=1024, 4:5=1024x1280, 9:16=1024x1536, 16:9=1536x1024).
IMAGE_RES = os.getenv("IMAGE_RES", "1k").lower()
# What the fill model sees as its reference: "wireframe" (every piece, text
# included, over transparency) or "fieldmap" (only the colour-control fields on
# an opaque canvas). Single-reference models such as FLUX.2 klein copy any text
# they are shown, so they get the fieldmap.
# what the painter sees: FLUX-family models copy what they see (letters, boxes), so
# they get a soft guide; models that respect a layout (gpt-image, Gemini) get it directly
FILL_REFERENCE = os.getenv("FILL_REFERENCE", "fieldmap" if IMAGE_BACKEND in ("cloudflare", "fal") else "wireframe")


def image_model_label() -> str:
    """The model the configured image backend paints with (health, variant records)."""
    return {
        "fal": FAL_IMAGE_MODEL,
        "cloudflare": CF_IMAGE_MODEL,
        "openai": f"{OPENAI_IMAGE_MODEL} ({OPENAI_IMAGE_MODE})",
    }.get(IMAGE_BACKEND, IMAGE_MODEL)


_RES_SCALE = {"1k": 1.0, "2k": 1.5, "4k": 2.0}.get(IMAGE_RES, 1.0)

def _res_scale() -> float:
    return _RES_SCALE

# Cloudflare Workers AI (free tier) — fallback image backend
def cloudflare_credentials() -> list[tuple[str, str]]:
    """[(token, account_id)], paired by position in comma-separated lists."""
    toks = [t.strip() for t in (os.getenv("CLOUDFLARE_API_TOKEN") or os.getenv("CF_KEY", "")).split(",") if t.strip()]
    accs = [a.strip() for a in (os.getenv("CLOUDFLARE_ACCOUNT_ID") or os.getenv("CF_ACCOUNT_ID", "")).split(",") if a.strip()]
    return list(zip(toks, accs))


# several free accounts rotate when one runs out of its daily allocation;
# the single-account names below are the first pair (CF text/vision calls)
CLOUDFLARE_CREDENTIALS = cloudflare_credentials()
CLOUDFLARE_API_TOKEN, CLOUDFLARE_ACCOUNT_ID = CLOUDFLARE_CREDENTIALS[0] if CLOUDFLARE_CREDENTIALS else ("", "")
# FLUX.2 [klein] takes one reference image (the layout wireframe) and draws at
# an exact size; 9b is the stronger, 4b the cheaper (~1/3 the neurons).
CF_IMAGE_MODEL = os.getenv("CF_IMAGE_MODEL", "@cf/black-forest-labs/flux-2-klein-9b")
CF_T2I_MODEL = os.getenv("CF_T2I_MODEL", "@cf/black-forest-labs/flux-1-schnell")
CF_I2I_MODEL = os.getenv("CF_I2I_MODEL", "@cf/runwayml/stable-diffusion-v1-5-inpainting")

# Text/vision agent backend ("litellm" | "nvidia" | "gemini" | "cloudflare"; "auto" = first with secrets)
LLM_TEXT_BACKEND = os.getenv("LLM_TEXT_BACKEND", "auto").lower()
CF_LLM_TEXT_MODEL = os.getenv("CF_LLM_TEXT_MODEL", "@cf/meta/llama-3.3-70b-instruct-fp8-fast")
CF_LLM_VISION_MODEL = os.getenv("CF_LLM_VISION_MODEL", "@cf/meta/llama-4-scout-17b-16e-instruct")
GEMINI_KEY = os.getenv("GEMINI_KEY", "")


def _csv(name: str, default: str = "") -> list[str]:
    return [v.strip() for v in os.getenv(name, default).split(",") if v.strip()]


# NVIDIA NIM (free, OpenAI-compatible). Each role is a fallback chain: a busy
# or failing model hands the call to the next one.
NVIDIA_BASE = os.getenv("NVIDIA_BASE", "https://integrate.api.nvidia.com/v1")
NVIDIA_API_KEYS = _csv("NVIDIA_API_KEY")
# text: planning, copy, layout specs (reasoning matters most; text-only is fine)
NVIDIA_TEXT_MODELS = _csv(
    "NVIDIA_TEXT_MODELS", "nvidia/nemotron-3-ultra-550b-a55b,minimaxai/minimax-m3.1-flash"
)
# a hung NIM request is cut off here and the call moves to the next model
NVIDIA_TIMEOUT_S = float(os.getenv("NVIDIA_TIMEOUT_S", "150"))
# text calls plan whole designs with reasoning on: they get longer
NVIDIA_TEXT_TIMEOUT_S = float(os.getenv("NVIDIA_TEXT_TIMEOUT_S", "300"))
# a rate-limited (429) call waits this long x attempt before trying the same model again
NVIDIA_RATE_WAIT_S = float(os.getenv("NVIDIA_RATE_WAIT_S", "10"))
# vision calls (judges, classification) skip nemotron's reasoning phase: ~4x faster
NVIDIA_VISION_THINKING = os.getenv("NVIDIA_VISION_THINKING", "0") == "1"
# vision: judges and the edit agent (its tools return images)
NVIDIA_VISION_MODELS = _csv(
    "NVIDIA_VISION_MODELS", "nvidia/nemotron-3.5-super-vl-120b-a12b,minimaxai/minimax-m3.1-flash"
)
GEMINI_TEXT_MODEL = os.getenv("GEMINI_TEXT_MODEL", "gemini-3.5-flash-lite")
GEMINI_VISION_MODEL = os.getenv("GEMINI_VISION_MODEL", "gemini-3.5-flash")


def resolve_text_backend() -> str:
    be = LLM_TEXT_BACKEND
    if be == "auto":
        be = (
            "litellm" if LITELLM_KEY
            else "nvidia" if NVIDIA_API_KEYS
            else "gemini" if GEMINI_KEY
            else "cloudflare" if CLOUDFLARE_ACCOUNT_ID and CLOUDFLARE_API_TOKEN
            else "litellm"
        )
    return be

# How variants are made, alternated across a job: "layout" (plan the layout,
# then paint around it) and "bg" (paint a strategy-led scene that leaves room
# for the copy, then set the layout on its calm areas). Wins are tallied per
# brand (trajectory_stats.json) so the data can pick the default.
TRAJECTORIES = [t.strip() for t in os.getenv("TRAJECTORIES", "layout,bg").split(",") if t.strip() in ("layout", "bg")] or ["layout"]

MAX_ASSET_REFS = int(os.getenv("MAX_ASSET_REFS", "2"))
ASSETS_PER_COMPOSITION = int(os.getenv("ASSETS_PER_COMPOSITION", "4"))  # fixed asset count per design
MAX_JUDGE_ROUNDS = int(os.getenv("MAX_JUDGE_ROUNDS", "2"))
IMAGE_QUALITY = os.getenv("IMAGE_QUALITY", "low")
VARIANTS = 4
BRAND_FONT = os.getenv("BRAND_FONT", "Figtree")
BRAND_FONT_FALLBACK = "system-ui, sans-serif"
