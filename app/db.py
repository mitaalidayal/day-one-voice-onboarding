"""SQLite storage for fake Acme Voice data: personas and checklists (D9), plus IT tickets (D11).
(The handbook lives in data/handbook/*.md and is indexed by app/rag.py.)

The database is rebuilt from data/seed.json on every start. It's fake demo data,
so the JSON file is the source of truth and the DB is just a fast, queryable copy.
"""

import json
import sqlite3
from pathlib import Path

import os

ROOT = Path(__file__).resolve().parent.parent
# Vercel's code folder is read-only; /tmp is writable. Nothing here needs to outlive the instance:
# personas are rebuilt from seed.json at startup and tickets are session-only.
DB_PATH = Path(os.getenv("DAYONE_DB_PATH") or ("/tmp/dayone.db" if os.getenv("VERCEL") else ROOT / "dayone.db"))
SEED_PATH = ROOT / "data" / "seed.json"


def connect() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row  # rows behave like dicts: row["name"]
    return conn


def init_db() -> dict:
    """(Re)create tables from the seed file. Returns the contacts dict."""
    seed = json.loads(SEED_PATH.read_text())
    with connect() as conn:
        conn.executescript("""
            DROP TABLE IF EXISTS personas;
            DROP TABLE IF EXISTS checklist_items;
            DROP TABLE IF EXISTS handbook;
            CREATE TABLE personas (
                id TEXT PRIMARY KEY, name TEXT, role TEXT, team TEXT, location TEXT,
                manager TEXT, buddy TEXT, first_one_on_one TEXT,
                direct_reports TEXT,  -- JSON list
                tools TEXT            -- JSON list
            );
            CREATE TABLE checklist_items (
                persona_id TEXT REFERENCES personas(id), position INTEGER, item TEXT
            );
            -- Session-only (Step 3a): rows are deleted when the session ends. Dropping the
            -- table at startup also clears rows left behind if the server crashed mid-session.
            DROP TABLE IF EXISTS tickets;
            CREATE TABLE tickets (
                id TEXT PRIMARY KEY,          -- random, like IT-4821
                session_id TEXT NOT NULL,     -- whose session filed it; every query filters on this
                persona_id TEXT REFERENCES personas(id),
                category TEXT NOT NULL,       -- access_issue | tool_request | other_it
                summary TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'open',  -- open | cancelled
                created_at TEXT NOT NULL DEFAULT (datetime('now'))
            );
        """)
        for p in seed["personas"]:
            conn.execute(
                "INSERT INTO personas VALUES (?,?,?,?,?,?,?,?,?,?)",
                (p["id"], p["name"], p["role"], p["team"], p["location"], p["manager"],
                 p["buddy"], p["first_one_on_one"], json.dumps(p["direct_reports"]), json.dumps(p["tools"])),
            )
            conn.executemany(
                "INSERT INTO checklist_items VALUES (?,?,?)",
                [(p["id"], i, item) for i, item in enumerate(p["checklist"])],
            )
    return seed["contacts"]


def get_persona(persona_id: str) -> dict | None:
    with connect() as conn:
        row = conn.execute("SELECT * FROM personas WHERE id = ?", (persona_id,)).fetchone()
        if row is None:
            return None
        items = conn.execute(
            "SELECT item FROM checklist_items WHERE persona_id = ? ORDER BY position", (persona_id,)
        ).fetchall()
    persona = dict(row)
    persona["direct_reports"] = json.loads(persona["direct_reports"])
    persona["tools"] = json.loads(persona["tools"])
    persona["checklist"] = [r["item"] for r in items]
    return persona


def list_personas() -> list[dict]:
    with connect() as conn:
        rows = conn.execute("SELECT id, name, role, team, location FROM personas").fetchall()
    return [dict(r) for r in rows]



# ------------------------------ tickets (D11, Step 3a) ------------------------------

def insert_ticket(ticket_id: str, session_id: str, persona_id: str, category: str, summary: str):
    with connect() as conn:
        conn.execute(
            "INSERT INTO tickets (id, session_id, persona_id, category, summary) VALUES (?,?,?,?,?)",
            (ticket_id, session_id, persona_id, category, summary),
        )


def list_tickets(session_id: str) -> list[dict]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT id, category, summary, status, created_at FROM tickets "
            "WHERE session_id = ? ORDER BY created_at, rowid", (session_id,)
        ).fetchall()
    return [dict(r) for r in rows]


def set_ticket_status(session_id: str, ticket_id: str, status: str):
    with connect() as conn:
        conn.execute("UPDATE tickets SET status = ? WHERE id = ? AND session_id = ?",
                     (status, ticket_id, session_id))


def delete_session_tickets(session_id: str):
    with connect() as conn:
        conn.execute("DELETE FROM tickets WHERE session_id = ?", (session_id,))
