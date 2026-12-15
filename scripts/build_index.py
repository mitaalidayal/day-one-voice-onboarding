"""Precompute the handbook embeddings (D10, hosting).

    python scripts/build_index.py           # rebuild data/handbook_index.npz after editing the handbook
    python scripts/build_index.py --check   # fail (exit 1) if the saved index is stale; used by the deploy build

Embedding all chunks takes ~17 s and ~1 GB of memory, so it happens here, once, not on every server start.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app.rag import INDEX_PATH, Handbook, StaleIndexError  # noqa: E402

if __name__ == "__main__":
    if "--check" in sys.argv:
        try:
            hb = Handbook()  # loads the saved vectors and compares fingerprints
        except StaleIndexError as exc:
            sys.exit(f"STALE INDEX: {exc}")
        print(f"index OK: {len(hb.chunks)} chunks, fingerprint {hb.fingerprint[:12]}")
    else:
        hb = Handbook(build=True)
        hb.save_index()
        print(f"wrote {INDEX_PATH.relative_to(INDEX_PATH.parent.parent)}: {len(hb.chunks)} chunks, "
              f"fingerprint {hb.fingerprint[:12]}")
