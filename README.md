# Day One: voice onboarding buddy

> 🚧 **Work in progress.** Core voice, handbook answers and IT tickets work, and it's deployed on Vercel. Sensitive-topic escalation and People team notifications are being built next; the public demo link will be shared once they're done.

Day One is a voice assistant for remote new hires on their first day. They can ask the small questions they'd feel awkward asking their manager, by voice, and get a short answer with its source. It can also file IT tickets for them (only after they say yes), and it's designed to hand anything sensitive to a human instead of answering.

Everything is fictional: "Acme Voice" isn't a real company, and the people, policies and handbook were written for this demo.

## What works today

- **Real-time voice conversation** in the browser, including interrupting it mid-answer.
- **It knows who you are.** Pick a persona (standing in for SSO) and it greets you by name, knows your manager, first 1:1 and today's checklist.
- **Handbook answers with sources.** Answers come only from four fictional handbook documents. Each answer shows its source, the exact passage, and a link to the full document with that passage highlighted.
- **"I don't know" instead of guessing.** If the handbook has no good match, it says so and points to the People team.
- **IT tickets with a real confirmation.** It drafts the ticket, reads it back, and files it only if your actual next words are a clear yes. Code checks the transcript, so the LLM can't file a ticket on its own. Tickets can be cancelled the same way.

## Coming next

- Sensitive topics (pay, leave, health, workplace concerns, performance) never answered, and handed to the People team with your consent
- Slack notification to the People team, carrying no personal details
- Simple metrics: what got asked, answered, escalated, and what the handbook is missing
- Public demo link

## How it works

```
Browser (mic + speaker)
   ⇅  WebSocket
FastAPI server (holds the API key, runs the tools, enforces the safety rules)
   ⇅  WebSocket
Deepgram Voice Agent:  Flux (speech-to-text) → Claude Haiku 4.5 (LLM) → Aura-2 (text-to-speech)
```

- **Handbook search:** documents are split by heading into chunks of at most 300 tokens, with overlap. Search combines keyword (SQLite FTS5) and meaning (local embeddings), then a reranker scores the results and a cutoff decides between "answer" and "I don't know".
- **Safety rules live in code, not just the prompt.** The prompt asks the LLM to behave; the server enforces what matters (for example, no ticket without a real yes).
- **Privacy by default:** no transcripts are stored, and tickets only last for the session.
- **Built for a public demo:** sessions are capped at 4 minutes (enforced by the server, with a spoken warning), each visitor gets one session at a time and five an hour, and voice can be switched off with one setting.
- **Hosting:** the whole app runs on Vercel (Hobby). Handbook embeddings are precomputed (`data/handbook_index.npz`), which cut startup from 17 s and ~1 GB of memory to under 1 s and ~400 MB. A fingerprint check fails the build if the handbook changes without a rebuild.

**Stack:** Python, FastAPI, Deepgram Voice Agent API, FastEmbed, SQLite, plain HTML/CSS/JS, pytest.

## Run it locally

Needs Python 3.14, [uv](https://docs.astral.sh/uv/) and a [Deepgram API key](https://console.deepgram.com/).

```bash
uv sync
cp .env.example .env                         # then add your DEEPGRAM_API_KEY
uv run python scripts/vercel_build.py        # downloads the search models into .models/ (once)
uv run uvicorn app.server:app                # open http://localhost:8000
uv run pytest                                # tests run without a mic or API key
```

Edited a handbook file in `data/handbook/`? Rebuild the index with `uv run python scripts/build_index.py`, or the server and the deploy will refuse to start with a stale index.

## Design notes

- [DECISIONS.md](DECISIONS.md): every design decision, the alternatives and why.
- [DEBUGGING.md](DEBUGGING.md): bugs found along the way and how they were fixed.
