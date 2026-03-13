from datetime import datetime
from uuid import uuid4, UUID

from sqlalchemy import String, Float, Integer, UniqueConstraint, Enum as SAEnum
from sqlalchemy.orm import Mapped, mapped_column
from pydantic import BaseModel

from models.db import Base
from models.enums import SemanticCategory


class DictionaryEntry(Base):
    __tablename__ = "semantic_dictionary"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    key_normalized: Mapped[str] = mapped_column(String(500), nullable=False)
    key_original: Mapped[str] = mapped_column(String(500), nullable=False)
    language: Mapped[str] = mapped_column(String(10), nullable=False)
    semantic_category: Mapped[SemanticCategory] = mapped_column(
        SAEnum(SemanticCategory), nullable=False
    )
    confidence: Mapped[float] = mapped_column(Float, default=0.5)
    frequency: Mapped[int] = mapped_column(Integer, default=1)
    contributor_count: Mapped[int] = mapped_column(Integer, default=0)
    last_seen: Mapped[datetime] = mapped_column(default=datetime.utcnow)

    __table_args__ = (
        UniqueConstraint("key_normalized", "language", name="uq_dict_key_lang"),
    )


# --- Pydantic schemas ---

class DictionaryEntryCreate(BaseModel):
    key_original: str
    language: str
    semantic_category: SemanticCategory
    confidence: float = 0.5


class DictionaryEntryResponse(BaseModel):
    id: UUID
    key_normalized: str
    key_original: str
    language: str
    semantic_category: SemanticCategory
    confidence: float
    frequency: int
    contributor_count: int
