"""
Document ingestion and preprocessing.

Accepts image or PDF files, returns clean page images ready for OCR and VLM.
Each PageImage carries both the original color image (for VLM) and a
binarized grayscale image (for OCR).
"""

import os
from pathlib import Path
from typing import NamedTuple

import cv2
import numpy as np
from PIL import Image


class PageImage(NamedTuple):
    """A single document page in two representations."""
    original: np.ndarray    # BGR color — fed to VLM
    binarized: np.ndarray   # grayscale, denoised, binarized — fed to OCR


def normalize(file_path: str) -> list[PageImage]:
    """
    Accept an image or PDF file path. Return a list of clean PageImage objects,
    one per page.

    Steps per page:
    1. Load as BGR (PDF pages converted via pdf2image)
    2. Deskew using minAreaRect on thresholded pixel coords
    3. Denoise with bilateralFilter
    4. Adaptive binarization for OCR copy
    5. Return both original (color) and binarized
    """
    path = Path(file_path)
    if not path.exists():
        raise FileNotFoundError(f"File not found: {file_path}")

    suffix = path.suffix.lower()

    if suffix == ".pdf":
        raw_pages = _load_pdf(file_path)
    elif suffix in (".jpg", ".jpeg", ".png", ".tiff", ".tif", ".bmp", ".webp"):
        raw_pages = _load_image(file_path)
    else:
        raise ValueError(f"Unsupported file type: {suffix}")

    return [_process_page(page) for page in raw_pages]


def _load_pdf(file_path: str) -> list[np.ndarray]:
    """Convert PDF pages to BGR numpy arrays using pdf2image + poppler."""
    try:
        from pdf2image import convert_from_path
    except ImportError:
        raise RuntimeError(
            "pdf2image is required for PDF support. "
            "Install with: pip install pdf2image\n"
            "Also requires system dependency: apt-get install -y poppler-utils"
        )

    pil_pages = convert_from_path(file_path, dpi=200)
    return [cv2.cvtColor(np.array(page), cv2.COLOR_RGB2BGR) for page in pil_pages]


def _load_image(file_path: str) -> list[np.ndarray]:
    """Load a single image file as BGR numpy array."""
    img = cv2.imread(file_path)
    if img is None:
        # Fallback to PIL for formats OpenCV may not handle (e.g. WebP on some builds)
        pil_img = Image.open(file_path).convert("RGB")
        img = cv2.cvtColor(np.array(pil_img), cv2.COLOR_RGB2BGR)
    return [img]


def _process_page(bgr: np.ndarray) -> PageImage:
    """Deskew, denoise, and binarize a single page image."""
    deskewed = _deskew(bgr)
    gray = cv2.cvtColor(deskewed, cv2.COLOR_BGR2GRAY)
    binarized = _binarize(gray)
    return PageImage(original=deskewed, binarized=binarized)


def _deskew(image: np.ndarray) -> np.ndarray:
    """
    Detect and correct document skew using minAreaRect on text pixel coords.
    Only corrects if skew > 0.5 degrees to avoid unnecessary rotation artifacts.
    """
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY) if len(image.shape) == 3 else image

    # Invert so text pixels are white on black
    _, thresh = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)

    coords = np.column_stack(np.where(thresh > 0))
    if len(coords) < 10:
        return image  # not enough content to estimate skew

    angle = cv2.minAreaRect(coords)[-1]

    # minAreaRect returns angles in [-90, 0); normalize to rotation degrees
    if angle < -45:
        angle = -(90 + angle)
    else:
        angle = -angle

    if abs(angle) < 0.5:
        return image  # negligible skew — skip rotation

    (h, w) = image.shape[:2]
    M = cv2.getRotationMatrix2D((w // 2, h // 2), angle, 1.0)
    return cv2.warpAffine(
        image, M, (w, h),
        flags=cv2.INTER_CUBIC,
        borderMode=cv2.BORDER_REPLICATE,
    )


def _binarize(gray: np.ndarray) -> np.ndarray:
    """
    Denoise with bilateralFilter then apply adaptive Gaussian thresholding.
    Returns a binary image suitable for OCR.
    """
    denoised = cv2.bilateralFilter(gray, d=9, sigmaColor=75, sigmaSpace=75)
    return cv2.adaptiveThreshold(
        denoised,
        maxValue=255,
        adaptiveMethod=cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
        thresholdType=cv2.THRESH_BINARY,
        blockSize=11,
        C=2,
    )
