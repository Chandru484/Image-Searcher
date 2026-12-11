# StoreImage Finder — Agent Instructions

## Governing quality contract

**Read `docs/PRODUCT_IMAGE_QUALITY_CONTRACT.md` before any change to search,
ranking, validation, caching, or provider code.** It is the permanent,
non-negotiable quality contract: authentic product identity is mandatory,
identity/presentation/provenance/rights are independent dimensions, zero
results beat wrong products, and existing identity protections must never be
weakened to increase result counts.

## Project layout

- `backend/` — FastAPI service (`app/services/` holds search, ranker,
  validator, provider manager; `app/database/mongodb.py` holds the shared
  Atlas query cache and API-key auth).
- `frontend/` — Vite/React app; API base via `VITE_API_BASE`
  (`frontend/src/services/apiConfig.js`).
- `scratch/` — gitignored investigation scripts and stage reports
  (`scratch/stage*/REPORT.md`).
- Deployed API: `https://storeimage-finder-api.onrender.com` (Render).
  Local and Render share the same MongoDB Atlas database — cache entries
  written locally are served by Render.

## Verification

- Backend tests: `.venv\Scripts\python.exe -m pytest backend/tests -x -q`
  (baseline ~633 passed, 1 skipped).
- Frontend: `cd frontend && npm test && npm run build`.

## Boundaries

- No paid APIs/providers without explicit approval.
- Never commit secrets or API keys; never write plaintext keys to disk.
- Preserve unrelated working-tree modifications.
