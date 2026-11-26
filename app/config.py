"""App settings, read from environment variables (or a local .env file)."""
import os

from dotenv import load_dotenv

load_dotenv()

# An empty MODAL_TOKEN_ID= line in .env would hide the login saved by `modal setup`.
for _k in ("MODAL_TOKEN_ID", "MODAL_TOKEN_SECRET"):
    if not os.environ.get(_k):
        os.environ.pop(_k, None)


def _list(name: str, default: str) -> list[str]:
    raw = os.getenv(name, default)
    return [x.strip() for x in raw.split(",") if x.strip()]


GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
# gemini-3.1-flash-live-preview is now legacy; 3.8 Live is Google's current default.
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.8-live")
# The SDK defaults to API "v1", which has no Live endpoint (-> HTTP 404). Live lives on v1beta.
GEMINI_API_VERSION = os.getenv("GEMINI_API_VERSION", "v1beta")
# Hints for code-switched speech. Empty list = pure auto-detect.
LANGUAGE_CODES = _list("LANGUAGE_CODES", "en-IN")
# Names / jargon the recogniser should get right (keep it under ~100 terms).
CUSTOM_VOCABULARY = _list("CUSTOM_VOCABULARY", "")
# VERBATIM keeps every word; SMART removes "umm", "uh" and repeats.
TRANSCRIPTION_MODE = os.getenv("TRANSCRIPTION_MODE", "SMART")

# "latin": convert any Devanagari to casual Hinglish Latin script ("bahut achchha hai").
# "native": keep whatever script the recogniser returns.
OUTPUT_SCRIPT = os.getenv("OUTPUT_SCRIPT", "latin")

# "gemini" (real) or "mock" (fake text, for testing the UI without a key).
STT_PROVIDER = os.getenv("STT_PROVIDER", "gemini" if GEMINI_API_KEY else "mock")

DATABASE_URL = os.getenv("DATABASE_URL", "")
