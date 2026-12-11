"""The LLM design planner returns the model's concept (not the template fallback)."""
import json

from app import llm, store
from app.brief import fastplan
from app.models import Asset, Grammar

DESIGN = {
    "name": "Streak hero",
    "angle": "aspirational_gain",
    "story": "daily habit wins",
    "idea": "a giant streak flame",
    "color_story": "green and orange",
    "archetype": "poster_center",
    "boldness": "bold",
    "copy": {"headline": "Five minutes. Every day.", "sub": "Your streak, your fluency.", "body": [], "cta": "Start now"},
    "placements": [
        {"kind": "text", "role": "headline", "rect": [0.1, 0.1, 0.8, 0.2], "content": "Five minutes. Every day.", "style": {"color": "#FFFFFF"}},
        {"kind": "image", "role": "charm", "rect": [0.3, 0.4, 0.4, 0.4], "asset_id": "flame", "style": {}},
    ],
    "bg_story": "a sunny park",
    "bg_fields": [{"rect": [0, 0, 1, 0.35], "intent": "deep green field", "color": "#58CC02", "why": "white headline"}],
    "palette_refs": [],
}


def _systems(monkeypatch, use_case, n=2):
    flame = Asset(id="flame", name="streak flame", kind="charm", png="x.png", cls="element")
    monkeypatch.setattr(store, "query_assets", lambda *a, **k: [flame])
    seen = []
    monkeypatch.setattr(llm, "chat_text", lambda system, user, **k: seen.append(system) or json.dumps(DESIGN))
    fastplan.plan_cohorts_llm("duo", use_case, Grammar(brand="Duolingo"), n=n, seed=1)
    return seen


def test_an_infographic_brief_gets_infographic_layouts(monkeypatch):
    systems = _systems(monkeypatch, "Infographic: 4 stats about how people learn languages")
    assert all("INFOGRAPHIC" in s for s in systems)
    assert all("ONE COPY BLOCK" not in s for s in systems)
    assert len({s for s in systems}) == 2  # each concept gets a different infographic layout


def test_an_ad_brief_keeps_the_ad_compositions(monkeypatch):
    systems = _systems(monkeypatch, "Flyer for the summer streak challenge")
    assert all("ONE COPY BLOCK" in s and "ONE FOCAL POINT" in s for s in systems)


def test_an_unusable_concept_is_asked_again_not_replaced_by_template_copy(monkeypatch):
    flame = Asset(id="flame", name="streak flame", kind="charm", png="x.png", cls="element")
    monkeypatch.setattr(store, "query_assets", lambda *a, **k: [flame])
    replies = ["", "not json at all", json.dumps(DESIGN)]
    monkeypatch.setattr(llm, "chat_text", lambda *a, **k: replies.pop(0))
    out = fastplan.plan_cohorts_llm("duo", "Flyer for the summer streak challenge", Grammar(brand="Duolingo"), n=1)
    assert out[0].copy.headline == "Five minutes. Every day."


def test_a_request_is_never_used_as_the_headline():
    assert not fastplan._headline("Flyer for Duolingo's summer streak challenge").lower().startswith("flyer")
    assert not fastplan._headline("Infographic: Duolingo by the numbers").lower().startswith("infographic")


def test_the_llm_concept_survives_to_the_cohort(monkeypatch):
    flame = Asset(id="flame", name="streak flame", kind="charm", png="x.png", cls="element")
    monkeypatch.setattr(store, "query_assets", lambda *a, **k: [flame])
    monkeypatch.setattr(llm, "chat_text", lambda *a, **k: json.dumps(DESIGN))
    out = fastplan.plan_cohorts_llm("duo", "streak flyer", Grammar(brand="Duolingo"), n=1)
    assert len(out) == 1
    assert out[0].copy.headline == "Five minutes. Every day."
    assert any(p.asset_id == "flame" for p in out[0].placements)
