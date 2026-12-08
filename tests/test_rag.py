"""Handbook search tests (D20 layer 1): no Deepgram, no mic, no API key needed.

The same 31 labeled questions used to pick the -6.3 cutoff (see DEBUGGING.md #22),
plus checks that chunking keeps its promises (size cap, overlap, citations).
"""

import pytest

from app.rag import CHUNK_TOKENS, Handbook


@pytest.fixture(scope="module")
def handbook():
    return Handbook()  # loads models + indexes data/handbook/*.md once for all tests


# (question, any of these words must appear in the top chunk's heading)
ANSWERABLE = [
    # PTO phrasings: the abbreviation broke the old meaning-only search (#20)
    ("What's the PTO policy?", ["Time off"]),
    ("PTO policy", ["Time off"]),
    ("how much PTO do I get", ["Time off"]),
    ("PTO policy for managers", ["Time off", "Approving time off"]),
    ("how many vacation days do I get", ["Time off"]),
    ("do unused vacation days roll over", ["carryover"]),
    ("when's payday", ["Payroll"]),
    ("my okta isn't working", ["Okta"]),
    ("I need access to figma", ["Software access"]),
    ("when are performance reviews", ["Performance reviews"]),
    ("how do I sign up for health insurance", ["Enrolling", "Health insurance"]),
    ("what's the 401k match", ["401k"]),
    ("how does the ESPP work", ["ESPP"]),
    # answers that live inside long sections that were split with overlap
    ("can I fly business class", ["Travel policy"]),
    ("what's the hotel limit in London", ["Travel policy"]),
    ("can I use ChatGPT for work", ["Acceptable use"]),
    ("can I add my partner to my health insurance", ["Frequently asked"]),
    ("can I expense a chair", ["Home office"]),
    ("do we get christmas off", ["holidays"]),
    ("what happens if I lose my laptop", ["Lost or stolen"]),
    ("how often should I have 1:1s with my reports", ["Running 1:1s"]),
]

# Handbook gaps kept on purpose for the demo: "I don't know" + People team contact.
NOT_IN_HANDBOOK = [
    "is there pet insurance",
    "where can I park",
    "what's the wifi password",
    "do we get a gym membership",
    "what's for lunch in the cafeteria",
    "can I get company swag",
    "is there a learning budget",
    "is there a referral bonus",
    "can I bring my dog to the offsite",
    "what's the dress code",
]


@pytest.mark.parametrize("question,want", ANSWERABLE)
def test_answers_from_the_right_section(handbook, question, want):
    result = handbook.search(question)
    assert result["found"] is True
    top = result["results"][0]["title"].lower()
    assert any(w.lower() in top for w in want), top


@pytest.mark.parametrize("question", NOT_IN_HANDBOOK)
def test_says_not_found_instead_of_guessing(handbook, question):
    assert handbook.search(question)["found"] is False


def test_chunks_respect_the_size_cap(handbook):
    assert all(handbook._tokens(c["text"]) <= CHUNK_TOKENS for c in handbook.chunks)


def test_long_sections_split_with_overlap(handbook):
    by_heading = {}
    for c in handbook.chunks:
        by_heading.setdefault(c["heading"], []).append(c)
    split = {h: cs for h, cs in by_heading.items() if len(cs) > 1}
    assert split, "expected at least one long section to be split"
    for cs in split.values():
        for a, b in zip(cs, cs[1:]):
            assert set(a["blocks"]) & set(b["blocks"]), "neighbouring chunks should share overlap text"


def test_every_chunk_cites_its_document(handbook):
    for c in handbook.chunks:
        assert c["heading"].startswith(handbook.docs[c["doc"]]["title"])
