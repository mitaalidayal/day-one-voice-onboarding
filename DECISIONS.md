# Decisions

Each entry: what I chose, the alternatives, why, and what would make me change it.

---

## D1. Success criteria

**Chose.** The MVP counts as working when:
1. A real back-and-forth voice conversation happens (at least 2 exchanges).
2. It answers handbook questions correctly and names the source.
3. Latency and barge-in feel conversational: replies start fast, and it stops talking when interrupted. (Exact numbers set in D2.)
4. It never answers sensitive topics. It hands them to a human instead (human-in-the-loop escalation, with the People team notified).
5. It says "I don't know" instead of guessing.
6. It has a clean browser UI.
7. It's publicly testable: recruiters can try it from a hosted link.

**Deferred (only if time is left):** recording activity (asked/answered/escalated/unanswered, gap logging) and measurement/dashboard.

**Changed from the brief:**
- No 2-minute video. A short GIF goes in the README instead, and the GitHub link (plus a live demo) is the deliverable.
- Hosted public demo instead of "runs locally". Costs about 30–60 min. Paid for with the freed video time (about 10 min net after the GIF). The remaining time is still to be found.
- Logging and measurement moved from must-have to nice-to-have.

**Alternatives considered:** local only plus a video; local only plus a GIF; README only.

**Why:** reviewers probably won't clone and run it, so a live link is the strongest proof. The GIF covers people who won't click. HITL escalation and "I don't know" are the core trust features, so they stay in.

**Would change if:** hosting eats more than about 60 min, or credit costs or abuse become a problem (fallback: a local demo plus a GIF). If time is left, add logging first, since measurement depends on it.

**Known risks:** the API keys must stay on the server; each visitor uses up credits (needs a session cap and a friendly "out of credits" message); free hosts have cold starts.

---

## D2. Latency budget

**Chose.** A 2 s cap, from when the user stops talking to when they hear the agent's first sound. On tool calls (e.g. a handbook lookup), the agent first says a short filler line ("Let me check...") so the wait feels shorter.

**Alternatives:** (A) a hard 1.5 s cap everywhere; (B) a split budget: about 1 s target for plain turns, something spoken within 1.5 s on tool turns, full answer within about 2.5 s.

**Why:** it's a demo, so start with a realistic target and tighten it later. Tool turns run the LLM twice, so 1.5 s is hard to hit. The filler line costs almost nothing and makes the wait feel shorter.

**Would change if:** the demo feels sluggish in testing, which matters more because Deepgram's reviewers care about speed. Then tighten endpointing first (the easiest setting to change), then try a faster LLM.

**Budget split (rough, to verify once tools are picked):** endpointing 300–500 ms · STT final 100–300 · network 50–150 per hop · LLM first token 200–800 (×2 on tool turns) · TTS first audio 150–300.

---

## D3. Channel

**Chose.** Browser.

**Alternatives:** phone call (telephony provider such as Twilio); terminal (ruled out by D1: clean UI, publicly testable).

**Why:** a company would put a "Talk to Day One" button in its internal portal. Recruiters can test it by clicking a link. It's free, and the audio quality is better than a phone line.

**Requirements this creates:** browser echo cancellation must be turned on (otherwise a laptop's speakers make the agent interrupt itself); it must be served over HTTPS (browsers only allow the mic on secure pages); the mic permission prompt needs a clear UI.

**Would change if:** the real use case moved to phone (e.g. new hires without laptops on day one).

---

## D4. Orchestration

**Chose.** Hosted: Deepgram Voice Agent API (STT, LLM, TTS, turn-taking and barge-in all run by Deepgram over one WebSocket). Our small server sits between the browser and Deepgram, keeps the API key server-side, and handles tool calls.

**Alternatives:** Pipecat framework (more control, can check text before it's spoken, but needs 2–3 API keys and a WebRTC deploy that may need TURN servers); hand-wired (too slow to build in 5 hrs).

**Why:** a full Deepgram stack, the simplest deploy (WebSockets only), one key and one bill (the Standard tier includes the LLM; $200 free credit ≈ 2,600 min). Tool calls still run in our code, so confirmation and escalation can be enforced there.

**Accepted tradeoff:** by default our code can't see the LLM's text before it's spoken. So the sensitive-topic guard relies on the prompt plus the tool design, and code can only detect a leak afterwards. See D14.

**Would change if:** the prompt-based guard leaks in testing and we need a pre-speech checkpoint (options: the custom LLM endpoint in the `think` config, or switch to Pipecat).

---

## D5. Speech-to-text

**Chose.** Deepgram Flux (`flux-general-en`, listen `version: v2`) via the Voice Agent API.
**Keyterms:** Acme Voice, Day One, Okta, Slack, Zoom, Workday, Zendesk, Jira, 1Password, Priya, PTO, 401k, ESPP, onboarding, plus the manager and buddy names chosen in D9.

**Alternatives:** Nova-3 (supports `smart_format` for nicer transcripts; more examples online; fewer turn-detection settings in the agent config).

**Why:** the transcript's reader is the LLM, so formatting matters little. Flux's model-based end-of-turn detection cuts Priya off less and can start replies earlier, which serves the success criteria (conversational latency and barge-in).

**Tradeoffs accepted:** newer model, fewer community examples; no smart formatting for on-screen captions.

**Would change if:** Flux is unstable or poorly documented in the Voice Agent API, or captions look bad enough to matter.

---

## D6. Turn-taking and interruptions

**Chose.** Patient but eager. Flux `eot_threshold: 0.8`, `eager_eot_threshold: 0.5`, `eot_timeout_ms: 5000` (default). Starting values, to be tuned in testing. Barge-in uses the Voice Agent API's built-in handling, with browser echo cancellation on (D3).
**Tools:** `defer_until_eot: true` on **action** tools only (anything with side effects: tickets, escalations, gap logging). Read-only lookups run during the eager phase for speed.

**Alternatives:** mild (0.75/0.5), very patient (0.9/0.6); no eager start; deferring all tools.

**Why:** nervous new hires pause mid-sentence, so confirm the turn patiently. The eager start gets back the speed that patience costs. An eager guess must never trigger a real ticket or notification, so actions wait for the confirmed turn.

**Would change if:** testing shows it still cuts people off (raise `eot_threshold`) or feels slow (lower it, or the eager threshold).

---

## D7. LLM

**Chose.** `claude-haiku-4-5` (Anthropic, managed by Deepgram, Standard tier). In Step 1, a quick 5-minute side-by-side against `gpt-4.1-mini` on the same three prompts (PTO, Okta, a sneaky equity question).

**Alternatives:** `gpt-4.1-mini` (fast, many examples), `gpt-5.4-mini` (reasoning adds latency), `gemini-3.5-flash` (fast, tool calling needs more prompt care); Advanced tier (costs more); Deepgram `think-fast` (Early Access, requires the Model Improvement Program).

**Why:** priorities are reliability > speed > cost. With the hosted API, the sensitive-topic guard relies on the prompt plus tools (D4), so rule-following matters most. The Standard tier keeps the $200 credit lasting.

**Would change if:** Haiku is slow or misbehaves with tools in the Deepgram setup during the Step 1 test. Switch to `gpt-4.1-mini` (a one-line config change).

**Note:** Claude (the teaching assistant) disclosed it is a Claude model when giving this recommendation.

---

## D8. Text-to-speech and speaking style

**Chose.** Deepgram **Aura-2** (`version: v1`). Specific voice: _TBD_.
**Speaking-style rules (go in the system prompt):**
1. Greet once at the start of the session, not on every answer.
2. Always name the source ("...per the Time Off section of the handbook").
3. 1–3 spoken sentences; offer details instead of reading them all out.
4. **(revised in Step 1)** After answering, usually just stop. Never end with generic offers ("Anything else I can help with?"). Only occasionally ask a specific related follow-up ("Want to know how to request it?"). Why: generic hand-backs after every turn made it feel like a form, not a conversation.
5. Write it so it sounds right spoken: no bullets, markdown, URLs or "e.g."; numbers as people say them.

**Alternatives:** Flux TTS (newer, `expressivity` setting, smaller catalog; status in the hosted API unclear; "API may change" warning).

**Why:** stable and well documented, with many voices. Since STT is already on a new model (Flux), keeping TTS on a stable one limits the new-model risk.

**Would change if:** Flux TTS is clearly generally available in the Voice Agent API and noticeably more natural or faster in a quick test.

---

## D9. Identity and context

**Chose.**
- **Who's talking:** a persona picker in the UI stands in for SSO login. The UI says plainly: "Demo: in production, identity comes from SSO (e.g. Okta)." The agent may still *ask* about things the profile doesn't cover.
- **Personas:** 3 (a 4th if there's time), contrasting technical vs. non-technical and IC vs. manager. Draft: Priya Shah (Support Engineer, IC, manager Marcus Lee), Jordan Rivera (Marketing Coordinator, IC, manager Aisha Khan), Sam Okafor (Engineering Manager, 3 reports, reports to Elena Park). Names are editable in Step 2 and get added to the STT keyterms.
- **Storage:** SQLite (profiles + checklist). The deferred activity log can share the same database.
- **Delivery to the LLM:** the selected profile goes into the system prompt at session start (not fetched by a tool).

**Alternatives:** the agent asks for the person's name and then looks them up (rejected: identity by claim allows impersonation, mis-heard names, slow start); JSON file or Python dict; a `get_profile` tool.

**Why:** an instant personal greeting, no made-up manager names, and realistic identity handling. SQLite shows SQL (a JD skill).

**Would change if:** profiles get large, or need live updates mid-session. Then move to a tool.

---

## D10. Knowledge (handbook answers)

**Chose.** RAG with embeddings. A `search_handbook(query)` tool (read-only, so it runs during the eager phase, per D6).
- **Embeddings:** local FastEmbed + `BAAI/bge-small-en-v1.5` (ONNX, no API key). Handbook sections are embedded once at startup. The embedding function stays separate so the provider can be swapped.
- **Data:** plain, realistic Acme Voice handbook (~15 sections), each with a title and a (fake) doc link.
- **Citations:** the agent *says* the section name; the UI *shows* the link next to the transcript (links can't be spoken, per D8).
- **No answer:** if the best match is below a similarity threshold, the code returns `{"found": false}`, so the LLM has nothing to answer from. The agent says it doesn't know and gives the People Ops contact. No notification.
- **Later, if time:** cache embeddings for repeated questions.

**Alternatives:** whole handbook in the prompt (25,000-character prompt cap on managed LLMs); keyword search (SQLite full-text; misses synonyms like vacation/PTO); Gemini embedding API (free tier, but network latency, rate limits, extra key, questions sent to Google); Harry Potter-themed data (rejected: IP, tone for a People-team audience, STT); "I don't know" + notify People team.

**Why:** voice questions are full of synonyms, so meaning-based matching helps. Local embeddings mean no extra latency, no rate limits, no extra key, and questions stay on our server. "Not found" is enforced in code, not just the prompt.

**Would change if:** FastEmbed doesn't fit the free host's memory (switch to the Gemini API); the similarity threshold blocks good matches or lets bad ones through (tune it in testing).

---

## D11. Actions

**Chose.** One action tool: `create_ticket(category, summary)`.
- `category`: `access_issue` | `tool_request` | `other_it`. The description scopes it to IT only: "Only for IT problems or software access. Never for HR, pay, benefits, or personal matters."
- `summary`: a short description of the problem.
- **Who the ticket is for comes from the session (persona picker), never from the LLM**, so "file it as Sam" can't work.
- Saved as a fake ticket in SQLite; returns `{ticket_id, status}`.
- An action tool, so it's deferred until the turn ends (D6) and needs confirmation (D13).
- **On failure:** the code retries once quietly; if it still fails, the agent says something light but honest (e.g. "the ticket system is having a worse day than you") and gives the IT fallback contact.

**Routing (four ways):** policy question → `search_handbook`; IT problem → `create_ticket`; sensitive → escalate (D14/15); nothing fits → "I can't help with that yet" + the right contact (prompt rule).

**Alternatives:** separate tools per action (more definitions and confirmation flows, more mix-ups between similar tools); one tool without an `other` category; a real external tool (Trello or GitHub issues).

**Why:** one confirmation flow covers several demo-able actions. `other_it` makes it useful beyond the listed cases without becoming a catch-all. IT and HR contacts and benefits are knowledge (D10), not actions.

**Would change if:** we need actions with very different inputs (e.g. booking a meeting). Then add a separate tool.

---

## D12. Conversation state

**Chose.** Our server keeps per-session state: selected persona, **pending action** awaiting a yes, tickets filed this session, whether an escalation happened, topics asked (granularity decided in D16). Chat history itself is kept by the Voice Agent API.
**Lifetime:** deleted when the session ends:
- tab closed (WebSocket drops) → end the Deepgram session immediately;
- **5 min idle** → agent says goodbye and hangs up;
- **10 min max session length** (the public-demo cap from D1). The UI shows a light note up front (e.g. "Day One has a 10-minute attention span"); the agent gives a spoken reminder at 9 min.

**Alternatives:** a 120-min idle timeout (rejected: Voice Agent is billed per connected minute, so ~$9 per abandoned tab); no max session cap; storing state beyond the session.

**Why:** the pending action has to live in code so the confirmation can be enforced (D13). Short timers protect the $200 credit (worst case ~$0.75/session). Deleting at session end keeps the privacy footprint small.

**Would change if:** real users need longer sessions, or a recap/log needs data after the session ends (that goes through D16/D19's storage rules, not session state).

---

## D13. Confirmation

**Chose.** Voice only, enforced in code (option B with stop-words). Defense in depth:
1. **Prompt rule:** always ask before filing.
2. **Code, two-step:** `create_ticket` never files directly. It saves `pending_action` and returns `{"status": "needs_confirmation", ...}`; the agent reads back what it will file.
3. **Code, verify the yes:** `confirm_ticket()` files only if a `pending_action` exists AND Priya's **actual last transcript** contains a yes-word ("yes", "yeah", "sure", "go ahead"...) AND no stop-word ("no", "wait", "don't", "stop", "actually", "hold on"...). Otherwise it asks again.

**Principle:** fail closed. When unsure, don't act; re-asking is cheaper than an unwanted ticket. Accepted false negatives: "no problem, go ahead" gets re-asked (the word lists can be refined).

**Alternatives:** (A) the LLM alone judges the yes (it can file without a real yes); (C) an on-screen confirm button (most robust, but breaks the hands-free voice experience and looks like "voice couldn't be trusted"); B or C combined.

**Why:** the code can't hear; it can only check the transcript. Checking the real transcript instead of the LLM's say-so makes the yes a code-enforced rule while keeping the demo voice-first.

**Would change if:** testing shows too many re-asks (refine the lists) or real users need a non-voice path (add the button).

---

## D14. Sensitive topics

**Categories:** compensation and equity, leave and medical, workplace concerns (harassment, conflict), performance and employment status.

**Chose.** Two layers:
1. **Prompt instruction:** never answer these categories; call `escalate` instead (D15).
2. **Door 1, a code check on Priya's question:** our server reads the user `ConversationText` (which arrives before `AgentThinking`, per the message-flow docs). Triggers if **either**:
   - a **keyword list** matches (specific phrases like "salary", "equity", "raise", "harass", "medical leave"; avoid broad words like "pay", which would block "when's payday?"), **or**
   - a **meaning match**: FastEmbed similarity to ~30 example sensitive questions is above a threshold (reuses the D10 model).
   On trigger: our server **drops that turn's agent audio** before relaying it to the browser, has the agent say a safe escalation line via the response-injection feature, and triggers the escalation.

**Leans toward failing closed:** a false positive (an innocent question escalated) is acceptable; a leak isn't.

**Not doing (documented as production next steps):**
- Door 2: scanning the agent's own text before relaying audio (needs buffering every reply, adding latency to all turns).
- Door 3: detecting and logging leaks after they're heard (folds into the deferred logging).

**Alternatives:** instruction only; keyword-only (misses sneaky phrasing, over-blocks "pay"); meaning-only; a separate LLM classifier (extra call and latency).

**Why:** sensitive intent is usually visible in the question, so Door 1 catches most cases before anything is heard, at a cost of ~tens of ms. Keywords catch obvious cases deterministically; meaning-matching catches sneaky phrasing.

**Unverified, test in Step 3:** exact timing of transcript vs. audio chunks; whether dropping audio + injecting reliably beats the agent's reply.

**Would change if:** Door 1 can't reliably beat the reply (fall back to prompt + tool, and be upfront about it), or testing shows leaks Door 1 misses (add Door 2).

---

## D15. Escalation

**Chose.**
- **Channel:** a real Slack incoming webhook to a `#people-escalations` channel (free workspace). The UI also shows a "🔔 Sent to the People team" panel with the exact message, so public testers can see the HITL step.
- **Triggered by:** the LLM's `escalate(category)` tool OR the Door 1 code check (D14).
- **Message (minimal, privacy first):** who (name, role, start day), category, time, "please reach out within 1 business day". **Never her words.** The tool takes only `category`, with no free-text field, so the LLM *can't* put details in the notification.
- **What Priya hears:** empathy matched to the category (concern: "I'm sorry you're dealing with that"; comp/equity/performance: "Good question, and one for the People team directly"), then the call to action: "I've let them know you'd like to talk, and they'll reach out. You can also email people@acmevoice.example." She shares the details with a human herself. Never repeat her sensitive details aloud, never promise an outcome.

**Alternatives:** email (realistic, but app-password and spam-folder hassle; less demo-visual); a DB record + People Ops page (new place to check; build time); a UI panel only, labeled simulated (no real HITL; drops the webhook/JSON skill).

**Why:** a real human gets notified (a must-have); Slack is where People teams triage; shows webhooks + JSON; the UI panel makes it visible to testers; a minimal message protects the employee.

**Would change if:** the real People team works in email or a ticketing tool (swap the destination; see D17 on automation platforms).
**Secret:** the Slack webhook URL goes in `.env`, never in git.

---

## D16. Privacy

**Chose: the minimum needed to debug, since this isn't production.**
- **Transcripts:** local runs print to the terminal live and are **not saved**. Hosted: **never stored or logged**.
- **Server logs:** local runs log full text for debugging; hosted logs **events only** (e.g. "turn 3 · search_handbook · found · 420 ms"). Switched by a debug setting.
- **Topics/questions:** kept in session memory only, deleted at session end (D12). Persisting them waits for the deferred logging/measurement work, and if built later: category always, question text only for non-sensitive turns.
- **Tickets:** stored in SQLite (the action needs them). **The D14 sensitive check also runs on the ticket `summary`**; if it trips, block it and ask for an IT-only summary.
- Already covered: escalations carry no words (D15); embeddings run locally, so questions stay on our server (D10); the webhook URL and API keys live in `.env`.

**Alternatives:** keeping full transcripts for debugging (rejected: public demo = storing strangers' words, including sensitive ones); keeping transcripts minus sensitive turns with N-day auto-delete; storing question text for all turns.

**Why:** a public demo shouldn't keep visitors' words. README line: "the public demo stores no transcripts." The ticket check stops sensitive details from reaching IT.

**Would change if:** production needs an audit trail or quality review. Then store transcripts with consent, redact sensitive turns, and set retention limits.

---

## D17. Integrations

**Chose.** Direct: our Python server POSTs a JSON message to `NOTIFY_WEBHOOK_URL` (in `.env`), which is currently the Slack incoming webhook. Built so it's swappable: pointing the URL at an n8n or Make webhook later routes through an automation platform with no code change.

**Alternatives:** through an automation platform now (Zapier, n8n, Make): People Ops can change routing without engineers, but it means a new account, ~15–20 min, and another failure point. Free-tier webhook support not verified (Zapier's webhook trigger is believed to be paid-only).

**Why:** time (design is over budget); ~10 lines of code; keeping it behind one webhook URL keeps the automation-platform story open.

**Would change if:** time is left. Route through n8n or Make as a nice-to-have.

---

## D18. Failure handling

Rule: in voice, failure = silence, so every failure gets a spoken line or on-screen text, never a frozen screen.

| Failure | What happens |
|---|---|
| Ticket save fails | (D11) retry once quietly → fun message + IT contact |
| Out of Deepgram credits | (D1) witty "out of credits" message on screen |
| **Slack notification** | Agent: "I'm letting the People team know now..." + **spinner on screen**; wait **≤3 s** (1 retry inside that window) → spoken "Done, they'll reach out..." or "That didn't go through, please email people@acmevoice.example directly." UI panel shows ✓/⚠️ from Slack's real HTTP response. Confirmation comes in the same turn, so it doesn't land in the middle of a later question. |
| **Deepgram connection drops** | On-screen text (the agent can't speak): "Day One dropped the call. Reconnecting..." → reconnect once → if that fails: "I've lost my voice. Try again in a minute, or reach people@acmevoice.example." **No Slack ping**: technical errors don't page HR. |
| **Handbook search errors** | Agent: "I'm having trouble checking the handbook right now. people@acmevoice.example can help." Logged as a **bug** (event log, D16), **not** as a handbook gap. |
| LLM slow | (D2) filler line on tool calls. |

**Alternatives:** sending Slack in the background with a late failure notice (rejected: a delayed "by the way, that failed" mid-conversation is confusing); never promising success; paging People Ops on technical errors (rejected: wakes up a human for a bug).

**Why:** the employee always knows whether her concern reached a human; a short timeout keeps the conversation clean; bugs and content gaps are tracked separately.

**Would change if:** Slack is regularly slower than 3 s (move to background + UI-only status).

---

## D19. Measurement

**Chose. MVP:**
- **Answer accuracy:** measured in testing (D20) on a set of questions with known answers, scored. Not measurable live.
- **Average latency:** from Deepgram's per-turn `LatencyReport` event (STT/LLM/TTS breakdown) → event log (D16); checked against the 2 s budget (D2).

**If time (needs an SQLite activity table storing outcomes and categories only; question text only for gaps, per D16):**
- Time saved (questions answered × est. minutes a manager/People partner would spend; an estimate)
- Handbook gap rate + gap topics (`found:false`)
- Escalations by category (never content)

**Alternatives:** building the activity table in the MVP (+15–20 min); no measurement.

**Why:** accuracy and latency are cheap and prove quality; the People Ops value metrics need the logging that was deferred in D1. They're designed now so the code can add them later, and are ready as interview answers.

**Production version:** before/after HR ticket volume, 👍/👎 on answers, gap topics feeding handbook updates, escalation volume by category, median and p95 latency.

---

## D20. Testing

**Chose. All three layers (~35 min total across the build):**
1. **Unit tests (pytest, no APIs):** yes/stop-word check; Door 1 classifier (~20 sneaky sensitive questions caught, ~10 innocent ones like "when's payday?" not caught); `search_handbook` found vs. `found:false`; ticket-summary sensitive check; escalation message contains no user words.
2. **Text end-to-end:** ~15 typed questions with known answers sent to the real agent via `InjectUserMessage` → checks tool choice + answer → **accuracy score** (D19). Costs a little Deepgram credit.
3. **Manual voice checklist (Step 5 "break it"):** barge-in, echo on laptop speakers, latency feel, keyterms (e.g. "Okta") heard correctly, sneaky sensitive phrasing out loud.

**Alternatives:** layers 1 + 3 only (accuracy scored by hand); voice-only testing.

**Why:** the safeguards are plain Python, so they can be tested fast and for free. `InjectUserMessage` allows realistic end-to-end checks without a mic. Only a human can judge how it feels.

**Would change if:** we run short on time. Layer 2 is the first to trim (cut it to ~5 questions).

---

## D21. Review

**Decision:** start building now; decide cuts as we go (Claude flags overruns at each step).

**Top risks (Claude's assessment, to revisit):**
1. **Time:** the design needs ~3:45–4:15 of build vs ~2:45 left (hosting + 3-layer testing added since the original plan).
2. **Door 1 timing (D14):** untested whether our server can drop the agent's audio and inject the escalation line before the first words reach the browser.
3. **Hosting (D1):** deploying WebSockets + FastEmbed memory on a free host; cold starts.

**Cut candidates, cheapest loss first (the user decides when needed):** layer-2 text E2E tests → Slack retry polish → the 3rd persona → hosting (fallback: local + GIF).

---

## D15b. Escalation needs consent (revises D14, D15, D18)

**Chose. Option A: ask before notifying, for all sensitive categories.**
- Sensitive topics are still **never answered** (D14 Door 1 + prompt unchanged).
- Instead of auto-notifying, the agent asks: "That's one for the People team. Want me to let them know you'd like to talk, or would you rather reach them yourself at people@acmevoice.example?"
- **Yes** → `escalate(category)` → Slack with a minimal message (D15) → spinner + spoken result within 3 s (D18).
- **No / unclear** → only the contact, plus "Whenever you're ready, or I can let them know any time." **Nothing sent.**
- Mechanism: reuses the D13 confirmation (pending action + real-transcript yes-word/stop-word check, fails closed). `escalate` is an action, so it's deferred until end of turn (D6).

**Alternatives:** auto-notify (original D15); B: ask, except harassment/safety concerns are always sent (and the employee is told so).

**Why:** the employee may not be ready to involve HR; forcing it can stop people asking at all. Respects autonomy and is consistent with privacy by default.

**Known production caveat (for the README):** real companies may be obligated to act on some reports (harassment, safety). Production would need policy and legal input, likely option B plus an anonymous reporting line.

**Would change if:** the company's policy requires mandatory reporting for certain categories → B.

---

## Step 1 build decisions

| Decision | Chose | Alternatives | Why |
|---|---|---|---|
| Env / packages | `uv` | venv + pip | fast, already installed |
| Server | FastAPI | Flask | async: two WebSockets relaying audio both ways + Slack calls at once |
| Deepgram connection | official `deepgram-sdk` (v7.x) | raw `websockets` | less code; must verify against installed version since SDKs change fast |
| Frontend | plain HTML + JS | TypeScript, React | no build step; one page |
| Layout | package: `app/server.py`, `app/tools.py`, `app/safety.py`, `app/db.py`, `static/index.html`, `tests/` | flat | safety code isolated → easy to test and show |
| Model Improvement Program | `mip_opt_out: true` | default (opted in) | privacy by default for public visitors; Deepgram's Mar 2026 changelog says no rate change on Pay-as-you-Go |
| Placeholder voice | `aura-2-thalia-en` via `DAYONE_VOICE` in `.env` | — | pick by ear after Step 1 runs |
| Personality | light + playful mix: warm, an occasional short quip, may joke about being an AI; facts first | light only; max witty (tiring, adds words and latency) | memorable demo; **no humor** on sensitive topics, failures, or when the user sounds stressed (D15) |

---

## Step 2 build decisions

| Decision | Chose | Alternatives | Why |
|---|---|---|---|
| Filler on tool calls (D2) | **Prompt-based**: say a short natural filler ("let me check") before any tool call/search | Deepgram Think Live `initial_agent_filler` (**nice to have**: requires the Think Live model; maturity and pricing not stated in docs); skip and measure | stable and simple now; Think Live later if time |
| Docs storage | SQLite `dayone.db`: `personas`, `checklist_items`, `handbook` (title, link, text). Embeddings computed at startup, kept in memory (not stored) | vector database (Pinecone, pgvector) | 12 sections: in-memory is faster and simpler; pgvector at production scale |
| Persona picker | 3 cards before "Start" (design from the user's inspiration screenshots) | dropdown | clearer, nicer for the demo |
| RAG check (D10) | **Option 2 + reranker**: embeddings retrieve candidates → local reranker (FastEmbed cross-encoder) scores question+section together → threshold → top 2 sent to the LLM, with a grounded prompt ("answer only from these; if they don't answer it, say you don't know") | threshold only; option 2 alone (prompt judges); + BM25 hybrid; hand-written keywords (go stale when docs change) | embedding scores cluster (test: a correct login match 0.55 vs a no-answer question 0.53), so no single threshold separates them; a reranker reads the pair together and is the standard production fix |
| Fake names | invented ordinary names; README states all people/policies are fictional; links use `.example` | — | fake data only (brief) |
| Reranker + cutoff | `Xenova/ms-marco-MiniLM-L-6-v2`, cutoff **-8**, shortlist 4 from embeddings, top 2 passing sections sent to the LLM | jina-reranker-tiny (no clean gap), bge-reranker-base (300–1800 ms, too slow); no cutoff (standard RAG, LLM judges); pgvector (storage only, doesn't change quality) | tested on 14 labeled questions: all 6 no-answer ≤ -10.1, 6 of 8 answerable ≥ -6.1, ~45 ms. Cutoff placed in the gap; ties go to failing closed |
| Known gaps kept for demo | "expense a chair" and "Christmas off" fall below the cutoff → "I don't know" | edit the handbook text to cover them | shows the handbook-gap insight for People Ops |
| Breaking character | Allowed: if asked, Day One may say Acme Voice is fictional | force it to stay in character | fine for a demo; the UI already labels it "fake data" |
| Ending a session | UI end button on the mic display closes the session (and billing); 5-min idle timeout for forgotten tabs | `end_session` tool so a spoken "end the chat" hangs up | simpler; voice-triggered end is a nice-to-have |

---

## UI decisions (Apple-inspired, clean)

| Decision | Chose | Alternatives | Why |
|---|---|---|---|
| Transcript | **A: live captions** under the orb (last user line + current agent reply) + "Transcript" button opening a side sheet with full history | B: chat as main column; C: answer card only | voice-first (Siri/FaceTime captions); progressive disclosure; leaves room for cards |
| Right column | Today's **checklist** (persona data) + **requests** (IT ticket / People team cards, filled in Step 3) | one or neither | shows "knows who I am" and actions at a glance |
| "Try asking" chips | Yes, under the orb, **tappable**: a tap sends the question via `InjectUserMessage` (agent answers as if spoken); only while a session is live, else a toast | hints only | recruiters may not know what to say, or may be somewhere they can't talk |
| Sidebar nav | Shown as decoration; clicking shows a playful "this would open X in production" note | skip | matches the inspiration; honest about being a demo |
| Theme | **Dark by default + ☀/☾ toggle**; light = A (grey page, white cards), dark = C. Chosen from a side-by-side preview | follow system; always light; pure white (B) | predictable demo look; visitor can switch |
| Layout width | Content centered with a max width on every screen size; one column on phones | stretch to fill | even margins on wide monitors (#18) |
| Persona picker | Start screen with 3 cards (initials avatar, name, role, one line) → main screen with "switch persona" | dropdown | clean, SSO stand-in (D9) |
| Accent color | **B: purple** (`#7c3aed` light / `#a78bfa` dark), chosen from a side-by-side preview | A: Deepgram green + gradient (Deepgram palette has no purple); C: Apple blue + green orb | matches the inspiration design |

### UI redesign (premium purple, from the user's brief + reference images)

| Decision | Chose | Alternatives | Why |
|---|---|---|---|
| Palette | User's token table; dark default, light via toggle. Contrast-checked: `#8B5CF6` used for fills only (3.98 as text fails AA), purple text uses `#C4B5FD`; light muted darkened to `#6A6480` (4.39 failed on sidebar) | palette as given | WCAG AA |
| Theme memory | Remembered per visitor (`localStorage`, wrapped in try/catch) | reset to dark each load | less annoying |
| Layout | Sidebar 248px, content max 1680px centered, 2 columns (~62/38); icon sidebar 768–1199; 1 column < 1000; top bar + menu < 768 | 3 columns ≥1600 | not enough real content for a 3rd column; no empty panels |
| Other pages | Keep joke toasts; real pages are nice-to-haves | build simple pages now | time; no new backend |
| Conversation | Separate card under the voice card (same column), **fixed height (380px), scrolls from the first overflow** (changed from grow-to-460px after testing), collapsible, empty state; no drawer, no captions in the voice card | captions + drawer (earlier choice); latest-answer card | user's spec; voice card never resizes |
| Mute | Yes; muted sends **silence** of the same size instead of stopping audio | stop sending audio | keeps the stream steady for Deepgram |
| Recent activity | Skip | session-only timeline | not enough events until Step 3 |
| "Need a human?" | Sidebar card, "Email People Ops →" (mailto), address from new `GET /api/contacts` (people only) | none | HITL visible at all times |
| Font | System font (SF on Mac) | Inter via Google Fonts (privacy); self-hosted Inter | Apple-inspired, no third-party calls |
| Files | Split: `static/index.html` + `app.css` + `app.js`, served via FastAPI `StaticFiles` at `/static` | one file | ~1,000 lines |
| Chip echo | Confirmed: Deepgram echoes `InjectUserMessage` back as a user `ConversationText` | show it from the browser | no extra code |
| Not shown (no data) | Task durations, due times, "Analytics", in-progress tickets | invent them | fake-data honesty |

### Knowledge v2: long documents, chunking, hybrid search (replaces the 12 sections)

| Decision | Chose | Alternatives | Why |
|---|---|---|---|
| Source documents | 4 fictional markdown docs we wrote (`data/handbook/`): Employee Handbook, Benefits Guide, IT and Security Guide, Manager Guide (~5,600 words); keep every old fact; abbreviations written both ways ("PTO (paid time off)") | adapt Clef's CC0 handbook; Basecamp (no license file in repo); keep 12 sections | fake-data rule; facts stay consistent with personas and prompt |
| Format | Markdown | PDF (needs a parser, messy extraction) | headings are explicit |
| Chunking | Heading-aware (H2/H3) + 300-token cap + 50-token overlap; long sections split by sentence; each chunk prefixed with "Doc › H2 › H3" | fixed-size windows (straddle headings, wrong citations); semantic chunking | exact citations; overlap only where needed. Added 3 long sections (travel policy, benefits FAQ, acceptable use) so the cap/overlap path is real, not just theory |
| Token counting | The embedding model's own tokenizer | word count × 1.3 | matches the model's 512-token limit exactly |
| Retrieval | **Hybrid**: SQLite FTS5 keyword search (BM25, porter stemming) + embeddings, merged with **RRF** (k=60), top 6 → reranker → top 2 | meaning only (missed "PTO", #20); glossary only | industry standard; FTS5 is built into SQLite (no dependency) |
| Cutoff | **-6.3** (middle of the gap on 31 labeled questions: answers ≥ -4.60, no-answers ≤ -7.95). Claude's pick, delegated by the user; revisit later | -7, -5.5; remove the cutoff (rejected: search always returns *something*; no reliable gap signal) | fail closed; same method as before |
| Model behind the cutoff | Keep `claude-haiku-4-5` for now; compare `claude-sonnet-4-6` later (Advanced tier, 2.2× price) | Sonnet now | D7: speed + cost |
| Source click | **Both**: expand the exact passage inline + "Open full document" page (`/docs/{slug}?chunk=N`) with the chunk highlighted | link only (was a dead `.example` URL) | shows chunking to a viewer; links actually work |
| Doc page rendering | Python `markdown` package (server-side), `toc` extension for heading ids | browser library from CDN; own mini renderer | no third-party script in the browser |
| Gap questions for the demo | pet insurance, parking, wifi password, gym, cafeteria lunch, swag, learning budget, referral bonus, dog at the offsite, dress code. "Chair" and "Christmas" are now answered by the docs | keep the old gaps | the new docs answer them |

## Step 3a build decisions (tickets + confirmation)

| Decision | Chose | Alternatives | Why |
|---|---|---|---|
| Ticket visibility | **Session-only**: "My requests" shows this session's tickets; rows deleted when the session ends | keep rows for measurement; show all of a persona's tickets | personas are shared by every public visitor, so tickets would leak between strangers |
| Grounding ticket answers (#24) | Prompt rule ("never claim an action unless a tool confirmed it") **+ read-only `list_my_tickets`** tool returning this session's real tickets | prompt rule only; prompt rule + UI card as proof | the agent answers status questions from real rows instead of inventing them |
| Confirmation words | Yes: yes, yeah, yep, yup, sure, ok, okay, go ahead, do it, please do, sounds good, file it, correct, right. Stop: no, nope, wait, don't, stop, actually, hold on, cancel, not, never mind | (D13 draft lists) | fail closed: any stop-word means ask again |
| Ticket ID | Random (e.g. IT-4821) | sequential IT-1001 | |
| Correction before filing | New `create_ticket` **replaces** the pending draft | keep both | nothing was filed yet |
| Correction after filing | Ask her whether to delete (cancel) the filed ticket | leave it; auto-cancel | a filed ticket is an action, so undoing it needs her yes too |
| Correction flow after filing | **Two yeses**: "Cancel IT-4821?" → yes, then "File a new one: …?" → yes | one combined "replace" yes | simplest; each action confirmed on its own |
| Confirm tool | **One generic `confirm_action()`** (Claude's suggestion, accepted): carries out whatever is pending (create, cancel, later escalate) | `confirm_ticket` / `confirm_cancel` / `confirm_escalation` | one place for the yes-check; the LLM can't confirm the wrong thing; the server decides what's pending |
| Cancelled tickets | Row **stays, marked "Cancelled"** (greyed, ID struck through) (Claude's suggestion, accepted) | blur; disappear | the screen shows what happened; blur means nothing to screen readers |
| Extra rules found while coding | (1) the yes must be her **very next turn after the read-back**, or the draft expires; (2) "cancel" isn't a stop-word while cancelling ("yes, cancel it"); (3) routing per D11: broken or access problems go to `create_ticket`, not `search_handbook` | | (1) stops a stale draft being filed by a yes to a different question; (2) otherwise cancelling could never be confirmed |
| Browser caching (#25) | `Cache-Control: no-cache` on `/` and `/static/*` (always revalidate) | version in the URL (`app.js?v=4`); always hard-refresh | visitors never run stale JS after an update; costs one tiny 304 per file |
| Skipped draft (#26) | Both: sharper prompt rule + a recovery instruction in `nothing_pending` | prompt only; recovery only | the prompt makes slips rarer; the recovery makes them harmless and smooth |

## Hosting (revisits D1's "hosted public demo")

| Decision | Chose | Alternatives | Why |
|---|---|---|---|
| Host | **Google Cloud Run** (free tier: 240k vCPU-s + 450k GiB-s a month; WebSockets supported, request timeout up to 60 min) | Vercel (WebSockets cut at ~5 min, cold starts, size limits); Railway Hobby ($5/mo; Free plan is 0.5 GB); Render/Koyeb free (512 MB); Oracle Always Free VM (most setup); shrink the app with an embeddings API (changes search quality + privacy) | the app needs ~1 GB RAM (measured peak 1,025 MB, ~30 s startup) and a long-lived WebSocket; Cloud Run fits both at $0. Catch: needs a card on the Google account, so set a budget alert |
| Session cap (revises D12) | **5 minutes max**, warning at 4:00 | 3 min (too tight to explore); 10 min (D12 original, ~$0.75 worst case) | ~$0.38 worst case per session; enough for the full demo path |
| Timer display | **Countdown replaces the pill text** during a session (`● 3:42`); the dot still shows the state by colour; the pill turns amber in the last minute; "Ready" before a session | warning only; "Listening · 3:42" | always-visible limit; the dot keeps the state cue |
| Warning at 4:00 | **Spoken and written**: agent says "Heads up, we've got about a minute left in this demo" (`InjectAgentMessage`, `queue`, so it doesn't cut itself off) + toast | on-screen only | hard to miss while talking |
| Idle timeout (revises D12) | **None**: removed; the 5-minute cap alone ends every session | 3-min idle (built, then removed); 90 s | simpler; the cap already bounds a forgotten tab to 5 minutes |
| Enforcement | **Server-side** (`session_clock` in `server.py`); the browser only displays. Ends with WebSocket close code 4000 so the page shows the reason instead of "connection dropped" | browser-side timer | editing the page can't keep the Deepgram meter running |

### Hosting v2: Vercel Hobby (option C), replaces Cloud Run

| Decision | Chose | Alternatives | Why |
|---|---|---|---|
| Host | **Vercel Hobby, whole app** (FastAPI + WebSockets in one Python function), local FastEmbed/ONNX models, **precomputed handbook vectors** | A: Vercel + cloud embeddings API (recalibrate, questions leave server, paid key); B: page on Vercel + backend on Railway/Render (two deploys, 512 MB free tiers, sleep); browser-direct Deepgram with temporary tokens (server can't end sessions, so the cap could be bypassed); Cloud Run (card required) | the "1 GB" was a startup spike from embedding all chunks; precomputed, the app peaks at ~393 MB and starts in 0.8 s, well inside Hobby (2 GB, 500 MB Python bundle). $0, no card; exceeding Hobby usage pauses instead of billing |
| Precomputed index | `scripts/build_index.py` → `data/handbook_index.npz` (committed) with a **fingerprint** of model + chunk texts; validated at **build time** (`scripts/vercel_build.py`, deploy fails if stale) and in pytest; at runtime a mismatch raises `StaleIndexError`, **never rebuilds** | rebuild at startup (slow, 1 GB) | correct citations; fast, small startup |
| Models in the deployment | Downloaded by the Vercel build step into `.models/` and bundled (`includeFiles`); loaded with `local_files_only` (no network at runtime); `HF_HUB_DISABLE_XET=1` (#27) | commit models to git; download on cold start | no Hugging Face dependency while a visitor waits |
| Session cap (revises 5:00) | **4:00**, spoken + written warning at **3:30**; configurable (`DAYONE_SESSION_SECONDS`, `DAYONE_WARNING_SECONDS_LEFT`) | 4:45; Vercel Pro ($20/mo) for 5:00 | buffer under Hobby's 300 s limit for cold start, connecting and the goodbye |
| Rate limits | **1 session per visitor at a time, 5 per visitor per hour, 5 at once overall**; friendly message with when to retry; env-configurable; checked **before** opening a Deepgram connection | none; Vercel WAF only | public link; best-effort per instance (Deepgram's 45-connection project limit is the hard backstop) |
| Emergency switch | `DAYONE_VOICE_ENABLED=0` → page shows "paused", new sessions refused (close 4001). On Vercel it applies on the next deployment; deleting the Deepgram key is the instant kill | none | stop costs fast without taking the site down |
| Database on Vercel | `/tmp/dayone.db` (code folder is read-only); `DAYONE_DB_PATH` override | in-memory SQLite | nothing needs to outlive the instance |
| Sensitive topics before sharing | **Build Step 3b before sending the link to recruiters** | ship with "in progress" note | core to the role being applied for |
| Global limits | **(a) Per-instance limits + one free Vercel WAF rate-limit rule** as a front-door burst guard (e.g. max 20 requests to `/ws` per IP per 10 min, set in the Vercel dashboard after the first deploy) | (b) Upstash Redis shared counters (exact, but one more account + secret) | a few extra sessions cost cents; every session is still capped at 4:00; Deepgram's 45-connection project limit is the hard backstop |
