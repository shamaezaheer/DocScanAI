# CLAUDE.md — DocScan AI v2

## Project Overview

DocScan AI is a universal document intelligence API that extracts key-value pairs from any business document (invoices, receipts, challans, gate passes, work orders) and returns structured JSON for ERP ingestion. It serves any company's documents, not just internal ones — this is a multi-tenant SaaS product.

### Core Innovation

A **shared semantic dictionary** sits in front of all model inference. Known key text (e.g., "Invoice No," "চালান নং," "মোট") is matched instantly to semantic categories and paired with adjacent values using spatial rules — zero model calls, sub-millisecond. The dictionary grows from every scan across all tenants, creating a network effect where customer #100 gets dramatically better day-one accuracy than customer #1.

### Architecture Summary

The system uses a hybrid VLM approach:
- **Primary model**: Qwen3.5-0.8B (0.9B param vision-language model) — sees document images directly, extracts KV pairs as JSON
- **Text extraction layer**: PaddleOCR — always runs to feed the dictionary and provide Bangla fallback
- **Dictionary**: PostgreSQL-backed shared semantic dictionary with fuzzy matching
- **Routing logic**: Dictionary intercepts known keys first → unmatched blocks go to Qwen3.5 VLM (primary) or PaddleOCR spatial pairing (Bangla fallback)

### Tech Stack

- **Language**: Python 3.11+
- **API Framework**: FastAPI with async support
- **VLM**: Qwen3.5-0.8B via vLLM or HuggingFace Transformers
- **OCR**: PaddleOCR (en + bengali models)
- **Database**: PostgreSQL 16 with SQLAlchemy 2.0 ORM
- **Migrations**: Alembic
- **Task Queue**: Celery + Redis
- **Validation**: Pydantic v2
- **Image Processing**: OpenCV, Pillow, pdf2image
- **Containerization**: Docker + docker-compose

---

## Project Structure

```
docscan-ai/
├── app/                          # FastAPI application
│   ├── main.py                   # App factory, middleware, CORS, lifespan
│   ├── config.py                 # Settings via pydantic-settings, env vars
│   ├── auth.py                   # API key validation, tenant resolution
│   └── routers/
│       ├── scan.py               # POST /v1/scan, GET /v1/scan/{scan_id}
│       ├── corrections.py        # PUT /v1/scan/{scan_id}/corrections
│       ├── tenants.py            # POST /v1/tenants
│       └── dictionary.py         # GET /v1/dictionary/stats
│
├── pipeline/                     # Core extraction engine
│   ├── orchestrator.py           # Runs full pipeline, routes stages
│   ├── ingestion.py              # Normalize, deskew, binarize, PDF split
│   ├── ocr_engine.py             # PaddleOCR wrapper, dual-language
│   ├── vlm_engine.py             # Qwen3.5-0.8B image→JSON extraction
│   ├── dictionary_matcher.py     # Shared dict lookup + fuzzy matching
│   ├── spatial_pairer.py         # Coordinate-based KV pairing for dict hits
│   ├── language_detector.py      # Script detection → extraction path routing
│   ├── validator.py              # Pydantic validation, confidence scoring, merge
│   └── learner.py                # Corrections → dictionary updates
│
├── dictionary/                   # Shared knowledge network
│   ├── store.py                  # PostgreSQL CRUD for dictionary entries
│   ├── normalizer.py             # Unicode normalization, case folding, trim
│   ├── fuzzy.py                  # Levenshtein distance + phonetic matching
│   ├── seed_en.json              # 300 common English business key terms
│   └── seed_bn.json              # 200 common Bangla business key terms
│
├── models/                       # SQLAlchemy ORM + Pydantic schemas
│   ├── db.py                     # Engine, async session factory, Base
│   ├── tenant.py                 # Tenant ORM model + API schemas
│   ├── scan.py                   # Scan ORM model + API schemas
│   ├── kv_result.py              # KVResult ORM model + API schemas
│   ├── dictionary_entry.py       # DictionaryEntry ORM model + API schemas
│   └── correction.py             # Correction ORM model + API schemas
│
├── prompts/                      # VLM prompt templates
│   ├── universal_kv.txt          # Main extraction prompt
│   ├── table_extract.txt         # Table-specific structured extraction
│   └── low_confidence.txt        # Disambiguation for edge cases
│
├── workers/                      # Async task processing
│   ├── celery_app.py             # Celery configuration
│   ├── scan_task.py              # Async scan processing task
│   └── dict_optimize.py          # Nightly dictionary maintenance
│
├── tests/
│   ├── test_vlm_engine.py
│   ├── test_dictionary.py
│   ├── test_spatial.py
│   ├── test_pipeline_e2e.py
│   └── fixtures/                 # Sample documents (EN, BN, mixed)
│
├── migrations/                   # Alembic migrations
│   ├── env.py
│   └── versions/
│
├── docker-compose.yml            # app + postgres + redis + vllm
├── Dockerfile
├── pyproject.toml
├── requirements.txt
├── .env.example
├── README.md
└── CLAUDE.md                     # This file
```

---

## Database Schema

### Enums

```python
# models/enums.py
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
```

### Tables

**tenants**
| Column | Type | Notes |
|--------|------|-------|
| id | UUID PK | Default uuid4 |
| name | VARCHAR(255) | NOT NULL |
| api_key_hash | VARCHAR(255) | NOT NULL, UNIQUE |
| primary_languages | JSONB | e.g. ["bn", "en"] |
| industry | VARCHAR(100) | Optional |
| plan | ENUM(PlanType) | Default "free" |
| model_config | JSONB | {"primary": "qwen3.5-0.8b", "fallback": "paddleocr-bn"} |
| monthly_scans | INT | Default 0, reset monthly |
| created_at | TIMESTAMP | Default now() |

**scans**
| Column | Type | Notes |
|--------|------|-------|
| id | UUID PK | Default uuid4 |
| tenant_id | UUID FK → tenants.id | NOT NULL |
| file_hash | VARCHAR(64) | SHA-256 of uploaded file |
| file_url | VARCHAR(500) | S3/local path to stored file |
| status | ENUM(ScanStatus) | Default "pending" |
| extraction_path | ENUM(ExtractionPath) | Set after routing decision |
| page_count | INT | |
| processing_ms | INT | Total pipeline time |
| model_used | VARCHAR(50) | e.g. "qwen3.5-0.8b" |
| created_at | TIMESTAMP | Default now() |

**kv_results**
| Column | Type | Notes |
|--------|------|-------|
| id | UUID PK | Default uuid4 |
| scan_id | UUID FK → scans.id | NOT NULL |
| page_num | INT | 1-indexed |
| key_text | VARCHAR(500) | Raw key text from document |
| value_text | TEXT | Extracted value |
| semantic_category | ENUM(SemanticCategory) | |
| confidence | FLOAT | 0.0 to 1.0 composite score |
| source | ENUM(ExtractionSource) | Which layer extracted this |
| bbox | JSONB | {"key": [x1,y1,x2,y2], "value": [x1,y1,x2,y2]} |
| was_corrected | BOOLEAN | Default false |

**semantic_dictionary** (SHARED — not tenant-scoped)
| Column | Type | Notes |
|--------|------|-------|
| id | UUID PK | Default uuid4 |
| key_normalized | VARCHAR(500) | Lowercased, unicode-normalized, trimmed |
| key_original | VARCHAR(500) | Original casing/script |
| language | VARCHAR(10) | ISO 639-1: "en", "bn", "de", etc. |
| semantic_category | ENUM(SemanticCategory) | |
| confidence | FLOAT | 0.0 to 1.0, increases with confirmations |
| frequency | INT | Total times seen across all tenants |
| contributor_count | INT | Number of distinct tenants that confirmed |
| last_seen | TIMESTAMP | |
| UNIQUE(key_normalized, language) | | Prevent duplicates |

**corrections**
| Column | Type | Notes |
|--------|------|-------|
| id | UUID PK | Default uuid4 |
| kv_result_id | UUID FK → kv_results.id | NOT NULL |
| tenant_id | UUID FK → tenants.id | NOT NULL |
| action | ENUM(CorrectionAction) | |
| old_value | TEXT | |
| new_value | TEXT | |
| new_semantic | ENUM(SemanticCategory) | NULLABLE |
| created_at | TIMESTAMP | Default now() |

---

## API Endpoints

### POST /v1/scan
Upload a document and extract key-value pairs.

- **Auth**: API key in `X-API-Key` header → resolve tenant
- **Input**: multipart/form-data with `file` (image/PDF), optional `language_hint`, optional `callback_url`, optional `extraction_mode` ("auto" | "vlm_only" | "ocr_only")
- **Processing**: Async via Celery. Return 202 immediately with `scan_id`
- **Response**: `{ scan_id, status: "processing", estimated_ms }`

### GET /v1/scan/{scan_id}
Retrieve extraction results.

- **Auth**: API key, must belong to same tenant
- **Response**: Full result with `kv_pairs[]`, `tables[]`, `stats{}`, `review_needed`
- Each KV pair includes: `key`, `value`, `semantic`, `confidence`, `source`, `bbox`
- `stats` includes: `dict_hits`, `vlm_extractions`, `ocr_fallback`, `total_pairs`, `processing_ms`, `model_used`

### PUT /v1/scan/{scan_id}/corrections
Submit human corrections. Each correction triggers dictionary learning.

- **Input**: `{ corrections: [{ key, value, semantic, action }] }`
- **Side effects**:
  - `action: "fix_value"` → update kv_result, mark `was_corrected = true`
  - `action: "fix_key"` → update kv_result + add/update dictionary entry
  - `action: "add"` → insert new kv_result + dictionary entry
  - `action: "remove"` → soft-delete kv_result
  - All actions with key changes update `semantic_dictionary`: increment frequency, adjust confidence, add new entry if unseen

### GET /v1/dictionary/stats
Return dictionary health metrics.

- **Response**: `{ total_entries, languages: {}, categories: {}, dict_hit_rate_30d, vlm_call_rate_30d, ocr_fallback_rate_30d, avg_confidence }`

### POST /v1/tenants
Register a new tenant.

- **Input**: `{ name, primary_languages, industry, plan }`
- **Response**: `{ tenant_id, api_key, model_config }`
- Generate API key, hash and store. Return plaintext key once only.

---

## Pipeline Logic (orchestrator.py)

This is the most critical file. The orchestrator runs the full extraction pipeline:

```
async def process_scan(scan_id: UUID, file_path: str, tenant: Tenant) -> ScanResult:

    # STAGE 1: Ingest + Preprocess
    pages = ingestion.normalize(file_path)
    # Returns: list of clean, deskewed page images

    # STAGE 1b: OCR text extraction (always runs — feeds dictionary)
    ocr_blocks = []
    for page in pages:
        blocks = ocr_engine.extract(page, languages=tenant.primary_languages)
        ocr_blocks.append(blocks)
    # Each block: { text, bbox: [x1,y1,x2,y2], confidence, language }

    # STAGE 2: Dictionary intercept
    dict_pairs = []
    unmatched_blocks = []
    for page_blocks in ocr_blocks:
        matched, unmatched = dictionary_matcher.match(page_blocks)
        # matched: blocks where key_text matched dictionary → spatial_pairer finds value
        for m in matched:
            kv = spatial_pairer.pair(m, page_blocks)
            if kv:
                dict_pairs.append(kv)
            else:
                unmatched.append(m.block)
        unmatched_blocks.append(unmatched)

    # STAGE 3: Route unmatched blocks
    extraction_path = language_detector.decide(ocr_blocks, dict_coverage=len(dict_pairs))
    # Returns: "vlm_primary" or "ocr_fallback"
    # Decision: if >70% Bangla AND dict coverage <50% → ocr_fallback, else vlm_primary

    model_pairs = []
    if extraction_path == "vlm_primary":
        # Send document IMAGE (not text) to Qwen3.5-0.8B
        for i, page in enumerate(pages):
            if unmatched_blocks[i]:  # Only if there are unmatched blocks
                vlm_result = await vlm_engine.extract(page, hint_blocks=unmatched_blocks[i])
                model_pairs.extend(vlm_result)
    else:
        # PaddleOCR spatial pairing fallback
        for page_blocks in unmatched_blocks:
            spatial_result = spatial_pairer.extract_all(page_blocks)
            model_pairs.extend(spatial_result)

    # STAGE 4: Merge + Validate
    all_pairs = validator.merge(dict_pairs, model_pairs)
    # Deduplicates, prefers dict results for overlapping keys
    # Validates types, normalizes dates/currency formats
    # Computes composite confidence scores
    # Flags pairs with confidence < 0.7

    # STAGE 5: Learn
    learner.update_dictionary(model_pairs)
    # New key→category mappings from VLM are added to shared dictionary
    # Existing entries get frequency incremented

    return ScanResult(kv_pairs=all_pairs, extraction_path=extraction_path)
```

---

## Key Component Specifications

### ingestion.py

```python
def normalize(file_path: str) -> list[np.ndarray]:
    """
    Accept image or PDF. Return list of clean page images.

    Steps:
    1. If PDF → pdf2image.convert_from_path() to get page images
    2. For each page:
       a. Convert to grayscale
       b. Deskew using cv2.minAreaRect on contours (Hough transform)
       c. Denoise with cv2.bilateralFilter(d=9, sigmaColor=75, sigmaSpace=75)
       d. Adaptive binarization: cv2.adaptiveThreshold(ADAPTIVE_THRESH_GAUSSIAN_C)
       e. Return both binarized (for OCR) and original color (for VLM)
    """
```

### ocr_engine.py

```python
class OCREngine:
    """
    PaddleOCR wrapper. Always runs on every document to extract text blocks.

    Init: Load PaddleOCR with both 'en' and 'bengali' recognition models.
    Use PP-OCRv4 for best accuracy.

    extract(page_image, languages) -> list[OCRBlock]:
        Run PaddleOCR detection + recognition.
        Return list of OCRBlock(text, bbox, confidence, detected_language).

    Important: bbox format is [x1, y1, x2, y2] (top-left, bottom-right).
    Confidence is PaddleOCR's raw confidence float.
    """
```

### vlm_engine.py

```python
class VLMEngine:
    """
    Qwen3.5-0.8B vision-language model for document understanding.

    Init: Load model via vLLM or HuggingFace Transformers.
    If vLLM: serve as local OpenAI-compatible endpoint.
    If Transformers: load directly with torch, use bfloat16.

    Model: Qwen/Qwen3.5-0.8B
    Context: 262,144 tokens (more than enough for any document)
    VRAM: ~2GB in bf16, runs on CPU if needed (slower but viable)

    extract(page_image, hint_blocks=None) -> list[KVPair]:
        Send the document IMAGE directly to the model.
        Prompt loaded from prompts/universal_kv.txt.
        If hint_blocks provided, include them in prompt as context
        to help the model focus on unmatched regions.

        Parse JSON response. Each item: {key, value, semantic_category}

    Serving options (in order of preference):
    1. vLLM local server (best throughput):
       vllm serve Qwen/Qwen3.5-0.8B --port 8100 --max-model-len 8192
    2. SGLang (alternative):
       python -m sglang.launch_server --model-path Qwen/Qwen3.5-0.8B --port 8100
    3. HuggingFace Transformers (simplest, lowest throughput):
       Direct model.generate() calls

    Use non-thinking mode for extraction (faster, sufficient for KV tasks).
    Sampling: temperature=0.7, top_p=0.8, top_k=20, presence_penalty=1.5
    """
```

### dictionary_matcher.py

```python
class DictionaryMatcher:
    """
    Looks up OCR text blocks against the shared semantic dictionary.

    match(blocks: list[OCRBlock]) -> tuple[list[MatchedBlock], list[OCRBlock]]:
        For each block:
        1. Normalize text (lowercase, unicode NFKC, strip whitespace/punctuation)
        2. Exact match against semantic_dictionary.key_normalized
        3. If no exact match: fuzzy match (Levenshtein distance <= 2 AND ratio >= 0.85)
        4. If match found AND dictionary confidence >= 0.8:
           → MatchedBlock(block, dict_entry) → goes to spatial_pairer
        5. If no match or low confidence:
           → unmatched → goes to VLM or OCR fallback

    Cache hot dictionary entries in memory (refresh every 5 min).
    Use PostgreSQL trigram index (pg_trgm) for fast fuzzy lookups.
    """
```

### spatial_pairer.py

```python
class SpatialPairer:
    """
    Pairs a key block with its corresponding value block using spatial rules.

    pair(matched: MatchedBlock, all_blocks: list[OCRBlock]) -> KVPair | None:
        Given a key block with known semantic category, find the value:
        1. Look RIGHT: find nearest block to the right within same vertical band
           (y-overlap >= 50%, x-gap < 200px)
        2. Look BELOW: find nearest block directly below
           (x-overlap >= 30%, y-gap < 50px)
        3. For table cells: if key is in a header row, find the cell directly below
           in the same column (x-center alignment within 30px)
        4. Return best candidate by proximity score

    extract_all(blocks: list[OCRBlock]) -> list[KVPair]:
        Heuristic KV extraction for OCR fallback path.
        For every block that looks like a key (short text, ends with colon,
        or matches common key patterns), attempt spatial pairing.
        Key indicators: length < 30 chars, contains ':', ends with ':', 
        matches regex for common labels.
    """
```

### language_detector.py

```python
class LanguageDetector:
    """
    Determines extraction path based on script detection and dictionary coverage.

    decide(ocr_blocks, dict_coverage: int) -> ExtractionPath:
        1. Count Bangla vs Latin script characters across all blocks
           (Unicode ranges: Bengali 0x0980-0x09FF)
        2. Calculate bangla_ratio = bangla_chars / total_chars
        3. Calculate dict_coverage_ratio = dict_pairs / total_blocks

        Routing logic:
        - If dict_coverage_ratio > 0.8 → "dictionary_only" (skip models entirely)
        - If bangla_ratio > 0.7 AND dict_coverage_ratio < 0.5 → "ocr_fallback"
        - Else → "vlm_primary"

    This routing exists because Qwen3.5-0.8B's Bangla vision performance
    is unproven at this model size. PaddleOCR has a dedicated, validated
    Bengali model. As we gather data on VLM Bangla accuracy, we can
    adjust thresholds or remove the fallback entirely.
    """
```

### learner.py

```python
class Learner:
    """
    Updates the shared dictionary from model extractions and human corrections.

    update_dictionary(model_pairs: list[KVPair]):
        For each pair extracted by VLM or OCR:
        1. Normalize key text
        2. Check if (key_normalized, language) exists in dictionary
        3. If exists: increment frequency, update last_seen
        4. If new: insert with initial confidence = ocr_confidence * 0.8
           (conservative — model-only mappings start lower than human-confirmed)

    apply_correction(correction: Correction):
        1. Update the kv_result record
        2. If key was corrected or added:
           a. Upsert dictionary entry for the corrected key→semantic mapping
           b. Set confidence boost: existing_confidence + 0.05 (capped at 0.99)
           c. Increment contributor_count if this tenant hasn't confirmed before
        3. If key was removed:
           a. Decrement frequency (don't delete — other tenants may use it)
           b. If frequency drops to 0, soft-delete
    """
```

### validator.py

```python
class Validator:
    """
    Merges, deduplicates, validates, and scores extraction results.

    merge(dict_pairs, model_pairs) -> list[KVPair]:
        1. Combine all pairs
        2. Deduplicate: if same key_text appears from both dict and model,
           prefer dict result (higher reliability)
        3. For each pair, compute composite confidence:
           - Dictionary source: ocr_confidence * dict_entry_confidence
           - VLM source: vlm_reported_confidence * 0.9 (slight discount)
           - OCR spatial source: ocr_confidence * 0.7 (heuristic discount)
        4. Validate value formats:
           - Dates: attempt parsing with dateutil, normalize to ISO 8601
           - Amounts: extract numeric value, detect currency (৳, $, etc.)
           - Identifiers: basic format validation (non-empty, reasonable length)
        5. Flag pairs with confidence < 0.7 as review_needed
    """
```

---

## Prompt Templates

### prompts/universal_kv.txt

```
You are a document scanner. Extract ALL key-value pairs from this business document image.

For each pair, return:
- "key": the field label exactly as it appears in the document
- "value": the corresponding value
- "semantic": one of: identifier, date, amount, total, tax, party_name, address, item_desc, quantity, unit_price, contact, reference, status, vehicle, material, site, other

If the document contains a table, also extract it as a separate "table" object with "headers" and "rows".

Return ONLY valid JSON. No explanations. Format:
{
  "kv_pairs": [
    {"key": "...", "value": "...", "semantic": "..."}
  ],
  "tables": [
    {"headers": ["..."], "rows": [["..."]]}
  ]
}
```

### prompts/table_extract.txt

```
Extract the table from this document image. Return structured JSON with:
- "headers": array of column headers
- "rows": array of arrays, each inner array is one row's values
- "summary": any totals or subtotals found below/beside the table

Return ONLY valid JSON. No explanations.
```

### prompts/low_confidence.txt

```
I'm having trouble reading part of this document. Focus on the highlighted region and extract any key-value pairs you can identify. For each pair, indicate your confidence (high/medium/low).

Context from other extractions on this document:
{context}

Return ONLY valid JSON with: key, value, semantic, confidence_level
```

---

## Configuration (.env.example)

```bash
# App
APP_HOST=0.0.0.0
APP_PORT=8000
APP_ENV=development
APP_LOG_LEVEL=info

# Database
DATABASE_URL=postgresql+asyncpg://docscan:docscan@localhost:5432/docscan
DATABASE_POOL_SIZE=10

# Redis (Celery broker + result backend)
REDIS_URL=redis://localhost:6379/0

# VLM (Qwen3.5-0.8B)
VLM_BACKEND=vllm                    # vllm | transformers
VLM_MODEL=Qwen/Qwen3.5-0.8B
VLM_ENDPOINT=http://localhost:8100/v1  # if using vllm server
VLM_MAX_TOKENS=4096
VLM_TEMPERATURE=0.7

# OCR
OCR_LANGUAGES=en,bengali
OCR_USE_GPU=false
OCR_DET_MODEL=PP-OCRv4
OCR_REC_MODEL=PP-OCRv4

# Dictionary
DICT_CACHE_TTL_SECONDS=300           # 5 min in-memory cache refresh
DICT_MIN_CONFIDENCE=0.8              # minimum confidence for dictionary match
DICT_FUZZY_THRESHOLD=0.85            # minimum Levenshtein ratio for fuzzy match

# File storage
STORAGE_BACKEND=local                # local | s3
STORAGE_LOCAL_PATH=./uploads
STORAGE_S3_BUCKET=docscan-uploads
STORAGE_S3_REGION=ap-south-1

# Routing thresholds
BANGLA_RATIO_THRESHOLD=0.7           # above this → consider OCR fallback
DICT_COVERAGE_THRESHOLD=0.5          # below this + high Bangla → use OCR fallback
DICT_ONLY_THRESHOLD=0.8              # above this → skip models entirely
CONFIDENCE_REVIEW_THRESHOLD=0.7      # below this → flag for human review
```

---

## Docker Compose

```yaml
services:
  app:
    build: .
    ports:
      - "8000:8000"
    env_file: .env
    depends_on:
      - db
      - redis
      - vllm
    volumes:
      - ./uploads:/app/uploads

  vllm:
    image: vllm/vllm-openai:latest
    command: >
      --model Qwen/Qwen3.5-0.8B
      --port 8100
      --max-model-len 8192
      --dtype bfloat16
    ports:
      - "8100:8100"
    # Add GPU config if available:
    # deploy:
    #   resources:
    #     reservations:
    #       devices:
    #         - capabilities: [gpu]

  worker:
    build: .
    command: celery -A workers.celery_app worker --loglevel=info --concurrency=4
    env_file: .env
    depends_on:
      - db
      - redis
      - vllm

  db:
    image: postgres:16
    environment:
      POSTGRES_USER: docscan
      POSTGRES_PASSWORD: docscan
      POSTGRES_DB: docscan
    ports:
      - "5432:5432"
    volumes:
      - pgdata:/var/lib/postgresql/data

  redis:
    image: redis:7-alpine
    ports:
      - "6379:6379"

volumes:
  pgdata:
```

---

## Development Commands

```bash
# Setup
docker compose up -d db redis          # Start dependencies
pip install -r requirements.txt
alembic upgrade head                    # Run migrations
python -m dictionary.store seed         # Seed dictionary with EN/BN terms

# Run
uvicorn app.main:app --reload --port 8000

# Start VLM (choose one):
# Option A: vLLM server (recommended for production)
vllm serve Qwen/Qwen3.5-0.8B --port 8100 --max-model-len 8192
# Option B: Direct transformers (simpler, for development)
# Set VLM_BACKEND=transformers in .env — model loads in-process

# Start worker
celery -A workers.celery_app worker --loglevel=info

# Test
pytest tests/ -v
pytest tests/test_pipeline_e2e.py -v -k "test_invoice_en"

# Full stack
docker compose up
```

---

## Build Order

Build in this sequence — each step is independently testable:

1. **models/** — Define all SQLAlchemy ORM models and Pydantic schemas. Run `alembic revision --autogenerate` to create migration. Test: `alembic upgrade head` succeeds.

2. **dictionary/** — Implement store.py (CRUD), normalizer.py, fuzzy.py. Create seed_en.json and seed_bn.json. Test: seed the dictionary, query for "Invoice No" returns `identifier`.

3. **pipeline/ingestion.py** — Image normalization. Test: feed a skewed PDF, get back clean page images.

4. **pipeline/ocr_engine.py** — PaddleOCR wrapper. Test: feed a sample invoice image, get back text blocks with bboxes.

5. **pipeline/dictionary_matcher.py** — Wire OCR output to dictionary lookup. Test: OCR blocks from step 4 match known dictionary entries.

6. **pipeline/spatial_pairer.py** — Coordinate-based KV pairing. Test: given a matched "Invoice No" key block, find the adjacent value block.

7. **pipeline/vlm_engine.py** — Qwen3.5-0.8B integration. Test: send a document image, get back JSON with KV pairs.

8. **pipeline/language_detector.py** — Script detection and routing. Test: Bangla-heavy document routes to OCR fallback.

9. **pipeline/validator.py** — Merge, deduplicate, score. Test: combine dict and VLM results, get clean output.

10. **pipeline/orchestrator.py** — Wire everything together. Test: end-to-end scan of a sample invoice returns correct KV pairs.

11. **pipeline/learner.py** — Dictionary learning loop. Test: process a document, verify new entries added to dictionary.

12. **app/** — FastAPI routes, auth, Celery integration. Test: POST /v1/scan with a sample file, poll until complete.

13. **workers/** — Celery tasks. Test: scan processing works async.

14. **Docker** — Containerize everything. Test: `docker compose up` and hit the API.

---

## Important Design Decisions

### Why PaddleOCR always runs (even when VLM is primary)
PaddleOCR is cheap (CPU, fast). Its text blocks feed the dictionary matcher, which is the zero-cost extraction path. Even if the VLM handles all unmatched blocks, the dictionary needs OCR text to do its lookups. Think of OCR as the "indexing" step and VLM as the "understanding" step.

### Why dictionary before VLM
The dictionary lookup costs effectively nothing — it's a PostgreSQL query with an in-memory cache. Every dictionary hit is a VLM call saved. At steady state (10K+ documents processed), 90%+ of KV pairs are extracted via dictionary, making the VLM's per-document cost negligible.

### Why Qwen3.5-0.8B over Mistral 7B
8× smaller model, native vision (no OCR→text serialization needed), sufficient accuracy for structured extraction tasks, runs on CPU. The vision capability means it understands table layouts, handwritten text, and stamp positions directly from the image — information that's lost in text serialization.

### Why PaddleOCR Bangla fallback still exists
Qwen3.5-0.8B claims 201 language support but Bangla vision OCR performance at 0.8B scale is unproven. PaddleOCR has a dedicated, well-tested Bengali model. The fallback path is a safety net that can be removed once VLM Bangla accuracy is validated on real documents.

### Why shared dictionary is the moat
The dictionary creates a genuine network effect — every customer's documents make the product better for every other customer, without sharing any actual document content. By the time a competitor tries to replicate this, you'll have tens of thousands of validated key→category mappings across multiple languages that took months of real-world usage to build.

---

## Coding Conventions

- **Async everywhere**: Use `async def` for all route handlers and database operations. SQLAlchemy 2.0 async sessions.
- **Type hints**: Full type annotations on all function signatures. Use Pydantic models for all API request/response schemas.
- **Error handling**: Custom exception classes in `app/exceptions.py`. FastAPI exception handlers for consistent error responses.
- **Logging**: Use `structlog` for structured JSON logging. Log scan_id and tenant_id in all pipeline logs.
- **Testing**: pytest with async support (`pytest-asyncio`). Use fixtures for database setup/teardown. Integration tests use a test PostgreSQL database.
- **Config**: All configuration via environment variables, loaded through pydantic-settings. No hardcoded values.
