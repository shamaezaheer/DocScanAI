import re
import unicodedata


def normalize(text: str) -> str:
    """
    Normalize a dictionary key for storage and lookup.

    Steps:
    1. Unicode NFKC normalization (handles full-width chars, ligatures, etc.)
    2. Lowercase
    3. Strip leading/trailing whitespace
    4. Collapse internal whitespace
    5. Strip trailing punctuation (colons, periods common in document labels)
    """
    if not text:
        return ""

    # Unicode NFKC normalization
    text = unicodedata.normalize("NFKC", text)

    # Lowercase
    text = text.lower()

    # Strip trailing punctuation common in document labels (e.g. "Invoice No:")
    text = text.rstrip(":-./ ")

    # Collapse internal whitespace
    text = re.sub(r"\s+", " ", text)

    # Strip surrounding whitespace
    text = text.strip()

    return text


def detect_language(text: str) -> str:
    """
    Detect the primary script of a text string.
    Returns ISO 639-1 language code based on Unicode block analysis.

    Bengali: U+0980–U+09FF
    Devanagari: U+0900–U+097F
    Arabic: U+0600–U+06FF
    Latin: basic ASCII letters
    """
    if not text:
        return "en"

    bengali_count = sum(1 for c in text if "\u0980" <= c <= "\u09ff")
    devanagari_count = sum(1 for c in text if "\u0900" <= c <= "\u097f")
    arabic_count = sum(1 for c in text if "\u0600" <= c <= "\u06ff")
    latin_count = sum(1 for c in text if c.isascii() and c.isalpha())

    counts = {
        "bn": bengali_count,
        "hi": devanagari_count,
        "ar": arabic_count,
        "en": latin_count,
    }

    detected = max(counts, key=lambda k: counts[k])

    # Default to "en" if no script characters found
    if counts[detected] == 0:
        return "en"

    return detected
