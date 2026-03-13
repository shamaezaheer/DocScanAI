"""
Dictionary matcher — fast first-pass KV extraction.

For each OCR block, checks the shared semantic dictionary via:
1. Exact match on normalized key text
2. Fuzzy match (Levenshtein) if no exact hit

Blocks that match with sufficient confidence become MatchedBlock objects
and go to the spatial pairer. Everything else goes to the VLM or OCR fallback.
"""

from sqlalchemy.ext.asyncio import AsyncSession

from dictionary.normalizer import normalize, detect_language
from dictionary.store import DictionaryStore
from models.kv_result import OCRBlock, MatchedBlock


class DictionaryMatcher:
    def __init__(
        self,
        store: DictionaryStore,
        min_confidence: float = 0.8,
        fuzzy_max_distance: int = 2,
        fuzzy_min_ratio: float = 0.85,
    ) -> None:
        self._store = store
        self._min_confidence = min_confidence
        self._fuzzy_max_distance = fuzzy_max_distance
        self._fuzzy_min_ratio = fuzzy_min_ratio

    async def match(
        self,
        blocks: list[OCRBlock],
        session: AsyncSession,
    ) -> tuple[list[MatchedBlock], list[OCRBlock]]:
        """
        Match OCR blocks against the shared semantic dictionary.

        For each block:
        1. Normalize text
        2. Try exact match
        3. If no exact match, try fuzzy match
        4. If matched AND entry confidence >= min_confidence → MatchedBlock
        5. Otherwise → unmatched

        Returns (matched_blocks, unmatched_blocks).
        """
        matched: list[MatchedBlock] = []
        unmatched: list[OCRBlock] = []

        for block in blocks:
            key_norm = normalize(block.text)
            if not key_norm:
                unmatched.append(block)
                continue

            lang = detect_language(block.text)

            # Exact match
            entry = await self._store.match(key_norm, lang, session)

            # Fuzzy fallback
            if entry is None:
                entry = await self._store.fuzzy_match(
                    key_norm,
                    lang,
                    session,
                    max_distance=self._fuzzy_max_distance,
                    min_ratio=self._fuzzy_min_ratio,
                )

            if entry is not None and entry.confidence >= self._min_confidence:
                matched.append(MatchedBlock(
                    block=block,
                    dict_entry_id=entry.id,
                    dict_category=entry.semantic_category,
                    dict_confidence=entry.confidence,
                ))
            else:
                unmatched.append(block)

        return matched, unmatched
