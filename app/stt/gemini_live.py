"""Gemini Live API used purely as a streaming speech recogniser.

Gemini Live is a voice-agent model: it listens AND talks back. We only want the
transcript of what the user said (`input_transcription`), so we:
  * tell it in the system instruction to stay silent, and
  * throw away whatever audio it generates anyway.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Optional

from google import genai
from google.genai import types

from .. import config
from ..romanize import romanize
from .base import Emit

log = logging.getLogger("stt.gemini")

SILENT_TRANSCRIBER = (
    "You are a silent speech transcription service. The user is dictating, not "
    "talking to you. Never answer, never ask questions, never speak. "
    "The speech may mix Hindi and English in the same sentence (Hinglish); "
    "write both Hindi and English words in Latin script. Do not use Devanagari for Hindi."
)

MIME = "audio/pcm;rate=16000"


def to_script(text: str) -> str:
    return romanize(text) if config.OUTPUT_SCRIPT == "latin" else text


def make_client() -> genai.Client:
    return genai.Client(
        api_key=config.GEMINI_API_KEY,
        vertexai=False,
        http_options=types.HttpOptions(api_version=config.GEMINI_API_VERSION),
    )


def build_config() -> types.LiveConnectConfig:
    transcription = types.AudioTranscriptionConfig(
        language_codes=config.LANGUAGE_CODES or None,
        custom_vocabulary=config.CUSTOM_VOCABULARY or None,
        mode=config.TRANSCRIPTION_MODE or None,
    )
    return types.LiveConnectConfig(
        response_modalities=[types.Modality.AUDIO],
        input_audio_transcription=transcription,
        system_instruction=SILENT_TRANSCRIBER,
    )


class GeminiLiveProvider:
    name = "gemini"

    def __init__(self) -> None:
        if not config.GEMINI_API_KEY:
            raise RuntimeError("GEMINI_API_KEY is not set")
        self.client = make_client()

    async def run(self, audio: "asyncio.Queue[Optional[bytes]]", emit: Emit) -> None:
        async with self.client.aio.live.connect(
            model=config.GEMINI_MODEL, config=build_config()
        ) as session:
            await emit({"type": "ready", "provider": self.name})
            sender = asyncio.create_task(self._send(session, audio))
            receiver = asyncio.create_task(self._receive(session, emit))

            done, _ = await asyncio.wait(
                {sender, receiver}, return_when=asyncio.FIRST_COMPLETED
            )
            if receiver in done:  # connection dropped / error before user stopped
                sender.cancel()
                receiver.result()  # re-raise the error, if any
                return

            sender.result()
            # User pressed stop: give Gemini a moment to deliver the last words.
            try:
                await asyncio.wait_for(receiver, timeout=2.5)
            except asyncio.TimeoutError:
                receiver.cancel()

    async def _send(self, session, audio: "asyncio.Queue[Optional[bytes]]") -> None:
        while True:
            chunk = await audio.get()
            if chunk is None:
                await session.send_realtime_input(audio_stream_end=True)
                return
            await session.send_realtime_input(
                audio=types.Blob(data=chunk, mime_type=MIME)
            )

    async def _receive(self, session, emit: Emit) -> None:
        ignored_model_audio = 0
        while True:
            got_any = False
            # receive() ends after each model turn, so loop around it.
            async for msg in session.receive():
                got_any = True
                sc = msg.server_content
                if not sc:
                    continue
                interim = sc.interim_input_transcription
                if interim and interim.text:
                    await emit({"type": "partial", "text": to_script(interim.text)})
                final = sc.input_transcription
                if final and final.text:
                    await emit({"type": "final", "text": to_script(final.text)})
                    if final.language_code:
                        await emit({"type": "language", "code": final.language_code})
                if sc.model_turn and sc.model_turn.parts:
                    for p in sc.model_turn.parts:
                        if p.inline_data and p.inline_data.data:
                            ignored_model_audio += len(p.inline_data.data)
            if ignored_model_audio:
                log.debug("discarded %d bytes of model speech", ignored_model_audio)
            if not got_any:
                return
