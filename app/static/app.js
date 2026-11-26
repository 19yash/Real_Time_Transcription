// Mic capture -> WebSocket -> live transcript.
const $ = (id) => document.getElementById(id);
const els = {
  mic: $("mic"), status: $("status"), timer: $("timer"), level: $("level"),
  final: $("final"), partial: $("partial"), placeholder: $("placeholder"), engine: $("engine"),
};

let ws = null, ctx = null, stream = null, node = null, source = null;
let recording = false, startedAt = 0, tick = null;
let durationMs = 0, languages = new Set(), providerName = "gemini";
let savedId = null, savedText = ""; // what the current transcript was saved as

function setStatus(text, cls = "") {
  els.status.textContent = text;
  els.status.className = "status " + cls;
}

function refreshPlaceholder() {
  const empty = !els.final.textContent && !els.partial.textContent;
  els.placeholder.style.display = empty ? "" : "none";
}

// Join recogniser fragments without gluing words together.
function appendFinal(text) {
  const cur = els.final.textContent;
  const needsSpace = cur && !/\s$/.test(cur) && !/^\s/.test(text);
  els.final.textContent = cur + (needsSpace ? " " : "") + text;
  els.partial.textContent = "";
  refreshPlaceholder();
}

function setPartial(text) {
  if (!text) { els.partial.textContent = ""; refreshPlaceholder(); return; }
  const cur = els.final.textContent;
  els.partial.textContent = (cur && !/\s$/.test(cur) && !/^\s/.test(text) ? " " : "") + text;
  refreshPlaceholder();
}

function wsUrl() {
  const proto = location.protocol === "https:" ? "wss" : "ws";
  return `${proto}://${location.host}/ws/transcribe?engine=${encodeURIComponent(els.engine.value)}`;
}

async function start() {
  els.mic.disabled = true;
  setStatus("Asking for microphone…");
  try {
    stream = await navigator.mediaDevices.getUserMedia({
      audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true, autoGainControl: true },
    });
  } catch (e) {
    setStatus("Microphone permission denied.", "err");
    els.mic.disabled = false;
    return;
  }

  ctx = new AudioContext();
  await ctx.audioWorklet.addModule("/static/pcm-worklet.js");
  source = ctx.createMediaStreamSource(stream);
  node = new AudioWorkletNode(ctx, "pcm-downsampler");

  setStatus("Connecting…");
  ws = new WebSocket(wsUrl());
  ws.binaryType = "arraybuffer";

  ws.onmessage = (ev) => {
    const msg = JSON.parse(ev.data);
    if (msg.type === "status") {
      setStatus(msg.message);
    } else if (msg.type === "ready") {
      providerName = msg.provider;
      source.connect(node);
      recording = true;
      startedAt = Date.now();
      tick = setInterval(updateTimer, 250);
      els.mic.classList.add("live");
      els.mic.disabled = false;
      els.engine.disabled = true;
      setStatus("Listening… speak now", "on");
    } else if (msg.type === "partial") {
      setPartial(msg.text);
    } else if (msg.type === "final") {
      appendFinal(msg.text);
    } else if (msg.type === "language") {
      languages.add(String(msg.code).split("-")[0]);
    } else if (msg.type === "error") {
      setStatus("Error: " + msg.message, "err");
    } else if (msg.type === "done") {
      setStatus("Done. Tap the mic to record again.");
      saveCurrent(true);
    }
  };
  ws.onclose = () => cleanup(false);
  ws.onerror = () => setStatus("Connection error — is the server running?", "err");

  node.port.onmessage = ({ data }) => {
    els.level.style.width = Math.min(100, data.level * 160) + "%";
    if (recording && ws && ws.readyState === WebSocket.OPEN) ws.send(data.pcm);
  };
}

function stop() {
  if (!recording) return;
  recording = false;
  durationMs += Date.now() - startedAt;
  setStatus("Finishing…");
  if (ws && ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify({ type: "stop" }));
  stopAudio();
}

function stopAudio() {
  try { source && source.disconnect(); } catch {}
  try { node && node.disconnect(); } catch {}
  if (stream) stream.getTracks().forEach((t) => t.stop());
  if (ctx) ctx.close();
  stream = ctx = node = source = null;
  clearInterval(tick);
  els.engine.disabled = false;
  els.level.style.width = "0%";
  els.mic.classList.remove("live");
}

function cleanup() {
  // move any leftover partial text into the transcript
  if (els.partial.textContent.trim()) appendFinal(els.partial.textContent.trim());
  recording = false;
  stopAudio();
  els.mic.disabled = false;
  ws = null;
}

function updateTimer() {
  const s = Math.floor((Date.now() - startedAt) / 1000);
  els.timer.textContent = `${String(Math.floor(s / 60)).padStart(2, "0")}:${String(s % 60).padStart(2, "0")}`;
}

els.mic.onclick = () => (recording ? stop() : start());
$("clear").onclick = () => {
  stopSpeaking();
  els.final.textContent = ""; els.partial.textContent = "";
  savedId = null; savedText = ""; durationMs = 0; languages = new Set();
  startedAt = Date.now(); // if still recording, the timer restarts from 0
  els.timer.textContent = "00:00";
  $("saveStatus").textContent = "Recordings are saved to history automatically when you stop.";
  refreshPlaceholder();
};
$("copy").onclick = () => navigator.clipboard.writeText(els.final.textContent.trim());

// Text-to-speech with the browser's built-in voices (Hindi voice when Devanagari is present).
// The button that started playback turns into "⏹ Stop"; clicking it (or any Speak) stops it.
const SPEAK_LABEL = "🔊 Speak", STOP_LABEL = "⏹ Stop";
let voices = [], speakingBtn = null;
function loadVoices() { voices = speechSynthesis.getVoices(); }
if ("speechSynthesis" in window) {
  loadVoices();
  speechSynthesis.addEventListener("voiceschanged", loadVoices); // list arrives async in Chrome
}

function resetSpeakBtn() {
  if (speakingBtn) { speakingBtn.textContent = SPEAK_LABEL; speakingBtn.classList.remove("speaking"); }
  speakingBtn = null;
}

function stopSpeaking() {
  if ("speechSynthesis" in window) speechSynthesis.cancel();
  resetSpeakBtn();
}

function speak(text, btn) {
  if (!("speechSynthesis" in window)) { alert("This browser has no text-to-speech."); return; }
  const wasThis = btn && btn === speakingBtn;
  stopSpeaking();
  if (wasThis || !text) return; // second click on the same button = Stop
  const u = new SpeechSynthesisUtterance(text);
  const hasHindi = /[\u0900-\u097F]/.test(text);
  if (!voices.length) loadVoices();
  u.voice = voices.find((v) => v.lang === (hasHindi ? "hi-IN" : "en-IN")) ||
            voices.find((v) => v.lang.replace("_", "-").startsWith(hasHindi ? "hi" : "en")) || null;
  u.lang = hasHindi ? "hi-IN" : "en-IN";
  u.onend = u.onerror = () => { if (speakingBtn === btn) resetSpeakBtn(); };
  if (btn) { speakingBtn = btn; btn.textContent = STOP_LABEL; btn.classList.add("speaking"); }
  speechSynthesis.speak(u);
}
$("speak").onclick = (e) => speak(els.final.textContent.trim(), e.currentTarget);

// ---------------------------------------------------------------- engine picker
function warmEngine() {
  if (els.engine.value === "whisper") fetch("/api/warmup?engine=whisper", { method: "POST" }).catch(() => {});
}
fetch("/api/health").then((r) => {
  if (!r.ok) throw new Error("HTTP " + r.status);
  return r.json();
}).then((h) => {
  let saved = null;
  try { saved = localStorage.getItem("engine"); } catch {}
  els.engine.replaceChildren(...h.engines.map((e) => el("option", { value: e.id, textContent: e.label })));
  const ids = h.engines.map((e) => e.id);
  els.engine.value = ids.includes(saved) ? saved : h.default;
  warmEngine();
}).catch((e) => {
  els.engine.replaceChildren(el("option", { value: "", textContent: "⚠ couldn't load engines" }));
  setStatus("Couldn't load the engine list from the server (" + e.message + "). Restart the server and hard-refresh (Ctrl+Shift+R).", "err");
});
els.engine.onchange = () => {
  try { localStorage.setItem("engine", els.engine.value); } catch {}
  warmEngine();
};


// ---------------------------------------------------------------- saving
async function api(path, opts = {}) {
  const r = await fetch(path, { headers: { "Content-Type": "application/json" }, ...opts });
  if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || r.statusText);
  return r.status === 204 ? null : r.json();
}

async function saveCurrent(auto = false) {
  const text = els.final.textContent.trim();
  const st = $("saveStatus");
  if (!text) { if (!auto) st.textContent = "Nothing to save yet."; return; }
  if (text === savedText) { if (!auto) st.textContent = "Already saved."; return; }
  try {
    if (savedId) {
      await api(`/api/transcriptions/${savedId}`, { method: "PATCH", body: JSON.stringify({ text }) });
    } else {
      const row = await api("/api/transcriptions", {
        method: "POST",
        body: JSON.stringify({
          text, duration_ms: durationMs, provider: providerName,
          languages: languages.size ? [...languages].join(",") : null,
        }),
      });
      savedId = row.id;
    }
    savedText = text;
    st.textContent = "✓ Saved to history";
    loadHistory(true);
  } catch (e) {
    st.textContent = "Save failed: " + e.message;
  }
}
$("save").onclick = () => saveCurrent(false);

// ---------------------------------------------------------------- history (CRUD)
const PAGE = 10;
let offset = 0, query = "", searchTimer = null;
const list = $("history");

function fmtDate(iso) {
  const d = new Date(iso);
  return d.toLocaleDateString(undefined, { day: "numeric", month: "short" }) + ", " +
         d.toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" });
}
function fmtDur(ms) {
  const s = Math.round(ms / 1000);
  return s ? `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}` : "";
}
function el(tag, props = {}, ...kids) {
  const n = Object.assign(document.createElement(tag), props);
  kids.forEach((k) => n.append(k));
  return n;
}
function btn(label, onclick, cls = "ghost") { return el("button", { className: cls, textContent: label, onclick }); }

function renderItem(t) {
  const li = el("li");
  li.dataset.id = t.id;
  const show = () => {
    li.replaceChildren();
    const title = el("span", { className: "h-title", textContent: t.title });
    if (t.languages) title.append(el("span", { className: "tag", textContent: t.languages }));
    const meta = el("span", { className: "h-meta", textContent: [fmtDur(t.duration_ms), fmtDate(t.created_at)].filter(Boolean).join(" · ") });
    const text = el("div", { className: "h-text clamp", textContent: t.text, title: "Click to expand" });
    text.onclick = () => text.classList.toggle("clamp");
    const actions = el("div", { className: "h-actions" },
      btn(SPEAK_LABEL, (e) => speak(t.text, e.currentTarget)),
      btn("Copy", () => navigator.clipboard.writeText(t.text)),
      btn("Edit", edit),
      btn("Delete", del, "ghost danger"),
    );
    li.append(el("div", { className: "h-top" }, title, meta), text, actions);
  };
  const edit = () => {
    li.replaceChildren();
    const ti = el("input", { className: "edit-title", value: t.title });
    const tx = el("textarea", { className: "edit-text", value: t.text });
    const save = btn("Save", async () => {
      try {
        const row = await api(`/api/transcriptions/${t.id}`, { method: "PATCH", body: JSON.stringify({ title: ti.value, text: tx.value }) });
        Object.assign(t, row);
        if (savedId === t.id) savedText = ""; // live view no longer matches saved row
        show();
      } catch (e) { alert("Update failed: " + e.message); }
    }, "primary");
    li.append(ti, tx, el("div", { className: "h-actions" }, save, btn("Cancel", show)));
    tx.focus();
  };
  const del = async () => {
    if (!confirm(`Delete "${t.title}"?`)) return;
    try {
      await api(`/api/transcriptions/${t.id}`, { method: "DELETE" });
      if (savedId === t.id) { savedId = null; savedText = ""; }
      li.remove();
      loadHistory(true);
    } catch (e) { alert("Delete failed: " + e.message); }
  };
  show();
  return li;
}

async function loadHistory(reset = false) {
  if (reset) offset = 0;
  try {
    const page = await api(`/api/transcriptions?limit=${PAGE}&offset=${offset}&q=${encodeURIComponent(query)}`);
    if (reset) list.replaceChildren();
    page.items.forEach((t) => list.append(renderItem(t)));
    offset += page.items.length;
    $("count").textContent = page.total ? `(${page.total})` : "";
    $("more").hidden = offset >= page.total;
    if (!page.total) list.replaceChildren(el("li", { className: "empty", textContent: query ? "No matches." : "No transcripts yet — record something!" }));
  } catch (e) {
    list.replaceChildren(el("li", { className: "empty", textContent: "Couldn't load history: " + e.message }));
  }
}
$("more").onclick = () => loadHistory(false);
$("search").oninput = (e) => {
  clearTimeout(searchTimer);
  searchTimer = setTimeout(() => { query = e.target.value.trim(); loadHistory(true); }, 250);
};
loadHistory(true);
