# DocScan AI v2 — Architecture & Implementation Plan

> **Relationship to CLAUDE.md**: This document provides system-level architecture, data flows, infrastructure design, risk register, and phased implementation plan. For component-level pseudocode and API endpoint details, see [CLAUDE.md](./CLAUDE.md).

---

## 1. System Overview

DocScan AI is a multi-tenant SaaS API that extracts key-value pairs from any business document (invoices, receipts, challans, gate passes, work orders) and returns structured JSON for ERP ingestion. Its core innovation is a **shared semantic dictionary** — a cross-tenant knowledge base that intercepts known document keys before any model inference, making extraction faster and cheaper with every scan processed across the platform. Accuracy compounds over time: customer #100 gets dramatically better day-one results than customer #1.

---

## 2. High-Level Architecture

```
┌─────────────────────────────────────────────────────────────────────┐
│                        MULTI-TENANT API LAYER                       │
│   POST /v1/scan          GET /v1/scan/{id}       PUT /corrections   │
│   X-API-Key → tenant     poll for results        human feedback     │
└──────────────────────────────┬──────────────────────────────────────┘
                               │ Celery task (async)
                               ▼
┌─────────────────────────────────────────────────────────────────────┐
│                        EXTRACTION PIPELINE                          │
│                                                                     │
│  ┌──────────┐   ┌─────────┐   ┌────────────────────────────────┐   │
│  │INGESTION │──▶│  OCR    │──▶│     DICTIONARY INTERCEPT       │   │
│  │          │   │(always) │   │  (zero-cost, sub-millisecond)  │   │
│  │normalize │   │PaddleOCR│   └──────────┬─────────────────────┘   │
│  │deskew    │   │en+bn    │              │                          │
│  │binarize  │   └─────────┘         matched?                       │
│  └──────────┘                       /       \                      │
│                                   YES        NO                    │
│                                    │          │                    │
│                            ┌───────▼───┐  ┌──▼──────────────────┐ │
│                            │ SPATIAL   │  │  ROUTE UNMATCHED    │ │
│                            │ PAIRER    │  │                     │ │
│                            │(bbox math)│  │  bangla>70%?        │ │
│                            └───────────┘  │  dict<50%?          │ │
│                                           │  /          \       │ │
│                                          YES            NO      │ │
│                                           │              │      │ │
│                                    ┌──────▼──┐   ┌───────▼───┐ │ │
│                                    │PaddleOCR│   │  Qwen VLM │ │ │
│                                    │spatial  │   │  (image→  │ │ │
│                                    │fallback │   │   JSON)   │ │ │
│                                    └──────┬──┘   └───────┬───┘ │ │
│                                           └──────┬────────┘    │ │
│                                                  ▼             │ │
│                            ┌─────────────────────────────────┐ │ │
│                            │   MERGE + VALIDATE + SCORE      │ │ │
│                            │ dedup · date normalize · conf   │ │ │
│                            └──────────────┬──────────────────┘ │ │
│                                           │                     │ │
│                            ┌──────────────▼──────────────────┐ │ │
│                            │   LEARNER (dictionary update)   │ │ │
│                            │ new keys → shared dictionary    │ │ │
│                            └─────────────────────────────────┘ │ │
└─────────────────────────────────────────────────────────────────────┘
                               │
                               ▼
┌─────────────────────────────────────────────────────────────────────┐
│              SHARED SEMANTIC DICTIONARY (PostgreSQL)                │
│                                                                     │
│   Tenant A ──┐                                                      │
│   Tenant B ──┼──▶  semantic_dictionary  ◀──── seed_en.json         │
│   Tenant C ──┘     (key → category)         seed_bn.json          │
│                    shared, not siloed                               │
└─────────────────────────────────────────────────────────────────────┘
```

---

## 3. Component Map

| Component | File | Responsibility | Depends On |
|-----------|------|----------------|------------|
| API routing | `app/routers/scan.py` | HTTP endpoints, 202 response | auth, celery |
| Auth | `app/auth.py` | API key → tenant resolution | models/tenant |
| Ingestion | `pipeline/ingestion.py` | Normalize images, split PDFs | pdf2image, OpenCV |
| OCR Engine | `pipeline/ocr_engine.py` | Extract text blocks + bboxes | PaddleOCR |
| Dict Matcher | `pipeline/dictionary_matcher.py` | Fast key lookup, fuzzy match | dictionary/store, dictionary/fuzzy |
| Spatial Pairer | `pipeline/spatial_pairer.py` | Bbox-based KV pairing | OCRBlock type |
| VLM Engine | `pipeline/vlm_engine.py` | Image → JSON via Qwen | vLLM / Transformers |
| Lang Detector | `pipeline/language_detector.py` | Script ratio → routing decision | — |
| Validator | `pipeline/validator.py` | Merge, dedup, score, normalize | dateutil, OCRBlock |
| Orchestrator | `pipeline/orchestrator.py` | Wires all pipeline stages | all pipeline modules |
| Learner | `pipeline/learner.py` | Model output → dictionary growth | dictionary/store |
| Dict Store | `dictionary/store.py` | PostgreSQL CRUD + cache | models/dictionary_entry |
| Normalizer | `dictionary/normalizer.py` | Unicode NFKC, lowercase, trim | — |
| Fuzzy | `dictionary/fuzzy.py` | Levenshtein + phonetic | — |
| Scan Task | `workers/scan_task.py` | Async Celery task wrapper | orchestrator |
| Dict Optimize | `workers/dict_optimize.py` | Nightly dictionary maintenance | dictionary/store |

---

## 4. Data Flow

### Path A — Dictionary Hit (fast path, ~0ms model cost)

```
1. Client: POST /v1/scan  (multipart, file + X-API-Key)
2. app/auth.py: resolve tenant from API key hash
3. app/routers/scan.py: create scan record (status=pending), enqueue Celery task → 202
4. workers/scan_task.py: picks up task
5. pipeline/ingestion.py: normalize → clean page images
6. pipeline/ocr_engine.py: PaddleOCR → list[OCRBlock] (text, bbox, conf, lang)
7. pipeline/dictionary_matcher.py: OCRBlock text → exact/fuzzy match → MatchedBlock
8. pipeline/spatial_pairer.py: MatchedBlock + all_blocks → KVPair (bbox math)
9. pipeline/validator.py: merge(dict_pairs, []) → score, normalize, flag
10. pipeline/learner.py: increment frequency for matched keys
11. scan record: status=complete, kv_results written
12. Client: GET /v1/scan/{id} → full result
```

### Path B — VLM Extract (new/unknown keys)

```
1-6. Same as Path A
7. pipeline/dictionary_matcher.py: no match → unmatched_blocks
8. pipeline/language_detector.py: decide(ocr_blocks, dict_coverage) → "vlm_primary"
9. pipeline/vlm_engine.py: page image + hint_blocks → Qwen → list[KVPair]
   └─ if any pair has confidence_level="low":
      pipeline/vlm_engine.py: low_confidence_extract(page, region_bbox, existing_pairs)
      → re-extract flagged region using low_confidence.txt prompt
10. pipeline/validator.py: merge(dict_pairs, vlm_pairs) → score, dedup, normalize
11. pipeline/learner.py: new key mappings → upsert semantic_dictionary
12. scan record: status=complete
13. Client: GET /v1/scan/{id} → full result
```

### Path C — Bangla Fallback

```
1-7. Same as Path B through language_detector
8. pipeline/language_detector.py: bangla_ratio > 0.7 AND dict_coverage < 0.5
   → "ocr_fallback"
9. pipeline/spatial_pairer.extract_all(unmatched_blocks)
   → heuristic KV pairing (colon detection, proximity)
10-13. Same merge/validate/learn/return
```

---

## 5. Database Architecture

### Entity-Relationship Diagram

```
tenants ──────────────────────────────────────────────────┐
  │ id (PK)                                               │
  │ name                                                  │
  │ api_key_hash (UNIQUE)                                 │
  │ primary_languages (JSONB)                             │
  │ plan, monthly_scans                                   │
  └──────────────────────────────────────────────────────-┤
            │1                                            │
            │                                             │
            │N                                            │N
          scans                                  corrections
            │ id (PK)                                │ id (PK)
            │ tenant_id (FK)                         │ tenant_id (FK)
            │ file_hash, file_url                    │ kv_result_id (FK)
            │ status, extraction_path                │ action
            │ processing_ms, model_used              │ old_value, new_value
            │                                        │ new_semantic
            │1
            │
            │N
        kv_results
            │ id (PK)
            │ scan_id (FK)
            │ key_text, value_text
            │ semantic_category
            │ confidence, source
            │ bbox (JSONB)
            │ was_corrected
            └───────────────────────┐
                                    │N (FK: kv_result_id)
                              corrections (above)


semantic_dictionary (SHARED — no tenant_id)
  │ id (PK)
  │ key_normalized (UNIQUE with language)
  │ key_original, language
  │ semantic_category
  │ confidence, frequency
  │ contributor_count  ← maintained by junction table below
  │ last_seen
  │
  └──────────────────────────────────1
                                     │
                                     │N
                      dictionary_confirmations  ← junction table
                           │ dictionary_entry_id (FK, PK)
                           │ tenant_id (FK, PK)
                           │ confirmed_at
                           │ PRIMARY KEY (dictionary_entry_id, tenant_id)
```

> **Why `dictionary_confirmations` exists**: `contributor_count` tracks how many distinct tenants have confirmed a dictionary entry via correction. Without this junction table, there is no way to check if a given tenant has already confirmed — making `contributor_count` increment correctly impossible. The junction table gives O(1) existence checks and prevents double-counting.

### Index Strategy

```sql
-- Fast tenant lookup on every request
CREATE INDEX idx_tenants_api_key_hash ON tenants(api_key_hash);

-- Scan polling
CREATE INDEX idx_scans_tenant_id ON scans(tenant_id);
CREATE INDEX idx_scans_status ON scans(status);

-- KV result retrieval
CREATE INDEX idx_kv_results_scan_id ON kv_results(scan_id);

-- Dictionary fuzzy matching (requires pg_trgm extension)
CREATE EXTENSION IF NOT EXISTS pg_trgm;
CREATE INDEX idx_dict_key_normalized_trgm ON semantic_dictionary
    USING gin(key_normalized gin_trgm_ops);
CREATE UNIQUE INDEX idx_dict_key_lang ON semantic_dictionary(key_normalized, language);

-- Corrections lookup
CREATE INDEX idx_corrections_tenant_id ON corrections(tenant_id);
CREATE INDEX idx_corrections_kv_result_id ON corrections(kv_result_id);

-- Junction table
CREATE INDEX idx_dict_conf_entry ON dictionary_confirmations(dictionary_entry_id);
```

---

## 6. API Architecture

### Async Request Flow

```
Client                  FastAPI              Redis/Celery          PostgreSQL
  │                        │                     │                     │
  │  POST /v1/scan         │                     │                     │
  │ ──────────────────────▶│                     │                     │
  │                        │── validate API key ─────────────────────▶│
  │                        │◀────────────────────────────── tenant ───│
  │                        │── INSERT scan (pending) ────────────────▶│
  │                        │── enqueue task ────▶│                     │
  │◀── 202 {scan_id} ──────│                     │                     │
  │                        │                     │                     │
  │  (poll)                │                     │── dequeue ──────────│
  │                        │                     │── process_scan()    │
  │                        │                     │── UPDATE scan ─────▶│
  │                        │                     │── INSERT kv_results▶│
  │                        │                     │                     │
  │  GET /v1/scan/{id}     │                     │                     │
  │ ──────────────────────▶│                     │                     │
  │                        │── SELECT scan+kvs ──────────────────────▶│
  │◀── 200 {kv_pairs} ─────│                     │                     │
```

### Authentication Model

```
1. Client sends: X-API-Key: <plaintext_key>
2. app/auth.py: SHA-256(plaintext_key) → lookup api_key_hash in tenants
3. If found: resolve Tenant object, attach to request state
4. If not found: 401 Unauthorized

Key generation (POST /v1/tenants):
  plaintext = str(uuid4())         # return to client ONCE, never stored
  stored    = sha256(plaintext)    # stored in tenants.api_key_hash
```

### Rate Limiting

Two tiers enforced in `app/routers/scan.py`:

| Limit | Scope | Response on breach |
|-------|-------|--------------------|
| `RATE_LIMIT_PER_MINUTE` (default: 10) | per tenant, sliding window via Redis | 429 + `Retry-After` header |
| `monthly_scans` vs plan quota | per tenant, monthly counter in DB | 429 + `X-Quota-Reset` header |

---

## 7. Infrastructure Architecture

### Docker Services

```
┌─────────────────────────────────────────────────────────┐
│                    docker-compose                       │
│                                                         │
│  ┌──────────┐     ┌──────────┐     ┌─────────────────┐ │
│  │   app    │     │  worker  │     │      vllm       │ │
│  │ FastAPI  │     │  Celery  │     │ Qwen VLM server │ │
│  │ :8000    │     │ concur=4 │     │ :8100 (OpenAI   │ │
│  └────┬─────┘     └────┬─────┘     │  compatible)    │ │
│       │                │           └─────────────────┘ │
│       └───────┬────────┘                               │
│               ▼                                         │
│  ┌────────────────────┐    ┌───────────────────────┐   │
│  │        db          │    │        redis          │   │
│  │  PostgreSQL 16     │    │  Redis 7 (broker +    │   │
│  │  :5432             │    │  result backend)      │   │
│  └────────────────────┘    │  :6379                │   │
│                             └───────────────────────┘  │
└─────────────────────────────────────────────────────────┘
```

### Startup Order

```
db → redis → vllm → app → worker
(app and worker both depend on db, redis, vllm)
```

### VLM Serving Options

| Option | Command | Throughput | Best For |
|--------|---------|------------|---------|
| vLLM server | `vllm serve Qwen/... --port 8100` | High (batching) | Production |
| SGLang | `python -m sglang.launch_server ...` | Medium | Alternative |
| HuggingFace Transformers | In-process `model.generate()` | Low (sequential) | Dev/testing |

### System Dependencies (must be in Dockerfile)

```dockerfile
RUN apt-get update && apt-get install -y \
    poppler-utils \    # pdf2image requires this for PDF→image conversion
    libgl1 \           # OpenCV requires this in headless containers
    libglib2.0-0 \     # OpenCV runtime dependency
    && rm -rf /var/lib/apt/lists/*
```

> **Why this matters**: `pdf2image` is a Python wrapper around `poppler-utils`. Without it, all PDF uploads will raise `PDFInfoNotInstalledError` at runtime, not at import time — a silent failure that only surfaces on first real document.

---

## 8. Extraction Pipeline Decision Tree

```
                    ┌─────────────────────┐
                    │   OCR complete       │
                    │   (all pages)        │
                    └──────────┬──────────┘
                               │
                    ┌──────────▼──────────┐
                    │  Dictionary match    │
                    │  all OCR blocks      │
                    └──────────┬──────────┘
                               │
              ┌────────────────▼────────────────┐
              │  dict_coverage_ratio > 0.8?      │
              └────────┬────────────────┬────────┘
                      YES               NO
                       │                │
              ┌────────▼───┐   ┌────────▼────────────────┐
              │ DICTIONARY │   │  bangla_ratio > 0.7      │
              │ ONLY       │   │  AND                     │
              │ (skip VLM) │   │  dict_coverage < 0.5?    │
              └────────────┘   └────────┬────────┬────────┘
                                       YES       NO
                                        │         │
                              ┌─────────▼──┐ ┌────▼──────────┐
                              │ OCR        │ │ VLM PRIMARY   │
                              │ FALLBACK   │ │ (Qwen image   │
                              │ (PaddleOCR │ │  → JSON)      │
                              │ spatial)   │ └───────────────┘
                              └────────────┘
                                        │
                              ┌─────────▼──────────────┐
                              │  low confidence pairs? │
                              │  (confidence_level=low) │
                              └─────────┬──────────────┘
                                       YES
                                        │
                              ┌─────────▼──────────────┐
                              │  low_confidence_extract │
                              │  crop + re-extract      │
                              │  region with context    │
                              └────────────────────────┘
```

**Threshold configuration** (all in `.env`):
- `DICT_ONLY_THRESHOLD=0.8` — skip all model inference
- `BANGLA_RATIO_THRESHOLD=0.7` — above this, Bangla-dominant document
- `DICT_COVERAGE_THRESHOLD=0.5` — below this, dict is insufficient

---

## 9. Dictionary Network Effect & Confidence Model

### How the Dictionary Grows

```
Scan processed                Correction submitted
      │                              │
      ▼                              ▼
VLM/OCR extracts          Human fixes key or semantic
new key "PO No"                      │
      │                    ┌─────────▼──────────────────┐
      ▼                    │ learner.apply_correction()  │
learner.update_dictionary()│                             │
      │                    │ 1. upsert dict entry        │
      │                    │ 2. confidence += 0.05       │
      ▼                    │ 3. check dictionary_        │
INSERT entry               │    confirmations for this   │
confidence = ocr_conf*0.8  │    (tenant, entry) pair     │
(conservative start)       │ 4. if not exists: INSERT    │
                           │    confirmation row         │
                           │    contributor_count += 1   │
                           └─────────────────────────────┘
```

### Confidence Model

| Source | Initial Confidence | Boost Mechanism | Cap |
|--------|-------------------|-----------------|-----|
| Seed data (seed_en/bn.json) | 0.90 | Human corrections | 0.99 |
| VLM extraction | `ocr_conf * 0.8` | Frequency + corrections | 0.99 |
| Human correction | `existing + 0.05` | Per-correction | 0.99 |
| OCR spatial (fallback) | `ocr_conf * 0.7` | Frequency | 0.99 |

**Dictionary match threshold**: `DICT_MIN_CONFIDENCE=0.8` — entries below this go to VLM anyway.

### `low_confidence.txt` — Rendering Spec

This prompt is triggered inside `vlm_engine.extract()` when any returned pair has `confidence_level: "low"`:

```python
def low_confidence_extract(
    self,
    page_image: np.ndarray,
    region_bbox: list[int],      # [x1, y1, x2, y2] of the low-conf region
    existing_pairs: list[KVPair] # other pairs extracted from this page
) -> list[KVPair]:
    """
    Crops page_image to region_bbox (+ 20px padding each side).
    Renders low_confidence.txt with:
        {context} = json.dumps([{"key": p.key, "value": p.value,
                                 "semantic": p.semantic} for p in existing_pairs])
    Sends cropped image + rendered prompt to VLM.
    Returns re-extracted pairs for the region only.
    """
```

Called from orchestrator Stage 4, after initial VLM extraction, before merge+validate.

---

## 10. Security Model

### API Key Lifecycle
```
Registration:
  plaintext_key = str(uuid4())           ← returned to client ONCE
  stored_hash   = sha256(plaintext_key)  ← stored in DB, never reversible

Per-request auth:
  hash(X-API-Key header) == tenants.api_key_hash → tenant resolved
  Timing-safe comparison to prevent timing attacks (use hmac.compare_digest)
```

### Tenant Isolation

- Every `kv_results`, `scans`, `corrections` query is scoped: `WHERE tenant_id = :current_tenant`
- Shared dictionary contains **only key→category mappings** — no document content, no values, no tenant-identifying information
- File storage uses `{tenant_id}/{scan_id}/{filename}` path prefix to prevent cross-tenant file access

### File Handling

```
Upload → SHA-256 hash computed → check if file_hash exists in scans table
  └─ If duplicate: reuse existing file_url (dedup saves storage)
  └─ If new: store to STORAGE_BACKEND (local or S3)
```

---

## 11. VLM Model — Verification Required

> **Action item before Phase 3**: Verify the exact HuggingFace model ID.

`Qwen3.5-0.8B` as written in CLAUDE.md does not match any confirmed Qwen release. Known viable candidates (verify availability before coding `vlm_engine.py`):

| Model | HuggingFace ID | Size | Vision | Notes |
|-------|---------------|------|--------|-------|
| **Preferred** | `Qwen/Qwen2.5-VL-3B-Instruct` | 3B | ✓ | Confirmed available, good doc understanding |
| Alternative | `Qwen/Qwen2-VL-2B-Instruct` | 2B | ✓ | Smaller, less accurate |
| Alternative | `Qwen/Qwen2.5-VL-7B-Instruct` | 7B | ✓ | Better accuracy, more VRAM |

Update `VLM_MODEL` in `.env.example` once confirmed. The `vlm_engine.py` spec is otherwise accurate — vLLM serving, OpenAI-compatible endpoint, bfloat16, non-thinking mode.

---

## 12. Implementation Plan

### Phase 1 — Foundation
**Goal**: Database is live, dictionary is queryable, migrations pass.

| Step | Task | Test |
|------|------|------|
| 1 | `models/enums.py` — all Enum classes | `python -c "from models.enums import *"` |
| 1 | `models/db.py` — async engine + session factory | — |
| 1 | `models/tenant.py`, `scan.py`, `kv_result.py`, `dictionary_entry.py`, `correction.py`, `dictionary_confirmation.py` | — |
| 1 | `alembic revision --autogenerate` + `alembic upgrade head` | All tables created, indexes applied |
| 2 | `dictionary/normalizer.py`, `dictionary/fuzzy.py` | Unit tests: normalize("Invoice No.") == "invoice no" |
| 2 | `dictionary/store.py` — CRUD + 5-min in-memory cache | Query "Invoice No" → returns `identifier` |
| 2 | `seed_en.json` (300 terms), `seed_bn.json` (200 terms) | `python -m dictionary.store seed` succeeds |

### Phase 2 — Extraction Core
**Goal**: Can process a document image and return dict-matched KV pairs.

| Step | Task | Test |
|------|------|------|
| 3 | `pipeline/ingestion.py` — normalize, deskew, binarize, PDF split | Skewed PDF → clean page images |
| 4 | `pipeline/ocr_engine.py` — PaddleOCR wrapper, dual-language | Invoice image → OCRBlock list with bboxes |
| 5 | `pipeline/dictionary_matcher.py` — exact + fuzzy match | OCR blocks from step 4 match known dict entries |
| 6 | `pipeline/spatial_pairer.py` — bbox KV pairing | "Invoice No" key block → adjacent value block found |

### Phase 3 — Intelligence Layer
**Goal**: Full extraction pipeline works end-to-end in-process.

| Step | Task | Test |
|------|------|------|
| 7 | `pipeline/vlm_engine.py` — Qwen integration, vLLM/Transformers, low_confidence_extract | Document image → JSON KV pairs |
| 8 | `pipeline/language_detector.py` — script detection + routing | Bangla-heavy doc → "ocr_fallback" |
| 9 | `pipeline/validator.py` — merge, dedup, score, format normalization | Dict + VLM pairs → clean deduped output |

### Phase 4 — Orchestration + Learning
**Goal**: Complete pipeline with dictionary feedback loop.

| Step | Task | Test |
|------|------|------|
| 10 | `pipeline/orchestrator.py` — wire all 5 stages | End-to-end: sample invoice → correct KV pairs |
| 11 | `pipeline/learner.py` — update_dictionary + apply_correction | New VLM extractions appear in dictionary after scan |

### Phase 5 — API + Async
**Goal**: HTTP API works, scans process asynchronously.

| Step | Task | Test |
|------|------|------|
| 12 | `app/auth.py`, `app/config.py`, `app/main.py` | — |
| 12 | `app/routers/scan.py`, `corrections.py`, `tenants.py`, `dictionary.py` | POST /v1/scan → 202, poll → complete |
| 12 | `app/exceptions.py` — custom exception classes + handlers | 401 on bad API key, 429 on rate limit |
| 13 | `workers/celery_app.py`, `workers/scan_task.py` (idempotent, acks_late=True) | Scan processes async, worker crash → retry |
| 13 | `workers/dict_optimize.py` — nightly maintenance task | — |

### Phase 6 — Productionization
**Goal**: `docker compose up` → working system.

| Step | Task | Test |
|------|------|------|
| 14 | `Dockerfile` with system deps (poppler-utils, libgl1) | PDF upload works end-to-end |
| 14 | `docker-compose.yml` — all 5 services | `docker compose up` → POST /v1/scan succeeds |
| 14 | `.env.example`, `pyproject.toml`, `requirements.txt` | Fresh clone → `pip install` + `docker compose up` works |
| 14 | Health check endpoint `GET /health` | Returns 200 with db/redis/vllm status |

---

## 13. Risk Register

| Risk | Impact | Likelihood | Mitigation |
|------|--------|-----------|------------|
| Qwen model ID invalid / unavailable | High | Medium | Verify HuggingFace ID before Phase 3. See §11 for candidates. |
| PaddleOCR Bengali accuracy below acceptable | Medium | Low | Add labeled BN test fixtures in `tests/fixtures/`. Benchmark in Phase 2 step 4. |
| VLM OOM on CPU-only deployment | Medium | Medium | Set `--max-model-len 8192`, use bfloat16, limit concurrent Celery workers. |
| `contributor_count` drift without junction table | High | Certain (without fix) | `dictionary_confirmations` table resolves this. See §5. |
| Celery worker crash → scan stuck in `processing` | Medium | Low | `acks_late=True` + idempotent retry in `scan_task.py`. See §14 below. |
| `pdf2image` / OpenCV fail silently in Docker | High | High if unaddressed | `poppler-utils` + `libgl1` in Dockerfile. See §7. |
| `pg_trgm` extension not enabled | Medium | Low | Add `CREATE EXTENSION IF NOT EXISTS pg_trgm` to migration env.py. |

---

## 14. Celery Task — Idempotency Spec

`workers/scan_task.py` must be safe to retry:

```python
@celery_app.task(
    bind=True,
    max_retries=3,
    default_retry_delay=10,   # seconds, exponential via self.retry(countdown=...)
    acks_late=True,           # task not acknowledged until completion — prevents loss
)
def process_scan_task(self, scan_id: str) -> None:
    """
    Idempotency contract:
      - On task start: check scan.status
        * If 'complete': return immediately (duplicate delivery)
        * If 'failed': reset to 'processing' before retrying
        * If 'processing': another worker may be running — check created_at age
      - On unhandled exception:
        * UPDATE scan SET status='failed'
        * self.retry(exc=exc, countdown=2 ** self.request.retries * 10)
      - After max_retries exhausted:
        * status stays 'failed'
        * Log with scan_id, tenant_id, exception detail
    """
```

---

## 15. Known Spec Gaps — Resolution Index

Issues identified during CLAUDE.md review, with resolution location in this document:

| # | Issue | Resolution |
|---|-------|-----------|
| 1 | `contributor_count` unimplementable without junction table | §5 — `dictionary_confirmations` table added |
| 2 | `low_confidence.txt` `{context}` never specified | §9 — `low_confidence_extract()` method spec |
| 3 | `pdf2image` requires `poppler-utils` not mentioned | §7 — Dockerfile system deps |
| 4 | Qwen3.5-0.8B model ID unverified | §11 — verified candidates listed |
| 5 | No per-minute rate limiting spec | §6 — rate limiting design added |
| 6 | Celery task crash behavior unspecified | §14 — idempotency spec added |
