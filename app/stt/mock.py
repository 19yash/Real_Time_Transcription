"""Fake engine: lets you test the mic -> WebSocket -> UI path without any API key."""
from __future__ import annotations

import asyncio
from typing import Optional

from ..romanize import romanize
from .. import config
from .base import Emit

WORDS = "aaj ka weather बहुत अच्छा है so let's go for a walk in the park".split()
BYTES_PER_WORD = 16000 * 2 // 2  # one fake word every 0.5 s of audio



class MockProvider:
    name = "mock"

    @staticmethod
    def _s(text: str) -> str:
        return romanize(text) if config.OUTPUT_SCRIPT == "latin" else text

    async def run(self, audio: "asyncio.Queue[Optional[bytes]]", emit: Emit) -> None:
        await emit({"type": "ready", "provider": self.name})
        received, said, partial = 0, 0, []
        while True:
            chunk = await audio.get()
            if chunk is None:
                break
            received += len(chunk)
            while received >= (said + 1) * BYTES_PER_WORD:
                partial.append(WORDS[said % len(WORDS)])
                said += 1
                await emit({"type": "partial", "text": self._s(" ".join(partial))})
                if len(partial) == 5:
                    await emit({"type": "final", "text": self._s(" ".join(partial))})
                    partial = []
        if partial:
            await emit({"type": "final", "text": self._s(" ".join(partial))})
