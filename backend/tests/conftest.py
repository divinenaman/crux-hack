import sys
from pathlib import Path

import pytest

# `app` is the backend package; tests run from the repo root or from backend/
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


@pytest.fixture(autouse=True)
def _isolated_workspace(tmp_path, monkeypatch):
    """Every test gets its own empty workspace. A test once monkeypatched the
    catalog while the store's one-time migration ran over the REAL brands and
    saved a one-asset catalog over Duolingo's: tests must never see real data."""
    from app import config, store

    ws = tmp_path / "workspace"
    (ws / "brands").mkdir(parents=True)
    monkeypatch.setattr(config, "WORKSPACE", ws)
    monkeypatch.setattr(config, "BRANDS_DIR", ws / "brands")
    monkeypatch.setattr(config, "ASSETS_DIR", ws / "assets")
    monkeypatch.setattr(config, "CATALOG_PATH", ws / "catalog.json")
    monkeypatch.setattr(config, "GRAMMAR_PATH", ws / "grammar" / "grammar.json")
    monkeypatch.setattr(store, "_migrated", True)  # never migrate during tests
    yield
