from uuid import uuid4, UUID

from sqlalchemy import String, Float, Boolean, Integer, Text, Enum as SAEnum, ForeignKey
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column
from pydantic import BaseModel

from models.db import Base
from models.enums import SemanticCategory, ExtractionSource


class KVResult(Base):
    __tablename__ = "kv_results"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    scan_id: Mapped[UUID] = mapped_column(ForeignKey("scans.id"), nullable=False)
    page_num: Mapped[int] = mapped_column(Integer, default=1)
    key_text: Mapped[str] = mapped_column(String(500), nullable=False)
    value_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    semantic_category: Mapped[SemanticCategory | None] = mapped_column(
        SAEnum(SemanticCategory), nullable=True
    )
    confidence: Mapped[float] = mapped_column(Float, default=0.0)
    source: Mapped[ExtractionSource | None] = mapped_column(
        SAEnum(ExtractionSource), nullable=True
    )
    bbox: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    was_corrected: Mapped[bool] = mapped_column(Boolean, default=False)


# --- Pipeline data types (used internally across pipeline modules) ---

class OCRBlock(BaseModel):
    """A single text block returned by PaddleOCR."""
    text: str
    bbox: list[int]  # [x1, y1, x2, y2]
    confidence: float
    language: str = "en"


class KVPair(BaseModel):
    """Internal representation of an extracted key-value pair."""
    key_text: str
    value_text: str
    semantic_category: SemanticCategory
    confidence: float
    source: ExtractionSource
    bbox: dict | None = None  # {"key": [x1,y1,x2,y2], "value": [x1,y1,x2,y2]}
    page_num: int = 1


class MatchedBlock(BaseModel):
    """An OCR block that matched a dictionary entry."""
    block: OCRBlock
    dict_entry_id: UUID
    dict_category: SemanticCategory
    dict_confidence: float


# --- Pydantic response schema ---

class KVPairResponse(BaseModel):
    id: UUID
    key: str
    value: str | None
    semantic: SemanticCategory | None
    confidence: float
    source: ExtractionSource | None
    bbox: dict | None
    was_corrected: bool
