"""Common interface every speech-to-text engine implements.

The WebSocket handler only talks to this interface, so switching from Gemini Live
to a self-hosted open-source engine (e.g. Whisper on Modal) is a config change.
"""
from __future__ import annotations

import asyncio
from typing import Awaitable, Callable, Optional, Protocol

# emit(event) sends one JSON event back to the browser. Events:
#   {"type": "ready", "provider": "..."} engine connected; browser starts streaming mic audio
#   {"type": "partial", "text": "..."}   low-latency guess for the words being spoken now
#   {"type": "final",   "text": "..."}   stable text; append it to the transcript
#   {"type": "language", "code": "hi"}   detected language, when the engine reports it
#   {"type": "error",   "message": "..."}
Emit = Callable[[dict], Awaitable[None]]

# The audio queue carries raw 16 kHz, 16-bit little-endian mono PCM chunks.
# None means "user pressed stop": flush and finish.
AudioQueue = "asyncio.Queue[Optional[bytes]]"


class STTProvider(Protocol):
    name: str

    async def run(self, audio: "asyncio.Queue[Optional[bytes]]", emit: Emit) -> None:
        """Consume audio until None arrives, emitting events as text is recognised."""
        ...
