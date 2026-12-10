# StoreImage Finder — Project Handoff

> Purpose of this file: complete context to continue development in a new chat.
> Generated 2026-12-10 at HEAD `44ad524` (+ large staged changeset, see Git state).

## 1. What the project is

**StoreImage Finder** — a departmental-store product **image search engine and catalogue builder** for store owners/retail staff. A user types a product query (English, Tamil script, or Tanglish); the backend searches open image repositories, ranks results deterministically, and the frontend shows genuine product photos with attribution. Users can save chosen products to a local catalogue (SQLite) with license/creator info.

**Core rule:** never fabricate product names/brands/licenses/URLs; never use AI generation as a substitute for real packaging photos. AI providers (Gemini/Groq/OpenAI vision) exist only for *validation/verification* of retrieved images, not generation.

## 2. Stack

- **Backend:** FastAPI + Uvicorn (Python 3.12), `.venv\Scripts\python.exe`
- **DB:** MongoDB (relevance cache, optional) + SQLite/SQLAlchemy (saved-products catalogue)
- **Auth:** API-key/tenant model (`app/auth/`, `app/models/tenant.py`, `scripts/provision_tenant.py`)
- **Frontend:** React + Vite (`frontend/`, `npm run dev` → :5173)
- **Backend port:** 8001 (`BACKEND_PORT`)

## 3. Request pipeline (search)

`GET /api/search?query=...&limit=&category=` → `app/api/search.py`:

1. **Auth/tenant** resolution (`app/auth/dependencies.py`).
2. **Query processing** — `services/query_processor.py::process_query()`:
   - `services/language_translator.py::translate_query()` — offline dictionaries only (no external API): `TAMIL_SCRIPT_MAP`, `TANGLISH_MAP`, `ENGLISH_SCRIPT_BRANDS={"aavin"}`. Returns (english_query, lang ∈ english/tamil/tanglish).
   - `COMMON_TERM_SPLITS` — glued-word fixes (`milkbikis`→`milk bikis`).
   - `KNOWN_BRANDS` — ~150 keys `dict[key]=(Canonical, Category)`; multi-word keys sorted by length at match time.
   - `CATEGORY_KEYWORDS` + `processed_food_terms` — category classification & fresh-produce detection (`is_fresh_produce`).
   - Produces `ProcessedQuery`: brand, category, cleaned_terms, product_terms, identity_phrase, is_brand_only, is_fresh_produce, search_variants, intent.
3. **Provider orchestration** — `services/image_search_manager.py::ImageSearchManager`:
   - Order: **DDGS Images → category-matched fact providers (Open Food Facts / Open Beauty Facts / Open Products Facts) → Openverse → Tavily (optional, last)**.
   - `get_providers_for_category()` picks fact providers by category.
   - Per-provider `asyncio.gather`, timeouts, fallback when <5 relevant results.
   - **Tavily:** `TAVILY_ENABLED` env, default **false**; call budgets `TAVILY_MAX_CALLS_PER_SEARCH/BATCH`.
   - Telemetry/logging via `services/telemetry.py` (query_id requires configured secret; raw queries not logged).
4. **Validation** — `services/image_validator.py` (+ `image_validator_groq.py`): URL syntax/SSRF domain allowlist, size limits, dedupe, format checks.
5. **Ranking** — `services/image_ranker.py::calculate_relevance()` → `(score, match_type)`:
   - `exact_product` (~0.95–1.0), `same_brand` (brand-only queries, 0.80+0.04·overlap), `category_match` (≥0.70), `generic_keyword`.
   - **`MIN_RELEVANCE_THRESHOLD = 0.70`** in `app/thresholds.py` — single contract for ranking, fallback counting, cache store & retrieval. `is_relevant_score()` is the only check.
   - Brand rules: different explicit brand → `COMPETING_BRAND_SCORE=0.20`; same brand wrong product → `WRONG_PRODUCT_SCORE=0.30`; negative product forms (`NEGATIVE_KEYWORDS`, e.g. tomato→ketchup) → `NEGATIVE_MATCH_SCORE=0.35`; form conflicts fresh↔processed.
   - **Stage 3.5:** mockup/design-template/stock-asset title evidence (`MOCKUP_TITLE_TOKENS/PHRASES`, `_has_mockup_evidence`) caps exact_product → `MOCKUP_MATCH_SCORE=0.60`.
   - **Stage 3.6:** stock-asset phrases added (`stock illustration`, `vector illustration/graphic/art`, `clipart`, `clip art`, `stock vector`).
   - **Stage 3.10:** `PRODUCT_SYNONYMS = {sesame↔gingelly}` in `_has_title_match`.
6. **Cache** — `app/database/mongodb.py`: relevance-cached results respect the same 0.70 contract; legacy records rescored.
7. **Response** — `schemas/image_schema.py` `ImageResult`/`SearchResponse`; frontend renders grid + detail modal; save → `POST /api/products` (SQLite).

## 4. Providers (`app/providers/`)

`base.py` abstract; `ddgs.py` (DuckDuckGo images, first), `openfoodfacts.py`, `openbeautyfacts.py`, `openproductsfacts.py`, `openverse.py`, `wikimedia.py`, `tavily.py` (disabled default). `ai_base.py`/`ai_manager.py`/`gemini.py`/`groq.py`/`openai_vision.py` = optional AI image validation (not generation). `google.py` was deleted (replaced by DDGS).

## 5. Categories (current, post-3.11)

`Packaged Groceries`, `Fruits and Vegetables`, `Personal Care`, `Household Products`, `Beverages and Snacks`, `Other`. `is_fresh_produce` gates FV logic; `processed_food_terms` now includes snack/beverage words so `potato chips` etc. don't misclassify as fresh.

**Designed but NOT implemented (Stage 3.12):** `Baby Care` and `Frozen and Ready-to-Eat` categories + `AMBIGUOUS_BRAND_KEYS` contextual brand binding — full spec in `scratch/stage3_12/REPORT.md` + JSONs. Recommended as Stage 3.13.

## 6. Tests & evaluation history

- **Suite:** `pytest backend/tests/ -q` → **396 passed, 1 skipped** (as of Stage 3.11). Run with `.venv\Scripts\python.exe -m pytest backend/tests/ -q`.
- Stage test files: `test_stage3_2_*` (correctness/brand identity/fallback/telemetry), `test_stage3_3_1_*` (image quality, language), `test_stage3_5_corrections.py` (mockups), `test_stage3_6_stock_titles.py` (stock assets), `test_stage3_10_corrections.py` (sesame/gingelly), `test_stage3_11_benchmark.py` (65-case category/language matrix).
- **Stage 3.3:** live retrieval eval of 12 approved queries → `scratch/stage3_3/results.json` + `digest.txt`.
- **Stage 3.4:** 55 images downloaded + contact sheets → `scratch/stage3_4/` (visual audit population).
- **Stage 3.8:** offline baseline → `scratch/stage3_8/` (dataset.json 74 cases, metrics.json, REPORT.md).
- **Stage 3.9:** human labeling UI (`scratch/stage3_9/index.html`) → `labels.json` (55/55 labeled) → `metrics.json` + `FINAL_REPORT.md`.
- **Stage 3.11:** offline category benchmark → `scratch/stage3_11/` (65 cases).

### Visual metrics (human-labeled, Stage 3.9.1)
- Precision@1 **0.9167**, Precision@5 **0.8364**
- Exact-product P@1 **0.75**, P@5 **0.5636**
- Branded top-1 relevant **4/4**; wrong-product 1/55; broken 0/55
- Worst queries: `நல்லெண்ணெய்`/`nallennai` (sesame oil, label-1 dominant), `paal`/`பால்` (milk packshots = label 2), Colgate (2 uncertain)

## 7. Known limitations / open findings

- **P3:** neutral-titled stock assets (e.g. "Premium Photo | Milk pack isolated") can still pass `exact_product` — needs image-content verification (out of scope so far).
- **P3:** `labels.json` evaluator field = `"PENDING-HUMAN"` placeholder — provenance unconfirmed.
- **P2 (designed, not implemented):** common-word brand keys (`hit wheel vim rin comfort naga anil leo slice perk munch boost`) bind brands on bare queries — see `scratch/stage3_12/brand_ambiguity_audit.json`.
- **P2 (designed):** no Baby Care / Frozen-RTE categories — `diapers`/`frozen peas` misclassify.
- **P3:** `perk`→Cadbury and `munch`→Nestle leak the key token into `product_terms` (canonical≠key quirk).
- **P3:** pre-existing trailing whitespace in some staged files.
- Sesame-oil variant handling was deferred; only the sesame↔gingelly synonym was added (3.10).

## 8. How to run

```bash
# Backend (from repo root)
.venv\Scripts\python.exe -m uvicorn app.main:app --app-dir backend --port 8001
# or however the project is normally launched (check for a run script)

# Frontend
cd frontend && npm run dev   # :5173, proxies /api to backend

# Tests
.venv\Scripts\python.exe -m pytest backend/tests/ -q
```

Env: copy `.env.example` → `.env`. MongoDB optional (`DATABASE_BACKEND=sqlite` fallback). Tavily stays disabled unless `TAVILY_ENABLED=true` + key.

## 9. Git state (important)

- HEAD = initial commit `44ad524`. **~70 files are STAGED** (phases 1–3 work) plus unstaged modifications and untracked test/scratch files — this is the intended state; do NOT commit/stash/reset casually.
- Untracked eval dirs: `scratch/stage3_3/`, `stage3_4/`, `stage3_8/`, `stage3_9/`, `stage3_11/`, `stage3_12/` — preserve; they're the evaluation record.
- New tests from stages 3.5/3.6/3.10/3.11 are untracked; stage test files 3.2.x/3.3.1 are staged.

## 10. Suggested next steps (in priority order)

1. **Stage 3.13** — implement the approved Stage 3.12 design: Baby Care + Frozen/RTE categories, `is_fresh_produce` suppression for `frozen`, provider mapping, `AMBIGUOUS_BRAND_KEYS` context rule + regression tests.
2. Validate Tamil/Tanglish baby/frozen dictionary entries with a native speaker before adding.
3. Optional: human re-label or spot-check after any retrieval change (reuse `scratch/stage3_9/` labeler pattern).
4. Optional future: image-content verification for neutral-title stock assets; brand-catalog expansion for baby/frozen brands with demand evidence.
