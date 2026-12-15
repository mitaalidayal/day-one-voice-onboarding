"""Vercel build step (runs after dependencies install, before deploy; see pyproject [tool.vercel.scripts]).

1. Download both models into .models/ so they ship INSIDE the deployment: no download on cold start,
   no dependency on Hugging Face being up while a recruiter waits.
2. Flatten the Hugging Face cache: replace symlinks with the real files and delete blobs/, so the
   bundler doesn't pack every model file twice (DEBUGGING.md #28).
3. Check the precomputed handbook index is fresh. A stale index fails the deploy instead of
   serving wrong vectors (we never rebuild it at production runtime).
"""

import os
import shutil
import sys
from pathlib import Path

# Hugging Face's "xet" transfer hung at 0 bytes in testing (DEBUGGING.md #27); plain HTTPS took 10 s.
os.environ.setdefault("HF_HUB_DISABLE_XET", "1")

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app.rag import MODELS_DIR, Handbook, StaleIndexError, load_models  # noqa: E402


def flatten(models_dir: Path) -> int:
    """HF cache layout: snapshots/<rev>/<file> is a symlink to ../../blobs/<hash>.
    Make every snapshot file a real file, then drop blobs/. Returns how many links were replaced."""
    replaced = 0
    for link in [p for p in models_dir.rglob("*") if p.is_symlink()]:
        target = link.resolve()
        link.unlink()
        shutil.copy2(target, link)
        replaced += 1
    for blobs in models_dir.glob("*/blobs"):
        shutil.rmtree(blobs)
    return replaced


def size_mb(path: Path) -> float:
    return sum(f.stat().st_size for f in path.rglob("*") if f.is_file() and not f.is_symlink()) / 1e6


if __name__ == "__main__":
    load_models(offline=False)
    n = flatten(MODELS_DIR)
    print(f"models ready in {MODELS_DIR}: {size_mb(MODELS_DIR):.0f} MB ({n} links replaced with files)")
    try:
        hb = Handbook()  # loads offline from the flattened folder: proves the layout still works
    except StaleIndexError as exc:
        sys.exit(f"BUILD FAILED, stale index: {exc}")
    print(f"index OK: {len(hb.chunks)} chunks")
