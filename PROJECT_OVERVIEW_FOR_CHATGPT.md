# StoreImage Finder — Complete Project Overview (for ChatGPT / another AI)

> **How to use:** Copy everything below the line and paste it into ChatGPT, then ask your improvement question (suggested prompt at the end, §15).
> Repo: `D:\Task\Image_Search` · Platform: Windows 11 / PowerShell · Python venv: `.venv\Scripts\python.exe` · HEAD: `44ad524` (initial commit) + a large staged changeset, **not yet committed** (see §12).

---

## 1. What this project is

**StoreImage Finder** is a departmental-store **product image search engine + catalogue builder** for store owners, retail employees and inventory managers (target: Tamil Nadu, India).

- User types a product query in **English, Tamil script, or Tanglish** (romanised Tamil) — e.g. `தக்காளி`, `thakkali`, `aavin paal`, `Tata Salt`, `Parle-G`.
- Backend translates/normalises the query, detects **brand + category**, searches **open public image repositories**, validates/ranks/dedupes results, and returns up to 5 **genuine product photographs** with source, licence and creator attribution.
- User can **save** chosen products to a personal catalogue (SQLite + optional MongoDB cache) and browse/delete them.
- It can also **batch-search** (≤50 queries, e.g. from a spreadsheet) and **forward** clean results to an external API/webhook (`POST /api/search/forward`).

### Golden rules (non-negotiable, inherited from product owner)

1. **Never fabricate** product names, brands, licences or image URLs.
2. **Never AI-generate** product photos. AI (Gemini/Groq/OpenAI Vision, optional & disabled by default) may only *verify* retrieved images, never create them.
3. **Lightweight**: must run comfortably on an 8 GB RAM laptop, <~120 MB RAM in operation. No local LLMs, no paid subscriptions required.
4. **Single relevance contract**: minimum relevance **0.70** everywhere (ranker, fallback counting, cache store/retrieval). Score == 0.70 is accepted.
5. **Provider order is frozen**: DDGS first → category fact providers → Openverse → Tavily (last, disabled by default).
6. **Do not weaken security**: API-key auth, tenant isolation, SSRF protection, image-proxy validation, CORS, debug-endpoint gating.
7. **Do not introduce new search providers** or redesign architecture without explicit approval (per Stage 3.2.2 scope).

---

## 2. Tech stack

| Layer | Tech |
|---|---|
| Backend | FastAPI + Uvicorn, Python 3.12 (`backend/`, package `app`) |
| Catalogue DB | SQLite via SQLAlchemy 2.0 (`app/database/connection.py`, `app/models/product.py`) |
| Search cache | MongoDB via PyMongo (`app/database/mongodb.py`) — optional; falls back to SQLite-only |
| Auth / tenancy | API keys (hashed, multi-generation secret rotation) + tenants (`app/auth/`, `app/models/tenant.py`, `backend/scripts/provision_tenant.py`) |
| Frontend | React 19 + Vite 6 + plain CSS + Lucide icons, Axios (`frontend/`) |
| HTTP | httpx (async, pooled: `max_keepalive=10`, `max_connections=20`) |
| Image libs | Pillow |
| Providers SDKs | `ddgs>=0.2.1`, `tavily-python` (optional), `groq` (optional AI verify) |
| Tests | pytest + pytest-asyncio + FastAPI TestClient, in-memory SQLite |

**Ports:** backend `8001` (`BACKEND_PORT`), frontend Vite `:5173` (proxies `/api → :8001`).

**Size:** ~8,600 LOC (backend `app/` + frontend `src/`), 43 backend Python files, 31 test files, **397 tests collected**.

---

## 3. Architecture & request pipeline

```
Browser (React :5173)
   │  GET /api/search?q=...&limit=5&category=all   (optional X-API-Key header)
   ▼
FastAPI (app/main.py) ── CORS ── lifespan: DB init, secret-registry validation, legacy-tenant backfill
   ▼
API layer (app/api/)
   ├─ search.py     → pipeline orchestration per request
   ├─ products.py   → saved catalogue CRUD (tenant-scoped)
   ├─ images.py     → SSRF-safe image proxy  GET /api/images/proxy
   └─ categories.py → GET /api/categories
   ▼
1) Auth      app/auth/dependencies.py — API key → tenant; anonymous allowed only if API_KEYS_ENABLED=false / no key configured (tenant = legacy)
2) Query     app/services/query_processor.py::process_query()
   ├─ language_translator.py — offline dictionaries ONLY (no network):
   │    TAMIL_SCRIPT_MAP ~140 words, TANGLISH_MAP ~170 terms, COMMON_TERM_SPLITS ~30 glued-word fixes
   │    (milkbikis→milk bikis, aavinpaal→aavin milk). Tamil detected via Unicode U+0B80–U+0BFF.
   ├─ KNOWN_BRANDS ~150 entries dict[key]=(Canonical, Category), longest-match-first, \b boundaries
   │    (incl. TN brands: Aavin, Aachi, Sakthi, Idhayam, Hatsun, Leo, Narasus, Cothas…)
   ├─ brand extraction → is_brand_only / identity_phrase (e.g. "parle-g", "tata salt" carry product identity)
   └─ category classification → CATEGORY_KEYWORDS + processed_food guard
      (potato chips / apple juice / tomato ketchup ≠ fresh produce) + is_fresh_produce flag
3) Providers app/services/image_search_manager.py::ImageSearchManager
   └─ get_providers_for_category(): FV→OFF, PersonalCare→OBF+OFF, Household→OPF+OFF,
      Groceries/Snacks→OFF, else OFF+OBF+OPF; Openverse always secondary.
      All providers run via asyncio.gather with per-provider timeouts (fault-tolerant:
      one timeout/rate-limit does not fail the others). Overall budget 35s + 2s grace.
4) Validation app/services/image_validator.py — URL syntax, SSRF allowlist (private-IP/DNS
   fail-closed), MAX_IMAGE_SIZE_BYTES, redirect-hop validation, URL+visual dedupe,
   tracking-param stripping. Optional: image_validator_groq.py AI pass.
5) Ranking   app/services/image_ranker.py::calculate_relevance() → (score 0–1, match_type)
6) Cache     app/database/mongodb.py — relevance-scored docs per tenant+query; legacy docs
   rescored on read with the live query category; explicit ?category= bypasses cache.
7) Telemetry app/services/telemetry.py — privacy-safe structured events; query_id = HMAC-SHA256
   ONLY if TELEMETRY_HASH_SECRET set (never falls back to API_KEY_HASH_SECRET). Raw queries never logged.
8) Response  app/schemas/image_schema.py → SearchResponse{query, original_query, detected_language,
   translated_query, brand, category, unbranded_only, total_results, results[]}
```

### Relevance ranking (deterministic, no ML)

`match_type` values: `exact_product` (0.95–1.00 branded / 0.90–0.95 generic) · `same_brand` (0.80–0.89) · `category_match` (≥0.85) · `generic_keyword` · negative caps 0.20–0.35 for competing-brand / wrong-form / negative-keyword hits (e.g. *tomato* rejects *tomato ketchup*; *milk* rejects *milk powder* unless asked).

- Token overlap (Jaccard-ish) between query/cleaned terms and candidate title.
- Known-brand detection in title/provider brand field; competing brand in a branded query → hard penalty.
- Mockup/stock-asset penalty: titles containing mockup/template/psd/clipart/"packaging design"/"vector illustration" etc. downgrade `exact_product → generic_keyword @ 0.60` (filtered out).
- Sesame↔gingelly synonym bridge (`PRODUCT_SYNONYMS`).
- `rank_and_filter_results()` sorts by (relevance, match-type weight, unbranded preference, thumbnail presence), drops <0.70, returns top `limit` (default 5).
- Thresholds centralised in `app/thresholds.py`: `MIN_RELEVANCE_THRESHOLD=0.70` (env-overridable), `SEARCH_TIMEOUT_SECONDS=35`, `is_relevant_score()` is the *only* relevance check.

---

## 4. Repo structure (current)

```
D:\Task\Image_Search\
├── backend/
│   ├── app/
│   │   ├── main.py                  # FastAPI app, CORS, lifespan, /health
│   │   ├── thresholds.py            # 0.70 contract, timeouts
│   │   ├── api/        search.py · products.py · images.py · categories.py
│   │   ├── auth/       dependencies.py · keys.py · inventory.py  (API-key + tenant)
│   │   ├── providers/  base.py · ddgs.py · openfoodfacts.py · openbeautyfacts.py
│   │   │               openproductsfacts.py · openverse.py · wikimedia.py · tavily.py
│   │   │               ai_base.py · ai_manager.py · gemini.py · groq.py · openai_vision.py
│   │   ├── services/   query_processor.py · language_translator.py · image_search.py
│   │   │               image_search_manager.py · image_ranker.py
│   │   │               image_validator.py · image_validator_groq.py · telemetry.py
│   │   ├── database/   connection.py (SQLite) · mongodb.py (cache)
│   │   ├── models/     product.py (SavedProduct) · tenant.py (Tenant, ApiKey)
│   │   └── schemas/    image_schema.py (ImageResult, SearchResponse, batch/product schemas)
│   ├── scripts/        provision_tenant.py · test_provider.py
│   ├── tests/          ~30 files, 397 tests (see §10)
│   └── requirements.txt
├── frontend/
│   └── src/
│       ├── components/ Header · SearchBar · CategoryFilter · ImageCard
│       │               ImageGallery · ProductDetailModal · SourceFilter
│       ├── pages/      Home.jsx · SavedProducts.jsx
│       ├── services/   api.js (Axios client)
│       └── App.jsx · main.jsx · index.css
├── scratch/stage3_*/   # evaluation artifacts — PRESERVE, do not delete (see §9)
├── storage/selected_images/   # local permitted-image storage mount (/static/images)
├── .env.example · .gitignore · README.md
├── run_backend.py · sync_to_mongo.py · test_batch.py · verify_tn_suite.py (manual helpers)
└── PROJECT_HANDOFF.md · PROJECT_HANDOFF_FULL.md (handoff notes)
```

---

## 5. Providers (frozen order: DDGS → fact providers → Openverse → Tavily)

| # | Provider | File | Departments | Endpoint / notes | Licence |
|---|---|---|---|---|---|
| 1 | **DDGS** (primary) | `providers/ddgs.py` | General web images | DuckDuckGo via `ddgs` lib | DDGS terms |
| 2 | Open Food Facts | `openfoodfacts.py` | Groceries, food, snacks, beverages | `world.openfoodfacts.org/cgi/search.pl` | ODbL / CC BY-SA |
| 3 | Open Beauty Facts | `openbeautyfacts.py` | Personal care, cosmetics, soap | `world.openbeautyfacts.org/...` | ODbL / CC BY-SA |
| 4 | Open Products Facts | `openproductsfacts.py` | Household, cleaning, consumer goods | `world.openproductsfacts.org/...` | ODbL / CC BY-SA |
| 5 | Openverse | `openverse.py` | CC images fallback (always secondary) | `api.openverse.org/v1/images/` | CC BY / CC0 / PDM |
| — | Wikimedia Commons | `wikimedia.py` | **Disabled**, not run automatically | — | CC |
| 6 | Tavily | `tavily.py` | Paid web search, **last resort** | `TAVILY_ENABLED=false` default; budgets: 1/search, 5/batch; only if free results < `MIN_FREE_RESULTS=3` | Tavily |

Optional **AI verification** (never generation): `ai_manager.py` fans out to Gemini / Groq Vision / OpenAI Vision, sets `ai_verified, ai_confidence, ai_product_match, ai_brand_match, ai_category_match, ai_reasoning` on each result. Disabled by default (`AI_VERIFICATION_ENABLED=false`).

Fallback rule: if DDGS yields <5 relevant results (≥0.70), fact providers/Openverse engage; Tavily only if still short and enabled+b within budget.

---

## 6. API surface

| Method & path | Auth | Purpose |
|---|---|---|
| `GET /health`, `GET /`, `GET /swagger→/docs` | none | Health (DB + provider status), root, docs redirect |
| `GET /api/search?q=&limit=5&category=all&unbranded=` | API key* | Single search (main endpoint) |
| `POST /api/search/batch` | API key* | Batch search ≤50 queries |
| `POST /api/search/forward` | API key* | Search + forward clean results to external API/webhook (host allowlist) |
| `GET /api/search/debug/providers`, `GET /api/search/debug/provider/{name}` | gated | Provider debug — **disabled by default** (`DEBUG_ENDPOINTS_ENABLED=false`) |
| `POST /api/products/save` | tenant | Save product to catalogue |
| `GET /api/products/saved`, `GET /api/products/{id}` | tenant | List / fetch saved products (newest first) |
| `DELETE /api/products/{id}` | tenant owner | Delete saved product |
| `GET /api/images/proxy?url=` | SSRF-validated | Safe image proxy (private-IP/DNS/redirect checks, size cap) |
| `GET /api/categories` | none | Categories + sample queries |

\* Auth behaviour: if `API_KEYS_ENABLED=true` (production default) keys are required and tenant-isolated; anonymous search works in dev or with a mocked dependency in tests. Keys are HMAC-hashed (`API_KEY_HASH_SECRET`, supports multi-generation registry `API_KEY_SECRETS=1:..,2:..` + `API_KEY_CURRENT_GENERATION` for rotation). Provision via `backend/scripts/provision_tenant.py`.

**Response schema** (`ImageResult`): `product_name, brand, category, image_url, thumbnail_url, source, source_url, license, creator, match_type, relevance, is_unbranded, ai_*`. Example relevance: Tata Salt → `exact_product @ 0.98`.

---

## 7. Categories & multilingual support

**Implemented categories** (constants in `query_processor.py`): Packaged Groceries · Fruits & Vegetables · Personal Care · Household Products · Beverages & Snacks · Other.

**Language support** (all offline dictionaries, zero external calls):
- Tamil script (~140 words): `தக்காளி→tomato`, `டாடா உப்பு→tata salt`, `நல்லெண்ணெய்→gingelly oil (sesame oil)`
- Tanglish (~170 terms): `thakkali→tomato`, `vengayam→onion`, `aavin paal→aavin milk`, `Dove soapu→dove soap`
- Glued-word splits: `milkbikis`, `aavinpaal` … Response includes `detected_language ∈ {english,tamil,tanglish}` badges in UI.

**Designed but NOT implemented** (Stage 3.12 spec ready in `scratch/stage3_12/`): `Baby Care` (diapers, wipes, formula milk separation rule) and `Frozen and Ready-to-Eat` (frozen-peas must not be fresh produce; provider map OFF+OPF). Awaiting implementation approval.

---

## 8. Security model (do not weaken)

- **API keys**: stored hashed only; multi-generation secret registry with fail-closed startup validation in production (invalid/missing config aborts boot; dev fallback only for `APP_ENV=development|local|test`).
- **Tenant isolation**: cache keys, Mongo collections (`get_tenant_collection`) and saved products are tenant-scoped; cross-tenant access returns 404. Legacy tenant (`legacy-tenant`) backfilled at startup for pre-auth data.
- **SSRF / image proxy**: domain allowlist, private-IP rejection, DNS-failure-closed, redirect-target re-validation, max size (`IMAGE_MAX_SIZE_MB=10`), timeout. Tested in `test_security_phase1.py`.
- **CORS**: explicit origins only (`ALLOWED_ORIGINS`); production with none set = deny all; dev regex `^http://(localhost|127.0.0.1):\d+$`. No wildcard+credentials.
- **Privacy**: raw query text must never appear in logs (log length/category/query_id only); telemetry `query_id` = HMAC-SHA256 with **dedicated** `TELEMETRY_HASH_SECRET` only (no fallback to API-key secret, no hardcoded secret; missing secret ⇒ no ID). No credentials/URIs in logs.

---

## 9. Evaluation history & measured quality

| Stage | Artifact (`scratch/…`, preserve) | Outcome |
|---|---|---|
| 3.3 | `stage3_3/results.json` — 12 approved live queries captured | retrieval snapshot (pre-ranker-fixes) |
| 3.4 | `stage3_4/manifest.json`, 55 images, 7 contact sheets | visual-audit population (no labels) |
| 3.8 | `stage3_8/dataset.json` (74 offline cases), `metrics.json` | offline baseline; visual metrics NOT CALCULABLE |
| 3.9 | `stage3_9/labels.json` (55/55 human-labelled), `FINAL_REPORT.md` | **human visual metrics below** |
| 3.10 | code+tests | sesame↔gingelly synonym |
| 3.11 | `stage3_11/benchmark_results.json` (65-case offline benchmark) | 65/65 OK after 2 fixes |
| 3.12 | `stage3_12/category_design.json`, `brand_ambiguity_audit.json` | design only, awaiting approval |

**Human visual metrics (Stage 3.9.1):** Precision@1 = **0.9167** (11/12) · Precision@5 = **0.8364** (46/55 relevant) · Exact-product P@1 = 0.75, P@5 = 0.5636 · Branded top-1 relevant 4/4 · Wrong-product 1/55 · Broken images 0.
Label scale: 3=exact product+brand+variant, 2=correct product+brand (minor variant), 1=category/uncertain, 0=wrong, −1=broken. Relevant={2,3}.
Worst queries: `நல்லெண்ணெய்` (1/5), `nallennai` (3/5), `paal/பால்` (all label-2), `Colgate Toothpaste` (1/3).
⚠️ Caveat: `labels.json.evaluator = "PENDING-HUMAN"` — provenance unconfirmed.
**Release verdict so far: READY WITH LIMITATIONS.**

---

## 10. Tests (397 collected, all offline)

```powershell
.venv\Scripts\python.exe -m pytest backend/tests/ -q     # main suite
.venv\Scripts\python.exe -m pytest backend/ -q           # full backend suite
.venv\Scripts\python.exe -m pytest backend/tests/test_stage3_2_1_corrections.py -q
```

Key files: `test_image_ranker.py`, `test_query_processor.py`, `test_image_validator.py`, `test_providers.py`, `test_api_endpoints.py`, `test_multilingual.py`, `test_unbranded_search.py`, `test_auth_tenant.py`, `test_security_phase1.py`, `test_phase1b3*.py` (secret rotation), `test_stage2_2_*` (fallback/cache/telemetry), `test_stage3_2_*` (correctness/brand-identity), `test_stage3_2_2_*` (brand-only, query-logging privacy, telemetry secret, live-provider mocking), `test_stage3_5/3_6_*` (mockups/stock titles), `test_stage3_10_*`, `test_stage3_11_benchmark.py`, `test_tavily_provider.py`.
Normal tests must require **no network** (provider calls mocked; genuine live tests gated behind `RUN_LIVE_PROVIDER_TESTS=true`).

---

## 11. Run instructions (Windows PowerShell)

```powershell
# Backend (from repo root)
.venv\Scripts\python.exe -m uvicorn app.main:app --app-dir backend --port 8001
# Docs: http://127.0.0.1:8001/docs   Health: http://127.0.0.1:8001/health

# Frontend (second terminal)
cd frontend; npm install; npm run dev        # http://localhost:5173

# Config: Copy-Item .env.example .env  then fill values (see .env.example — 139 lines, fully documented)
```

Required env (prod): `API_KEY_HASH_SECRET`, `API_KEYS_ENABLED=true`, `TELEMETRY_HASH_SECRET` (dedicated), `MONGODB_URI` (optional, SQLite fallback), `ALLOWED_ORIGINS`. Optional: `TAVILY_API_KEY`, `OPENVERSE_CLIENT_ID/SECRET`, AI keys (`GEMINI_API_KEY`, `GROQ_API_KEY`, `OPENAI_API_KEY`), `MIN_RELEVANCE_THRESHOLD`, `SEARCH_TIMEOUT_SECONDS`.

---

## 12. ⚠️ Git state — read before touching anything

- HEAD = `44ad524` "Initial commit". **~70 files are STAGED** (all Phase 1–3.2.2 work) and **must not be committed/stashed/reset/unstaged without explicit user approval**. Several files are `MM` (staged + further unstaged edits: `image_ranker.py`, `image_validator.py`, `language_translator.py`, `query_processor.py`).
- Untracked: stage test files (3.3.1, 3.5, 3.6, 3.10, 3.11), `scratch/stage3_*/` eval artifacts, `.kilo/`, `PROJECT_HANDOFF*.md`, `test_batch.py` (modified, unstaged).
- `.gitignore` had to be fixed (staged `M .gitignore`): `/tests/` → replaced so `backend/tests/` is trackable while root `/tests/` stays excluded. `.env`, `*.db`, `.venv/`, `node_modules/` are ignored — **never stage secrets or DBs**.

---

## 13. Known issues / open findings (prioritised)

| Pri | Issue |
|---|---|
| **P0/P1 (Stage 3.2.2)** | Brand-only matching: `Aavin` incorrectly marks Aavin Ghee/Curd as `exact_product`; `Parle-G` can accept Parle Milk. Fix in progress: separate exact vs same-brand vs brand-only, never claim exact for brand-only, keep ≥0.70, reject competing brands; `Parle-G` (identity phrase) ≠ broad `Parle`. Tests: `test_stage3_2_2_brand_only.py`. |
| **P2** | Raw-query logging: some log lines still include query text (`Searching providers for '…'`, cache-hit lines). Fix: replace with length/category/HMAC `query_id` only; regression tests `test_stage3_2_2_query_logging.py`. |
| **P2** | Telemetry secret coupling: was `API_KEY_HASH_SECRET → TELEMETRY_HASH_SECRET`; must be dedicated-only (`test_stage3_2_2_telemetry_secret.py`). |
| **P2** | Common-word brand keys (`hit, wheel, vim, rin, comfort, naga, perk, munch, boost…`) bind brands on bare queries; need contextual binding, NOT removal (audit: `scratch/stage3_12/brand_ambiguity_audit.json`). |
| **P2** | Missing categories: Baby Care + Frozen/RTE not implemented (spec ready, §7). |
| **P3** | Neutral-title stock assets (`"Premium Photo \| Milk pack isolated"`) can still score `exact_product` — needs image-content verification (AI validators exist, not wired into ranking). |
| **P3** | Tamil/Tanglish gaps for baby/frozen terms (needs native validation); evaluator provenance (`PENDING-HUMAN`); `perk/munch` canonical≠key term leak. |

**Stage history:** 1 (core search+providers) → 1b (auth/tenants/secret rotation) → 2 (DDGS-first fallback, Mongo cache, telemetry, relevance contract) → 3.2/3.2.1 (correctness, brand identity, `is_relevant_score` unification) → 3.2.2 (reproducibility, brand-only, privacy hardening — **current**) → 3.3 eval → 3.5/3.6 mockup/stock penalties → 3.8–3.9 human visual eval → 3.10 sesame synonym → 3.11 category benchmark → 3.12 category design (unimplemented).

---

## 14. Constraints for any improvement proposal

1. Preserve all Stage 1–3.2.2 functionality; **no architecture/provider changes**, no new providers, no enabling Tavily, no SearXNG.
2. Keep DDGS-first order, 0.70 threshold, offline-first (no mandatory external calls in tests or startup).
3. Never weaken auth/tenant/SSRF/CORS/proxy security; never log raw queries or secrets.
4. Stay 8 GB-RAM friendly; prefer deterministic dictionary/token logic over ML models.
5. Every change needs regression tests; normal suite (`pytest backend/tests/ -q`, 397 tests) must stay green offline.
6. Respect licence/attribution propagation (source, licence, creator on every result).

---

## 15. Suggested prompt to ChatGPT (customise the bracketed part)

> "Based on the project overview above, act as a senior staff/full-stack engineer reviewing my **StoreImage Finder** project (FastAPI + React, Tamil/Tanglish product image search for TN departmental stores).
> Please [review and propose improvements / prioritise a roadmap / debug X / design feature Y — pick one].
> Constraints: preserve DDGS-first provider order, 0.70 relevance contract, offline tests, 8 GB RAM budget, all existing security (API-key tenancy, SSRF proxy, CORS); **do not** invent new providers, fabricate data, or propose AI-generated images; never log raw queries or secrets.
> For each suggestion give: problem it solves, concrete files to change, rough effort/risk, and the tests that would prove it. Separate quick wins (<1 day) from larger investments. Flag anything that conflicts with the constraints in §14."

**Good first questions to ask ChatGPT:**
1. "Prioritise the top 10 improvements from §13 + §9 metrics — impact vs effort."
2. "Design the Stage 3.13 implementation for Baby Care + Frozen/RTE categories from the §7 spec."
3. "How should brand-only matching be scored so Aavin/Colgate pass ≥0.70 as same_brand but Parle-G rejects Parle Milk?"
4. "Review the ranking pipeline (§3) for precision@5 — what deterministic signals am I missing?"
5. "Propose a production deployment plan (auth secrets, Mongo/SQLite, CORS, proxy) for a single small VPS."

---

*Overview generated 2026-12-10 from repo inspection (README, PROJECT_HANDOFF_FULL.md, source tree, git status, .env.example). If code has changed since, re-check `git status` and `backend/app/services/query_processor.py` / `image_ranker.py` first.*
