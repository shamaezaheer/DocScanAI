from datetime import datetime
from uuid import UUID

from sqlalchemy import ForeignKey, PrimaryKeyConstraint
from sqlalchemy.orm import Mapped, mapped_column

from models.db import Base


class DictionaryConfirmation(Base):
    """
    Junction table tracking which tenants have confirmed each dictionary entry.
    Used to correctly maintain DictionaryEntry.contributor_count without double-counting.
    """
    __tablename__ = "dictionary_confirmations"

    dictionary_entry_id: Mapped[UUID] = mapped_column(
        ForeignKey("semantic_dictionary.id"), nullable=False
    )
    tenant_id: Mapped[UUID] = mapped_column(
        ForeignKey("tenants.id"), nullable=False
    )
    confirmed_at: Mapped[datetime] = mapped_column(default=datetime.utcnow)

    __table_args__ = (
        PrimaryKeyConstraint("dictionary_entry_id", "tenant_id"),
    )
