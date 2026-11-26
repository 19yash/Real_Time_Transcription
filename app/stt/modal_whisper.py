"""Self-hosted open-source engine: Whisper-Hindi2Hinglish-Apex running on a Modal GPU.

Whisper models don't stream, so we fake it the usual way:
  * a simple energy-based voice activity detector (VAD) splits the mic audio into
    utterances at pauses (or every MAX_SEGMENT_S of non-stop speech);
  * each finished utterance is transcribed once -> a "final" event;
  * while you are still talking, the growing utterance is re-transcribed every
    PARTIAL_EVERY_S seconds -> "partial" events, so text still appears as you speak.
"""
from __future__ import annotations

import array
import asyncio
import logging
import math
import os
from typing import Optional

from .. import config
from ..romanize import romanize
from .base import Emit

log = logging.getLogger("stt.modal")

RATE = 16000
BYTES_PER_S = RATE * 2

SPEECH_RMS = float(os.getenv("VAD_SPEECH_RMS", "350"))     # int16 RMS that counts as speech
END_SILENCE_S = float(os.getenv("VAD_END_SILENCE_S", "0.6"))  # pause that ends an utterance
MAX_SEGMENT_S = float(os.getenv("VAD_MAX_SEGMENT_S", "12"))   # force a cut in long monologues
MIN_SPEECH_S = 0.25                                           # ignore clicks / coughs
PRE_ROLL_S = 0.3                                              # keep a little audio before speech
PARTIAL_EVERY_S = float(os.getenv("PARTIAL_EVERY_S", "1.5"))

MODAL_APP = os.getenv("MODAL_APP_NAME", "bolo-whisper-hinglish")
MODAL_CLS = "WhisperHinglish"

# Phrases Whisper sometimes invents on near-silence.
HALLUCINATIONS = {"", "thank you.", "thanks for watching!", "thank you for watching.", "you"}


def rms(chunk: bytes) -> float:
    a = array.array("h")
    a.frombytes(chunk[: len(chunk) // 2 * 2])
    if not a:
        return 0.0
    return math.sqrt(sum(x * x for x in a) / len(a))


def _remote():
    import modal

    return modal.Cls.from_name(MODAL_APP, MODAL_CLS)()


async def warmup() -> None:
    """Start a GPU container (if none is warm) without waiting for a transcription."""
    await _remote().warmup.remote.aio()


def clean(text: str) -> str:
    text = (text or "").strip()
    if text.lower() in HALLUCINATIONS:
        return ""
    return romanize(text) if config.OUTPUT_SCRIPT == "latin" else text


class Segmenter:
    """Feeds 100 ms PCM chunks; tells you when an utterance starts/ends."""

    def __init__(self) -> None:
        self.pre = bytearray()       # rolling pre-roll buffer while silent
        self.seg = bytearray()       # current utterance
        self.in_speech = False
        self.silence_s = 0.0
        self.speech_s = 0.0

    def push(self, chunk: bytes) -> Optional[bytes]:
        """Returns a finished utterance, or None."""
        dur = len(chunk) / BYTES_PER_S
        loud = rms(chunk) >= SPEECH_RMS
        if not self.in_speech:
            self.pre += chunk
            del self.pre[: max(0, len(self.pre) - int(PRE_ROLL_S * BYTES_PER_S))]
            if loud:
                self.in_speech = True
                self.seg = bytearray(self.pre)
                self.silence_s, self.speech_s = 0.0, dur
            return None

        self.seg += chunk
        if loud:
            self.silence_s = 0.0
            self.speech_s += dur
        else:
            self.silence_s += dur
        seg_s = len(self.seg) / BYTES_PER_S
        if self.silence_s >= END_SILENCE_S or seg_s >= MAX_SEGMENT_S:
            return self.cut()
        return None

    def cut(self) -> Optional[bytes]:
        seg, enough = bytes(self.seg), self.speech_s >= MIN_SPEECH_S
        self.seg, self.pre = bytearray(), bytearray()
        self.in_speech, self.silence_s, self.speech_s = False, 0.0, 0.0
        return seg if enough else None


class ModalWhisperProvider:
    name = "whisper"

    def __init__(self, transcribe=None) -> None:
        # `transcribe` can be injected for tests; default calls the Modal GPU function.
        self._transcribe = transcribe

    async def _call(self, pcm: bytes) -> str:
        if self._transcribe is None:
            self._transcribe = _remote().transcribe.remote.aio
        return await self._transcribe(pcm)

    async def run(self, audio: "asyncio.Queue[Optional[bytes]]", emit: Emit) -> None:
        await emit({"type": "status", "message": "Starting GPU (first use can take ~30-60 s)…"})
        if self._transcribe is None:
            await warmup()
        await emit({"type": "ready", "provider": self.name})

        seg = Segmenter()
        finals: "asyncio.Queue[Optional[bytes]]" = asyncio.Queue()
        utterance_no = 0          # bumps when an utterance ends; stale partials are dropped
        partial_task: Optional[asyncio.Task] = None
        since_partial = 0.0

        async def final_worker() -> None:
            # Transcribe finished utterances one by one so text stays in order.
            while True:
                pcm = await finals.get()
                if pcm is None:
                    return
                try:
                    text = clean(await self._call(pcm))
                except Exception as e:
                    log.exception("transcribe failed")
                    await emit({"type": "error", "message": f"Whisper on Modal failed: {e}"})
                    continue
                if text:
                    await emit({"type": "final", "text": text})
                else:
                    await emit({"type": "partial", "text": ""})  # clear a stale partial

        async def do_partial(pcm: bytes, no: int) -> None:
            try:
                text = clean(await self._call(pcm))
            except Exception:
                return
            if text and no == utterance_no and seg.in_speech:
                await emit({"type": "partial", "text": text})

        worker = asyncio.create_task(final_worker())
        try:
            while True:
                chunk = await audio.get()
                if chunk is None:
                    break
                done = seg.push(chunk)
                if done is not None:
                    utterance_no += 1
                    since_partial = 0.0
                    await finals.put(done)
                    continue
                if seg.in_speech:
                    since_partial += len(chunk) / BYTES_PER_S
                    busy = partial_task is not None and not partial_task.done()
                    if since_partial >= PARTIAL_EVERY_S and not busy:
                        since_partial = 0.0
                        partial_task = asyncio.create_task(do_partial(bytes(seg.seg), utterance_no))
            # user pressed stop: flush what's left
            last = seg.cut() if seg.in_speech else None
            utterance_no += 1
            if last:
                await finals.put(last)
            await finals.put(None)
            await worker
        finally:
            worker.cancel()
            if partial_task:
                partial_task.cancel()
