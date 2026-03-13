from datetime import datetime
from uuid import uuid4, UUID

from sqlalchemy import Text, ForeignKey, Enum as SAEnum
from sqlalchemy.orm import Mapped, mapped_column
from pydantic import BaseModel

from models.db import Base
from models.enums import CorrectionAction, SemanticCategory


class Correction(Base):
    __tablename__ = "corrections"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    kv_result_id: Mapped[UUID] = mapped_column(
        ForeignKey("kv_results.id"), nullable=False
    )
    tenant_id: Mapped[UUID] = mapped_column(
        ForeignKey("tenants.id"), nullable=False
    )
    action: Mapped[CorrectionAction] = mapped_column(
        SAEnum(CorrectionAction), nullable=False
    )
    old_value: Mapped[str | None] = mapped_column(Text, nullable=True)
    new_value: Mapped[str | None] = mapped_column(Text, nullable=True)
    new_semantic: Mapped[SemanticCategory | None] = mapped_column(
        SAEnum(SemanticCategory), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(default=datetime.utcnow)


# --- Pydantic schemas ---

class CorrectionItem(BaseModel):
    key: str
    value: str | None = None
    semantic: SemanticCategory | None = None
    action: CorrectionAction


class CorrectionsRequest(BaseModel):
    corrections: list[CorrectionItem]
