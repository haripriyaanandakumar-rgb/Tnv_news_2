# TNV News — Same-Origin Production Deployment Guide

This guide documents deploying the React SPA (`dist/`) and FastAPI backend (`backend/app/main.py`) on the **same platform under the same HTTPS domain**.

---

## 1. Architecture & Reverse Proxy Routing

The hosting platform's reverse proxy (Nginx, Caddy, or platform ingress) must:

1. **Terminate TLS (HTTPS)** and redirect all HTTP (`:80`) traffic to HTTPS (`:443`).
2. **Route backend endpoints BEFORE SPA static fallback**:
   - `/api/` (all `/api/v1/*` requests) -> `http://127.0.0.1:8000`
   - `/health` -> `http://127.0.0.1:8000`
3. **Serve React static assets** from `dist/` with SPA fallback (`try_files $uri $uri/ /index.html;`) **excluding** `/api/` and `/health` so unknown `/api/*` routes return FastAPI JSON `404` instead of `index.html`.
4. **Overwrite `X-Forwarded-For`** at the edge proxy (`proxy_set_header X-Forwarded-For $remote_addr;` or platform equivalent) so clients cannot spoof forwarded headers to bypass login or newsletter rate limits. Set `TRUST_PROXY_HEADERS=true` and `TRUSTED_PROXY_HOSTS=["127.0.0.1","::1"]` in backend production config.

### Reference Nginx Block

```nginx
server {
    listen 443 ssl http2;
    server_name news.example.org;

    root /var/www/tnv-news/dist;
    index index.html;

    # Backend API & health checks (never caught by SPA fallback)
    location ~ ^/(api|health)(/|$) {
        proxy_pass http://127.0.0.1:8000;
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $remote_addr;
        proxy_set_header X-Forwarded-Proto $scheme;
        client_max_body_size 55M;
    }

    # React SPA static files & fallback
    location / {
        try_files $uri $uri/ /index.html;
    }
}
```

---

## 2. Backend Worker & Process Setup

- Run **1 Uvicorn worker initially (`--workers 1`)** because `LoginRateLimiter` and `NewsletterRateLimiter` in `backend/app/core/rate_limit.py` store attempt windows in process memory. Scaling beyond 1 worker requires replacing the in-memory limiter with shared Redis or PostgreSQL rate tracking.
- Always run behind HTTPS so bearer JWTs, refresh tokens, passwords, and signed URLs are encrypted in transit.

Startup commands (after configuring production env and running `alembic upgrade head`):

```powershell
# Frontend build (leave VITE_API_BASE_URL unset for relative same-origin /api/v1)
npm ci
npm run build

# Backend production startup (single worker)
cd backend
.\.venv\Scripts\uvicorn.exe app.main:app --host 127.0.0.1 --port 8000 --workers 1
```

---

## 3. Manual Supabase Storage Configuration

Two buckets are referenced by `backend/app/services/storage_service.py`:

| Bucket Env Var | Default Name | Current Status | Privacy Recommendation | Size Limit & Allowed MIME Types |
|---|---|---|---|---|
| `SUPABASE_MEDIA_BUCKET` | `tnv-media` | **Must be created manually** | Keep **Private** (`SUPABASE_MEDIA_BUCKET_PUBLIC=false`) with backend-issued signed URLs, OR **Public** (`true`) if public CDN URLs are preferred | **Images**: max `5 MB` (`image/jpeg`, `image/png`, `image/webp`); **Videos**: max `50 MB` (`video/mp4`, `video/webm`) |
| `SUPABASE_EPAPER_BUCKET` | `tnv-epaper` | Private (`public: false`) | Keep **Private** (`SUPABASE_EPAPER_BUCKET_PUBLIC=false`) strictly | **E-Paper PDFs**: max `50 MB` (`application/pdf`) |

- Keep `SUPABASE_SERVICE_ROLE_KEY` exclusively on the backend.
- Add no permissive anonymous `INSERT`/`UPDATE`/`DELETE` RLS storage policies on `storage.objects` — all uploads, deletions, and signed-URL grants run exclusively through authenticated FastAPI RBAC endpoints using the backend service-role key.

---

## 4. Production Environment Checklist (`backend/.env.production.example`)

Copy [`backend/.env.production.example`](backend/.env.production.example) as a starting template (never commit secrets):

- `APP_ENV=production`, `DEBUG=false`
- `JWT_SECRET_KEY`: unique cryptographically random secret (`>= 32` chars, zero placeholder substrings)
- `CORS_ORIGINS`: exact production `https://` origin(s) (no `*`)
- `API_BASE_URL` and `PUBLIC_BASE_URL`: set to your `https://` domain
- `TRUST_PROXY_HEADERS=true` and `TRUSTED_PROXY_HOSTS=["127.0.0.1","::1"]`
- `DATABASE_URL` / `DATABASE_URL_SYNC`: Supabase PostgreSQL connection strings (`port 6543` transaction pooler for IPv4 asyncpg if direct `5432` is IPv6-only)
- `SMTP_ENABLED=true`, valid `SMTP_HOST`, `SMTP_PORT=587`, `SMTP_USE_TLS=true`, `SMTP_USERNAME`, `SMTP_PASSWORD`, and verified `SMTP_FROM_EMAIL` for real newsletter confirmation and notification emails.

When `SMTP_ENABLED=false`, background email jobs are recorded with `status="skipped"` (`Notification.email_sent=false`) and newsletter subscribe informs the caller that email delivery is disabled without claiming an email was sent.
