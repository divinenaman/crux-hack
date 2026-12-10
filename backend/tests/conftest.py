import sys
from pathlib import Path

# `app` is the backend package; tests run from the repo root or from backend/
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
