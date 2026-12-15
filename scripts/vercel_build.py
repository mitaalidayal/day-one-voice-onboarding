"""Vercel build step (runs after dependencies install, before deploy; see pyproject [tool.vercel.scripts]).

1. Download both models into .models/ so they ship INSIDE the deployment: no download on cold start,
   no dependency on Hugging Face being up while a recruiter waits.
2. Check the precomputed handbook index is fresh. A stale index fails the deploy instead of
   serving wrong vectors (we never rebuild it at production runtime).
"""

import os
import sys
from pathlib import Path

# Hugging Face's "xet" transfer hung at 0 bytes in testing (DEBUGGING.md #27); plain HTTPS took 10 s.
os.environ.setdefault("HF_HUB_DISABLE_XET", "1")

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app.rag import MODELS_DIR, Handbook, StaleIndexError, load_models  # noqa: E402

load_models(offline=False)
print(f"models ready in {MODELS_DIR}")
try:
    hb = Handbook()
except StaleIndexError as exc:
    sys.exit(f"BUILD FAILED, stale index: {exc}")
print(f"index OK: {len(hb.chunks)} chunks")
