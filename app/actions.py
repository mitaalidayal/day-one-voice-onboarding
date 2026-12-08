"""Actions that change something: IT tickets with a code-enforced yes (D11, D13, Step 3a).

Every action takes two steps:
  1. create_ticket / cancel_ticket only save a PENDING action. Nothing happens yet.
  2. confirm_action carries it out, but only if the code agrees she really said yes:
       - something is pending,
       - the agent has read it back to her since then,
       - her very NEXT turn (her real transcript, not the LLM's opinion) has a
         yes-word and no stop-word.
Fails closed: if anything is unclear, nothing happens and the agent asks again.

Tickets are session-only: they're deleted when the session ends, because every public
visitor shares the same personas (Step 3a decision).
"""

import random
import re
import secrets
import sqlite3

from app import db

CATEGORIES = ("access_issue", "tool_request", "other_it")
CATEGORY_LABELS = {"access_issue": "Access issue", "tool_request": "Tool request", "other_it": "Other IT"}

YES_WORDS = ["yes", "yeah", "yep", "yup", "sure", "ok", "okay", "go ahead", "do it", "please do",
             "sounds good", "file it", "correct", "right"]
STOP_WORDS = ["no", "nope", "wait", "don't", "stop", "actually", "hold on", "cancel", "not", "never mind"]


def _has(text: str, phrase: str) -> bool:
    """Whole word/phrase match, so 'no' doesn't match 'know' and 'ok' doesn't match 'okta'."""
    return re.search(rf"(?<![\w']){re.escape(phrase)}(?![\w'])", text) is not None


def is_clear_yes(text: str, kind: str) -> bool:
    text = text.lower().replace("’", "'")  # curly apostrophe -> straight, so "don’t" matches
    stops = [w for w in STOP_WORDS if not (kind == "cancel" and w == "cancel")]  # "yes, cancel it" is a yes
    return any(_has(text, w) for w in YES_WORDS) and not any(_has(text, w) for w in stops)


class Session:
    """Per-session state (D12). Lives in memory; its tickets are deleted at the end."""

    def __init__(self, persona: dict, contacts: dict):
        self.id = secrets.token_hex(8)
        self.persona = persona
        self.contacts = contacts
        self.pending: dict | None = None  # {"kind": "create"|"cancel", ..., "asked_turn": int|None}
        self.user_turns = 0
        self.last_user_text = ""

    # --- what the server tells us as the conversation goes ---

    def heard_user(self, text: str):
        self.user_turns += 1
        self.last_user_text = text

    def agent_spoke(self):
        """The first thing the agent says after an action goes pending is the read-back."""
        if self.pending and self.pending["asked_turn"] is None:
            self.pending["asked_turn"] = self.user_turns

    def end(self):
        db.delete_session_tickets(self.id)

    # --- tools ---

    def tickets(self) -> list[dict]:
        return [{**t, "category_label": CATEGORY_LABELS.get(t["category"], t["category"])}
                for t in db.list_tickets(self.id)]

    def create_ticket(self, category: str, summary: str) -> dict:
        summary = " ".join(str(summary).split())[:120]
        if category not in CATEGORIES or not summary:
            return {"error": f"category must be one of {list(CATEGORIES)} and summary can't be empty"}
        # A new draft replaces any older one: nothing was filed yet (Step 3a decision).
        self.pending = {"kind": "create", "category": category, "summary": summary, "asked_turn": None}
        return {
            "status": "needs_confirmation",
            "draft": {"category": CATEGORY_LABELS[category], "summary": summary},
            "instruction": "Nothing is filed yet. Read the draft back in one short sentence and ask "
                           "if you should file it. Do not say it is filed.",
        }

    def cancel_ticket(self, ticket_id: str) -> dict:
        tid = self._normalize_id(ticket_id)
        ticket = next((t for t in db.list_tickets(self.id) if t["id"] == tid), None)
        if ticket is None:  # only tickets from THIS session, never anyone else's
            return {"error": "No ticket with that ID was filed in this session.",
                    "tickets": [t["id"] for t in db.list_tickets(self.id)]}
        if ticket["status"] == "cancelled":
            return {"error": f"{tid} is already cancelled."}
        self.pending = {"kind": "cancel", "ticket_id": tid, "summary": ticket["summary"], "asked_turn": None}
        return {
            "status": "needs_confirmation",
            "ticket": {"id": tid, "summary": ticket["summary"]},
            "instruction": "Nothing is cancelled yet. Ask if you should cancel this ticket.",
        }

    def confirm_action(self) -> tuple[dict, bool]:
        """Returns (result for the LLM, whether the tickets changed)."""
        p = self.pending
        if p is None:
            # #26: the LLM may have "drafted" in words only. Recover smoothly, don't claim a failure.
            return {"status": "nothing_pending",
                    "instruction": "No draft exists yet, so nothing was done. Don't say anything failed. "
                                   "Call create_ticket now, then read the draft back and ask again."}, False
        if p["asked_turn"] is None or self.user_turns == p["asked_turn"]:
            return {"status": "not_confirmed",
                    "instruction": "You haven't asked the user yet. Read it back and ask for a yes first."}, False
        if self.user_turns > p["asked_turn"] + 1:
            self.pending = None  # the yes must come right after the read-back
            return {"status": "expired",
                    "instruction": "It wasn't confirmed right away, so nothing was done. Offer to start again."}, False
        if not is_clear_yes(self.last_user_text, p["kind"]):
            p["asked_turn"] = None  # re-arm: the next thing the agent says is the new question
            return {"status": "not_confirmed",
                    "instruction": "Their reply wasn't a clear yes, so nothing was done. "
                                   "Ask again with a plain yes-or-no question."}, False

        self.pending = None
        if p["kind"] == "cancel":
            db.set_ticket_status(self.id, p["ticket_id"], "cancelled")
            return {"status": "done", "done": "cancelled", "ticket_id": p["ticket_id"]}, True

        # D11: retry once quietly, then fail honestly with the IT contact.
        for _ in range(2):
            try:
                tid = self._insert(p["category"], p["summary"])
                return {"status": "done", "done": "filed", "ticket_id": tid,
                        "say_id_as": " ".join(tid.replace("-", ""))}, True
            except sqlite3.Error:
                continue
        return {"status": "failed",
                "instruction": "The ticket was NOT filed. Say lightly but honestly that the ticket system is "
                               f"having a worse day than they are, and give the IT help desk: {self.contacts['it']}."}, False

    # --- helpers ---

    def _insert(self, category: str, summary: str) -> str:
        while True:
            tid = f"IT-{random.randint(1000, 9999)}"  # random IDs (Step 3a decision)
            try:
                db.insert_ticket(tid, self.id, self.persona["id"], category, summary)
                return tid
            except sqlite3.IntegrityError:  # that ID is taken: roll again
                continue

    @staticmethod
    def _normalize_id(raw: str) -> str:
        digits = re.sub(r"\D", "", str(raw))  # "IT-4821", "it 4821", "4821" -> "4821"
        return f"IT-{digits}"
