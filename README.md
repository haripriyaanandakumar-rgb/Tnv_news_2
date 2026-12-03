# TNV News — Tamil Nadu Volunteers News Platform

Full-stack digital journalism and district newsroom platform for Tamil Nadu's 38 districts, built with **React 18 + TypeScript + Vite** and **FastAPI + SQLAlchemy 2.0 + Supabase PostgreSQL & Storage**.

---

## Key Features

- **Public Newsroom**: Featured story carousel, latest & popular news feeds, category navigation, full-text/keyword search, and all 38 Tamil Nadu district pages.
- **Reader Engagement**: Likes, bookmarks (Saved Stories), threaded comments with reply/edit/soft-delete, deduplicated article view tracking, and personal reading analytics.
- **Role-Based Editorial Workflow (`RBAC`)**:
  - `reader`: Public browsing, likes, bookmarks, comments, district subscriptions, content reporting, personal reading analytics.
  - `volunteer`: Draft creation, media attachment, submission for editorial review, workflow history, and article status tracking (`My Articles`).
  - `editor`: District-scoped Stage 2 editorial review queue (approve/reject with feedback), district breaking news management, and district moderation reports.
  - `admin` / `super_admin`: Final publication (and admin bypass), homepage featured story curation, breaking news ticker management with expiry/reactivation, category CRUD, moderation resolution, E-Paper PDF publishing, and user/role/district assignment management.
- **Digital E-Paper Module**: Private Supabase Storage PDF upload (`pypdf` metadata/page-count inspection, 50 MB limit), draft/publish/archive lifecycle, signed inline viewing URLs, and signed attachment download URLs.
- **Notifications & Subscriptions**: In-app notification inbox, unread badge, per-user notification preferences, district article/E-Paper subscriptions, breaking news ticker alerts, and double-opt-in newsletter (`confirm` / `unsubscribe`) with optional SMTP delivery.

---

## Project Structure

```text
.
├── src/                        # React + TypeScript + Vite frontend
│   ├── context/                # AuthContext (JWT refresh/RBAC) & TaxonomyContext
│   ├── lib/                    # API client (src/lib/api.ts) & formatters
│   ├── pages/                  # Role & feature views (Admin, Editor, E-Paper, Write, Profile, etc.)
│   ├── types/                  # TypeScript API contracts (src/types/api.ts)
│   ├── App.tsx                 # Router & shell integration
│   ├── components.tsx          # Cards, Carousel, Auth, Comments, Banners
│   ├── layout.tsx              # Sticky Ticker, Header, CategoryBar, DistrictSidebar, Right Rail
│   └── pages.tsx               # Home, Latest/Popular listings, Saved, Districts, Article detail
├── backend/                    # FastAPI + SQLAlchemy 2.0 backend
│   ├── alembic/                # Alembic migrations (current head: d99276d78bff)
│   ├── app/
│   │   ├── api/v1/routers/     # Modular REST routers (/api/v1/*) & /health
│   │   ├── core/               # Settings validation, JWT/Argon2 security, rate limits, logging
│   │   ├── db/                 # Async/sync SQLAlchemy engines & taxonomy/admin seeder
│   │   ├── models/             # SQLAlchemy 2.0 ORM models
│   │   ├── schemas/            # Pydantic v2 request/response schemas
│   │   └── services/           # Business logic, Supabase Storage, SMTP queue
│   ├── tests/                  # Pytest integration & security regression suite (69 tests)
│   ├── .env.example            # Safe development env template
│   ├── .env.production.example # Safe production env template (placeholders only)
│   └── requirements.txt        # Python dependencies
├── .env.example                # Frontend build-time env template (VITE_API_BASE_URL)
├── DEPLOYMENT.md               # Same-origin production deployment guide (Nginx + Uvicorn + Dist)
├── RENDER_DEPLOYMENT.md        # Separate-origin Render backend deployment guide
└── render.yaml                 # Render Web Service Blueprint
```

---

## Prerequisites

- **Node.js** `>= 20` and `npm`
- **Python** `3.12+` (verified on `3.13.7`)
- **Supabase Project** (PostgreSQL database + Storage)

---

## Local Development Setup

### 1. Backend Setup (`backend/`)

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
```

Edit `backend/.env` with your real values (never commit `backend/.env`):
- `DATABASE_URL` (`postgresql+asyncpg://...`) and `DATABASE_URL_SYNC` (`postgresql+psycopg://...`)
- `JWT_SECRET_KEY` — generate with `python -c "import secrets; print(secrets.token_urlsafe(48))"`
- `SUPABASE_URL` and `SUPABASE_SERVICE_ROLE_KEY` (supports both `sb_secret_...` and legacy JWT service-role keys)
- `SEED_ADMIN_EMAIL` / `SEED_ADMIN_PASSWORD`

Apply migrations, seed Tamil Nadu's 38 districts, 8 default categories, and initial Super Admin, then start FastAPI:

```powershell
alembic upgrade head
python -m app.db.seed
uvicorn app.main:app --reload --port 8000
```

- API Docs: `http://127.0.0.1:8000/docs`
- Health Check: `http://127.0.0.1:8000/health`

### 2. Frontend Setup (Repository Root)

```powershell
npm ci
Copy-Item .env.example .env
```

- **Local dev against local backend (`http://127.0.0.1:8000`)**: leave `VITE_API_BASE_URL=` blank in `.env`; Vite automatically proxies `/api/*` and `/health` via [vite.config.ts](vite.config.ts).
- **Local dev proxied to Render (`https://tnv-news.onrender.com`)**: keep `VITE_API_BASE_URL=` blank and run:
  ```powershell
  $env:VITE_API_PROXY_TARGET="https://tnv-news.onrender.com"; npm run dev
  ```
- Open `http://localhost:5173`.

---

## Supabase Storage Setup

Two private buckets are used by [backend/app/services/storage_service.py](backend/app/services/storage_service.py):

| Env Var | Default Bucket | Recommended Access | Purpose |
|---|---|---|---|
| `SUPABASE_EPAPER_BUCKET` | `tnv-epaper` | Private (`SUPABASE_EPAPER_BUCKET_PUBLIC=false`) | E-Paper PDF editions via time-limited signed URLs |
| `SUPABASE_MEDIA_BUCKET` | `tnv-media` | Private (`false`) or Public (`true`) | Article cover images (max 5 MB) & videos (max 50 MB) |

> **Important**: Create both `tnv-epaper` (private) and `tnv-media` manually in Supabase Dashboard -> Storage before using live uploads in those modules. Never expose `SUPABASE_SERVICE_ROLE_KEY` to the frontend.

---

## Automated Tests & Build Verification

### Backend Regression Suite
```powershell
cd backend
.\.venv\Scripts\pytest.exe -v
```

### Frontend Typecheck, Lint & Production Build
```powershell
npm run typecheck
npm run lint
npm run build
```

---

## Production Deployment

- **Same-origin deployment (recommended for final production)**: Follow [DEPLOYMENT.md](DEPLOYMENT.md) and [backend/.env.production.example](backend/.env.production.example). Leave `VITE_API_BASE_URL` unset during `npm run build` so requests stay relative to `/api/v1`.
- **Separate-origin Render backend + Cloudflare Workers frontend**: Follow [RENDER_DEPLOYMENT.md](RENDER_DEPLOYMENT.md) and [render.yaml](render.yaml). Build the frontend with `VITE_API_BASE_URL=https://tnv-news.onrender.com` and configure Render `CORS_ORIGINS` with your exact `https://` frontend origin.
