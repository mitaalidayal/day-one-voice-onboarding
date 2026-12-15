"""Public-demo protections: rate limits, emergency switch, index freshness. No Deepgram needed."""

import numpy as np
import pytest

from app import limits
from app.limits import Limiter


@pytest.fixture
def lim(monkeypatch):
    monkeypatch.setattr(limits, "VOICE_ENABLED", True)
    monkeypatch.setattr(limits, "MAX_PER_VISITOR", 1)
    monkeypatch.setattr(limits, "MAX_PER_HOUR", 5)
    monkeypatch.setattr(limits, "MAX_TOTAL", 5)
    return Limiter()


def test_one_session_per_visitor_at_a_time(lim):
    assert lim.try_start("a")[0]
    ok, msg, _ = lim.try_start("a")
    assert not ok and "another tab" in msg
    lim.finish("a")
    assert lim.try_start("a")[0]  # allowed again once the first one ends


def test_five_sessions_per_hour_then_says_when(lim):
    for _ in range(5):
        assert lim.try_start("a")[0]
        lim.finish("a")
    ok, msg, retry = lim.try_start("a")
    assert not ok and "5 demo sessions" in msg and "minutes" in msg and 3500 < retry <= 3600


def test_five_sessions_overall(lim):
    for v in "abcde":
        assert lim.try_start(v)[0]
    ok, msg, retry = lim.try_start("f")
    assert not ok and "busy" in msg and retry == 60


def test_refusals_dont_use_up_the_hourly_allowance(lim):
    assert lim.try_start("a")[0]
    for _ in range(10):
        lim.try_start("a")  # refused: already has a session open
    lim.finish("a")
    assert len(lim.starts["a"]) == 1


def test_emergency_switch(lim, monkeypatch):
    monkeypatch.setattr(limits, "VOICE_ENABLED", False)
    ok, msg, _ = lim.try_start("a")
    assert not ok and "paused" in msg


def test_index_is_fresh():
    """Fails if someone edits data/handbook/*.md without running scripts/build_index.py."""
    from app.rag import Handbook
    hb = Handbook()  # raises StaleIndexError if the fingerprint doesn't match
    assert hb.vectors.shape == (len(hb.chunks), 384)


def test_stale_index_fails_loudly(tmp_path):
    from app.rag import Handbook, StaleIndexError
    bad = tmp_path / "index.npz"
    np.savez(bad, vectors=np.zeros((1, 384)), fingerprint=np.array("old"))
    with pytest.raises(StaleIndexError):
        Handbook(index_path=bad)
