"""Confirmation safeguard tests (D13, Step 3a): no Deepgram, no mic.

Each test plays a conversation by calling the same hooks the server calls:
heard_user() for her transcript, agent_spoke() for the agent's read-back.
"""

import pytest

from app import db
from app.actions import Session, is_clear_yes

CONTACTS = {"people": "people@acmevoice.example", "it": "it-help@acmevoice.example", "payroll": "payroll@acmevoice.example"}


@pytest.fixture
def s(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "test.db")  # never touch the real DB
    db.init_db()
    return Session(db.get_persona("priya"), CONTACTS)


def draft_and_answer(s, answer):
    s.heard_user("my okta isn't working")
    s.create_ticket("access_issue", "Okta login failing")
    s.agent_spoke()                      # "I'll file an IT ticket: Okta login failing. Go ahead?"
    s.heard_user(answer)
    return s.confirm_action()


# --- the yes check itself ---

@pytest.mark.parametrize("text", ["Yes", "yeah go ahead", "Sure, do it.", "okay", "yep please do", "That's right"])
def test_clear_yes(text):
    assert is_clear_yes(text, "create")


@pytest.mark.parametrize("text", [
    "no", "wait", "yes, actually hold on", "yeah but don't file it yet", "I'm not sure",
    "hmm", "my okta is still broken", "I know",  # "know" must not count as "no", and must not count as yes
    "yes don’t",                            # curly apostrophe from STT
])
def test_not_a_clear_yes(text):
    assert not is_clear_yes(text, "create")


def test_okta_is_not_ok():
    assert not is_clear_yes("okta", "create")  # whole words only


def test_yes_cancel_it_counts_when_cancelling():
    assert is_clear_yes("yes, cancel it", "cancel")
    assert not is_clear_yes("yes, cancel it", "create")


# --- the flow ---

def test_files_after_a_real_yes(s):
    result, changed = draft_and_answer(s, "yes please")
    assert result["status"] == "done" and changed
    assert [t["status"] for t in s.tickets()] == ["open"]
    assert s.tickets()[0]["id"].startswith("IT-")


def test_no_ticket_without_yes(s):
    result, changed = draft_and_answer(s, "hmm, let me think")
    assert result["status"] == "not_confirmed" and not changed
    assert s.tickets() == []


def test_llm_confirming_before_asking_does_nothing(s):
    s.heard_user("yes my okta is broken")   # a yes-word in the FIRST message
    s.create_ticket("access_issue", "Okta login failing")
    result, _ = s.confirm_action()          # LLM skips the read-back
    assert result["status"] == "not_confirmed"
    assert s.tickets() == []


def test_confirm_with_nothing_pending(s):
    s.heard_user("yes")
    result, _ = s.confirm_action()
    assert result["status"] == "nothing_pending"


def test_stale_draft_expires(s):
    s.heard_user("my okta is broken")
    s.create_ticket("access_issue", "Okta login failing")
    s.agent_spoke()
    s.heard_user("what's the PTO policy?")  # she changed topic
    s.agent_spoke()
    s.heard_user("yes")                     # a yes to some other question
    result, _ = s.confirm_action()
    assert result["status"] == "expired"
    assert s.tickets() == []


def test_correction_before_yes_replaces_the_draft(s):
    s.heard_user("my okta is broken")
    s.create_ticket("access_issue", "Okta login failing")
    s.agent_spoke()
    s.heard_user("actually it's Slack, not Okta")
    s.create_ticket("access_issue", "Slack login failing")
    s.agent_spoke()
    s.heard_user("yes")
    s.confirm_action()
    assert [t["summary"] for t in s.tickets()] == ["Slack login failing"]


def test_cancel_needs_its_own_yes_and_keeps_the_row(s):
    draft_and_answer(s, "yes")
    tid = s.tickets()[0]["id"]
    s.cancel_ticket(tid.lower().replace("-", " "))  # "it 4821" still finds it
    s.agent_spoke()
    s.heard_user("yes, cancel it")
    result, changed = s.confirm_action()
    assert result["done"] == "cancelled" and changed
    assert s.tickets()[0]["status"] == "cancelled"  # marked, not deleted


def test_cannot_cancel_someone_elses_ticket(s):
    other = Session(db.get_persona("sam"), CONTACTS)
    draft_and_answer(other, "yes")
    result = s.cancel_ticket(other.tickets()[0]["id"])
    assert "error" in result


def test_tickets_are_deleted_when_the_session_ends(s):
    draft_and_answer(s, "yes")
    s.end()
    assert s.tickets() == []


def test_rejects_unknown_category(s):
    assert "error" in s.create_ticket("payroll", "change my salary")
