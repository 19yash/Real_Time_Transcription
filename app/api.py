"""REST CRUD for saved transcriptions."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, or_, select

from .db import SessionLocal, Transcription

router = APIRouter(prefix="/api/transcriptions", tags=["transcriptions"])


class TranscriptionIn(BaseModel):
    title: Optional[str] = Field(None, max_length=200)
    text: str = Field(..., min_length=1)
    languages: Optional[str] = Field(None, max_length=100)
    duration_ms: int = 0
    provider: str = "gemini"


class TranscriptionPatch(BaseModel):
    title: Optional[str] = Field(None, max_length=200)
    text: Optional[str] = None


class TranscriptionOut(BaseModel):
    id: int
    title: str
    text: str
    languages: Optional[str]
    duration_ms: int
    provider: str
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}

    @field_validator("created_at", "updated_at")
    @classmethod
    def _utc(cls, v: datetime) -> datetime:
        # SQLite drops the timezone; stored values are always UTC.
        return v if v.tzinfo else v.replace(tzinfo=timezone.utc)


class Page(BaseModel):
    items: list[TranscriptionOut]
    total: int


def default_title(text: str) -> str:
    words = text.split()
    title = " ".join(words[:7])
    return (title + "…") if len(words) > 7 else (title or "Untitled")


@router.get("", response_model=Page)
def list_transcriptions(
    q: str = "", limit: int = Query(20, ge=1, le=100), offset: int = Query(0, ge=0)
):
    with SessionLocal() as s:
        stmt = select(Transcription)
        if q.strip():
            like = f"%{q.strip()}%"
            stmt = stmt.where(or_(Transcription.title.ilike(like), Transcription.text.ilike(like)))
        total = s.scalar(select(func.count()).select_from(stmt.subquery()))
        rows = s.scalars(
            stmt.order_by(Transcription.created_at.desc(), Transcription.id.desc())
            .limit(limit)
            .offset(offset)
        ).all()
        return Page(items=rows, total=total or 0)


@router.get("/{tid}", response_model=TranscriptionOut)
def get_transcription(tid: int):
    with SessionLocal() as s:
        row = s.get(Transcription, tid)
        if not row:
            raise HTTPException(404, "Not found")
        return row


@router.post("", response_model=TranscriptionOut, status_code=201)
def create_transcription(body: TranscriptionIn):
    text = body.text.strip()
    if not text:
        raise HTTPException(422, "Text is empty")
    with SessionLocal() as s:
        row = Transcription(
            title=(body.title or "").strip() or default_title(text),
            text=text,
            languages=body.languages,
            duration_ms=body.duration_ms,
            provider=body.provider,
        )
        s.add(row)
        s.commit()
        s.refresh(row)
        return row


@router.patch("/{tid}", response_model=TranscriptionOut)
def update_transcription(tid: int, body: TranscriptionPatch):
    with SessionLocal() as s:
        row = s.get(Transcription, tid)
        if not row:
            raise HTTPException(404, "Not found")
        if body.title is not None:
            row.title = body.title.strip() or default_title(row.text)
        if body.text is not None:
            if not body.text.strip():
                raise HTTPException(422, "Text is empty")
            row.text = body.text.strip()
        s.commit()
        s.refresh(row)
        return row


@router.delete("/{tid}", status_code=204)
def delete_transcription(tid: int):
    with SessionLocal() as s:
        row = s.get(Transcription, tid)
        if not row:
            raise HTTPException(404, "Not found")
        s.delete(row)
        s.commit()
