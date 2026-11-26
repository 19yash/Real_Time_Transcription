"""Find out why the Gemini Live connection fails. Run:  python scripts/diagnose_gemini.py

Checks: SDK version, env vars that change where the SDK connects, which Live models
your key can see, and tries a short connection to each candidate model/API version.
"""
from __future__ import annotations

import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import google.genai as genai_pkg  # noqa: E402
from google import genai  # noqa: E402
from google.genai import types  # noqa: E402

from app import config  # noqa: E402

print("google-genai version:", genai_pkg.__version__)
key = config.GEMINI_API_KEY
print("GEMINI_API_KEY loaded:", f"yes ({key[:6]}…{key[-4:]}, {len(key)} chars)" if key else "NO")
for k, v in sorted(os.environ.items()):
    if k.startswith(("GOOGLE_", "GEMINI_")) and "KEY" not in k:
        print(f"env {k}={v}")
for k in ("GOOGLE_API_KEY",):
    if os.getenv(k):
        print(f"env {k} is set too (the SDK may prefer it over GEMINI_API_KEY!)")

client = genai.Client(api_key=key, vertexai=False)

print("\nModels your key can use with the Live API (bidiGenerateContent):")
live_models = []
try:
    for m in client.models.list():
        actions = getattr(m, "supported_actions", None) or []
        if "bidiGenerateContent" in actions:
            live_models.append(m.name.removeprefix("models/"))
            print("  -", m.name)
    if not live_models:
        print("  (none found)")
except Exception as e:
    print("  could not list models:", type(e).__name__, e)

candidates = [config.GEMINI_MODEL] + [m for m in live_models if m != config.GEMINI_MODEL]
for extra in ("gemini-3.8-live", "gemini-3.1-flash-live-preview"):
    if extra not in candidates:
        candidates.append(extra)


async def try_connect(model: str, version: str) -> str:
    c = genai.Client(api_key=key, vertexai=False, http_options=types.HttpOptions(api_version=version))
    cfg = types.LiveConnectConfig(
        response_modalities=[types.Modality.AUDIO],
        input_audio_transcription=types.AudioTranscriptionConfig(),
    )
    try:
        async with c.aio.live.connect(model=model, config=cfg):
            return "OK ✅"
    except Exception as e:
        return f"{type(e).__name__}: {str(e)[:120]}"


async def main():
    print("\nConnection tests:")
    for model in candidates[:6]:
        for version in ("v1beta", "v1alpha"):
            print(f"  {model:40s} {version:8s} → {await try_connect(model, version)}")


asyncio.run(main())
print("\nPaste this whole output back to Claude.")
