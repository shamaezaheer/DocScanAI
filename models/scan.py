from datetime import datetime
from uuid import uuid4, UUID

from sqlalchemy import String, Integer, Enum as SAEnum, ForeignKey
from sqlalchemy.orm import Mapped, mapped_column
from pydantic import BaseModel

from models.db import Base
from models.enums import ScanStatus, ExtractionPath


class Scan(Base):
    __tablename__ = "scans"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    tenant_id: Mapped[UUID] = mapped_column(ForeignKey("tenants.id"), nullable=False)
    file_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    file_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    status: Mapped[ScanStatus] = mapped_column(
        SAEnum(ScanStatus), default=ScanStatus.pending
    )
    extraction_path: Mapped[ExtractionPath | None] = mapped_column(
        SAEnum(ExtractionPath), nullable=True
    )
    page_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    processing_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    model_used: Mapped[str | None] = mapped_column(String(50), nullable=True)
    created_at: Mapped[datetime] = mapped_column(default=datetime.utcnow)


# --- Pydantic schemas ---

class ScanCreate(BaseModel):
    tenant_id: UUID
    file_hash: str | None = None
    file_url: str | None = None


class ScanSubmitResponse(BaseModel):
    scan_id: UUID
    status: ScanStatus
    estimated_ms: int = 3000


class ScanStatusResponse(BaseModel):
    scan_id: UUID
    status: ScanStatus
    extraction_path: ExtractionPath | None = None
    page_count: int | None = None
    processing_ms: int | None = None
    model_used: str | None = None
    kv_pairs: list = []
    tables: list = []
    stats: dict = {}
    review_needed: bool = False
