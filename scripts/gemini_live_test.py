"""Day 1 spike: check Gemini Live transcription quality for Hinglish, from the terminal.

Usage (from the project root, with GEMINI_API_KEY in .env):
    python scripts/gemini_live_test.py --mic             # speak for 15 s
    python scripts/gemini_live_test.py --mic --seconds 30
    python scripts/gemini_live_test.py --file sample.wav  # any WAV; needs ffmpeg if not 16 kHz mono

It prints interim (grey-ish) and final text with timings, plus how much audio the
model tried to speak back (should be ~0 if the "stay silent" instruction works).
"""
from __future__ import annotations

import argparse
import asyncio
import os
import subprocess
import sys
import time
import wave

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from google import genai  # noqa: E402
from google.genai import types  # noqa: E402

from app import config  # noqa: E402
from app.stt.gemini_live import MIME, build_config, make_client, to_script  # noqa: E402

RATE = 16000
CHUNK = 3200  # 100 ms of 16-bit mono


def load_wav_16k(path: str) -> bytes:
    try:
        with wave.open(path, "rb") as w:
            if w.getframerate() == RATE and w.getnchannels() == 1 and w.getsampwidth() == 2:
                return w.readframes(w.getnframes())
    except wave.Error:
        pass
    # convert anything else (mp3, m4a, 48 kHz stereo wav…) with ffmpeg
    out = subprocess.run(
        ["ffmpeg", "-loglevel", "error", "-i", path, "-f", "s16le", "-ac", "1", "-ar", str(RATE), "-"],
        check=True, capture_output=True,
    )
    return out.stdout


async def mic_chunks(seconds: float):
    import sounddevice as sd  # pip install sounddevice

    q: asyncio.Queue[bytes] = asyncio.Queue()
    loop = asyncio.get_running_loop()

    def cb(indata, frames, t, status):
        loop.call_soon_threadsafe(q.put_nowait, bytes(indata))

    with sd.RawInputStream(samplerate=RATE, channels=1, dtype="int16", blocksize=CHUNK // 2, callback=cb):
        print(f"🎙  Speak now ({seconds:.0f}s)…")
        end = time.time() + seconds
        while time.time() < end:
            yield await q.get()


async def file_chunks(path: str):
    pcm = load_wav_16k(path)
    print(f"▶  Streaming {len(pcm) / (RATE * 2):.1f}s of audio in real time…")
    for i in range(0, len(pcm), CHUNK):
        yield pcm[i : i + CHUNK]
        await asyncio.sleep(0.1)  # real-time pace


async def main(args):
    if not config.GEMINI_API_KEY:
        sys.exit("Set GEMINI_API_KEY in .env first.")
    client = make_client()
    print(f"Model: {config.GEMINI_MODEL} ({config.GEMINI_API_VERSION})  languages: {config.LANGUAGE_CODES or 'auto'}")
    t0 = time.time()
    finals: list[str] = []
    model_audio = 0

    async with client.aio.live.connect(model=config.GEMINI_MODEL, config=build_config()) as session:
        print(f"Connected in {time.time() - t0:.2f}s")
        t0 = time.time()

        async def send():
            source = mic_chunks(args.seconds) if args.mic else file_chunks(args.file)
            async for chunk in source:
                await session.send_realtime_input(audio=types.Blob(data=chunk, mime_type=MIME))
            await session.send_realtime_input(audio_stream_end=True)

        async def receive():
            nonlocal model_audio
            while True:
                async for msg in session.receive():
                    sc = msg.server_content
                    if not sc:
                        continue
                    ts = f"{time.time() - t0:6.2f}s"
                    if sc.interim_input_transcription and sc.interim_input_transcription.text:
                        print(f"{ts}  ~ {to_script(sc.interim_input_transcription.text)!r}")
                    if sc.input_transcription and sc.input_transcription.text:
                        tr = sc.input_transcription
                        shown = to_script(tr.text)
                        note = f"   (raw: {tr.text!r})" if shown != tr.text else ""
                        print(f"{ts}  ✔ {shown!r}  lang={tr.language_code}{note}")
                        finals.append(shown)
                    if sc.model_turn and sc.model_turn.parts:
                        for p in sc.model_turn.parts:
                            if p.inline_data and p.inline_data.data:
                                model_audio += len(p.inline_data.data)
                            if p.text:
                                print(f"{ts}  (model said: {p.text!r})")

        recv = asyncio.create_task(receive())
        await send()
        await asyncio.sleep(3)  # let the last words arrive
        recv.cancel()

    print("\n=== Full transcript ===")
    print("".join(finals).strip() or "(nothing recognised)")
    print(f"\nModel tried to speak back: {model_audio / 48000:.1f}s of audio (should be ~0)")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--mic", action="store_true")
    g.add_argument("--file")
    ap.add_argument("--seconds", type=float, default=15)
    asyncio.run(main(ap.parse_args()))
