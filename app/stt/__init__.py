import os
from pathlib import Path

from .. import config
from .base import STTProvider

LABELS = {
    "gemini": "Gemini Live (cloud API)",
    "whisper": "Whisper Hinglish · self-hosted on Modal",
    "mock": "Mock (testing, no API)",
}


def whisper_configured() -> bool:
    try:
        import modal  # noqa: F401
    except ImportError:
        return False
    return bool(os.getenv("MODAL_TOKEN_ID")) or (Path.home() / ".modal.toml").exists()


def available_engines() -> list[str]:
    engines = []
    if config.GEMINI_API_KEY:
        engines.append("gemini")
    if whisper_configured():
        engines.append("whisper")
    if not engines or config.STT_PROVIDER == "mock":
        engines.append("mock")
    return engines


def default_engine() -> str:
    engines = available_engines()
    return config.STT_PROVIDER if config.STT_PROVIDER in engines else engines[0]


def get_provider(name: str | None = None) -> STTProvider:
    name = name or default_engine()
    if name not in available_engines():
        raise ValueError(f"Engine '{name}' is not configured on this server")
    if name == "gemini":
        from .gemini_live import GeminiLiveProvider

        return GeminiLiveProvider()
    if name == "whisper":
        from .modal_whisper import ModalWhisperProvider

        return ModalWhisperProvider()
    if name == "mock":
        from .mock import MockProvider

        return MockProvider()
    raise ValueError(f"Unknown engine: {name}")
