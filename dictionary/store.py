"""
Shared semantic dictionary store.

Provides in-memory caching (5-min TTL) backed by PostgreSQL.
Cache stores all entries with confidence >= DICT_MIN_CONFIDENCE.

Usage:
    store = DictionaryStore(session_factory)
    entry = await store.match("invoice no", "en", session)

Seeding:
    python -m dictionary.store seed
"""

import json
import sys
from datetime import datetime, timedelta
from pathlib import Path
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from dictionary.normalizer import normalize
from dictionary.fuzzy import best_fuzzy_match
from models.dictionary_entry import DictionaryEntry
from models.dictionary_confirmation import DictionaryConfirmation
from models.enums import SemanticCategory


class DictionaryStore:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory
        # Cache: key_normalized -> DictionaryEntry
        self._cache: dict[str, DictionaryEntry] = {}
        self._cache_loaded_at: datetime | None = None
        self._cache_ttl_seconds: int = 300

    def _is_cache_valid(self) -> bool:
        if self._cache_loaded_at is None:
            return False
        return (datetime.utcnow() - self._cache_loaded_at) < timedelta(
            seconds=self._cache_ttl_seconds
        )

    async def load_cache(self, session: AsyncSession, min_confidence: float = 0.8) -> None:
        """Load all high-confidence entries into memory."""
        result = await session.execute(
            select(DictionaryEntry).where(
                DictionaryEntry.confidence >= min_confidence
            )
        )
        entries = result.scalars().all()
        self._cache = {f"{e.key_normalized}:{e.language}": e for e in entries}
        self._cache_loaded_at = datetime.utcnow()

    async def _ensure_cache(self, session: AsyncSession) -> None:
        if not self._is_cache_valid():
            await self.load_cache(session)

    async def match(
        self, key_normalized: str, language: str, session: AsyncSession
    ) -> DictionaryEntry | None:
        """
        Exact match lookup. Checks cache first, falls back to DB.
        Returns None if no entry found.
        """
        await self._ensure_cache(session)
        cache_key = f"{key_normalized}:{language}"

        entry = self._cache.get(cache_key)
        if entry:
            return entry

        # DB fallback (may exist below min_confidence)
        result = await session.execute(
            select(DictionaryEntry).where(
                DictionaryEntry.key_normalized == key_normalized,
                DictionaryEntry.language == language,
            )
        )
        return result.scalar_one_or_none()

    async def fuzzy_match(
        self,
        key_normalized: str,
        language: str,
        session: AsyncSession,
        max_distance: int = 2,
        min_ratio: float = 0.85,
    ) -> DictionaryEntry | None:
        """
        Fuzzy match against cached entries for the given language.
        Only considers entries already in cache (high-confidence entries).
        """
        await self._ensure_cache(session)

        lang_keys = [
            k.split(":", 1)[0]
            for k in self._cache
            if k.endswith(f":{language}")
        ]

        best_key = best_fuzzy_match(key_normalized, lang_keys, max_distance, min_ratio)
        if best_key is None:
            return None

        return self._cache.get(f"{best_key}:{language}")

    async def upsert(
        self,
        key_original: str,
        language: str,
        semantic_category: SemanticCategory,
        confidence: float,
        session: AsyncSession,
    ) -> DictionaryEntry:
        """
        Insert a new dictionary entry or update frequency/last_seen if it exists.
        Returns the upserted entry.
        """
        key_norm = normalize(key_original)

        stmt = (
            pg_insert(DictionaryEntry)
            .values(
                key_normalized=key_norm,
                key_original=key_original,
                language=language,
                semantic_category=semantic_category,
                confidence=confidence,
                frequency=1,
                contributor_count=0,
                last_seen=datetime.utcnow(),
            )
            .on_conflict_do_update(
                constraint="uq_dict_key_lang",
                set_={
                    "frequency": DictionaryEntry.frequency + 1,
                    "last_seen": datetime.utcnow(),
                },
            )
            .returning(DictionaryEntry)
        )

        result = await session.execute(stmt)
        entry = result.scalar_one()
        # Invalidate cache so next read picks up the update
        self._cache_loaded_at = None
        return entry

    async def boost_confidence(
        self,
        entry_id: UUID,
        boost: float,
        session: AsyncSession,
        cap: float = 0.99,
    ) -> None:
        """Increment confidence by boost amount, capped at cap."""
        await session.execute(
            update(DictionaryEntry)
            .where(DictionaryEntry.id == entry_id)
            .values(
                confidence=DictionaryEntry.confidence + boost
                if DictionaryEntry.confidence + boost <= cap
                else cap
            )
        )
        self._cache_loaded_at = None

    async def increment_frequency(
        self, entry_id: UUID, session: AsyncSession
    ) -> None:
        await session.execute(
            update(DictionaryEntry)
            .where(DictionaryEntry.id == entry_id)
            .values(frequency=DictionaryEntry.frequency + 1, last_seen=datetime.utcnow())
        )

    async def add_confirmation(
        self, entry_id: UUID, tenant_id: UUID, session: AsyncSession
    ) -> bool:
        """
        Record that tenant_id confirmed this dictionary entry.
        Increments contributor_count only if this is a new (entry, tenant) pair.
        Returns True if this was a new confirmation.
        """
        existing = await session.execute(
            select(DictionaryConfirmation).where(
                DictionaryConfirmation.dictionary_entry_id == entry_id,
                DictionaryConfirmation.tenant_id == tenant_id,
            )
        )
        if existing.scalar_one_or_none() is not None:
            return False

        session.add(DictionaryConfirmation(
            dictionary_entry_id=entry_id,
            tenant_id=tenant_id,
        ))
        await session.execute(
            update(DictionaryEntry)
            .where(DictionaryEntry.id == entry_id)
            .values(contributor_count=DictionaryEntry.contributor_count + 1)
        )
        self._cache_loaded_at = None
        return True

    async def seed_from_file(
        self, session: AsyncSession, seed_file: Path
    ) -> int:
        """
        Seed dictionary from a JSON file.
        Skips entries that already exist (by key_normalized + language).
        Returns count of new entries inserted.
        """
        with open(seed_file, encoding="utf-8") as f:
            entries = json.load(f)

        inserted = 0
        for item in entries:
            key_norm = normalize(item["key_original"])
            existing = await session.execute(
                select(DictionaryEntry).where(
                    DictionaryEntry.key_normalized == key_norm,
                    DictionaryEntry.language == item["language"],
                )
            )
            if existing.scalar_one_or_none() is not None:
                continue

            session.add(DictionaryEntry(
                key_normalized=key_norm,
                key_original=item["key_original"],
                language=item["language"],
                semantic_category=SemanticCategory(item["semantic_category"]),
                confidence=item.get("confidence", 0.90),
                frequency=1,
                contributor_count=0,
                last_seen=datetime.utcnow(),
            ))
            inserted += 1

        return inserted


async def _seed_main() -> None:
    from app.config import settings
    from models.db import get_engine, get_session_factory

    engine = get_engine(settings.DATABASE_URL, settings.DATABASE_POOL_SIZE)
    session_factory = get_session_factory(engine)
    store = DictionaryStore(session_factory)

    seed_dir = Path(__file__).parent
    async with session_factory() as session:
        count_en = await store.seed_from_file(session, seed_dir / "seed_en.json")
        count_bn = await store.seed_from_file(session, seed_dir / "seed_bn.json")
        await session.commit()

    await engine.dispose()
    print(f"Seeded {count_en} English + {count_bn} Bangla entries")


if __name__ == "__main__":
    import asyncio

    if len(sys.argv) > 1 and sys.argv[1] == "seed":
        asyncio.run(_seed_main())
    else:
        print("Usage: python -m dictionary.store seed")
        sys.exit(1)
