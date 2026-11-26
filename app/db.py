"""Database: Neon Postgres in production, local SQLite file when DATABASE_URL is empty."""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import DateTime, Integer, String, Text, create_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker

from . import config


def _engine_url(url: str) -> str:
    if not url:
        return "sqlite:///./local.db"
    # Neon gives postgresql://… ; tell SQLAlchemy to use the psycopg 3 driver.
    for prefix in ("postgresql://", "postgres://"):
        if url.startswith(prefix):
            return "postgresql+psycopg://" + url[len(prefix):]
    return url


url = _engine_url(config.DATABASE_URL)
engine = create_engine(
    url,
    pool_pre_ping=True,  # Neon suspends idle computes; reconnect transparently
    pool_recycle=300,
    connect_args={"check_same_thread": False} if url.startswith("sqlite") else {},
)
SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)


def now() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


class Transcription(Base):
    __tablename__ = "transcriptions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    title: Mapped[str] = mapped_column(String(200), default="Untitled")
    text: Mapped[str] = mapped_column(Text, default="")
    languages: Mapped[str | None] = mapped_column(String(100), nullable=True)  # e.g. "hi,en"
    duration_ms: Mapped[int] = mapped_column(Integer, default=0)
    provider: Mapped[str] = mapped_column(String(40), default="gemini")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)


def init_db() -> None:
    Base.metadata.create_all(engine)
