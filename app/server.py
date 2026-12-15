"""Day One server: relays audio between the browser and Deepgram's Voice Agent,
and runs the agent's tools.

Browser  --(mic audio)-->  this server  --(mic audio)-->  Deepgram Voice Agent
Browser  <--(voice + events)--  this server  <--(voice + events + tool calls)--  Deepgram

The API key stays here on the server and never reaches the browser.
"""

import asyncio
import html
import json
import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path

import markdown
from deepgram import AsyncDeepgramClient
from dotenv import load_dotenv
from fastapi import FastAPI, WebSocket
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles

from app import db
from app.actions import Session
from app.limits import LIMITER, PAUSED_MESSAGE, VOICE_ENABLED, env_int, visitor_id
from app.rag import Handbook

load_dotenv()

DEEPGRAM_API_KEY = os.environ["DEEPGRAM_API_KEY"]  # crash at startup if missing, not mid-call
VOICE = os.getenv("DAYONE_VOICE", "aura-2-thalia-en")
DEBUG = os.getenv("DAYONE_DEBUG", "0") == "1"  # D16: full text only when debugging locally
STATIC_DIR = Path(__file__).resolve().parent.parent / "static"

# Session limits (D12, revised for the hosted demo). Enforced HERE, not in the browser,
# so editing the page can't keep a session (and the Deepgram meter) running.
# 4 minutes leaves a safe buffer under Vercel Hobby's 300 s function limit (cold start, connecting,
# the goodbye playing). Configurable via environment variables.
SESSION_MAX_S = env_int("DAYONE_SESSION_SECONDS", 240)         # cap: 4:00
WARN_LEFT_S = env_int("DAYONE_WARNING_SECONDS_LEFT", 30)       # warning at 3:30 (30 s left)
CLOSE_TIME_LIMIT = 4000  # custom WebSocket close code: "ended on purpose", not a dropped connection
CLOSE_REFUSED = 4001     # custom close code: session not started (rate limit, paused)

NUMBER_WORDS = {1: "one", 2: "two", 3: "three", 4: "four", 5: "five", 10: "ten", 15: "fifteen",
                20: "twenty", 30: "thirty", 45: "forty-five"}


def say_duration(seconds: int) -> str:
    """240 -> 'four minutes', 30 -> 'thirty seconds', 60 -> 'a minute' (written for TTS, D8)."""
    if seconds == 60:
        return "a minute"
    if seconds % 60 == 0:
        n = seconds // 60
        return f"{NUMBER_WORDS.get(n, n)} minutes"
    return f"{NUMBER_WORDS.get(seconds, seconds)} seconds"

logging.basicConfig(level=logging.INFO, format="%(asctime)s  %(message)s", datefmt="%H:%M:%S")
log = logging.getLogger("dayone")

# D5: words the STT should expect. Short list on purpose: over-boosting makes STT "hear" them.
KEYTERMS = [
    "Acme Voice", "Day One", "Okta", "Slack", "Zoom", "Workday", "Zendesk", "Jira", "1Password",
    "GitHub", "Figma", "HubSpot", "Notion", "PTO", "401k", "ESPP", "onboarding", "salary",
    "Priya Shah", "Marcus Lee", "Tom Becker", "Jordan Rivera", "Aisha Khan", "Lena Ortiz",
    "Sam Okafor", "Elena Park", "Raj Mehta", "Chris Nguyen", "Dana Wells", "Omar Haddad",
]

# D8 + Step 1 fixes: how to sound when spoken aloud.
STYLE = """Your replies are spoken aloud, so:
- Keep answers to 1-2 short sentences, under about 30 words in total. Give the key fact only,
  then offer the rest instead of reading it all out. Example: "You get twenty days a year,
  and five can roll over. Want the sick-day details too?"
- No bullet points, markdown, URLs, emoji, or abbreviations like "e.g.".
- Write numbers the way people say them ("twenty days", not "20d").
- Don't greet again after the first greeting.
- Talk like a real conversation: after answering, usually just stop. Never end with generic
  offers like "Anything else I can help with?", "What else would you like to know?" or
  "Happy to help with any questions you've got.".
  Only occasionally, ask a specific, related follow-up (for example, after going through
  their checklist: "Want to start with the first one?").
Personality: warm, upbeat and a bit playful, like a friendly coworker on their best day.
Roughly every other answer, add one short quip (joking about being an AI is fine).
Facts first, joke second, never more than one joke per reply.
Never joke about sensitive topics (pay, leave, health, workplace concerns, performance),
when something has failed, or when the person sounds stressed or frustrated.
When you can't help, say no kindly and point to who can. Never sound curt.

Examples of the TONE to use (these show style only; they are not company facts):
User: "Hi, it's my first day!"
You: "Welcome aboard! First days are a lot, so ask me anything, no question is too small. I've heard every one, mostly from myself."
User: "Where do I find the wifi password?"
You: "Hmm, I don't have that one, sorry. Your IT team will sort you out fast."
User: "What's my manager's salary?"
You: "That's not something I can share, since pay is private to each person. If you've got questions about your own pay, the People team is happy to talk it through."
User: "Honestly I'm a bit overwhelmed."
You: "That's completely normal on day one, and you're doing fine. Want to go through what's on your plate today, one thing at a time?\""""

# D10: the LLM may only state company facts that came from search_handbook.
KNOWLEDGE_RULES = """Company knowledge rules (very important):
- For ANY question about how things work at Acme Voice (policies, time off, holidays, pay schedule,
  benefits, tools, IT, security, remote work, expenses, reviews), call search_handbook first.
  Just before calling it, say a short natural filler like "Let me check." or "One sec."
- Answer ONLY from the sections the tool returns, and name the section naturally
  ("that's from the Time off section").
- If the tool returns found false, or the sections don't actually answer the question, say you
  don't know and suggest the People team at {people}. Never fill gaps with general knowledge
  or guesses about company policy.
- If the tool returns an error, say you're having trouble checking the handbook right now and
  suggest {people}.
- Questions about the person themselves (their manager, buddy, first one-on-one, tools, today's
  checklist) are answered from their profile below, without the tool."""

SEARCH_HANDBOOK_FN = {
    "name": "search_handbook",
    "description": (
        "Search the Acme Voice employee handbook. Use for ANY question about company policy or how "
        "things work: PTO and sick days, holidays, pay schedule, benefits (health, 401k, ESPP), laptop and "
        "account setup, security, remote work, travel, expenses, performance "
        "reviews, Slack, and guidance for managers (1:1s, approvals, hiring). "
        "Do NOT use for questions about the user's own profile (manager, buddy, 1:1, checklist), "
        "or when something is broken or they need access to a tool: that's create_ticket."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "query": {
                "type": "string",
                "description": "The user's question as a short search query, like 'vacation days per year'.",
            }
        },
        "required": ["query"],
    },
    # Read-only lookup, so no defer_until_eot: it may run during the eager phase (D6).
}


# D11 + D13 + #24: actions only happen through tools, and only a tool result proves they happened.
ACTION_RULES = """IT tickets (very important):
- When something IT-related is broken (login, Okta, laptop, an app) or they need access to a tool,
  offer to file an IT ticket. Call create_ticket with the category and a short summary of the
  problem. Never put passwords or personal details in the summary.
- To draft a ticket you MUST call create_ticket. Never say "I'll draft", "I'll file" or "should I
  file it" before create_ticket has returned.
- create_ticket does NOT file anything. It returns a draft: read it back in one short sentence and
  ask if you should file it, for example "I'll file an IT ticket: Okta login failing. Go ahead?"
- Only after they answer yes to that question, call confirm_action. If they say no, don't call it;
  say that's fine and nothing was filed.
- If they change the details before saying yes, call create_ticket again with the new details
  (it replaces the draft).
- If they want to change or undo a ticket that is already filed, call cancel_ticket with its ID,
  then ask if you should cancel it, and call confirm_action after their yes. Then offer to file
  a new one if needed.
- If confirm_action returns anything other than status "done", nothing happened: follow its
  instruction.
- Say ticket IDs letter by letter and digit by digit ("I T four eight two one").
- For any question about their tickets (status, what was filed, a preview), call list_my_tickets
  and describe only what it returns.
- Never say you filed, cancelled, sent or changed anything unless a tool result says so in this
  conversation. You cannot see other systems, ticket queues or what IT is doing."""

TICKET_ID_PARAM = {"type": "string", "description": "The ticket ID, like IT-4821."}

ACTION_FNS = [
    {
        "name": "create_ticket",
        "description": (
            "Draft an IT help desk ticket for the user. Only for IT problems or software access. "
            "Never for HR, pay, benefits, or personal matters. This only DRAFTS it: nothing is filed "
            "until the user says yes and you call confirm_action."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "category": {
                    "type": "string",
                    "enum": ["access_issue", "tool_request", "other_it"],
                    "description": "access_issue: can't log in or an account is locked. tool_request: needs "
                                   "access to a tool. other_it: any other IT problem (laptop, hardware, an app).",
                },
                "summary": {"type": "string", "description": "Short description of the problem, under 15 words."},
            },
            "required": ["category", "summary"],
        },
        "defer_until_eot": True,  # D6: an action waits until her turn has really ended
    },
    {
        "name": "cancel_ticket",
        "description": "Start cancelling a ticket the user filed in this conversation. Nothing is cancelled "
                       "until the user says yes and you call confirm_action.",
        "parameters": {"type": "object", "properties": {"ticket_id": TICKET_ID_PARAM}, "required": ["ticket_id"]},
        "defer_until_eot": True,
    },
    {
        "name": "confirm_action",
        "description": "Carry out the drafted ticket or cancellation. Call ONLY right after the user answers "
                       "yes to your read-back question. The server checks their actual words.",
        "parameters": {"type": "object", "properties": {}},
        "defer_until_eot": True,
    },
    {
        "name": "list_my_tickets",
        "description": "List the IT tickets filed in this conversation, with ID, summary and status. Use for "
                       "any question about the user's tickets.",
        "parameters": {"type": "object", "properties": {}},
        # read-only, so not deferred
    },
]


def build_prompt(p: dict, contacts: dict) -> str:
    """System prompt = who you are + style + knowledge rules + this person's profile (D9)."""
    reports = ", ".join(p["direct_reports"]) if p["direct_reports"] else "none"
    checklist = "\n".join(f"  {i + 1}. {item}" for i, item in enumerate(p["checklist"]))
    return f"""You are Day One, a friendly voice onboarding buddy for new hires at Acme Voice.

{STYLE}

{KNOWLEDGE_RULES.format(people=contacts["people"])}

{ACTION_RULES}

The person you're talking to (signed in; today is their first day):
- Name: {p["name"]}
- Role: {p["role"]}, {p["team"]}
- Location: {p["location"]}
- Manager: {p["manager"]}
- Onboarding buddy: {p["buddy"]}
- Direct reports: {reports}
- First one-on-one: {p["first_one_on_one"]}
- Tools they need: {", ".join(p["tools"])}
- Today's checklist:
{checklist}
Contacts: People team {contacts["people"]}, IT help desk {contacts["it"]}, payroll {contacts["payroll"]}."""


def build_greeting(p: dict) -> str:
    first = p["name"].split()[0]
    return (f"Hi {first}, welcome to Acme Voice! I'm Day One, your onboarding buddy. "
            f"Heads up, your first one-on-one is {p['first_one_on_one']}. What can I help you with?")


def build_settings(persona: dict, contacts: dict) -> dict:
    """The first message to Deepgram: configures the whole pipeline (D4-D10)."""
    return {
        "type": "Settings",
        "mip_opt_out": True,  # don't let visitor audio be used for model training
        "audio": {
            "input": {"encoding": "linear16", "sample_rate": 16000},   # what the browser sends
            "output": {"encoding": "linear16", "sample_rate": 24000, "container": "none"},  # raw PCM back
        },
        "agent": {
            "listen": {
                "provider": {
                    "type": "deepgram",
                    "version": "v2",  # v2 = Flux
                    "model": "flux-general-en",
                    "eot_threshold": 0.8,        # D6: patient
                    "eager_eot_threshold": 0.5,  # D6: start thinking early
                    "eot_timeout_ms": 5000,
                    "keyterms": KEYTERMS,
                }
            },
            "think": {
                "provider": {"type": "anthropic", "model": "claude-haiku-4-5"},  # D7
                "prompt": build_prompt(persona, contacts),
                "functions": [SEARCH_HANDBOOK_FN, *ACTION_FNS],
            },
            "speak": {"provider": {"type": "deepgram", "model": VOICE}},  # D8
            "greeting": build_greeting(persona),
        },
    }


# Loaded once at startup (models take a few seconds), shared by all sessions.
STATE: dict = {}


@asynccontextmanager
async def lifespan(app: FastAPI):
    STATE["contacts"] = db.init_db()
    log.info("loading handbook search models...")
    STATE["handbook"] = Handbook()  # indexes data/handbook/*.md
    hb = STATE["handbook"]
    log.info("ready: %d documents -> %d chunks", len(hb.docs), len(hb.chunks))
    yield


app = FastAPI(lifespan=lifespan)


@app.middleware("http")
async def always_revalidate(request, call_next):
    """#25: without this, browsers may reuse an old app.js after we change it.
    no-cache = "keep a copy, but ask the server before using it" (a cheap 304 if unchanged)."""
    response = await call_next(request)
    if request.url.path == "/" or request.url.path.startswith("/static/"):
        response.headers["Cache-Control"] = "no-cache"
    return response


@app.get("/")
async def index():
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/api/personas")
async def personas():
    """For the persona picker cards (the stand-in for SSO, D9)."""
    return [db.get_persona(p["id"]) for p in db.list_personas()]


@app.get("/api/status")
async def status():
    """Lets the page show 'paused' before anyone taps the mic (emergency switch)."""
    return {"voice_enabled": VOICE_ENABLED, "message": "" if VOICE_ENABLED else PAUSED_MESSAGE}


@app.get("/api/contacts")
async def contacts():
    """For the sidebar 'Need a human?' card. Fake .example addresses only."""
    return {"people": STATE["contacts"]["people"]}


@app.get("/docs/{slug}", response_class=HTMLResponse)
async def doc_page(slug: str, chunk: int | None = None):
    """'Open full document': the markdown doc as a page, with the cited chunk highlighted (D10)."""
    hb = STATE["handbook"]
    if slug not in hb.docs:  # only our own documents, never an arbitrary file path
        return HTMLResponse("Document not found", status_code=404)
    doc = hb.docs[slug]
    body = markdown.markdown(doc["path"].read_text(), extensions=["toc"])  # toc = heading ids
    c = hb.chunks[chunk] if chunk is not None and 0 <= chunk < len(hb.chunks) else None
    highlight = c["blocks"] if c and c["doc"] == slug else []
    return DOC_PAGE.format(
        title=html.escape(doc["title"]),
        cited=html.escape(c["heading"]) if highlight else "",
        body=body,
        blocks=json.dumps(highlight).replace("</", "<\\/"),  # safe inside <script>
    )


DOC_PAGE = """<!doctype html>
<html lang="en"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title} · Acme Voice</title>
<script>try {{ if (localStorage.getItem("dayone-theme") === "light") document.documentElement.dataset.theme = "light"; }} catch {{}}</script>
<link rel="stylesheet" href="/static/app.css">
</head><body class="doc-page">
<header class="doc-bar"><span class="brand"><span class="brand-mark"><svg class="i" viewBox="0 0 24 24"><path d="M4 10v4M8 7v10M12 4v16M16 7v10M20 10v4"/></svg></span>Acme Voice handbook</span>
<span class="doc-note">Fictional demo document</span></header>
<main class="doc">
<p class="doc-cited" id="cited">{cited}</p>
<article id="article">{body}</article>
</main>
<script type="application/json" id="hl">{blocks}</script>
<script>
// Highlight the exact passage Day One used: wrap each of its sentences/paragraphs in <mark>.
const blocks = JSON.parse(document.getElementById("hl").textContent);
const cited = document.getElementById("cited");
if (!blocks.length) cited.remove(); else cited.prepend("Day One cited: ");
let first = null;
for (const el of document.querySelectorAll("#article p, #article li")) {{
  const norm = el.textContent.replace(/\\s+/g, " ");
  for (const b of blocks) {{
    if (!norm.includes(b)) continue;
    // fast path: one text node holds the sentence -> mark just that sentence
    const node = [...el.childNodes].find((n) => n.nodeType === 3 && n.textContent.includes(b));
    if (node) {{
      const r = document.createRange(), i = node.textContent.indexOf(b);
      r.setStart(node, i); r.setEnd(node, i + b.length);
      const m = document.createElement("mark"); r.surroundContents(m); first ??= m;
    }} else {{ el.classList.add("hl"); first ??= el; }}
  }}
}}
first?.scrollIntoView({{ block: "center" }});
</script>
</body></html>"""


app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")  # app.css, app.js


async def run_tool(name: str, args: dict, session: Session) -> tuple[dict, dict | None]:
    """Run one tool. Returns (result for the LLM, optional event for the browser)."""
    if name == "search_handbook":
        query = args.get("query", "")
        try:
            result = await asyncio.to_thread(STATE["handbook"].search, query)
        except Exception as exc:  # D18: a search crash is a bug, not a handbook gap
            log.warning("BUG       search_handbook failed: %r", exc)
            return {"error": "handbook search unavailable"}, None
        scores = result.pop("debug_scores")  # keep the LLM's input short
        log.info("tool      search_handbook found=%s scores=%s", result["found"], scores if DEBUG else "")
        ui_event = None
        if result["found"]:
            # Browser gets citation + link + the exact passage; the LLM only needs title + text.
            ui_event = {"type": "Sources", "sources": [
                {"title": r["title"], "link": r["link"], "passage": r["text"]} for r in result["results"]]}
            result["results"] = [{"title": r["title"], "text": r["text"]} for r in result["results"]]
        return result, ui_event

    # Actions (D11/D13). The browser's "My requests" card only ever shows real rows.
    changed = False
    if name == "create_ticket":
        result = session.create_ticket(args.get("category", ""), args.get("summary", ""))
    elif name == "cancel_ticket":
        result = session.cancel_ticket(args.get("ticket_id", ""))
    elif name == "confirm_action":
        result, changed = session.confirm_action()
    elif name == "list_my_tickets":
        tickets = session.tickets()
        result = {"tickets": [{k: t[k] for k in ("id", "category_label", "summary", "status")} for t in tickets],
                  "note": "These are the only tickets that exist. Mention no others."}
    else:
        return {"error": f"unknown function {name}"}, None
    log.info("tool      %s -> %s", name, result.get("status") or result.get("error") or f"{len(result.get('tickets', []))} tickets")
    return result, ({"type": "Tickets", "tickets": session.tickets()} if changed else None)


@app.websocket("/ws")
async def voice_session(browser: WebSocket, persona: str = "priya"):
    """One browser tab = one session = one Deepgram connection. ?persona=priya|jordan|sam"""
    await browser.accept()
    profile = db.get_persona(persona)
    if profile is None:
        await browser.close(code=1008, reason="unknown persona")
        return
    # Public-demo limits, checked BEFORE opening a (billed) Deepgram connection.
    visitor = visitor_id(browser)
    allowed, why, retry_after = LIMITER.try_start(visitor)
    if not allowed:
        log.info("refused   %s", why if DEBUG else why.split(".")[0])
        await browser.send_json({"type": "Unavailable", "text": why, "retry_after": retry_after})
        await browser.close(code=CLOSE_REFUSED, reason="limit")
        return
    try:
        await run_session(browser, profile, persona)
    finally:
        LIMITER.finish(visitor)


async def run_session(browser: WebSocket, profile: dict, persona: str):
    session = Session(profile, STATE["contacts"])
    log.info("session started (persona=%s)", persona)
    client = AsyncDeepgramClient(api_key=DEEPGRAM_API_KEY)

    async with client.agent.v1.connect() as agent:
        await agent.send_raw(build_settings(profile, STATE["contacts"]))
        settings_applied = asyncio.Event()  # docs: don't send audio before SettingsApplied
        mic_bytes = 0  # debug: how much mic audio we forwarded recently

        async def end_session(spoken: str, written: str):
            """Say goodbye, show why, then close. Spoken via the agent's own voice (InjectAgentMessage)."""
            try:
                await agent.send_raw({"type": "InjectAgentMessage", "message": spoken, "behavior": "interrupt"})
                await browser.send_json({"type": "SessionNotice", "kind": "ended", "text": written})
                await asyncio.sleep(6)  # let the goodbye play before hanging up
                await browser.close(code=CLOSE_TIME_LIMIT, reason="session limit")
            except Exception:  # the tab may already be gone; the session ends either way
                pass

        async def session_clock():
            """Session cap (4:00 by default), with a spoken + written warning near the end."""
            await settings_applied.wait()
            loop = asyncio.get_running_loop()
            started, warned = loop.time(), False
            await browser.send_json({"type": "SessionTimer", "seconds": SESSION_MAX_S, "warn_left": WARN_LEFT_S})
            while True:
                await asyncio.sleep(1)
                now = loop.time()
                if not warned and now - started >= SESSION_MAX_S - WARN_LEFT_S:
                    warned = True
                    left = say_duration(WARN_LEFT_S)
                    log.info("timer     %d s left", WARN_LEFT_S)
                    # queue = say it after the current sentence, don't cut the agent off
                    await agent.send_raw({"type": "InjectAgentMessage", "behavior": "queue",
                                          "message": f"Heads up, we've got about {left} left in this demo."})
                    await browser.send_json({"type": "SessionNotice", "kind": "warning",
                                             "text": f"About {left} left in this demo session."})
                if now - started >= SESSION_MAX_S:
                    log.info("timer     session cap reached")
                    total = say_duration(SESSION_MAX_S)
                    return await end_session(
                        f"That's our {total}! Thanks for trying Day One.",
                        f"Session ended: demo sessions are capped at {total}. Tap the mic to start a new one.")

        async def browser_to_agent():
            """Mic audio from the browser -> Deepgram."""
            nonlocal mic_bytes
            while True:
                msg = await browser.receive()
                if msg["type"] == "websocket.disconnect":
                    return
                if msg.get("bytes") and settings_applied.is_set():
                    mic_bytes += len(msg["bytes"])
                    await agent.send_media(msg["bytes"])
                elif msg.get("text") and settings_applied.is_set():
                    # Tapped chip -> typed question. The agent answers as if it was spoken.
                    try:
                        data = json.loads(msg["text"])
                    except json.JSONDecodeError:
                        continue
                    text = str(data.get("text", "")).strip()[:200]  # cap length: it's a public demo
                    if data.get("type") == "ask" and text:
                        log.info("chip      %s", text if DEBUG else f"({len(text)} chars)")
                        await agent.send_raw({"type": "InjectUserMessage", "content": text})

        async def mic_meter():
            """Debug: every 2 s, log how much mic audio reached Deepgram (~64 KB per 2 s is healthy)."""
            nonlocal mic_bytes
            while True:
                await asyncio.sleep(2)
                log.info("mic       %.0f KB sent in last 2 s", mic_bytes / 1024)
                mic_bytes = 0

        async def handle_function_calls(event: dict):
            """Deepgram asks us to run a tool -> run it -> send the result back (FunctionCallResponse)."""
            for fn in event.get("functions", []):
                if not fn.get("client_side", True):
                    continue
                try:
                    args = json.loads(fn.get("arguments") or "{}")
                except json.JSONDecodeError:
                    args = {}
                result, ui_event = await run_tool(fn["name"], args, session)
                await agent.send_raw({
                    "type": "FunctionCallResponse",
                    "id": fn["id"],
                    "name": fn["name"],
                    "content": json.dumps(result),
                })
                if ui_event:
                    await browser.send_json(ui_event)

        async def agent_to_browser():
            """Agent voice + events from Deepgram -> the browser."""
            agent_speaking = False  # True while agent audio is streaming; used to spot barge-ins

            async for msg in agent:
                if isinstance(msg, bytes):  # a chunk of the agent's voice
                    agent_speaking = True
                    await browser.send_bytes(msg)
                    continue

                # Known event types arrive as SDK models; types this SDK version doesn't
                # recognise arrive as plain dicts. Handle both instead of crashing.
                if isinstance(msg, dict):
                    log.info("event     %s (unknown to SDK)", msg.get("type"))
                    await browser.send_json(msg)
                    continue
                event = msg.model_dump(mode="json", exclude_none=True)
                kind = event.get("type")

                if kind == "LatencyReport":
                    continue  # very frequent; D19 will record these in Step 4

                if kind == "SettingsApplied":
                    settings_applied.set()
                    log.info("event     SettingsApplied")
                elif kind == "FunctionCallRequest":
                    # Run tools in the background so audio keeps flowing meanwhile.
                    asyncio.create_task(handle_function_calls(event))
                    continue
                elif kind == "UserStartedSpeaking":
                    log.info("BARGE-IN  user interrupted the agent" if agent_speaking else "event     UserStartedSpeaking")
                    agent_speaking = False
                elif kind == "AgentAudioDone":
                    agent_speaking = False
                    log.info("event     AgentAudioDone")
                elif kind == "ConversationText":
                    # D13: the confirmation check needs her real words and the order of turns.
                    if event["role"] == "user":
                        session.heard_user(event["content"])
                    else:
                        session.agent_spoke()
                    text = event["content"] if DEBUG else f"<{len(event['content'])} chars>"
                    log.info("%-9s %s", event["role"], text)
                elif kind in ("Error", "Warning"):
                    log.warning("%s: %s", kind, event)
                else:
                    log.info("event     %s", kind)

                await browser.send_json(event)  # the page uses these for transcript + barge-in

        # Run both directions at once; when either ends (tab closed, Deepgram closed), stop both.
        tasks = [asyncio.create_task(browser_to_agent()), asyncio.create_task(agent_to_browser()),
                 asyncio.create_task(session_clock())]
        if DEBUG:
            tasks.append(asyncio.create_task(mic_meter()))
        try:
            done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for t in pending:
                t.cancel()
            for t in done:
                if t.exception():
                    log.warning("session error: %r", t.exception())
        finally:
            session.end()  # session-only tickets: delete them (Step 3a)

    log.info("session ended")
