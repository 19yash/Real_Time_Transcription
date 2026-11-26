# Bolo — Real-time Hinglish Speech to Text

Speak Hindi, English, or a mix of both, and watch the transcript appear live. Saved transcripts get a history dashboard with create, read, update and delete (CRUD).

## Architecture

```
Browser (mic → AudioWorklet → 16 kHz PCM16, 100 ms chunks)
   │  WebSocket /ws/transcribe   (binary audio up, JSON partial/final text down)
   ▼
FastAPI on Cloud Run (CPU only — no GPU, so no model warm-up)
   ├─ STTProvider interface
   │    ├─ GeminiLiveProvider  → Gemini Live API (gemini-3.8-live, input_audio_transcription)
   │    ├─ MockProvider        → fake text for UI testing without a key
   │    └─ ModalWhisperProvider → Whisper-Hindi2Hinglish-Apex, self-hosted on Modal (L4, falls back to A10G)
   └─ Neon Postgres  ← transcription history (CRUD)
```

**Why Gemini Live:** it streams low-latency partial results, handles Hindi and English switching mid-sentence, takes language hints (`hi-IN`, `en-IN`) and a custom vocabulary, and needs no GPU of our own, so there is no cold start. Gemini Live is a voice-agent model, so the app tells it to stay silent and discards any audio it generates. Only `input_transcription` is used.

**Why the audio goes through our backend** instead of straight from the browser to Gemini: the API key never reaches the browser, saving happens in one place, and the speech-to-text engine can be swapped with one environment variable (`STT_PROVIDER`).

## Self-hosted open-source engine (Modal)

**Model:** [`Oriserve/Whisper-Hindi2Hinglish-Apex`](https://huggingface.co/Oriserve/Whisper-Hindi2Hinglish-Apex). It's Apache-2.0, about 0.8B parameters, and writes Hindi and Hindi-English speech directly as Roman-script Hinglish. It was chosen over Qwen3-ASR-0.6B because Qwen3-ASR's only Indian language is Hindi and its full size is about the same (~0.78B including the audio encoder).

**How it streams:** Whisper isn't a streaming model. The backend runs simple voice-activity detection: each pause of 0.6 s or more (or every 12 s of continuous speech) ends a sentence, which is transcribed once as final text. While you're still talking, the growing sentence is re-transcribed every 1.5 s to show partial text.

**Cold starts:**
- The model weights are built into the container image, so nothing is downloaded at boot.
- A CPU memory snapshot means later boots only have to move the weights onto the GPU.
- The page calls `POST /api/warmup` as soon as you pick the Whisper engine, so the GPU usually starts before you press record.
- `scaledown_window=300` keeps a container warm for 5 minutes after use.
- For a demo, deploy with `MIN_CONTAINERS=1` to keep one GPU running at all times. This is billed while idle.

```bash
modal deploy modal_app/whisper_hinglish.py                          # deploy (first build ~5-10 min)
modal run modal_app/whisper_hinglish.py --wav clip.wav             # quick test from the terminal
MIN_CONTAINERS=1 modal deploy modal_app/whisper_hinglish.py        # demo day: no cold starts
WHISPER_GPU=A10G modal deploy modal_app/whisper_hinglish.py        # force a GPU type (default: L4, then A10G)
```

Once deployed, pick **Whisper Hinglish · self-hosted on Modal** from the engine menu in the app. Locally, the backend uses your `modal setup` login. On Cloud Run, set `MODAL_TOKEN_ID` and `MODAL_TOKEN_SECRET`; create a token with `modal token new` or copy it from `~/.modal.toml`.

## Run locally

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env        # paste your GEMINI_API_KEY
uvicorn app.main:app --reload --port 8000
# open http://localhost:8000
```

There's no key yet? Set `STT_PROVIDER=mock` to test the full mic → WebSocket → UI path with fake text.

### Day 1 test: transcription quality from the terminal

```bash
pip install sounddevice          # for --mic
python scripts/gemini_live_test.py --mic --seconds 20
python scripts/gemini_live_test.py --file my_hinglish_clip.wav   # ffmpeg needed for non-16 kHz files
```

The script prints interim (`~`) and final (`✔`) text with timings, the detected language, and how much audio the model tried to speak back.

## Database and API

Without `DATABASE_URL` the app uses a local SQLite file (`local.db`). With Neon's pooled connection string it uses Postgres. The `transcriptions` table is created automatically on startup.

| Method | Path | Does |
|---|---|---|
| GET | `/api/transcriptions?q=&limit=&offset=` | List and search (newest first) |
| GET | `/api/transcriptions/{id}` | Read one |
| POST | `/api/transcriptions` | Create `{text, title?, languages?, duration_ms?, provider?}` |
| PATCH | `/api/transcriptions/{id}` | Update `{title?, text?}` |
| DELETE | `/api/transcriptions/{id}` | Delete |
| WS | `/ws/transcribe` | Live audio in, transcript events out |

Interactive API docs are served at `/docs`.

## Deploy to Cloud Run

```bash
gcloud run deploy bolo --source . --region asia-south1 --allow-unauthenticated \
  --min-instances 1 --timeout 3600 --session-affinity \
  --set-env-vars "GEMINI_API_KEY=YOUR_KEY,DATABASE_URL=YOUR_NEON_URL,MODAL_TOKEN_ID=ak-...,MODAL_TOKEN_SECRET=as-..."
```

`--min-instances 1` keeps one CPU instance warm, so there's no cold start. `--timeout 3600` allows WebSocket sessions up to 60 minutes.

## Configuration (`.env`)

| Variable | Default | Purpose |
|---|---|---|
| `GEMINI_API_KEY` | — | Google AI Studio key |
| `GEMINI_MODEL` | `gemini-3.8-live` | Live model (3.1 Flash Live is now legacy) |
| `LANGUAGE_CODES` | `hi-IN,en-IN` | Language hints; leave empty for auto-detect |
| `CUSTOM_VOCABULARY` | — | Comma-separated names and jargon |
| `TRANSCRIPTION_MODE` | `SMART` | `SMART` drops fillers; `VERBATIM` keeps them |
| `STT_PROVIDER` | `gemini` | Default engine: `gemini`, `whisper` or `mock` (users can switch in the UI) |
| `OUTPUT_SCRIPT` | `latin` | `latin` converts any Devanagari to Hinglish; `native` keeps it |
| `MODAL_TOKEN_ID` / `MODAL_TOKEN_SECRET` | — | Only on servers without `modal setup` (e.g. Cloud Run) |
| `VAD_SPEECH_RMS` | `350` | Loudness threshold for speech (raise it in noisy rooms) |
| `DATABASE_URL` | — | Neon pooled connection string (Day 2) |

