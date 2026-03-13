"""
Spatial KV pairing using bounding box geometry.

Two modes:
1. pair() — given a known key block (MatchedBlock from dictionary), find its value.
2. extract_all() — heuristic extraction for the OCR fallback path.
   Identifies likely key blocks by text patterns and pairs them.

Coordinate system: [x1, y1, x2, y2] — top-left and bottom-right corners.
All thresholds are configurable but match spec defaults.
"""

import re

from models.enums import SemanticCategory, ExtractionSource
from models.kv_result import OCRBlock, KVPair, MatchedBlock

# Spatial thresholds (pixels)
RIGHT_MAX_X_GAP = 200    # max horizontal gap for "value is to the right"
RIGHT_MIN_Y_OVERLAP = 0.50   # min vertical overlap ratio for same-line pairing
BELOW_MAX_Y_GAP = 50     # max vertical gap for "value is below"
BELOW_MIN_X_OVERLAP = 0.30   # min horizontal overlap ratio for below pairing
TABLE_X_CENTER_TOL = 30  # x-center alignment tolerance for table column pairing

# Heuristic key detection
_KEY_COLON_RE = re.compile(r"^.{1,40}:\s*$")           # "Invoice No:"
_KEY_LABEL_RE = re.compile(r"^[A-Za-z\u0980-\u09FF\s/\-\.#]{2,30}$")  # "Invoice No"


class SpatialPairer:

    def pair(
        self,
        matched: MatchedBlock,
        all_blocks: list[OCRBlock],
    ) -> KVPair | None:
        """
        Given a key block that matched the dictionary, find the value block
        using spatial proximity rules.

        Search order:
        1. Look RIGHT — nearest block in the same horizontal band
        2. Look BELOW — nearest block directly below
        3. Look for table-column alignment (x-center within tolerance)

        Returns a KVPair with the best candidate, or None if no value found.
        """
        key_bbox = matched.block.bbox
        candidates: list[tuple[float, OCRBlock, str]] = []  # (score, block, direction)

        for block in all_blocks:
            if block is matched.block:
                continue
            if not block.text.strip():
                continue

            b = block.bbox

            # --- Check RIGHT ---
            x_gap = b[0] - key_bbox[2]
            if 0 <= x_gap <= RIGHT_MAX_X_GAP:
                y_overlap = _y_overlap_ratio(key_bbox, b)
                if y_overlap >= RIGHT_MIN_Y_OVERLAP:
                    score = _proximity_score(key_bbox, b, "right")
                    candidates.append((score, block, "right"))

            # --- Check BELOW ---
            y_gap = b[1] - key_bbox[3]
            if 0 <= y_gap <= BELOW_MAX_Y_GAP:
                x_overlap = _x_overlap_ratio(key_bbox, b)
                if x_overlap >= BELOW_MIN_X_OVERLAP:
                    score = _proximity_score(key_bbox, b, "below")
                    candidates.append((score, block, "below"))

            # --- Check TABLE COLUMN (x-center alignment) ---
            key_cx = (key_bbox[0] + key_bbox[2]) / 2
            b_cx = (b[0] + b[2]) / 2
            y_gap_table = b[1] - key_bbox[3]
            if abs(key_cx - b_cx) <= TABLE_X_CENTER_TOL and 0 <= y_gap_table <= 120:
                score = _proximity_score(key_bbox, b, "table")
                candidates.append((score, block, "table"))

        if not candidates:
            return None

        # Best candidate = highest score (proximity score is 1/distance, so higher = closer)
        candidates.sort(key=lambda c: c[0], reverse=True)
        _, value_block, direction = candidates[0]

        confidence = matched.block.confidence * matched.dict_confidence
        bbox = {
            "key": matched.block.bbox,
            "value": value_block.bbox,
        }

        return KVPair(
            key_text=matched.block.text,
            value_text=value_block.text,
            semantic_category=matched.dict_category,
            confidence=confidence,
            source=ExtractionSource.dictionary,
            bbox=bbox,
        )

    def extract_all(self, blocks: list[OCRBlock]) -> list[KVPair]:
        """
        Heuristic KV extraction for the OCR fallback path.

        For every block that looks like a key (colon suffix, short label),
        attempt spatial pairing with adjacent blocks. Used when the VLM is
        bypassed (high Bangla ratio + low dictionary coverage).
        """
        pairs: list[KVPair] = []
        used_as_value: set[int] = set()

        for i, block in enumerate(blocks):
            if i in used_as_value:
                continue
            if not _looks_like_key(block):
                continue

            value_block = _find_nearest_value(block, blocks, skip_indices=used_as_value)
            if value_block is None:
                continue

            value_idx = blocks.index(value_block)
            used_as_value.add(value_idx)

            confidence = block.confidence * 0.7  # heuristic discount per spec

            pairs.append(KVPair(
                key_text=block.text.rstrip(": "),
                value_text=value_block.text,
                semantic_category=SemanticCategory.other,
                confidence=confidence,
                source=ExtractionSource.paddleocr_spatial,
                bbox={"key": block.bbox, "value": value_block.bbox},
            ))

        return pairs


# --- Helpers ---

def _y_overlap_ratio(b1: list[int], b2: list[int]) -> float:
    """Fraction of the shorter block's height that overlaps vertically."""
    overlap = max(0, min(b1[3], b2[3]) - max(b1[1], b2[1]))
    height = min(b1[3] - b1[1], b2[3] - b2[1])
    return overlap / height if height > 0 else 0.0


def _x_overlap_ratio(b1: list[int], b2: list[int]) -> float:
    """Fraction of the shorter block's width that overlaps horizontally."""
    overlap = max(0, min(b1[2], b2[2]) - max(b1[0], b2[0]))
    width = min(b1[2] - b1[0], b2[2] - b2[0])
    return overlap / width if width > 0 else 0.0


def _proximity_score(
    key_bbox: list[int],
    value_bbox: list[int],
    direction: str,
) -> float:
    """
    Score a candidate value block by proximity (higher = closer).
    Returns 1 / (gap + 1) so closer blocks score higher.
    """
    if direction == "right":
        gap = max(0, value_bbox[0] - key_bbox[2])
    elif direction == "below":
        gap = max(0, value_bbox[1] - key_bbox[3])
    elif direction == "table":
        cx_dist = abs((key_bbox[0] + key_bbox[2]) / 2 - (value_bbox[0] + value_bbox[2]) / 2)
        y_gap = max(0, value_bbox[1] - key_bbox[3])
        gap = cx_dist + y_gap
    else:
        gap = 9999

    # Give a slight bonus for right-of-key (most common document layout)
    bonus = 1.1 if direction == "right" else 1.0
    return bonus / (gap + 1)


def _looks_like_key(block: OCRBlock) -> bool:
    """
    Heuristic: does this block look like a document field label?

    True if:
    - Ends with a colon
    - Short (< 40 chars) with colon inside
    - Short pure-text label (no digits, length < 30)
    """
    text = block.text.strip()
    if not text:
        return False
    if _KEY_COLON_RE.match(text):
        return True
    if ":" in text and len(text) <= 40:
        return True
    if _KEY_LABEL_RE.match(text) and len(text) <= 30:
        return True
    return False


def _find_nearest_value(
    key_block: OCRBlock,
    all_blocks: list[OCRBlock],
    skip_indices: set[int],
) -> OCRBlock | None:
    """
    Find the nearest block to the right or below key_block.
    Skips blocks already used as values.
    """
    key_bbox = key_block.bbox
    best_score = 0.0
    best_block = None

    for i, block in enumerate(all_blocks):
        if block is key_block or i in skip_indices:
            continue
        if not block.text.strip():
            continue

        b = block.bbox
        score = 0.0

        # Right
        x_gap = b[0] - key_bbox[2]
        if 0 <= x_gap <= RIGHT_MAX_X_GAP:
            if _y_overlap_ratio(key_bbox, b) >= RIGHT_MIN_Y_OVERLAP:
                score = _proximity_score(key_bbox, b, "right")

        # Below
        if score == 0.0:
            y_gap = b[1] - key_bbox[3]
            if 0 <= y_gap <= BELOW_MAX_Y_GAP:
                if _x_overlap_ratio(key_bbox, b) >= BELOW_MIN_X_OVERLAP:
                    score = _proximity_score(key_bbox, b, "below")

        if score > best_score:
            best_score = score
            best_block = block

    return best_block
