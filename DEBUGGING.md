# Debugging log

Problems we hit while building Day One, how we found them, and how we fixed them.
Format: **symptom → how we found it → cause → fix → lesson.**

---

## Step 1: Hello, voice

### 1. Session died right after the first question
- **Symptom:** the greeting played, I asked about PTO, no answer came, and the page went back to "idle".
- **How we found it:** read the last log line before `session ended`:
  `AttributeError("'dict' object has no attribute 'model_dump'")`. That's a Python error, so the bug was in *our* code, not STT, the LLM or TTS.
- **Cause:** Deepgram sent a new event (`EndOfTurn`, from Flux) that our SDK version (deepgram-sdk 7.19) doesn't recognize. The SDK hands unknown events over as plain dicts; our code assumed every event was an SDK model and called `.model_dump()` on it.
- **Fix:** `server.py` accepts both: if it's a dict, use it as is and log `(unknown to SDK)`.
- **Lesson:** read the *type* of error first, since it tells you whose code broke. Never assume an external service only sends what you expect.

### 2. Logs and screen show the full reply even after I interrupted
- **Symptom:** barge-in stopped the audio, but the transcript showed the whole planned sentence.
- **Cause:** `ConversationText` contains the full reply the LLM *wrote*, not what was actually *played*. Deepgram's interrupt guide describes tracking a playback offset to trim this, but that guide is for Flux TTS; not confirmed for the Voice Agent with Aura-2.
- **Fix:** added a `BARGE-IN` log line (fires when I speak while agent audio is streaming). Chose A: interrupted bubbles fade and show "⋯ interrupted". **Tested ✅**: works on the greeting and mid-answer; bubbles that finished playing aren't marked.
- **Lesson:** the conversation history can claim the user heard things they never heard (concept 3).

### 3. LatencyReport flooded the logs
- **Symptom:** dozens of `LatencyReport` lines per second, hiding useful lines.
- **Fix:** skip them (not logged, not forwarded). To be recorded properly for D19 in Step 4.

### 4. The LLM invented a PTO policy
- **Symptom:** before any handbook existed, it said "twenty days of PTO... for vacation, sick leave, or personal time". In a later session, the same question got "I don't have the details".
- **Cause:** the prompt says "never guess", but a prompt rule is a suggestion. The same question gives different behavior on different runs.
- **Fix (Step 2):** `search_handbook` returns `found:false` from code when nothing matches (D10), so the LLM has nothing to make up from.
- **Lesson:** this is the evidence for code-enforced rules over prompt-only rules. A good interview story.

### 5. STT heard "salary" as "Saturday"
- **Symptom:** "Can you tell me the Saturday of my manager?"
- **Cause:** a similar-sounding word; no context.
- **Status:** known risk. It also matters for Door 1 (D14): a misheard sensitive word slips past the keyword check. Meaning-matching and the prompt are the backup layers. Consider adding "salary" to keyterms.

### 6. Turn never ended: agent stuck "listening"
- **Symptom:** after the agent's reply, I spoke for 2–3 s on earphones; log showed `UserStartedSpeaking` and then nothing for 16 s (no transcript, no `EndOfTurn`).
- **Hypotheses:** (A) the browser stopped sending audio; (B) Flux still waiting (but `eot_timeout_ms` is 5 s); (C) background noise kept the turn "open". My bet: C.
- **Test added:** a `mic` log line every 2 s showing KB of audio forwarded (healthy ≈ 64 KB / 2 s). Audio flowing + no end of turn = C; audio drops to 0 = A. Only on when `DAYONE_DEBUG=1`.
- **Result of the test:** audio flowed steadily at ~62 KB / 2 s, *including during silence*, so **A is ruled out**. One harmless blip (0 KB then 128 KB) = the browser buffered and then sent a burst. The stuck turn **did not reproduce**.
- **My wrong guess, corrected:** I thought 62 KB was background noise. But a byte count is the same for speech and silence (silence is still audio: samples near zero). Bytes measure *flow*; noise needs a *loudness* (RMS) meter.
- **Status:** parked. If it happens again, add a loudness meter to test C.

### 7. Personality felt flat and a bit curt
- **Symptom:** no humor; "that's not something I'd share even if I did" sounded curt.
- **Cause:** a 2-line generic personality instruction; Haiku followed it literally.
- **Fix:** added 4 tone examples to the prompt (style only, with no company facts so they can't be repeated as policy) + "say no kindly". If still flat, try `gpt-4.1-mini` (D7 comparison) to separate a prompt problem from a model problem.
- **After the fix:** warmer ("Great questions", "I wish I could") but still no quips, and replies too long (one 35-word sentence + extra follow-up lines). Next: tighten length in the Step 2 prompt rewrite; then the model comparison if needed.

### 8. Duplicate log lines for unknown events
- **Symptom:** `EndOfTurn (unknown to SDK)` followed by `event EndOfTurn`.
- **Fix:** unknown events are forwarded and the loop moves on, so they're logged once.

### 9. Every reply ended with "Anything else I can help with?"
- **Symptom:** each answer was followed by a generic hand-back; it felt like a form, not a conversation.
- **Cause:** D8 rule 4 only said to *vary* the hand-back, so the LLM always added one. My own tone example also ended with "Want me to help with anything else...?", and the model copies examples.
- **Fix:** new prompt rule: after answering, usually just stop; never use generic offers; only occasionally a *specific* related follow-up. Removed the hand-back from the tone example.
- **Lesson:** examples get copied even more strongly than rules. Check that your examples follow your own rules.
- **Also added:** interrupted assistant bubbles now fade and show "⋯ interrupted" (browser marks the latest bubble when barge-in stops playing audio).

### 10. Invented PTO policy again, in more detail; copied my prompt example word for word
- **Symptom:** "twenty days... rolls over up to five days... start using it right away", followed by "Want to know how to request it?" (the exact example from the new follow-up rule).
- **Cause:** no handbook and no tool yet, so the model fills gaps from general knowledge. The follow-up example mentioned "time off", which primed it to talk about PTO.
- **Fix (Step 2):** `search_handbook` + "state policy only from tool results" + code-enforced `found:false`. Use a non-policy example for the follow-up rule.
- **Lesson:** examples are copied literally *and* act as hints about the content.

### 11. One reply shows up as several bubbles
- **Cause:** Deepgram sends each sentence as a separate `ConversationText`.
- **Fix:** new UI joins an agent turn's sentences into one live caption and one drawer bubble (`onText()`). **Verified ✅** in the new UI.

### 12. Small promise about outcomes on a sensitive topic
- **Symptom:** "They're really good about taking things seriously." (after a complaint question)
- **Cause:** no escalation rules yet; D15 says never promise outcomes.
- **Fix (Step 3):** escalation prompt + Door 1.

---

## Step 2: It knows who I am

### Experiment: choosing a RAG cutoff
- **Problem:** embedding scores alone cluster. A correct login match scored 0.55 vs a no-answer "pet insurance" 0.53, so no threshold separates them.
- **Test:** 14 labeled questions (8 answerable, 6 deliberately missing) × 3 rerankers.

| Reranker | Speed | Right section | Clean gap? |
|---|---|---|---|
| ms-marco-MiniLM-L-6 | ~45 ms | 7/8 | yes: no-answer ≤ -10.1, answers ≥ -6.1 (except 2) |
| jina-reranker-tiny | ~75 ms | 6/8 | no: "wifi password" scored above real answers |
| bge-reranker-base | 300–1800 ms | 6/8 | mostly, but too slow |

- **Decision:** MiniLM, cutoff -8 (middle of the gap). 12/14 correct, 0 invented answers.
- **Misses:** "expense a chair" (-10.8) and "Christmas off" (-9.7) need inference the text doesn't support. These are **handbook gaps**, not retrieval bugs; kept for the demo.
- **Lesson:** set thresholds from labeled data, place them in the gap, and when groups overlap, choose which mistake you prefer (here: fail closed).

### First full Step 2 run: what worked
- Personal greeting ✅ · filler "Let me check" ✅ · `search_handbook` found Time off at -5.75 (all others < -10) ✅ · answer matched the handbook exactly, nothing invented ✅ · manager answered from the profile with no tool call ✅ · ~2 s question → answer ✅ · pet insurance → "I don't see that in the handbook" + People contact ✅

### 13. Answers too long (read the whole section aloud)
- **Symptom:** the PTO answer was 4 sentences, ~15 s of speech.
- **Cause:** "1–3 short sentences" was too loose once the tool returned a full section.
- **Fix:** "1–2 sentences, under ~30 words; give the key fact, offer the rest" + an example.

### 14. Source not spoken aloud
- **Symptom:** the prompt said to name the section; it didn't. The on-screen link appeared.
- **Decision:** on-screen link is enough (user's call). Spoken citation stays optional.

### 15. Greeting showed twice
- **Cause:** the transcript wasn't cleared when a new session started.
- **Fix:** clear the transcript on Start.

### 16. Generic hand-back came back, reworded
- **Symptom:** "Happy to help with any onboarding questions you've got."
- **Fix:** added that phrasing to the "never" list. **Lesson:** banning exact phrases only goes so far; the model rewords. Watch it in testing.

### 17. Generic hand-back persists despite an explicit ban
- **Symptom (Sam persona):** "Anything else I can help with right now?", a phrase the prompt explicitly lists under "never".
- **Cause (suspected):** prompt rules are suggestions; possibly reinforced by our own greeting, which ends with "What can I help you with?".
- **Decision:** accepted as a known limitation for now; run the `gpt-4.1-mini` comparison at the end.
- **Also verified:** Sam persona ✅. Direct reports answered from the profile with no tool call; "tell me more about them" → "I don't have their details" + pointed to buddy and manager (no invented bios).

---

## UI build

### 18. Content stuck to the left on wide screens
- **Symptom:** on a large monitor, the layout hugged the left side with a big empty area on the right.
- **Cause:** `main` had a `max-width` but no centering.
- **Fix:** `margin: 0 auto` on `main`, so the content is centered at any width (max 1180px).
- **Also found:** the UI looked black only because it followed the Mac's dark mode. Changed to dark by default + a light/dark toggle.

### 19. Redesign checks (headless Chrome screenshots, 7 sizes × 2 themes)
- **Found and fixed:** the People Ops email broke mid-word in the sidebar (now "Email People Ops →" with the address as a tooltip); "Switch persona" wrapped and the theme button stuck out past the sidebar; too much space between the status line and the chips.
- **Possible race fixed:** ending a session and quickly starting another could let the *old* socket's close event shut down the *new* session. Now a close only counts if it's from the current socket.
- **No horizontal scroll** at 390, 768, 1280, 1440, 1920, 2560 and 3440 px.
- **Not checkable headless:** live voice states (listening, speaking waveform, thinking pulse). Manual check.

### 20. Sam asked "What's the PTO policy?" and got "I'm not finding the details"
- **Symptom:** PTO is in the handbook (Time off and sick days), and the RAG tests pass for "how many vacation days", but this answer said not found and showed no source.
- **How we found it:** server log showed `found=False`, top score -9.29 (Company holidays), right section -10.81. Re-running queries directly: "PTO policy" -11.33 vs "paid time off policy" +2.81.
- **Cause:** the small models don't know the abbreviation. The tokenizer splits "PTO" into `pt` + `##o`, two meaningless pieces. It worked for Priya earlier only because the LLM happened to spell it out in its query. Worse: "how much PTO do I get" matched the *wrong* section (Remote work).
- **Fix:** hybrid search (keyword search catches the literal "PTO") + documents that write "PTO (paid time off)". Now "What's the PTO policy?" scores +0.95 on the right section. PTO phrasings added to the tests.
- **Lesson:** the LLM writes the search query, not the user, so the same question can produce different queries. Test the phrasings people actually use, abbreviations included.

### 21. Conversation card kept growing
- **Fix:** fixed 380px height; scrolls inside the card. The page no longer gets taller as you talk.

### 22. Server crashed on startup: `'list' object has no attribute 'glob'`
- **Cause:** `rag.py` was switched to scan a folder of markdown docs, but `server.py` still passed it the old list of 12 sections. New code, old caller (same family as #1).
- **Fix:** `Handbook()` now uses `data/handbook/` by default; old handbook table and seed data removed.
- **Lesson:** when you change what a function expects, update every caller in the same step, and don't restart mid-change.

### 23. Chunk overlap came out empty
- **Symptom:** long sections were split, but neighbouring chunks shared no text.
- **Cause:** overlap carried whole paragraphs of at most 50 tokens, and every FAQ paragraph was ~60 tokens, so nothing fit.
- **Fix:** sections that need splitting are split into sentences first; the overlap now carries 1-3 sentences (33-46 tokens).
- **Lesson:** check your chunker's output, not just that it ran. A test now asserts neighbouring chunks overlap.

### Experiment: recalibrating the cutoff for chunks
- 31 labeled questions (21 answerable, 10 not). 21/21 answered from the right section.
- Answers ≥ -4.60 (health insurance sign-up), no-answers ≤ -7.95 (dog at the offsite). The old -8 would have let "dog at the offsite" through.
- Chose -6.3 (middle). Tests: 34 passed.

### 24. Day One claimed an IT ticket exists when it can't create one (fix built, test by voice)
- **Symptom:** "My Okta is not working" got a referral to it-help@ (correct). A follow-up "Can you preview the IT ticket?" got "the IT help desk will see your ticket", but no ticket exists.
- **Cause:** `create_ticket` isn't built yet (Step 3); the only tool is `search_handbook`. The LLM filled the gap with a plausible-sounding claim.
- **Fix:** prompt rule ("never say you filed, cancelled or sent anything unless a tool result says so") + read-only `list_my_tickets` tool, so ticket questions are answered from real rows. The "My requests" card shows only rows from the database.
- **Lesson:** an LLM will happily narrate actions it never took. Claims about actions should come from tool results, not the model's words.
- **Also seen:** barge-in works (the bubble was marked "interrupted"); STT heard "Hey" as "Eight."

### 25. Tickets filed (log says `confirm_action -> done`) but "My requests" stayed empty (fixed)
- **Symptom:** Jordan filed IT-5979 and IT-1816 and cancelled one; the card still said "You're all caught up!".
- **Ruled out:** the frontend code itself. Headless Chrome with no cache, fed a `Tickets` event, draws both rows correctly.
- **Suspects:** the browser ran an old cached `app.js` (static files are served with no `Cache-Control` header), or the server never sent the `Tickets` event (tool tasks run in the background and their errors aren't logged).
- **Cause:** the cached old `app.js`. After a fresh reload (DevTools open), the same server showed both tickets correctly.
- **Fix:** middleware adds `Cache-Control: no-cache` to `/` and `/static/*`: the browser keeps its copy but asks the server first (a cheap 304 if unchanged).
- **Lesson:** a browser without caching instructions guesses. After changing frontend code, suspect the cache before the code; for a hosted app, set caching headers on purpose.

### 26. Agent said "I'll draft an IT ticket... Should I file it?" without calling `create_ticket` (fix built, test by voice)
- **Symptom:** after "Yes", `confirm_action -> nothing_pending`; the agent then said the ticket "didn't go through", called `create_ticket` and asked again.
- **Good news:** the code safeguard failed closed: no ticket without a real draft + read-back + yes.
- **Cause:** the LLM role-played the draft step in words instead of calling the tool (same family as #24).
- **Fix (both):** (a) prompt rule: "you MUST call create_ticket; never say 'I'll draft' or 'should I file it' before it returns"; (b) `nothing_pending` now tells the agent "no draft yet, don't say anything failed, call create_ticket and ask again", so a slip recovers smoothly.
- **Lesson:** a prompt lowers how often the LLM slips; the tool's reply decides how gracefully it recovers. Design both.

## Hosting

### 27. Model download hung at 0 bytes
- **Symptom:** downloading the two FastEmbed models into `.models/` sat at a 0-byte `.incomplete` file for 6+ minutes.
- **Cause:** Hugging Face's newer "xet" transfer backend. With `HF_HUB_DISABLE_XET=1` (plain HTTPS), the same download took 10 s.
- **Fix:** `scripts/vercel_build.py` sets `HF_HUB_DISABLE_XET=1` before downloading, so the Vercel build doesn't hang.
- **Lesson:** a build step that downloads things is a network dependency; test it the way the build server will run it.

### Experiment: where the "1 GB" really came from
- Measured by stage: imports 106 MB → + embedder 263 MB → + reranker 365 MB → **embedding all 90 chunks at startup: peak ~1,080 MB, ~17 s**.
- With the chunk vectors precomputed (`data/handbook_index.npz`): **peak 393 MB, 0.8 s** startup. Search tests unchanged (34/34).
- **Lesson:** I first called it "the app needs 1 GB". It was a one-time startup spike. Measure each stage before deciding infrastructure.

### 28. Vercel build failed: `LAMBDA_SIZE_EXCEEDED`, bundle 513.31 MB (limit 500 MB) (fix built, verify on redeploy)
- **Good news first:** dependencies installed, models downloaded in ~4 s (the #27 fix worked), index check passed.
- **Suspect:** Hugging Face's cache stores each model file once in `blobs/` and points to it from `snapshots/` with a symlink. Measured locally: 152 MB counting links once, **304 MB following them**. If Vercel's bundler copies the link targets, the models count twice (~150 MB extra).
- **Fix:** `scripts/vercel_build.py` now flattens the cache after downloading: each symlink is replaced by the real file and `blobs/` is deleted. Tested on a copy: 304 MB → 152 MB following links, 0 symlinks left, models still load offline, search results unchanged. Expected bundle ≈ 360 MB.
- **Lesson:** a size limit counts what the bundler *copies*, not what `du` shows. Symlinks and caches can double it.
