# Evals: the automated exam for the AI Agent (runner, checks, datasets, baseline).
import sys
from pathlib import Path

# The backend is not an installed package, and evals runs from the repo root. So put backend/ on
# the import path: then `import app` works here (the seed data now, the real agent loop in Story 7.2).
_BACKEND = str(Path(__file__).resolve().parents[1] / "backend")
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)
