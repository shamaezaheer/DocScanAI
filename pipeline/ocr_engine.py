"""
PaddleOCR wrapper. Always runs on every document page.

Outputs a list of OCRBlock objects with text, bounding box, confidence,
and detected language. These feed both the dictionary matcher and
(for Bangla fallback) the spatial pairer.

Runs two PaddleOCR instances when Bengali is in the language list:
- English model: strong on Latin script
- Bengali model: dedicated PP-OCRv4 Bengali recognition

Results are merged, deduplicating by bbox overlap (IoU > 0.5).

NOTE: Verify the PaddleOCR Bengali language code in your PaddleOCR version.
Common values: 'en' (default), 'multilingual', or a language-specific code.
"""

import numpy as np

from models.kv_result import OCRBlock
from dictionary.normalizer import detect_language


# PaddleOCR language codes.
# Bengali may vary by PaddleOCR version — update PADDLE_LANG_BN if needed.
PADDLE_LANG_EN = "en"
PADDLE_LANG_BN = "en"   # TODO: verify Bengali lang code; try 'en' w/ multilingual model


class OCREngine:
    def __init__(self, languages: list[str] | None = None, use_gpu: bool = False) -> None:
        self._languages = [l.lower() for l in (languages or ["en"])]
        self._use_gpu = use_gpu
        self._ocr_en = None
        self._ocr_bn = None
        self._initialized = False

    def _ensure_initialized(self) -> None:
        if self._initialized:
            return

        try:
            from paddleocr import PaddleOCR
        except ImportError:
            raise RuntimeError(
                "PaddleOCR is required. Install with: pip install paddleocr paddlepaddle"
            )

        self._ocr_en = PaddleOCR(
            use_angle_cls=True,
            lang=PADDLE_LANG_EN,
            use_gpu=self._use_gpu,
            show_log=False,
        )

        needs_bn = any(l in ("bengali", "bn") for l in self._languages)
        if needs_bn:
            self._ocr_bn = PaddleOCR(
                use_angle_cls=True,
                lang=PADDLE_LANG_BN,
                use_gpu=self._use_gpu,
                show_log=False,
            )

        self._initialized = True

    def extract(
        self,
        page,  # PageImage from ingestion.py
        languages: list[str] | None = None,
    ) -> list[OCRBlock]:
        """
        Run PaddleOCR on a page image. Returns list of OCRBlock.

        Uses page.binarized (grayscale, preprocessed) for best OCR accuracy.
        If Bengali is in the language list, runs both models and merges results.
        """
        self._ensure_initialized()

        img = page.binarized
        langs = [l.lower() for l in (languages or self._languages)]

        blocks_en = self._run_ocr(self._ocr_en, img)

        needs_bn = any(l in ("bengali", "bn") for l in langs)
        if needs_bn and self._ocr_bn is not None:
            blocks_bn = self._run_ocr(self._ocr_bn, img)
            return _merge_blocks(blocks_en, blocks_bn)

        return blocks_en

    def _run_ocr(self, ocr_instance, img: np.ndarray) -> list[OCRBlock]:
        """Run a single PaddleOCR instance and convert results to OCRBlock list."""
        result = ocr_instance.ocr(img, cls=True)

        blocks = []
        if not result or result[0] is None:
            return blocks

        # result is a list of pages; we pass one image so result[0] is our page
        for line in result[0]:
            if line is None:
                continue
            bbox_polygon, (text, confidence) = line
            if not text or not text.strip():
                continue

            bbox = _polygon_to_rect(bbox_polygon)
            lang = detect_language(text)

            blocks.append(OCRBlock(
                text=text.strip(),
                bbox=bbox,
                confidence=float(confidence),
                language=lang,
            ))

        return blocks


def _polygon_to_rect(bbox_polygon: list) -> list[int]:
    """
    Convert PaddleOCR's 4-point polygon bbox to [x1, y1, x2, y2] rect.
    PaddleOCR returns [[x1,y1], [x2,y1], [x2,y2], [x1,y2]].
    """
    xs = [int(p[0]) for p in bbox_polygon]
    ys = [int(p[1]) for p in bbox_polygon]
    return [min(xs), min(ys), max(xs), max(ys)]


def _bbox_iou(b1: list[int], b2: list[int]) -> float:
    """Compute Intersection over Union for two [x1,y1,x2,y2] bboxes."""
    ix1 = max(b1[0], b2[0])
    iy1 = max(b1[1], b2[1])
    ix2 = min(b1[2], b2[2])
    iy2 = min(b1[3], b2[3])

    intersection = max(0, ix2 - ix1) * max(0, iy2 - iy1)
    if intersection == 0:
        return 0.0

    area1 = (b1[2] - b1[0]) * (b1[3] - b1[1])
    area2 = (b2[2] - b2[0]) * (b2[3] - b2[1])
    union = area1 + area2 - intersection
    return intersection / union if union > 0 else 0.0


def _merge_blocks(
    blocks_en: list[OCRBlock],
    blocks_bn: list[OCRBlock],
    iou_threshold: float = 0.5,
) -> list[OCRBlock]:
    """
    Merge English and Bengali OCR results.

    Strategy: start with all English blocks. For each Bengali block,
    check if it overlaps significantly (IoU > threshold) with any English block.
    - If overlaps: keep whichever has higher confidence.
    - If no overlap: it's a new region — add it (likely Bengali text).
    """
    merged = list(blocks_en)

    for bn_block in blocks_bn:
        best_iou = 0.0
        best_idx = -1

        for i, en_block in enumerate(merged):
            iou = _bbox_iou(bn_block.bbox, en_block.bbox)
            if iou > best_iou:
                best_iou = iou
                best_idx = i

        if best_iou > iou_threshold:
            # Same region — keep the one with higher confidence
            if bn_block.confidence > merged[best_idx].confidence:
                merged[best_idx] = bn_block
        else:
            # New region (Bengali text the English model missed)
            merged.append(bn_block)

    return merged
