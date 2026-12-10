# StoreImage Finder — Complete Project Handoff (for continuing in another AI chat)

> Self-contained briefing. Repo: `D:\Task\Image_Search`. Platform: Windows.
> Python venv: `.venv\Scripts\python.exe`. Date: 2026-12-10. HEAD: `44ad524` (initial commit) + large staged changeset.

---

## 1. PROJECT PURPOSE

**StoreImage Finder** is a departmental-store product **image search engine and catalogue builder** for store owners, retail employees, and inventory managers.

- User enters a product query in **English, Tamil script, or Tanglish** (e.g. `தக்காளி`, `thakkali`, `aavin paal`).
- Backend translates/normalizes the query, detects brand + category, then searches **open image repositories** and returns **genuine product photographs** with attribution (source, license, creator).
- Users can save chosen products to a catalogue (SQLite) and browse/manage them.

**Golden rules (from README):**
- Never fabricate product names, brands, licenses, or image URLs.
- Never use AI generation as a substitute for authentic product photos.
- AI providers (Gemini/Groq/OpenAI Vision) are used only for *verification* of retrieved images, never generation.
- Lightweight: no local LLMs, no paid AI subscriptions required.

---

## 2. TECH STACK

| Layer | Tech |
|---|---|
| Backend | FastAPI + Uvicorn, Python 3.12, `backend/` |
| DB cache | MongoDB Atlas/local (optional) — `app/database/mongodb.py` |
| Catalogue DB | SQLite via SQLAlchemy — `app/database/connection.py`, `app/models/product.py` |
| Auth/tenancy | API keys + tenants — `app/auth/` (`dependencies.py`, `keys.py`, `inventory.py`), `app/models/tenant.py`, `backend/scripts/provision_tenant.py` |
| Frontend | React + Vite + CSS + Lucide — `frontend/` |
| Tests | pytest + pytest-asyncio + FastAPI TestClient, in-memory SQLite — `backend/tests/` |

**Ports:** backend `BACKEND_PORT=8001`, frontend Vite `:5173`.

---

## 3. COMPLETE REQUEST PIPELINE

`GET /api/search?query=...&limit=5&category=all` → `app/api/search.py::search_product_images`:

1. **Auth** — API key → tenant resolution via `app/auth/dependencies.py`; tenant isolation enforced on cache + saved products.
2. **Query processing** — `app/services/query_processor.py::process_query(raw_query, requested_category, unbranded)`:
   - `language_translator.py::translate_query()` — **pure offline dictionaries** (no external calls): `TAMIL_SCRIPT_MAP` (~140 Tamil→English), `TANGLISH_MAP` (~170 Latin-spelling→English), `ENGLISH_SCRIPT_BRANDS={"aavin"}`. Returns `(english_query, detected_language ∈ {english,tamil,tanglish}, matched_term)`. Tamil detected via Unicode range U+0B80–U+0BFF.
   - `COMMON_TERM_SPLITS` — glued-word fixes (`milkbikis`→`milk bikis`, `aavinpaal`→`aavin milk`, ~30 entries).
   - `KNOWN_BRANDS` — ~150 entries `dict[key]=(CanonicalName, Category)`; keys include multi-word (`"india gate"`, `"head & shoulders"`) and TN regional brands (Aavin, Aachi, Sakthi, Idhayam, Hatsun, Leo, Narasus, Cothas…). Runtime sorts keys by `-len` for longest-match-first; matching uses `\b` boundaries.
   - Brand detection → `is_brand_only` logic: product_terms = query tokens minus canonical brand tokens; `identity_phrase` set when the brand *key* carries product words (e.g. `parle-g`, `tata salt`).
   - Category detection — `CATEGORY_KEYWORDS` per category + `processed_food_terms` guard so `potato chips`/`apple juice`/`tomato ketchup` don't classify as fresh produce; `is_fresh_produce` flag.
   - Output: `ProcessedQuery` dataclass-like object with `raw_query, normalized_query, brand, category, cleaned_terms, is_fresh_produce, detected_language, translated_query, unbranded_only, is_generic_query, search_variants, intent, is_brand_only, product_terms, identity_phrase` (+ `.to_dict()`).
3. **Provider orchestration** — `app/services/image_search_manager.py::ImageSearchManager`:
   - `get_providers_for_category()` selects fact providers by category: FV→OFF, Personal Care→OBF+OFF, Household→OPF+OFF, Groceries/Snacks→OFF, else→OFF+OBF+OPF; Openverse always secondary.
   - **Provider order (frozen contract): DDGS Images → category fact providers → Openverse → Tavily (optional, last).**
   - Providers run via `asyncio.gather` with per-provider timeouts; fallback engages when DDGS yields <5 relevant (`MIN_RELEVANCE_THRESHOLD`).
   - **Tavily:** `TAVILY_ENABLED` env default `"false"`; budgets `TAVILY_MAX_CALLS_PER_SEARCH=1`, `TAVILY_MAX_CALLS_PER_BATCH=5`.
   - `services/telemetry.py` — structured events; `query_id` requires configured secret; raw queries never logged.
4. **Validation** — `app/services/image_validator.py`: URL syntax, SSRF domain allowlist, `MAX_IMAGE_SIZE_BYTES`, redirect-hop validation, dedupe (URL + visual). `image_validator_groq.py` optional AI pass.
5. **Ranking** — `app/services/image_ranker.py::calculate_relevance(result, query_info) -> (score, match_type)`:
   - `tokenize()` = `\b\w+\b` lowercase.
   - `evidence_overlap` = query/cleaned token overlap with title tokens.
   - `detected_brands` = known brands found in title or provider brand field.
   - Brand logic: `brand_matched` (q_brand in brand/title/detected), `competing_brand` → 0.20; brand+product covered → `exact_product` 0.95–1.0; brand matched but wrong product → `WRONG_PRODUCT_SCORE=0.30`; brand-only query → `same_brand` = `0.80 + 0.04·overlap`.
   - Unbranded scenarios: exact phrase/overlap≥0.8 → `exact_product` 0.96+; category+overlap → `category_match` 0.85; overlap≥0.5 → 0.70+.
   - Branded-packaging-no-brand-requested scenario: exact → 0.82+ `exact_product`; category match → 0.70+.
   - **Negative forms:** `NEGATIVE_KEYWORDS` (tomato→ketchup/sauce/…, milk→powder/condensed/chocolate, oil→engine/motor, etc.) → cap 0.35 `NEGATIVE_MATCH_SCORE`; fresh↔processed form conflicts likewise.
   - **Mockup/stock-asset penalty (Stages 3.5–3.6):** `_has_mockup_evidence(title)` checks `MOCKUP_TITLE_TOKENS` {mockup(s), template(s), psd, wireframe, clipart} + `MOCKUP_TITLE_PHRASES` {packaging design, design template, ad template, label design, blank packaging/pack/carton/bottle/label/design, packaging mockup, stock illustration(s), vector illustration(s)/graphic(s)/art(s), clip art, stock vector(s)}. If match_type would be `exact_product` → downgraded to `generic_keyword` at `MOCKUP_MATCH_SCORE=0.60` (below threshold → filtered).
   - **Sesame↔gingelly synonym (Stage 3.10):** `PRODUCT_SYNONYMS={"sesame":{"gingelly"},"gingelly":{"sesame"}}` used inside `_has_title_match`.
   - `rank_and_filter_results()` sorts by (relevance, match_type weight, unbranded preference, thumbnail presence), drops <0.70, returns top `limit` (default 5).
6. **Threshold contract** — `app/thresholds.py`:
   - `MIN_RELEVANCE_THRESHOLD = env MIN_RELEVANCE_THRESHOLD, default 0.70` (score == 0.70 accepted).
   - `is_relevant_score()` is the ONLY relevance check — used by ranker, fallback counting, Mongo cache store & retrieval.
   - `SEARCH_TIMEOUT_SECONDS=35`, `SEARCH_TIMEOUT_GRACE_SECONDS=2`.
7. **Cache** — `app/database/mongodb.py`: relevance-scored docs cached per query; legacy docs rescored on read; explicit `?category=` requests bypass cache.
8. **Response** — `app/schemas/image_schema.py`: `ImageResult{product_name, brand, category, image_url, thumbnail_url, source, source_url, license, creator, match_type, relevance, is_unbranded, ai_verified, ai_confidence, ai_product_match, ai_brand_match, ai_category_match, ai_reasoning}`; `SearchResponse{query, original_query, detected_language, translated_query, brand, category, unbranded_only, total_results, results[]}`.

---

## 4. API SURFACE (`app/api/`)

| Endpoint | File | Purpose |
|---|---|---|
| `GET /api/search` (+`/`), `POST /api/search/batch`, `POST /api/search/forward`, `GET /api/search/debug/providers`, `GET /api/search/debug/provider/{name}` | `search.py` | Search, batch (≤50 queries), forward-to-external-API, debug |
| `POST /api/products/save`, `GET /api/products/saved`, `GET /api/products/{id}`, `DELETE /api/products/{id}` | `products.py` | Saved catalogue, tenant-scoped |
| `GET /api/images/proxy` | `images.py` | Image proxy (SSRF-safe fetch) |
| `GET /api/categories` | `categories.py` | Category list |
| `/health`, `/`, `/swagger` | `main.py` | Health + docs |

Auth: API-key via `app/auth/`; `scripts/provision_tenant.py` creates tenants/keys.

---

## 5. PROVIDERS (`app/providers/`)

- `base.py::BaseImageProvider` — `supports_category(category, is_fresh_produce)`, `async search(...)`.
- `ddgs.py` — DuckDuckGo image search (primary, always first).
- `openfoodfacts.py` / `openbeautyfacts.py` / `openproductsfacts.py` — OFF-family fact providers (packaged groceries / personal care / household).
- `openverse.py`, `wikimedia.py` — CC image fallbacks (treated as unbranded evidence).
- `tavily.py` — paid API, disabled by default.
- `ai_base.py`, `ai_manager.py`, `gemini.py`, `groq.py`, `openai_vision.py` — optional AI image *verification* (sets `ai_verified`, `ai_confidence`, `ai_*_match`, `ai_reasoning` on ImageResult). `google.py` was deleted; DDGS replaced it.

---

## 6. CATEGORIES (current state)

`CATEGORY_PACKAGED_GROCERIES`, `CATEGORY_FRUITS_VEGETABLES`, `CATEGORY_PERSONAL_CARE`, `CATEGORY_HOUSEHOLD_PRODUCTS`, `CATEGORY_BEVERAGES_SNACKS`, `CATEGORY_OTHER` — constants in `query_processor.py`; `ALL_CATEGORIES` drives `?category=` validation.

**Post-Stage-3.11 fix:** `processed_food_terms` now includes `chips, crisps, biscuits, biscuit, cookies, cookie, wafers, namkeen, noodles, chocolate, candy, snacks, cola, soda, tea, coffee, beverage, pasta, energy drink` → `potato chips` correctly → Beverages and Snacks (was Fruits & Vegetables). `biskit` added to `KNOWN_BRANDS` → Britannia.

**Designed, NOT implemented (Stage 3.12 spec ready):**
- `Baby Care` category: keywords diapers/wipes/baby powder-shampoo-soap-lotion/baby food/formula milk/infant formula/follow-on milk/cerelac/nan/enfagrow/feeding bottle/bib/newborn; formula-milk separation rule (formula+milk co-occurrence or known formula brand; bare `milk` stays groceries); provider map → OBF+OPF primary.
- `Frozen and Ready-to-Eat`: keywords frozen*/ready meal/ready-to-eat/instant food/pizza/burger/momos etc.; `is_fresh_produce=False` suppression for `frozen`/`ready` terms (pre-check before produce branch); `instant noodles` stays Beverages and Snacks; provider map → OFF+OPF.
- `AMBIGUOUS_BRAND_KEYS` context rule for 12 common-word brand keys (see §8).
- Full spec: `scratch/stage3_12/REPORT.md`, `category_design.json`, `brand_ambiguity_audit.json`.

---

## 7. TEST SUITE & EVALUATION HISTORY

**Tests:** `.venv\Scripts\python.exe -m pytest backend/tests/ -q` → **396 passed, 1 skipped** (post-Stage-3.11). Key files:
- `test_image_ranker.py`, `test_query_processor.py`, `test_image_validator.py`, `test_providers.py`, `test_api_endpoints.py`, `test_multilingual.py`, `test_unbranded_search.py`
- `test_auth_tenant.py`, `test_security_phase1.py`
- Stage files: `test_phase1b3*.py`, `test_stage2_2_*` (fallback/cache/telemetry), `test_stage3_2_*` (correctness/brand-identity/brand-only), `test_stage3_3_1_*` (image quality, language), `test_tavily_provider.py`, `test_stage3_5_corrections.py` (mockups), `test_stage3_6_stock_titles.py` (stock assets), `test_stage3_10_corrections.py` (sesame/gingelly), `test_stage3_11_benchmark.py` (65-case offline category/language benchmark → all OK).

**Evaluation artifacts (all under `scratch/`, preserve them):**

| Stage | Artifact | Result |
|---|---|---|
| 3.3 | `stage3_3/results.json`, `digest.txt`, `eval_retrieval.py`, `analyze.py` | 12 approved live queries captured (pre-3.5/3.6 ranking) |
| 3.4 | `stage3_4/manifest.json`, `images/` (55 imgs), `sheets/` (7 contact sheets) | visual-audit population; **no labels were recorded here** |
| 3.8 | `stage3_8/dataset.json` (74 cases), `metrics.json`, `REPORT.md`, `build_baseline.py` | offline baseline; visual metrics marked NOT CALCULABLE |
| 3.9 | `stage3_9/index.html` (labeler UI), `labels.json` (55/55 labeled), `compute_metrics.py`, `metrics.json`, `FINAL_REPORT.md` | **human visual metrics below** |
| 3.10 | code+tests only | sesame↔gingelly synonym |
| 3.11 | `stage3_11/benchmark_results.json` (65 cases), `run_benchmark.py`, `REPORT.md` | 65/65 OK after 2 fixes |
| 3.12 | `stage3_12/category_design.json`, `brand_ambiguity_audit.json`, `REPORT.md` | design only, awaiting implementation approval |

**Human visual metrics (Stage 3.9.1, labels complete):**
- Visual **Precision@1 = 0.9167** (11/12), **Precision@5 = 0.8364** (46/55)
- Exact-product **P@1 = 0.75**, **P@5 = 0.5636** (31/55)
- Branded top-1 relevant = 4/4; wrong-product = 1/55 (Aavin Milk rank 4); broken = 0
- Label scale: 3=exact product+brand+variant, 2=correct product+brand minor variant, 1=correct category/uncertain, 0=wrong/irrelevant, -1=broken. Relevant={2,3}, exact={3}.
- Worst queries: `நல்லெண்ணெய்` (1/5 relevant, 0 exact), `nallennai` (3/5), `paal`/`பால்` (all label-2 milk packshots), `Colgate Toothpaste` (1/3 relevant).
- Caveat: `labels.json.evaluator = "PENDING-HUMAN"` — provenance unconfirmed.

**Release verdict so far:** READY WITH LIMITATIONS.

---

## 8. KNOWN ISSUES / OPEN FINDINGS

- **P3 — neutral-title stock assets:** titles like `"Premium Photo | Milk pack isolated"` (no mockup/template/clipart wording) can still score `exact_product`. Needs image-content verification (AI validators exist but aren't wired into ranking).
- **P2 — common-word brand keys:** `hit, wheel, vim, rin, comfort, naga, anil, leo, slice, perk, munch, boost` all bind brands on bare queries (`brand_only=True`; `perk`/`munch` leak key into product_terms). All verified real brands — fix via contextual binding, NOT removal. Full audit in `scratch/stage3_12/brand_ambiguity_audit.json`.
- **P2 — missing categories:** `Diapers`/`Baby Wipes`/`Formula Milk` → Other/misclassified; `Frozen Peas` → fresh produce (`is_fresh_produce=True`); `Ready Meal` → Other. Design ready in `scratch/stage3_12/`.
- **P3 — `perk`→Cadbury, `munch`→Nestle:** canonical≠key causes `product_terms=['perk']`/`['munch']` leak.
- **P3 — Tamil/Tanglish gaps:** zero baby-care/frozen dictionary entries; candidates marked NEEDS VALIDATION.
- **P3 — evaluator provenance** unresolved (`PENDING-HUMAN`).
- **P3 — pre-existing trailing whitespace** in some staged files (`git diff --cached --check` noise; unstaged diff is clean).

---

## 9. ENVIRONMENT & RUN

```bash
# Backend
.venv\Scripts\python.exe -m uvicorn app.main:app --app-dir backend --port 8001
# Frontend
cd frontend && npm run dev        # :5173, proxies /api -> :8001
# Tests
.venv\Scripts\python.exe -m pytest backend/tests/ -q
```

`.env.example` → `.env`: `APP_ENV`, `BACKEND_PORT=8001`, `FRONTEND_URL`, `MONGODB_URI`/`MONGODB_DATABASE=image_search_db`/`MONGODB_COLLECTION=Image_Search`, `DATABASE_BACKEND=sqlite` fallback, `SQLITE_DB_PATH`, `OPENVERSE_CLIENT_ID/SECRET` (optional), `TAVILY_API_KEY(+_FALLBACK)`, `TAVILY_ENABLED=false`, AI keys for optional verification (`GEMINI_/GROQ_/OPENAI_` per provider files — check `app/providers/*.py` for exact names), `MIN_RELEVANCE_THRESHOLD` (default 0.70), `SEARCH_TIMEOUT_SECONDS` (35).

---

## 10. GIT STATE — IMPORTANT

- HEAD = `44ad524d935857416804f022a0700ee07c080857` ("Initial commit").
- **~70 files STAGED** (all Phase 1–3 work: auth, providers, services, tests, frontend) — this staged set is intentional; **do NOT commit/stash/reset/unstage without user approval**.
- Unstaged modifications on top of staged versions (e.g. `image_ranker.py`, `query_processor.py`, `image_validator.py`, `language_translator.py` show `MM`).
- Untracked: stage test files 3.3.1/3.5/3.6/3.10/3.11, `scratch/stage3_*/` eval dirs, `.kilo/`, `PROJECT_HANDOFF*.md`, `scratch/verify_mongo_cache.py`, `test_batch.py` (modified).
- `git diff --check` (unstaged) clean; `--cached --check` shows pre-existing trailing whitespace in staged files — leave as-is.

---

## 11. RECOMMENDED NEXT STEPS (priority order)

1. **Stage 3.13 (approved design, awaiting go):** implement `scratch/stage3_12/` spec — Baby Care + Frozen/RTE categories, `is_fresh_produce` frozen suppression, provider mapping, `AMBIGUOUS_BRAND_KEYS` contextual binding, regression tests. English keywords only; defer Tamil baby/frozen entries pending native validation.
2. Re-run benchmark (`scratch/stage3_11/run_benchmark.py`) + full suite after implementation.
3. Optional new human-labeled eval (reuse `scratch/stage3_9/` labeler pattern) to confirm no visual regressions.
4. Future candidates: image-content verification for neutral-title assets; baby/frozen brand catalog additions with demand evidence; resolve evaluator provenance.

---

## 12. FILE MAP (quick reference)

```
backend/app/
  main.py                  FastAPI app, lifespan DB migrations, routers
  thresholds.py            MIN_RELEVANCE_THRESHOLD=0.70, timeouts, is_relevant_score()
  api/{search,products,images,categories}.py
  auth/{__init__,dependencies,keys,inventory}.py
  database/{connection,mongodb}.py
  models/{product,tenant}.py
  providers/{base,ddgs,openfoodfacts,openbeautyfacts,openproductsfacts,openverse,wikimedia,tavily,ai_base,ai_manager,gemini,groq,openai_vision}.py
  schemas/image_schema.py  ImageResult/SearchResponse/Batch*/ProductSave*/SavedProduct*
  services/{query_processor,language_translator,image_search,image_search_manager,image_ranker,image_validator,image_validator_groq,telemetry}.py
backend/tests/             ~30 test files (see §7)
backend/scripts/          provision_tenant.py, test_provider.py
frontend/src/{components,pages,services/api.js}  React UI
scratch/stage3_*/         evaluation artifacts (preserve)
PROJECT_HANDOFF.md        shorter version of this doc
```
