// Day One browser client: persona picker, voice session (mic -> server -> Deepgram -> speaker),
// live conversation, and dashboard cards. Nothing here is stored except the theme choice.

const IN_RATE = 16000;   // must match server Settings audio.input
const OUT_RATE = 24000;  // must match server Settings audio.output
const $ = (id) => document.getElementById(id);
const REDUCED_MOTION = matchMedia("(prefers-reduced-motion: reduce)").matches;

let personas = [], me = null;
let ws, micStream, micCtx, playCtx, nextPlayTime = 0, playing = [];
let ready = false;    // true after SettingsApplied: only then may we send audio or typed questions
let muted = false;    // muted = send silence instead of mic audio (keeps the stream alive)
let turn = null;      // { text, msg, textEl, srcEl } for the agent's current reply

// ============================== Theme (dark default, remembered) ==============================
document.querySelectorAll(".theme-btn").forEach((b) => (b.onclick = () => {
  const toLight = document.documentElement.dataset.theme !== "light";
  if (toLight) document.documentElement.dataset.theme = "light"; else delete document.documentElement.dataset.theme;
  try { localStorage.setItem("dayone-theme", toLight ? "light" : "dark"); } catch {}
}));

// ============================== Persona picker ==============================
const initials = (name) => name.split(" ").map((w) => w[0]).join("").slice(0, 2).toUpperCase();
const firstName = (name) => name.split(" ")[0];

async function loadPersonas() {
  personas = await (await fetch("/api/personas")).json();
  $("personaGrid").replaceChildren(...personas.map((p) => {
    const b = document.createElement("button");
    b.className = "card persona";
    b.innerHTML = `<div class="avatar xl"></div><b></b><span></span><span></span>`;
    b.querySelector(".avatar").textContent = initials(p.name);
    b.querySelector("b").textContent = p.name;
    b.querySelectorAll("span")[0].textContent = p.role;
    b.querySelectorAll("span")[1].textContent = p.location;
    b.onclick = () => choose(p);
    return b;
  }));
}

async function loadContacts() {
  try {
    const { people } = await (await fetch("/api/contacts")).json();
    $("peopleLink").textContent = "Email People Ops →";
    $("peopleLink").title = people;
    $("peopleLink").href = $("humanIcon").href = `mailto:${people}`;
  } catch { /* card just shows without the address */ }
}

function choose(p) {
  me = p;
  $("picker").classList.add("hidden");
  $("app").classList.remove("hidden");
  $("meAvatar").textContent = $("meAvatarSm").textContent = initials(p.name);
  $("meName").textContent = p.name;
  $("meRole").textContent = p.role;
  const h = new Date().getHours();
  const part = h < 12 ? "morning" : h < 18 ? "afternoon" : "evening";
  $("hello").textContent = `Good ${part}, ${firstName(p.name)} 👋`;
  $("meTags").replaceChildren(
    tag("i-briefcase", p.role), tag("i-pin", p.location), tag("i-sparkle", "Day 1"),
  );
  renderUpNext(p);
  renderChecklist();
  resetConversation();
  window.scrollTo(0, 0);
}
function tag(icon, text) {
  const s = document.createElement("span"); s.className = "tag";
  s.innerHTML = `<svg class="i"><use href="#${icon}"/></svg><span></span>`;
  s.querySelector("span").textContent = text;
  return s;
}

$("switchBtn").onclick = () => {
  stop(); $("sidebar").classList.remove("open");
  $("app").classList.add("hidden"); $("picker").classList.remove("hidden");
};

// ============================== Dashboard cards ==============================
// D. Up next: built only from the persona's real fields (no invented meetings)
function renderUpNext(p) {
  const [, mgrName = p.manager, mgrRole = ""] = p.manager.match(/^(.*?)\s*\((.*)\)$/) || [];
  const when = p.first_one_on_one.replace(/\s+with\s+.*$/i, "");
  $("nextTitle").textContent = `Your first 1:1 with ${firstName(mgrName)}`;
  $("nextWhen").textContent = when.charAt(0).toUpperCase() + when.slice(1);
  $("nextWho").textContent = mgrRole ? `${mgrName} · ${mgrRole}` : mgrName;
}

// C. Checklist: ticked locally only (never marked done automatically)
function renderChecklist() {
  $("checklist").replaceChildren(...me.checklist.map((item) => {
    const l = document.createElement("label"); l.className = "check";
    l.innerHTML = `<input type="checkbox"><span></span>`;
    l.querySelector("span").textContent = item;
    l.querySelector("input").onchange = updateProgress;
    return l;
  }));
  updateProgress();
}
function updateProgress() {
  const boxes = [...$("checklist").querySelectorAll("input")];
  const done = boxes.filter((b) => b.checked).length;
  const pct = boxes.length ? Math.round((done / boxes.length) * 100) : 0;
  $("checkCount").textContent = `${done} of ${boxes.length} done`;
  $("checkPct").textContent = `${pct}%`;
  $("progressBar").style.width = `${pct}%`;
}

// ============================== Sidebar, menu, toast ==============================
$("nav").querySelectorAll("button[data-toast]").forEach((b) => (b.onclick = () => toast(b.dataset.toast)));
$("menuBtn").onclick = () => {
  const open = $("sidebar").classList.toggle("open");
  $("menuBtn").setAttribute("aria-expanded", open);
};
let toastTimer;
function toast(msg) {
  const t = $("toast"); t.textContent = msg; t.classList.add("show");
  clearTimeout(toastTimer); toastTimer = setTimeout(() => t.classList.remove("show"), 3200);
}

// ============================== Conversation card ==============================
const EMPTY_CONVO = `
  <div class="empty-state">
    <div class="empty-icon"><svg class="i"><use href="#i-chat"/></svg></div>
    <b>Your conversation starts here</b>
    <p>Answers and their handbook sources will appear as you talk to Day One.</p>
  </div>`;

$("collapseBtn").onclick = () => {
  const collapsed = $("convo").classList.toggle("collapsed");
  $("collapseBtn").setAttribute("aria-expanded", !collapsed);
  $("collapseBtn").setAttribute("aria-label", collapsed ? "Show conversation" : "Hide conversation");
  $("chev").style.transform = collapsed ? "rotate(-90deg)" : "";
};

function resetConversation() { $("history").innerHTML = EMPTY_CONVO; turn = null; renderTickets([]); }

// ---------- My requests (Step 3a): rows come ONLY from the server's real ticket table ----------
const EMPTY_REQUESTS = $("requests").innerHTML;  // the "all caught up" state from index.html
function renderTickets(tickets) {
  const box = $("requests");
  if (!tickets.length) { box.innerHTML = EMPTY_REQUESTS; return; }
  box.replaceChildren(...tickets.map((t) => {
    const row = document.createElement("div");
    row.className = `req ${t.status}`;
    row.innerHTML = `<div class="req-icon"><svg class="i"><use href="#i-ticket"/></svg></div>
      <div class="req-body"><b></b><span class="req-meta"><span class="req-id"></span> · <span class="req-cat"></span></span></div>
      <span class="pill"></span>`;
    row.querySelector("b").textContent = t.summary;           // textContent: never trust text as HTML
    row.querySelector(".req-id").textContent = t.id;
    row.querySelector(".req-cat").textContent = t.category_label;
    row.querySelector(".pill").textContent = t.status === "cancelled" ? "Cancelled" : "Open";
    return row;
  }));
}

function addMsg(role, text) {
  const h = $("history");
  h.querySelector(".empty-state")?.remove();
  const m = document.createElement("div"); m.className = `msg ${role}`;
  m.innerHTML = `<span class="who"></span><div class="bubble"><span class="text"></span></div>`;
  m.querySelector(".who").textContent = role === "user" ? "You" : "Day One";
  m.querySelector(".text").textContent = text;
  h.appendChild(m);
  h.scrollTop = h.scrollHeight;
  return m;
}
function newAgentTurn() {
  const msg = addMsg("assistant", "");
  return { text: "", msg, textEl: msg.querySelector(".text"), srcEl: null };
}

// Deepgram sends each agent sentence separately; join one turn's sentences into one bubble.
// Spoken and tapped questions both arrive here (Deepgram echoes InjectUserMessage as role "user").
function onText(role, text) {
  if (role === "user") { addMsg("user", text); turn = null; return; }
  if (!turn) turn = newAgentTurn();
  turn.text = (turn.text + " " + text).trim();
  turn.textEl.textContent = turn.text;
  $("history").scrollTop = $("history").scrollHeight;
}

// D10: sources sit under the answer, visually separate from it. Each one can expand to show
// the exact passage Day One read, with a link to the full document (passage highlighted there).
function onSources(sources) {
  if (!turn) turn = newAgentTurn();
  const box = document.createElement("div"); box.className = "srcs";
  for (const src of sources) {
    const s = document.createElement("div"); s.className = "src";
    s.innerHTML = `
      <button class="src-toggle" aria-expanded="false">
        <svg class="i"><use href="#i-book"/></svg><span class="src-label">Source:</span><span class="src-title"></span>
        <svg class="i chev"><use href="#i-chevron"/></svg>
      </button>
      <div class="passage" hidden><p></p><a target="_blank" rel="noopener">Open full document ↗</a></div>`;
    s.querySelector(".src-title").textContent = src.title;
    s.querySelector(".passage p").textContent = src.passage;
    s.querySelector(".passage a").href = src.link;
    const btn = s.querySelector(".src-toggle"), passage = s.querySelector(".passage");
    btn.onclick = () => {
      passage.hidden = !passage.hidden;
      btn.setAttribute("aria-expanded", !passage.hidden);
    };
    box.appendChild(s);
  }
  turn.srcEl?.remove();
  turn.srcEl = box; turn.msg.appendChild(box);
  $("history").scrollTop = $("history").scrollHeight;
}

// ============================== Voice states ==============================
const STATES = {
  idle:       ["Ready",        "Tap the mic to start talking"],
  connecting: ["Connecting",   "Connecting to Day One…"],
  listening:  ["Listening",    "Listening… go ahead"],
  hearing:    ["Listening",    "Hearing you…"],
  thinking:   ["Thinking",     "Let me check…"],
  speaking:   ["Speaking",     "Day One is speaking. Jump in anytime to interrupt."],
};
function setState(name, message) {
  const [pill, text] = STATES[name] || ["Disconnected", ""];
  $("voice").dataset.state = name === "hearing" ? "listening" : name;
  $("stateText").textContent = sessionEnds ? clockText() : pill;  // during a session the pill is the timer
  let msg = message || (name === "idle" && pausedMsg) || text;  // paused demo: keep saying so
  if (muted && (name === "listening" || name === "hearing")) msg = "You're muted. Unmute to talk, or tap a question below.";
  $("status").textContent = msg;
  $("status").classList.toggle("error", name === "error");
}
const showError = (msg) => setState("error", msg);

// ============================== Session timer (5-minute cap) ==============================
// The SERVER enforces the cap; this only displays it. The dot keeps showing the state by colour.
let sessionEnds = null, clockId = null, endNotice = null, warnLeftMs = 60_000, pausedMsg = "";
function clockText() {
  const left = Math.max(0, Math.ceil((sessionEnds - Date.now()) / 1000));
  return `${Math.floor(left / 60)}:${String(left % 60).padStart(2, "0")}`;
}
function startClock(seconds, warnLeft = 60) {
  sessionEnds = Date.now() + seconds * 1000;
  warnLeftMs = warnLeft * 1000;
  clearInterval(clockId);
  clockId = setInterval(() => {
    $("stateText").textContent = clockText();
    $("voice").classList.toggle("last-minute", sessionEnds - Date.now() <= warnLeftMs);  // amber from the warning on
  }, 250);
}
function stopClock() {
  clearInterval(clockId); sessionEnds = null;
  $("voice").classList.remove("last-minute");
}

// ============================== Waveform + orb glow ==============================
// Bars follow the real audio level: your mic while you talk, Day One's audio while it speaks.
const BARS = 18;
const envelope = Array.from({ length: BARS }, (_, i) => Math.pow(Math.sin((Math.PI * (i + 0.5)) / BARS), 1.2));
for (const side of ["waveL", "waveR"]) $(side).replaceChildren(...envelope.map(() => document.createElement("span")));
const bars = [...document.querySelectorAll(".wave span")];
let level = 0, raf = null;

function setLevel(v) { level = level * 0.8 + Math.min(1, v * 8) * 0.2; }
function drawWave() {
  const t = performance.now() / 1000;
  level *= 0.96;  // fade out when audio stops arriving
  bars.forEach((b, i) => {
    const e = envelope[i % BARS];
    const jitter = REDUCED_MOTION ? 1 : 0.65 + 0.35 * Math.sin(t * 7 + i * 1.7);
    b.style.height = `${4 + e * (6 + level * 50) * jitter}px`;
  });
  $("orb").style.setProperty("--lvl", level.toFixed(3));
  raf = requestAnimationFrame(drawWave);
}
function restWave() {
  cancelAnimationFrame(raf); raf = null; level = 0;
  bars.forEach((b, i) => (b.style.height = `${4 + envelope[i % BARS] * 8}px`));
  $("orb").style.setProperty("--lvl", 0);
}

// ============================== Voice session ==============================
$("orb").onclick = () => (ws ? stop() : start());
$("endBtn").onclick = () => stop();
$("muteBtn").onclick = () => {
  muted = !muted;
  $("muteBtn").setAttribute("aria-pressed", muted);
  $("muteBtn").querySelector("span").textContent = muted ? "Unmute" : "Mute";
  if ($("voice").dataset.state === "listening") setState("listening");  // refresh the hint text
};

// Tappable chips -> InjectUserMessage via our server (agent answers as if you said it)
$("chips").querySelectorAll(".chip").forEach((c) => (c.onclick = () => {
  if (!ws || !ready) { toast("Tap the mic first. I can't hear you yet (literally)."); return; }
  stopPlayback();  // a tap is like interrupting: cut any reply that's still playing
  ws.send(JSON.stringify({ type: "ask", text: c.textContent }));
}));

async function start() {
  try {
    micStream = await navigator.mediaDevices.getUserMedia({
      audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true },  // D3
    });
  } catch {
    showError("Microphone blocked. Click the lock icon in the address bar, allow the microphone, then tap the mic again.");
    return;
  }
  resetConversation();
  muted = false;
  $("muteBtn").setAttribute("aria-pressed", "false"); $("muteBtn").querySelector("span").textContent = "Mute";

  ws = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/ws?persona=${encodeURIComponent(me.id)}`);
  ws.binaryType = "arraybuffer";
  ws.onmessage = (e) => (typeof e.data === "string" ? onEvent(JSON.parse(e.data)) : playChunk(e.data));
  const sock = ws;
  sock.onclose = (e) => {
    if (ws !== sock) return;  // we closed it ourselves (End, or a newer session replaced it)
    stop();
    // 4000 = time cap reached, 4001 = not started (rate limit or paused): show why, not "dropped"
    if (e.code === 4000 || e.code === 4001) setState("idle", endNotice || "Session ended. Tap the mic to start a new one.");
    else showError("Connection dropped. Tap the mic to reconnect.");
    endNotice = null;
  };

  playCtx = new AudioContext({ sampleRate: OUT_RATE });
  micCtx = new AudioContext();
  const workletCode = `
    class Mic extends AudioWorkletProcessor {
      process(inputs) { const ch = inputs[0][0]; if (ch) this.port.postMessage(ch.slice(0)); return true; }
    }
    registerProcessor("mic", Mic);`;
  await micCtx.audioWorklet.addModule(URL.createObjectURL(new Blob([workletCode], { type: "text/javascript" })));
  const source = micCtx.createMediaStreamSource(micStream);
  const node = new AudioWorkletNode(micCtx, "mic");
  node.port.onmessage = (e) => {
    const samples = muted ? new Float32Array(e.data.length) : e.data;  // muted: same-size silence
    if (!muted) setLevel(rms(samples));
    if (ws?.readyState === WebSocket.OPEN) ws.send(toLinear16(samples, micCtx.sampleRate));
  };
  const sink = micCtx.createGain(); sink.gain.value = 0;
  source.connect(node).connect(sink).connect(micCtx.destination);

  $("orb").setAttribute("aria-label", "End session");
  $("micIcon").classList.add("hidden"); $("stopIcon").classList.remove("hidden");
  $("controls").classList.remove("off");
  setState("connecting");
  if (!raf) drawWave();
}

function stop() {
  const sock = ws; ws = null; ready = false; sock?.close();
  stopClock();
  micStream?.getTracks().forEach((t) => t.stop());
  micCtx?.close(); playCtx?.close();
  micCtx = playCtx = null; playing = []; nextPlayTime = 0;
  $("orb").setAttribute("aria-label", "Start talking");
  $("micIcon").classList.remove("hidden"); $("stopIcon").classList.add("hidden");
  $("controls").classList.add("off");
  restWave();
  setState("idle");
  // The conversation stays on screen (this tab only) until the next session or persona switch.
}

// Format conversion: browser mic (e.g. 48 kHz floats) -> 16 kHz 16-bit integers
function toLinear16(float32, fromRate) {
  const ratio = fromRate / IN_RATE;
  const out = new Int16Array(Math.floor(float32.length / ratio));
  for (let i = 0; i < out.length; i++) {
    const s = Math.max(-1, Math.min(1, float32[Math.floor(i * ratio)]));
    out[i] = s < 0 ? s * 0x8000 : s * 0x7fff;
  }
  return out.buffer;
}
function rms(samples) { let s = 0; for (const x of samples) s += x * x; return Math.sqrt(s / samples.length); }

function playChunk(arrayBuffer) {
  if (!playCtx) return;
  const ints = new Int16Array(arrayBuffer, 0, Math.floor(arrayBuffer.byteLength / 2));
  const buf = playCtx.createBuffer(1, ints.length, OUT_RATE);
  const ch = buf.getChannelData(0);
  for (let i = 0; i < ints.length; i++) ch[i] = ints[i] / 0x8000;
  setLevel(rms(ch));
  const src = playCtx.createBufferSource();
  src.buffer = buf; src.connect(playCtx.destination);
  nextPlayTime = Math.max(nextPlayTime, playCtx.currentTime);
  src.start(nextPlayTime);
  nextPlayTime += buf.duration;
  playing.push(src);
  src.onended = () => (playing = playing.filter((s) => s !== src));
}

// Barge-in: drop queued audio immediately and mark the reply that was cut off
function stopPlayback() {
  if (playing.length && turn) turn.msg.classList.add("interrupted");
  playing.forEach((s) => { try { s.stop(); } catch {} });
  playing = []; nextPlayTime = 0;
}

function onEvent(ev) {
  switch (ev.type) {
    case "SettingsApplied": ready = true; setState("listening"); break;
    case "UserStartedSpeaking": stopPlayback(); setState("hearing"); break;
    case "AgentThinking": setState("thinking"); break;
    case "AgentStartedSpeaking": setState("speaking"); break;
    case "AgentAudioDone": setState("listening"); break;
    case "ConversationText": onText(ev.role, ev.content); break;
    case "Sources": onSources(ev.sources); break;
    case "Tickets": renderTickets(ev.tickets); break;
    case "SessionTimer": startClock(ev.seconds, ev.warn_left); setState($("voice").dataset.state); break;
    case "Unavailable": endNotice = ev.text; break;  // the server is about to close with 4001
    case "SessionNotice":
      toast(ev.text);
      if (ev.kind === "ended") endNotice = ev.text;
      break;
    case "Error": showError("Something went wrong on our side. Tap the mic to try again."); break;
  }
}

// Emergency switch: if voice is paused, say so before anyone taps the mic.
async function loadStatus() {
  try {
    const st = await (await fetch("/api/status")).json();
    if (!st.voice_enabled) { pausedMsg = st.message; setState("idle"); }
  } catch {}  // status is a nicety; the server still refuses sessions when paused
}

restWave();
loadStatus();
loadPersonas();
loadContacts();
