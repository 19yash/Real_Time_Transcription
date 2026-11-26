# Bolo — Real-time Hinglish Speech to Text

Speak Hindi, English, or a mix of both in one sentence, and watch the transcript appear live. Every recording is saved to Postgres, and a history dashboard lets you search, edit, delete and listen to your transcripts.

**Live demo:** `https://bolo-1025648590800.asia-south1.run.app/` 
· **Repository:** `https://github.com/19yash/Real_Time_Transcription`

---

## Features

- **Real-time transcription.** Grey partial text appears while you talk and turns into confirmed text as each phrase is recognised.
- **Hindi + English in one sentence.** Output is in Roman-script Hinglish, e.g. *"kal office jaana hai, but meeting cancel ho gayi"*.
- **Two speech-to-text engines, switchable in the UI:**
  - **Gemini Live** (`gemini-3.8-live`), Google's streaming cloud API.
  - **Whisper Hinglish**, the open-source [`Oriserve/Whisper-Hindi2Hinglish-Apex`](https://huggingface.co/Oriserve/Whisper-Hindi2Hinglish-Apex), **self-hosted on a Modal GPU**.
- **History dashboard with full CRUD.** Transcripts auto-save when you stop recording. You can list, search, edit (title and text), delete, copy, and play them back.
- **Text to speech.** 🔊 Speak / ⏹ Stop on the live transcript and on every saved item.
- **Devanagari safety net.** Any Devanagari that slips through is converted to Hinglish on the server.

## Architecture

```
Browser
  mic → AudioWorklet → 16 kHz PCM16, 100 ms chunks
  │  WebSocket /ws/transcribe?engine=…   (binary audio up, JSON partial/final events down)
  │  REST /api/transcriptions           (history CRUD)
  ▼
FastAPI  (single service: UI + API + WebSocket; CPU only)
  ├─ STTProvider interface ─┬─ GeminiLiveProvider  → Gemini Live API (streaming)
  │                         ├─ ModalWhisperProvider → Modal GPU (L4, falls back to A10G)
  │                         │     └─ Whisper-Hindi2Hinglish-Apex, with pause detection
  │                         └─ MockProvider         → fake text for UI tests
  ├─ romanize.py            → Devanagari → Hinglish Latin
  └─ SQLAlchemy ─────────────→ Neon Postgres  (SQLite locally if no DATABASE_URL)
```

### Key design decisions

| Decision | Why |
|---|---|
| **Audio goes through our backend** rather than straight from the browser to Gemini | The API key never reaches the browser, saving happens in one place, and engines are swappable behind one interface. |
| **One FastAPI service** serves the UI, API and WebSocket | One deploy and no cross-origin (CORS) setup. |
| **CPU-only web service; the GPU model lives on Modal** | The web tier starts in about a second with no model warm-up. GPU cost only applies when Whisper is used. |
| **Gemini Live** as the default engine | It streams word by word, handles code-switching, and needs no GPU. |
| **Whisper-Hindi2Hinglish-Apex** as the self-hosted engine | Apache-2.0, ~0.8B parameters, and outputs Roman-script Hinglish directly. Qwen3-ASR-0.6B was considered, but Hindi is its only Indian language and its full size (~0.78B) is about the same. |
| **Roman script output** | It's how Hinglish is usually typed, and search works in one script. |
| **Neon Postgres** | Serverless Postgres with a free tier. The schema is created on startup. |

## How each engine works

### Gemini Live (cloud, streaming)

- The backend opens a Live session (`v1beta` API) with `input_audio_transcription` enabled and streams PCM to it.
- `interim_input_transcription` messages become **partial** text; `input_transcription` messages become **final** text.
- Gemini Live is a voice-agent model. A system instruction tells it to stay silent, and any audio it generates is discarded.
- Language hints (`LANGUAGE_CODES`) and an optional `CUSTOM_VOCABULARY` improve accuracy.
- Note: the `google-genai` SDK defaults to API `v1`, which has no Live endpoint and returns HTTP 404. The app sets `v1beta` explicitly.

### Whisper Hinglish on Modal (self-hosted, open source)

Whisper doesn't stream, so `app/stt/modal_whisper.py` imitates streaming:

1. **Pause detection** based on loudness splits the audio into sentences. A sentence ends after a ≥ 0.6 s pause, or every 12 s of continuous speech.
2. Each finished sentence is transcribed once and becomes a **final** event.
3. While you're still talking, the growing sentence is re-transcribed every 1.5 s and shown as a **partial** event.

**Cold starts on Modal** are kept short in five ways:

| Technique | Effect |
|---|---|
| Model weights built into the container image | Nothing to download at boot |
| CPU memory snapshot | Later boots restore the loaded model and only move it to the GPU |
| `POST /api/warmup` when Whisper is selected in the UI | The GPU usually boots before you press record |
| `scaledown_window=300` | A container stays warm 5 min after use |
| `MIN_CONTAINERS=1` at deploy time | Keeps one GPU always on, for demos (billed while idle) |

### Devanagari → Hinglish (`app/romanize.py`)

A deterministic, rule-based converter with no AI model involved. For each Devanagari word, it:

1. Splits the word into consonant + vowel-sign units.
2. Maps each unit to its Latin letters.
3. Drops the silent inherent "a": at the end of a word (कल → *kal*) and in the usual middle positions (करना → *karna*, आदमी → *aadmi*).

Example: बहुत अच्छा है → *bahut achchha hai*. English words pass through unchanged. Turn it off with `OUTPUT_SCRIPT=native`.

### Text to speech

The browser's built-in Web Speech API (`speechSynthesis`) reads the text aloud, so there's no server, key or cost. It picks a Hindi voice when it sees Devanagari and an English (India) voice otherwise. The button that started playback turns into ⏹ Stop. Available voices depend on the user's browser and operating system.

## Database and API

Table `transcriptions`: `id, title, text, languages, duration_ms, provider, created_at, updated_at`. It's created automatically on startup.

| Method | Path | Does |
|---|---|---|
| GET | `/api/transcriptions?q=&limit=&offset=` | List and search (newest first) |
| GET | `/api/transcriptions/{id}` | Read one |
| POST | `/api/transcriptions` | Create `{text, title?, languages?, duration_ms?, provider?}` |
| PATCH | `/api/transcriptions/{id}` | Update `{title?, text?}` |
| DELETE | `/api/transcriptions/{id}` | Delete |
| WS | `/ws/transcribe?engine=gemini\|whisper\|mock` | Live audio in, `ready / partial / final / error / done` events out |
| POST | `/api/warmup?engine=whisper` | Wake the Modal GPU |
| GET | `/api/health` | Status plus the engines configured on this server (not `/healthz`: Cloud Run reserves paths ending in `z`) |

Interactive API docs are at **`/docs`**.

## Run locally

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env          # add GEMINI_API_KEY and (optionally) DATABASE_URL
uvicorn app.main:app --reload --port 8000
# open http://localhost:8000
```

- **No database URL?** The app uses a local SQLite file (`local.db`).
- **No keys at all?** Set `STT_PROVIDER=mock` to test the full mic → WebSocket → UI → database path with fake text.

### Self-hosted Whisper (optional)

```bash
pip install modal && modal setup                                   # one-time login
modal deploy modal_app/whisper_hinglish.py                         # first build ~5-10 min
modal run modal_app/whisper_hinglish.py --wav clip.wav             # quick test (needs ffmpeg)
MIN_CONTAINERS=1 modal deploy modal_app/whisper_hinglish.py        # demo day: no cold starts
WHISPER_GPU=A10G modal deploy modal_app/whisper_hinglish.py        # force a GPU type
```

After deploying, pick **Whisper Hinglish · self-hosted on Modal** from the Engine menu.

### Testing and troubleshooting scripts

```bash
python scripts/gemini_live_test.py --mic --seconds 20   # live Gemini transcription in the terminal
python scripts/gemini_live_test.py --file clip.wav      # same, from a file
python scripts/diagnose_gemini.py                       # SDK version, env vars, which Live models connect
```

## Deploy to Google Cloud Run

Secrets go in `cloudrun.env.yaml`, never in the command line or README. The file is git-ignored and excluded from uploads.

```bash
cp cloudrun.env.yaml.example cloudrun.env.yaml      # fill in your keys
gcloud run deploy bolo --source . --region asia-south1 --allow-unauthenticated \
  --min-instances 1 --timeout 3600 --session-affinity \
  --env-vars-file cloudrun.env.yaml
```

`.gcloudignore` keeps `.env`, `.venv`, `.git` and the secrets file out of the upload to Cloud Build.

| Flag | Why |
|---|---|
| `--min-instances 1` | Keeps one CPU instance warm, so there's no cold start for the web app |
| `--timeout 3600` | Allows WebSocket sessions up to 60 minutes |
| `--session-affinity` | Keeps a browser connected to the same instance |
| `MODAL_TOKEN_*` | Only needed for the Whisper engine. Copy from `~/.modal.toml` or create with `modal token new` |

The microphone only works over HTTPS (or on localhost). Cloud Run URLs are HTTPS by default.

## Configuration (`.env`)

| Variable | Default | Purpose |
|---|---|---|
| `GEMINI_API_KEY` | — | Google AI Studio key |
| `GEMINI_MODEL` | `gemini-3.8-live` | Live model (3.1 Flash Live is now legacy) |
| `GEMINI_API_VERSION` | `v1beta` | API version for the Live endpoint |
| `LANGUAGE_CODES` | `en-IN` | Language hints for Gemini; empty = auto-detect |
| `CUSTOM_VOCABULARY` | — | Comma-separated names and jargon to bias recognition |
| `TRANSCRIPTION_MODE` | `SMART` | `SMART` drops fillers (umm, uh); `VERBATIM` keeps them |
| `OUTPUT_SCRIPT` | `latin` | `latin` converts Devanagari to Hinglish; `native` keeps it |
| `STT_PROVIDER` | `gemini` | Default engine: `gemini`, `whisper` or `mock` |
| `DATABASE_URL` | — | Neon pooled connection string; empty = SQLite |
| `MODAL_TOKEN_ID` / `MODAL_TOKEN_SECRET` | — | Only on servers without `modal setup` (e.g. Cloud Run) |
| `VAD_SPEECH_RMS` | `350` | Loudness that counts as speech (Whisper engine); raise it in noisy rooms |
| `VAD_END_SILENCE_S` | `0.6` | Pause length that ends a sentence (Whisper engine) |
| `VAD_MAX_SEGMENT_S` | `12` | Longest sentence before a forced cut (Whisper engine) |
| `PARTIAL_EVERY_S` | `1.5` | How often partial text refreshes (Whisper engine) |

Settings read at Modal deploy time: `WHISPER_GPU` (default `L4,A10G`), `MIN_CONTAINERS` (default `0`), `WHISPER_MODEL_ID`, `WHISPER_LANGUAGE` (default `en`).

## Project structure

```
app/
  main.py            FastAPI app: UI, WebSocket /ws/transcribe, /api/health, /api/warmup
  api.py             REST CRUD for transcriptions
  db.py              SQLAlchemy model + engine (Neon Postgres / SQLite)
  config.py          Settings from environment / .env
  romanize.py        Devanagari → Hinglish Latin converter
  stt/
    base.py          STTProvider interface + event format
    gemini_live.py   Gemini Live engine
    modal_whisper.py Whisper-on-Modal engine (pause detection, partial/final)
    mock.py          Fake engine for tests
  static/            index.html, app.js, pcm-worklet.js (mic → 16 kHz PCM), styles.css
modal_app/
  whisper_hinglish.py  Modal GPU app serving Whisper-Hindi2Hinglish-Apex
scripts/
  gemini_live_test.py  Terminal test for Gemini transcription
  diagnose_gemini.py   Connection diagnostics
Dockerfile           Cloud Run image
```

## Known limitations

- **Whisper doesn't stream word by word.** Text arrives a phrase at a time, about 0.5–1 s after a pause. Gemini Live updates as you speak.
- **Gemini Live sessions are limited to 15 minutes of audio.** Longer recordings need a reconnect, which isn't implemented yet.
- **Romanised spellings follow common WhatsApp-style Hinglish** and may differ from personal spelling (*paani* vs *pani*).
- **Hindi and English only.** Neither engine is set up for other Indian languages. IndicConformer (22 languages) would be the open-source path for that.
- **Browser voices vary** by operating system. An open-source TTS model (e.g. Indic Parler-TTS on Modal) would give consistent voices.
- **No user accounts.** All visitors share one history.
