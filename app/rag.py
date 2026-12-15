"""Handbook search: chunk -> hybrid retrieve -> rerank -> cutoff (D10).

Indexing (chunking at startup; embeddings PRECOMPUTED by scripts/build_index.py):
  1. Parse each markdown document into sections by heading (H2/H3).
  2. Chunk: a section under CHUNK_TOKENS stays whole; a longer one is split into
     ~CHUNK_TOKENS windows at paragraph/sentence boundaries, with OVERLAP_TOKENS of overlap.
  3. Every chunk is prefixed with its heading path ("Benefits Guide › Retirement"),
     so a chunk keeps its context and its citation.
  4. Index each chunk twice: an embedding (meaning) and a SQLite FTS5 row (keywords).
     The embeddings are loaded from data/handbook_index.npz, built ahead of time. Embedding all
     chunks at startup took ~17 s and spiked memory to ~1 GB; loading them takes milliseconds.
     A fingerprint of the chunk texts guards against a stale index (see StaleIndexError).

Searching:
  1. Keyword search (FTS5, BM25) and meaning search (embeddings) each return CANDIDATES.
  2. Merge with Reciprocal Rank Fusion (RRF) -> SHORTLIST.
  3. Careful reader (reranker): score question + chunk together.
  4. Bouncer (cutoff): keep chunks scoring >= CUTOFF; if none, found=False,
     so the LLM has nothing to invent an answer from.
"""

import hashlib
import os
import re
import sqlite3
from pathlib import Path

import numpy as np
from fastembed import TextEmbedding
from fastembed.rerank.cross_encoder import TextCrossEncoder
from markdown.extensions.toc import slugify

EMBED_MODEL = "BAAI/bge-small-en-v1.5"
RERANK_MODEL = "Xenova/ms-marco-MiniLM-L-6-v2"
ROOT = Path(__file__).resolve().parent.parent
DOCS_DIR = ROOT / "data" / "handbook"
INDEX_PATH = ROOT / "data" / "handbook_index.npz"            # precomputed chunk embeddings
MODELS_DIR = Path(os.getenv("DAYONE_MODELS_DIR", ROOT / ".models"))  # downloaded at build time

CHUNK_TOKENS = 300    # both models read max 512 tokens; the reranker must fit question + chunk
OVERLAP_TOKENS = 50   # ~15%: a sentence near a boundary still lands whole in one chunk
CANDIDATES = 10       # results from each retriever before fusion
RRF_K = 60            # standard RRF constant: dampens the gap between rank 1 and rank 2
SHORTLIST = 6         # chunks the reranker reads
TOP_K = 2             # max chunks sent to the LLM
CUTOFF = -6.3         # middle of the gap on a 31-question labeled test (see DEBUGGING.md)

STOPWORDS = set("a an and are can do does for get how i in is it me my of on or the to we what when where who why with you your".split())


# ------------------------------ parsing + chunking ------------------------------

def plain(md: str) -> str:
    """Markdown inline formatting -> plain text (matches what the browser shows)."""
    md = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", md)   # [text](url) -> text
    return re.sub(r"[*_`]", "", md).strip()


def parse_doc(path: Path) -> tuple[str, list[dict]]:
    """Return (document title, sections). A section = heading path + its text blocks.
    Blocks are paragraphs and list items, so they line up with <p> and <li> on the doc page."""
    title, sections, h2, h3 = path.stem, [], None, None
    current = {"path": [], "anchor": None, "blocks": []}
    para: list[str] = []

    def end_para():
        if para:
            current["blocks"].append(plain(" ".join(para)))
            para.clear()

    def new_section(heading_path, anchor):
        nonlocal current
        end_para()
        if current["blocks"]:
            sections.append(current)
        current = {"path": heading_path, "anchor": anchor, "blocks": []}

    for line in path.read_text().splitlines():
        s = line.strip()
        if s.startswith("# "):
            title = s[2:].strip()
        elif s.startswith("## "):
            h2, h3 = s[3:].strip(), None
            new_section([h2], slugify(h2, "-"))
        elif s.startswith("### "):
            h3 = s[4:].strip()
            new_section([h2, h3], slugify(h3, "-"))
        elif s.startswith("- "):
            end_para()
            current["blocks"].append(plain(s[2:]))
        elif not s:
            end_para()
        else:
            para.append(s)
    new_section([], None)  # flush the last one
    return title, sections


def split_sentences(text: str) -> list[str]:
    return [s for s in re.split(r"(?<=[.!?])\s+", text) if s]


class StaleIndexError(RuntimeError):
    """The handbook changed but data/handbook_index.npz wasn't rebuilt. Fail loudly instead of
    serving vectors that no longer match the text (wrong answers, wrong citations)."""


def load_models(offline: bool = True):
    """Models live in MODELS_DIR. offline=True never touches the network (production)."""
    kw = {"cache_dir": str(MODELS_DIR), "local_files_only": offline}
    return TextEmbedding(EMBED_MODEL, **kw), TextCrossEncoder(RERANK_MODEL, **kw)


class Handbook:
    def __init__(self, docs_dir: Path = DOCS_DIR, index_path: Path = INDEX_PATH, build: bool = False):
        """Load models, chunk every document, load the precomputed vectors, build the keyword index.
        build=True embeds the chunks instead of loading them (only scripts/build_index.py does this)."""
        self.embedder, self.reranker = load_models(offline=not build)
        self.tokenizer = self.embedder.model.tokenizer  # count tokens the way the model does
        self.docs: dict[str, dict] = {}                  # slug -> {title, path}
        self.chunks: list[dict] = []

        for path in sorted(docs_dir.glob("*.md")):
            title, sections = parse_doc(path)
            self.docs[path.stem] = {"title": title, "path": path}
            for sec in sections:
                for blocks in self._chunk(sec["blocks"]):
                    heading = " › ".join([title, *sec["path"]])
                    text = "\n".join(blocks)
                    self.chunks.append({
                        "id": len(self.chunks), "doc": path.stem, "heading": heading,
                        "anchor": sec["anchor"], "blocks": blocks, "text": text,
                        "indexed": f"{heading}\n{text}",  # what both indexes see
                    })

        indexed = [c["indexed"] for c in self.chunks]
        self.fingerprint = hashlib.sha256("\n\0".join([EMBED_MODEL, *indexed]).encode()).hexdigest()
        if build:
            self.vectors = np.array(list(self.embedder.embed(indexed)), dtype=np.float32)
        else:
            if not index_path.exists():
                raise StaleIndexError(f"{index_path.name} is missing. Run: python scripts/build_index.py")
            saved = np.load(index_path)
            if str(saved["fingerprint"]) != self.fingerprint:
                raise StaleIndexError("The handbook changed since the index was built. "
                                      "Run: python scripts/build_index.py")
            self.vectors = saved["vectors"]

        # Keyword index: SQLite FTS5 (BM25 ranking, porter stemming: "carries" matches "carry")
        self.db = sqlite3.connect(":memory:", check_same_thread=False)
        self.db.execute("CREATE VIRTUAL TABLE chunks_fts USING fts5(body, tokenize='porter unicode61')")
        self.db.executemany("INSERT INTO chunks_fts (rowid, body) VALUES (?, ?)", list(enumerate(indexed)))

    def save_index(self, index_path: Path = INDEX_PATH):
        np.savez(index_path, vectors=self.vectors, fingerprint=np.array(self.fingerprint))

    def _tokens(self, text: str) -> int:
        return len(self.tokenizer.encode(text, add_special_tokens=False).ids)

    def _chunk(self, blocks: list[str]) -> list[list[str]]:
        """Short section -> one chunk. Long section -> ~CHUNK_TOKENS windows with overlap,
        breaking between blocks (or sentences, if one block alone is too long)."""
        if sum(self._tokens(b) for b in blocks) <= CHUNK_TOKENS:
            return [blocks]
        # Too long: work in sentences, so the overlap can carry the last sentence or two.
        # (Whole paragraphs are often > OVERLAP_TOKENS, which would make the overlap empty.)
        units = [s for b in blocks for s in split_sentences(b)]
        sizes = [self._tokens(u) for u in units]

        chunks, cur = [], []  # cur = list of (unit, size)
        for unit, size in zip(units, sizes):
            if cur and sum(s for _, s in cur) + size > CHUNK_TOKENS:
                chunks.append([u for u, _ in cur])
                # carry the last unit(s) forward as overlap, up to OVERLAP_TOKENS
                overlap = []
                for u, s in reversed(cur):
                    if sum(x for _, x in overlap) + s > OVERLAP_TOKENS:
                        break
                    overlap.insert(0, (u, s))
                cur = overlap
            cur.append((unit, size))
        chunks.append([u for u, _ in cur])
        return chunks

    # ------------------------------ searching ------------------------------

    def keyword_search(self, query: str) -> list[int]:
        words = [w for w in re.findall(r"[a-z0-9]+", query.lower()) if w not in STOPWORDS]
        if not words:
            return []
        match = " OR ".join(f'"{w}"' for w in words)  # quoted: user text can't inject FTS syntax
        rows = self.db.execute(
            "SELECT rowid FROM chunks_fts WHERE chunks_fts MATCH ? ORDER BY bm25(chunks_fts) LIMIT ?",
            (match, CANDIDATES),
        ).fetchall()
        return [r[0] for r in rows]

    def meaning_search(self, query: str) -> list[int]:
        q = np.array(list(self.embedder.query_embed([query])))[0]
        return [int(i) for i in np.argsort(-(self.vectors @ q))[:CANDIDATES]]

    def search(self, query: str) -> dict:
        # 1. Two retrievers
        kw, sem = self.keyword_search(query), self.meaning_search(query)

        # 2. Reciprocal Rank Fusion: a chunk ranked high by either list (or both) rises
        fused: dict[int, float] = {}
        for ranking in (kw, sem):
            for rank, cid in enumerate(ranking):
                fused[cid] = fused.get(cid, 0) + 1 / (RRF_K + rank + 1)
        shortlist = sorted(fused, key=lambda c: -fused[c])[:SHORTLIST]

        # 3. Read carefully
        scores = list(self.reranker.rerank(query, [self.chunks[c]["indexed"] for c in shortlist]))
        ranked = sorted(zip(scores, shortlist), key=lambda x: -x[0])

        # 4. Bouncer
        passing = [(s, c) for s, c in ranked if s >= CUTOFF][:TOP_K]
        via = lambda c: "both" if c in kw and c in sem else "keyword" if c in kw else "meaning"
        debug = [(self.chunks[c]["heading"], round(float(s), 2), via(c)) for s, c in ranked]

        if not passing:
            return {"found": False, "debug_scores": debug}
        return {"found": True, "results": [self.public(c) for _, c in passing], "debug_scores": debug}

    def public(self, cid: int) -> dict:
        """What leaves this module for one chunk: citation, link, and the passage text."""
        c = self.chunks[cid]
        link = f"/docs/{c['doc']}?chunk={c['id']}" + (f"#{c['anchor']}" if c["anchor"] else "")
        return {"title": c["heading"], "link": link, "text": c["text"]}
