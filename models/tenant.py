from datetime import datetime
from uuid import uuid4, UUID

from sqlalchemy import String, Integer, Enum as SAEnum
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column
from pydantic import BaseModel, Field

from models.db import Base
from models.enums import PlanType


class Tenant(Base):
    __tablename__ = "tenants"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    api_key_hash: Mapped[str] = mapped_column(String(255), nullable=False, unique=True)
    primary_languages: Mapped[list | None] = mapped_column(JSONB, nullable=True)
    industry: Mapped[str | None] = mapped_column(String(100), nullable=True)
    plan: Mapped[PlanType] = mapped_column(SAEnum(PlanType), default=PlanType.free)
    vlm_config: Mapped[dict | None] = mapped_column(
        "model_config", JSONB, nullable=True
    )
    monthly_scans: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(default=datetime.utcnow)


# --- Pydantic schemas ---

class TenantCreate(BaseModel):
    name: str
    primary_languages: list[str] = Field(default_factory=lambda: ["en"])
    industry: str | None = None
    plan: PlanType = PlanType.free


class TenantResponse(BaseModel):
    tenant_id: UUID
    api_key: str
    model_config_: dict | None = Field(None, alias="model_config")

    model_config = {"populate_by_name": True}
