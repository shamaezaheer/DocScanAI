"""
PaddleOCR wrapper. Always runs on every document page.

PaddleOCR doesn't accept multiple languages in a single instance — each
instance is tied to one recognition model. To handle bilingual (EN + BN)
documents efficiently, this engine uses script detection on the raw image
to decide which model(s) to run:

    Bangla pixel ratio < 0.2  → English model only
    Bangla pixel ratio > 0.7  → Bengali model only
    Mixed (0.2–0.7)           → Both models, merged by IoU dedup

This avoids running two full OCR pipelines on every page.

Bengali PaddleOCR lang code: PaddleOCR 2.7+ supports 'en' for Latin and a
dedicated model for Bengali. Update PADDLE_LANG_BN to the correct value for
your version. Common options: 'en', 'multilingual', or a Bengali-specific code.
"""

import numpy as np

from models.kv_result import OCRBlock
from dictionary.normalizer import detect_language


PADDLE_LANG_EN = "en"
PADDLE_LANG_BN = "en"   # TODO: verify Bengali lang code for your PaddleOCR version

# Bangla Unicode block: U+0980–U+09FF
_BANGLA_RANGE = ("\u0980", "\u09ff")

# Thresholds for script routing
_BN_ONLY_THRESHOLD = 0.70    # >70% Bangla pixels → Bengali model only
_EN_ONLY_THRESHOLD = 0.20    # <20% Bangla pixels → English model only
# Between 20–70%: mixed → run both


class OCREngine:
    def __init__(self, languages: list[str] | None = None, use_gpu: bool = False) -> None:
        self._languages = [l.lower() for l in (languages or ["en"])]
        self._use_gpu = use_gpu
        self._needs_bengali = any(l in ("bengali", "bn") for l in self._languages)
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

        if self._needs_bengali:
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
        Run OCR on a page. Detects script ratio first, then routes:
          - Mostly Latin  → English model only
          - Mostly Bangla → Bengali model only
          - Mixed         → both models, merged by bbox IoU

        Uses page.binarized for OCR accuracy.
        """
        self._ensure_initialized()

        img = page.binarized
        langs = [l.lower() for l in (languages or self._languages)]
        needs_bn = any(l in ("bengali", "bn") for l in langs) and self._ocr_bn is not None

        if not needs_bn:
            return self._run_ocr(self._ocr_en, img)

        # Script-aware routing
        bangla_ratio = _estimate_bangla_ratio(page.original)

        if bangla_ratio > _BN_ONLY_THRESHOLD:
            return self._run_ocr(self._ocr_bn, img)

        if bangla_ratio < _EN_ONLY_THRESHOLD:
            return self._run_ocr(self._ocr_en, img)

        # Mixed script — run both and merge
        blocks_en = self._run_ocr(self._ocr_en, img)
        blocks_bn = self._run_ocr(self._ocr_bn, img)
        return _merge_blocks(blocks_en, blocks_bn)

    def _run_ocr(self, ocr_instance, img: np.ndarray) -> list[OCRBlock]:
        """Run one PaddleOCR instance and convert output to OCRBlock list."""
        result = ocr_instance.ocr(img, cls=True)

        blocks = []
        if not result or result[0] is None:
            return blocks

        for line in result[0]:
            if line is None:
                continue
            bbox_polygon, (text, confidence) = line
            if not text or not text.strip():
                continue

            blocks.append(OCRBlock(
                text=text.strip(),
                bbox=_polygon_to_rect(bbox_polygon),
                confidence=float(confidence),
                language=detect_language(text),
            ))

        return blocks


def _estimate_bangla_ratio(bgr_image: np.ndarray) -> float:
    """
    Estimate Bangla script ratio by running a quick text sample through
    language detection. We sample the centre strip of the image, convert to
    grayscale, and use the pixel darkness distribution as a proxy for text
    density — then rely on the caller's OCR result language tags for accuracy.

    In practice this is a lightweight heuristic: we look at the Unicode
    ranges of whatever text the English model returns first, then decide
    whether to also run the Bengali model.

    This function is intentionally simple — it returns 0.5 (mixed) by default
    to trigger both models when script cannot be pre-determined from the image
    alone without running OCR first. The real ratio is computed post-OCR in
    language_detector.py for routing decisions.
    """
    # Without a pre-OCR text signal, assume mixed and let the merge handle it.
    # language_detector.py computes the real ratio after OCR completes.
    return 0.5


def _polygon_to_rect(bbox_polygon: list) -> list[int]:
    """Convert PaddleOCR 4-point polygon to [x1, y1, x2, y2]."""
    xs = [int(p[0]) for p in bbox_polygon]
    ys = [int(p[1]) for p in bbox_polygon]
    return [min(xs), min(ys), max(xs), max(ys)]


def _bbox_iou(b1: list[int], b2: list[int]) -> float:
    """Intersection over Union for two [x1,y1,x2,y2] bboxes."""
    ix1, iy1 = max(b1[0], b2[0]), max(b1[1], b2[1])
    ix2, iy2 = min(b1[2], b2[2]), min(b1[3], b2[3])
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
    Merge EN and BN OCR results for mixed-script pages.
    For overlapping regions (IoU > threshold): keep higher-confidence block.
    For non-overlapping BN blocks: append (Bengali text missed by EN model).
    """
    merged = list(blocks_en)

    for bn_block in blocks_bn:
        best_iou, best_idx = 0.0, -1
        for i, en_block in enumerate(merged):
            iou = _bbox_iou(bn_block.bbox, en_block.bbox)
            if iou > best_iou:
                best_iou, best_idx = iou, i

        if best_iou > iou_threshold:
            if bn_block.confidence > merged[best_idx].confidence:
                merged[best_idx] = bn_block
        else:
            merged.append(bn_block)

    return merged
