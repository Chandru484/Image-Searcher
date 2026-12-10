# StoreImage Finder 🛒

**StoreImage Finder** is a departmental store product image search engine and catalogue builder designed for store owners, retail employees, and inventory managers. It retrieves **genuine, real-world product photographs** from open public repositories (DDGS, Open Food Facts, Open Beauty Facts, Open Products Facts, Openverse, and Tavily, when enabled) using asynchronous requests, intelligent query processing, URL validation, and deterministic relevance ranking.

> **Key Rule**: StoreImage Finder never fabricates product names, brands, licenses, or image URLs, and never uses AI generation as a substitute for authentic product packaging photos.

---

## 🌟 Key Features

- **Genuine Product Images**: Queries public open repositories for authentic packaging and produce photos.
- **Multilingual & Tanglish Search (NEW)**: Search in **English**, **Tamil** (e.g. தக்காளி, ஆப்பிள், டாடா உப்பு), or **Tanglish** (e.g. *thakkali*, *vengayam*, *Tata uppu*, *Dove soapu*). Automatically translated to English with detected language badges.
- **8 GB RAM Friendly**: Extremely lightweight Python backend and React frontend. Zero dependency on heavy local LLMs or paid AI subscriptions.
- **Intelligent Query Understanding**: Automatically detects brand names (e.g., *Tata*, *Aashirvaad*, *Parle*, *Dove*, *Colgate*, *Surf Excel*, *Pepsi*) and categorizes queries (Packaged Groceries, Fruits & Vegetables, Personal Care, Household Products, Beverages & Snacks).
- **Deterministic Multi-Tier Ranking with one relevance contract**:
  - `exact_product`: Exact product name and brand match (0.95 – 1.00), or exact item name match (0.90 – 0.95).
  - `same_brand`: Same brand in the appropriate category (0.80 – 0.89).
  - `category_match`: Relevant departmental category match (0.85 and above for brandless photos).
  - `generic_keyword`: Keyword or category evidence match.
  - **Minimum relevance is 0.70** (`MIN_RELEVANCE_THRESHOLD`). A score equal to 0.70 is accepted. The same 0.70 contract applies to ranking, fallback counting, cache storage and cache retrieval.
  - A plain product query rejects a different product form (for example *tomato* rejects *tomato ketchup*). An explicit form (*tomato ketchup*) is allowed.
  - A branded query rejects a different explicit brand, even when the provider has no brand metadata but the title names another known brand.
- **Deduplication & Image Validation**: Normalizes URLs, strips tracking query parameters, removes visual and URL duplicates, and verifies format syntax.
- **Fault-Tolerant Provider Routing**: Each provider executes independently via `asyncio.gather`. If one provider encounters network timeout or rate limits, other providers still succeed.
- **Catalogue & Offline Database**: Saves chosen products to a local SQLite database using SQLAlchemy, preserving provider name, source page link, original license terms, and author attribution.
- **Professional User Interface**: Built with React, Vite, CSS, and Lucide icons. Includes search bar with Enter-key support, 1-click example chips, category filters, loading skeleton, image detail modal, and saved catalogue view with deletion support.

---

## 🏛️ Architecture & Project Structure

```
store-image-finder/
├── backend/
│   ├── app/
│   │   ├── main.py                  # FastAPI application, CORS, lifespan & health check
│   │   ├── api/
│   │   │   ├── search.py            # GET /api/search (query, limit, category)
│   │   │   ├── products.py          # POST/GET/DELETE /api/products
│   │   │   └── categories.py        # GET /api/categories
│   │   ├── providers/
│   │   │   ├── base.py              # Abstract base provider class
│   │   │   ├── openfoodfacts.py     # Packaged groceries & beverages provider
│   │   │   ├── openbeautyfacts.py   # Personal care, cosmetics & soap provider
│   │   │   ├── openproductsfacts.py # Household & consumer goods provider
│   │   │   ├── ddgs.py              # DDGS image search provider (first)
│   │   │   ├── openverse.py         # Openverse CC images fallback provider
│   │   │   └── tavily.py            # Tavily image provider (disabled by default)
│   │   ├── services/
│   │   │   ├── query_processor.py   # Brand extraction & category classification
│   │   │   ├── image_search.py      # Unified concurrent search orchestrator
│   │   │   ├── image_validator.py   # URL syntax check & deduplication
│   │   │   └── image_ranker.py      # Deterministic relevance scoring (0.0 to 1.0)
│   │   ├── models/
│   │   │   └── product.py           # SQLAlchemy SavedProduct ORM model
│   │   ├── schemas/
│   │   │   └── image_schema.py      # Pydantic schemas (ImageResult, SearchResponse)
│   │   └── database/
│   │       └── connection.py        # SQLite engine & session management
│   ├── tests/
│   │   ├── conftest.py              # Test database & test fixtures
│   │   ├── test_query_processor.py  # Tests for brand & category detection
│   │   ├── test_image_ranker.py     # Tests for ranking scores & match types
│   │   ├── test_image_validator.py  # Tests for URL validation & deduplication
│   │   ├── test_providers.py        # Tests for provider parsing & error recovery
│   │   ├── test_api_endpoints.py    # Tests for all 8 specified queries & CRUD
│   │   └── fixtures/
│   │       └── sample_responses.py  # Mock provider payloads for tests
│   └── requirements.txt
├── frontend/
│   ├── src/
│   │   ├── components/
│   │   │   ├── Header.jsx           # Top navigation & saved count badge
│   │   │   ├── SearchBar.jsx        # Search input, Enter key, quick chips
│   │   │   ├── CategoryFilter.jsx   # Department pills (Groceries, Produce, etc.)
│   │   │   ├── ImageCard.jsx        # Product card with match badge & save button
│   │   │   ├── ImageGallery.jsx     # Responsive grid showing up to 5 genuine images
│   │   │   └── ProductDetailModal.jsx # Full-resolution preview & attribution
│   │   ├── pages/
│   │   │   ├── Home.jsx             # Search interface & loading skeletons
│   │   │   └── SavedProducts.jsx    # Catalogue manager with delete action
│   │   ├── services/
│   │   │   └── api.js               # Axios API client functions
│   │   ├── App.jsx                  # Main application container
│   │   ├── index.css                # Professional departmental-store styling
│   │   └── main.jsx
│   ├── package.json
│   ├── vite.config.js               # Vite config with API proxy
│   └── index.html
├── storage/
│   └── selected_images/             # Local storage folder for permitted images
├── .env.example
├── .gitignore
└── README.md
```

---

## 🔌 Image Providers

| Provider | Target Departments | API Endpoint | License / Attribution |
| :--- | :--- | :--- | :--- |
| **DDGS** | General web image search (primary) | DuckDuckGo Search (`ddgs` library) | DDGS search engine |
| **Open Food Facts** | Packaged Groceries, Food, Snacks, Beverages | `world.openfoodfacts.org/cgi/search.pl` | ODbL / Database Contents License (DbCL), CC BY-SA photos |
| **Open Beauty Facts** | Soaps, Shampoos, Cosmetics, Personal Care | `world.openbeautyfacts.org/cgi/search.pl` | ODbL / CC BY-SA |
| **Open Products Facts** | Detergents, Cleaning, Household Consumer Facts | `world.openproductsfacts.org/cgi/search.pl` | ODbL / CC BY-SA |
| **Openverse** | Additional open CC images fallback | `api.openverse.org/v1/images/` | Creative Commons (CC BY, CC0, PDM) |
| **Tavily** | Web image search (fallback, budget-controlled) | Tavily Search API (tavily-python SDK) | Tavily |

Provider order: DDGS, Open Food Facts, Open Beauty Facts, Open Products Facts, Openverse, Tavily.
Note: images from DDGS search engine are preferred. Wikimedia Commons is disabled and not run automatically. Tavily is disabled by default; it only runs when enabled and within its request budget.

---

## 📦 Unified JSON Schema

When querying `GET /api/search?q=Tata+Salt&limit=5&category=all`, the backend produces the standardized schema:

```json
{
  "query": "Tata Salt",
  "category": "Packaged Groceries",
  "total_results": 1,
  "results": [
    {
      "product_name": "Tata Salt Vacuum Evaporated Iodised Salt",
      "brand": "Tata",
      "category": "Packaged Groceries",
      "image_url": "https://images.openfoodfacts.org/images/products/890/103/038/3794/front_en.12.400.jpg",
      "thumbnail_url": "https://images.openfoodfacts.org/images/products/890/103/038/3794/front_en.12.200.jpg",
      "source": "Open Food Facts",
      "source_url": "https://world.openfoodfacts.org/product/8901030383794",
      "license": "ODbL / CC BY-SA 3.0 (Open Food Facts contributors)",
      "creator": "openfoodfacts-contributors",
      "match_type": "exact_product",
      "relevance": 0.98
    }
  ]
}
```

---

## 🚀 Installation & Execution Instructions (Windows PowerShell)

### Prerequisites
- Windows 10/11 with PowerShell.
- Python 3.12 installed.
- Node.js (v18+) installed.

### 1. Backend Setup
Open Windows PowerShell in the project root directory (`D:\Task\Image_Search`):

```powershell
# Navigate to backend directory
cd backend

# Create Python 3.12 virtual environment (if not already created)
py -3.12 -m venv venv

# Activate virtual environment
.\venv\Scripts\Activate.ps1

# Install backend dependencies
pip install -r requirements.txt

# Create .env from template (in project root)
cd ..
Copy-Item .env.example .env

# Start FastAPI backend server with Uvicorn
.\backend\venv\Scripts\uvicorn.exe app.main:app --app-dir backend --reload --host 127.0.0.1 --port 8000
```
- The backend API runs at: `http://127.0.0.1:8000`
- Interactive Swagger UI: `http://127.0.0.1:8000/docs`
- ReDoc Documentation: `http://127.0.0.1:8000/redoc`

### 2. Frontend Setup
Open a second PowerShell window:

```powershell
# Navigate to frontend directory
cd D:\Task\Image_Search\frontend

# Install node dependencies
npm install

# Start Vite development server
npm run dev
```
- Open your browser at: `http://localhost:5173`

---

## 🧪 Running Automated Tests

All tests are implemented using **Pytest** with comprehensive coverage of:
- Health and Categories endpoints.
- Empty and whitespace input validation.
- All required departmental store searches:
  - *Apple*, *Tata Salt*, *Aashirvaad Atta*, *Parle-G*, *Dove Soap*, *Colgate*, *Surf Excel*, *Pepsi*, *Tomato*, *Banana*.
- URL validation, tracking parameter normalization, and deduplication.
- Exact and same-brand relevance scoring.
- Provider error and timeout resilience.
- Full SQLite Catalogue CRUD flow (save, retrieve all, get by ID, delete).

Run the test suite:
```powershell
.\.venv\Scripts\python.exe -m pytest backend/tests/ -q
.\.venv\Scripts\python.exe -m pytest backend/ -q
```
All tests must pass. Do not hard-code a test count in this file; the suite grows.

---

## 🔍 API Endpoints Reference

| Method | Endpoint | Description |
| :--- | :--- | :--- |
| `GET` | `/health` | System health check, database status & registered provider endpoints |
| `GET` | `/api/search?q=apple&limit=5&category=all` | Search up to 5 real product images with relevance ranking |
| `GET` | `/api/categories` | List supported departmental categories and sample search queries |
| `POST` | `/api/products/save` | Save selected product to SQLite catalogue |
| `GET` | `/api/products/saved` | Retrieve all saved products ordered by newest first |
| `GET` | `/api/products/{id}` | Retrieve details of a single saved product |
| `DELETE` | `/api/products/{id}` | Remove a product from the saved catalogue |

---

## 💻 Hardware & Memory Optimization

- **RAM Footprint**: Under ~120 MB RAM in total operation.
- **No Heavy AI Models**: Uses deterministic Python string matching, token Jaccard similarity, and brand dictionary lookup.
- **Controlled Concurrency**: Asynchronous HTTP connection pool (`max_keepalive_connections=10`, `max_connections=20`) to prevent overwhelming memory or network bandwidth on standard 8 GB RAM laptops.
- **Streaming & Lightweight Headers**: Fetches image metadata and thumbnail links without downloading multi-megabyte raw photos unnecessarily.

---

## 📄 License & Attribution Compliance

StoreImage Finder complies with external provider terms of service:
- Identifies itself with a valid `User-Agent` string on all external requests.
- Preserves creator names and license strings (ODbL, CC BY-SA, CC BY, CC0, Public Domain).
- Provides direct links back to original provider product pages.
- Does not scrape or bypass provider endpoints.

---

## 🚀 Production Deployment

1. **Environment**: copy `.env.example` to `.env` and set `APP_ENV=production`.
2. **Required secrets**: set `API_KEY_HASH_SECRET` (random, >=32 chars), `API_KEY_SECRETS` + `API_KEY_CURRENT_GENERATION` (or single `API_KEY_HASH_SECRET`), `TELEMETRY_HASH_SECRET` (independent random secret), and `MONGODB_URI` if using MongoDB.
3. **CORS**: set `ALLOWED_ORIGINS` to the exact frontend origin(s), e.g. `https://app.example.com`. In production an empty value allows **no** origins (fail-closed).
4. **Providers**: DDGS-first order is default; Tavily stays disabled (`TAVILY_ENABLED=false`) unless explicitly enabled with a key. AI verification and CLIP stay disabled unless configured.
5. **Run**: `uvicorn app.main:app --app-dir backend --host 0.0.0.0 --port 8000` (no `--reload`). Build the frontend with `npm run build` and serve `frontend/dist` behind the same or a separate origin.
6. **Health check**: `GET /health` returns provider/database status for load balancers.
7. **Startup guards**: production startup fails closed if `API_KEY_HASH_SECRET` is missing, API keys are disabled, or the secret registry is invalid.
