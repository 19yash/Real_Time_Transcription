"""FastAPI app: serves the web UI and the real-time transcription WebSocket.

Browser  --(binary PCM16 @16 kHz chunks)-->  /ws/transcribe  -->  STT provider
Browser  <--(JSON partial/final events)---   /ws/transcribe  <--  STT provider
"""
from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from . import config
from .api import router as api_router
from .db import init_db
from .stt import LABELS, available_engines, default_engine, get_provider

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("app")

STATIC = Path(__file__).parent / "static"

app = FastAPI(title="Speech to Text")
app.include_router(api_router)


@app.on_event("startup")
def _startup() -> None:
    init_db()


# Not "/healthz": Cloud Run reserves some paths ending in "z" and answers them with its own 404.
@app.get("/api/health")
@app.get("/healthz", include_in_schema=False)  # old path, still works locally
async def health():
    engines = available_engines()
    return {
        "ok": True,
        "default": default_engine(),
        "engines": [{"id": e, "label": LABELS[e]} for e in engines],
        "gemini_model": config.GEMINI_MODEL,
    }


_warming: set = set()


@app.post("/api/warmup")
async def warmup(engine: str = "whisper"):
    """Called when the page opens / the engine is picked, so the GPU boots before you press record."""
    if engine != "whisper" or "whisper" not in available_engines():
        return {"warming": False}
    from .stt.modal_whisper import warmup as whisper_warmup

    async def safe() -> None:
        try:
            await whisper_warmup()
        except Exception as e:  # e.g. Modal app not deployed yet
            log.warning("whisper warm-up failed: %s", e)

    task = asyncio.create_task(safe())
    _warming.add(task)
    task.add_done_callback(_warming.discard)
    return {"warming": True}


@app.websocket("/ws/transcribe")
async def transcribe(ws: WebSocket):
    await ws.accept()
    audio: "asyncio.Queue[Optional[bytes]]" = asyncio.Queue()
    closed = False

    async def emit(event: dict) -> None:
        if not closed:
            await ws.send_text(json.dumps(event, ensure_ascii=False))

    try:
        provider = get_provider(ws.query_params.get("engine"))
    except Exception as e:  # e.g. missing API key
        await emit({"type": "error", "message": str(e)})
        await ws.close()
        return

    stt_task = asyncio.create_task(provider.run(audio, emit))

    async def pump_browser() -> None:
        while True:
            msg = await ws.receive()
            if msg["type"] == "websocket.disconnect":
                raise WebSocketDisconnect()
            if msg.get("bytes"):
                await audio.put(msg["bytes"])
            elif msg.get("text"):
                if json.loads(msg["text"]).get("type") == "stop":
                    await audio.put(None)
                    return

    browser_task = asyncio.create_task(pump_browser())
    try:
        done, _ = await asyncio.wait(
            {stt_task, browser_task}, return_when=asyncio.FIRST_COMPLETED
        )
        if browser_task in done:
            browser_task.result()  # raises WebSocketDisconnect if the tab closed
            await stt_task  # user pressed stop: wait for the last words
        else:
            browser_task.cancel()
            stt_task.result()
        await emit({"type": "done"})
    except WebSocketDisconnect:
        log.info("browser disconnected")
    except Exception as e:
        log.exception("transcription failed")
        try:
            await emit({"type": "error", "message": f"{type(e).__name__}: {e}"})
        except Exception:
            pass
    finally:
        closed = True
        for t in (stt_task, browser_task):
            t.cancel()
        try:
            await ws.close()
        except Exception:
            pass


NO_CACHE = {"Cache-Control": "no-cache"}  # browser must re-check files on every load


class NoCacheStatic(StaticFiles):
    async def get_response(self, path, scope):
        resp = await super().get_response(path, scope)
        resp.headers.update(NO_CACHE)
        return resp


@app.get("/")
async def index():
    return FileResponse(STATIC / "index.html", headers=NO_CACHE)


app.mount("/static", NoCacheStatic(directory=STATIC), name="static")
