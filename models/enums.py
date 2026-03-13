from enum import Enum


class PlanType(str, Enum):
    free = "free"
    growth = "growth"
    enterprise = "enterprise"


class ScanStatus(str, Enum):
    pending = "pending"
    processing = "processing"
    complete = "complete"
    failed = "failed"


class ExtractionPath(str, Enum):
    vlm_primary = "vlm_primary"
    ocr_fallback = "ocr_fallback"
    dictionary_only = "dictionary_only"


class ExtractionSource(str, Enum):
    dictionary = "dictionary"
    qwen_vlm = "qwen_vlm"
    paddleocr_spatial = "paddleocr_spatial"
    human_correction = "human_correction"


class SemanticCategory(str, Enum):
    identifier = "identifier"
    date = "date"
    amount = "amount"
    total = "total"
    tax = "tax"
    party_name = "party_name"
    address = "address"
    item_desc = "item_desc"
    quantity = "quantity"
    unit_price = "unit_price"
    contact = "contact"
    reference = "reference"
    status = "status"
    signature = "signature"
    vehicle = "vehicle"
    material = "material"
    site = "site"
    other = "other"


class CorrectionAction(str, Enum):
    fix_value = "fix_value"
    fix_key = "fix_key"
    add = "add"
    remove = "remove"
