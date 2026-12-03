# TNV News — Temporary Render Backend Deployment Guide

This guide explains how to deploy **ONLY the FastAPI backend (`backend/`)** to Render for temporary API testing and demonstration, while keeping the existing Cloudflare Workers frontend (`https://tnv-news.haripriyaanand24.workers.dev`), Supabase database, and Supabase Storage buckets untouched.

---

## 1. Render Account Setup

1. Create or sign in to an account at [render.com](https://render.com) using GitHub/GitLab/email.
2. Connect the Git repository containing this TNV News project (ensure `backend/.env` is **never** committed; `.gitignore` already excludes it).

---

## 2. Recommended Service Type

- Choose **New + -> Web Service** (Python native runtime, using this repository).
- For temporary testing/demonstration, select the **Free** (or **Starter** if you want zero cold-start spin-down) instance plan.
- Set **Auto-Deploy** to **Off** (or `autoDeploy: false` in `render.yaml`) so temporary changes do not redeploy automatically without approval.

---

## 3. Root Directory and Build Command

- **Root Directory**: `backend`
- **Build Command**:
  ```bash
  pip install --upgrade pip && pip install -r requirements.txt
  ```

---

## 4. Start Command

- **Start Command**:
  ```bash
  uvicorn app.main:app --host 0.0.0.0 --port $PORT --workers 1
  ```
- **Why `--workers 1`**: Login brute-force protection and newsletter rate limiting currently use in-memory tracking (`app/core/rate_limit.py`). Binding `--host 0.0.0.0 --port $PORT` uses the port Render injects automatically at runtime.
- **Health Check Path**: `/health`

---

## 5. Required Environment Variable Names

Configure all values privately inside **Render Dashboard -> Service -> Environment** (never commit real secrets):

### Non-Secret Configuration
- `APP_NAME` = `TNV News API`
- `APP_VERSION` = `1.0.0`
- `APP_ENV` = `production`
- `DEBUG` = `false`
- `LOG_LEVEL` = `INFO`
- `API_V1_PREFIX` = `/api/v1`
- `CORS_ORIGINS` = `https://tnv-news.haripriyaanand24.workers.dev`
- `TRUST_PROXY_HEADERS` = `false` *(keep `false` for initial temporary Render deployment so arbitrary client-supplied `X-Forwarded-For` headers are never trusted; `TRUSTED_PROXY_HOSTS=*` is explicitly rejected by configuration validation)*
- `TRUSTED_PROXY_HOSTS` = `["127.0.0.1","::1"]` *(loopback-only safe value; keep `TRUST_PROXY_HEADERS=false` unless you configure exact verified reverse-proxy host IPs that overwrite/strip incoming `X-Forwarded-For`)*
- `JWT_ALGORITHM` = `HS256`
- `JWT_ISSUER` = `tnv-news-api`
- `ACCESS_TOKEN_EXPIRE_MINUTES` = `30`
- `REFRESH_TOKEN_EXPIRE_DAYS` = `7`
- `SUPABASE_MEDIA_BUCKET` = `tnv-media`
- `SUPABASE_MEDIA_BUCKET_PUBLIC` = `false`
- `SUPABASE_EPAPER_BUCKET` = `tnv-epaper`
- `SUPABASE_EPAPER_BUCKET_PUBLIC` = `false`
- `SUPABASE_SIGNED_URL_EXPIRES_SECONDS` = `3600`
- `SMTP_ENABLED` = `false` *(leave `false` for temporary testing so no real emails are sent)*

### Sensitive Environment Variables (Set Privately in Render Only)
- `DATABASE_URL` — Supabase PostgreSQL connection string (`postgresql+asyncpg://...`; plain `postgresql://...` is also accepted and auto-normalized)
- `DATABASE_URL_SYNC` — Sync PostgreSQL connection string (`postgresql+psycopg://...`, only required if running Alembic manually; **do not run migrations during temporary Render startup without approval**)
- `JWT_SECRET_KEY` — Newly generated cryptographically random secret (>= 32 chars, zero placeholder words). Generate locally with:
  ```bash
  python -c "import secrets; print(secrets.token_urlsafe(48))"
  ```
- `SUPABASE_URL` — Your Supabase project URL (`https://<project-ref>.supabase.co`)
- `SUPABASE_SERVICE_ROLE_KEY` — Your Supabase backend **service_role** key
- `API_BASE_URL` — Your temporary Render service URL (e.g. `https://tnv-news-api-temp.onrender.com`)
- `PUBLIC_BASE_URL` — `https://tnv-news.haripriyaanand24.workers.dev`

*(Optional if enabling email later: `SMTP_HOST`, `SMTP_PORT`, `SMTP_USERNAME`, `SMTP_PASSWORD`, `SMTP_FROM_EMAIL`, `SMTP_USE_TLS=true`.)*

---

## 6. Configuring Supabase Connection Securely

1. In Supabase Dashboard -> **Connect**, prefer the **Transaction Pooler (IPv4 compatible, port `6543`)** connection string if deploying on standard cloud containers without IPv6 routing to `db.<ref>.supabase.co:5432`.
2. Notice the backend (`app/db/session.py`) automatically disables `asyncpg` prepared-statement caching when `DATABASE_URL` uses port `6543` (`statement_cache_size=0`), so PgBouncer transaction pooling works cleanly.
3. Keep `SUPABASE_SERVICE_ROLE_KEY` strictly in Render's server environment — never place it in frontend code or `VITE_*` variables.
4. Keep `SUPABASE_EPAPER_BUCKET_PUBLIC=false` and `SUPABASE_MEDIA_BUCKET_PUBLIC=false` unless you intentionally configure public media delivery. Note that `tnv-media` does not exist in Supabase Storage yet — leave bucket creation until approved, or E-Paper tests alone can be read safely on the existing private `tnv-epaper` bucket.

---

## 7. Configuring CORS

1. Set `CORS_ORIGINS` to:
   ```text
   https://tnv-news.haripriyaanand24.workers.dev
   ```
   *(The backend accepts either a plain URL, comma-separated URLs, or a JSON array string `["https://tnv-news.haripriyaanand24.workers.dev"]`, and strips accidental trailing slashes.)*
2. Never set `CORS_ORIGINS=*` in `production` (rejected automatically on startup because `allow_credentials=True`).
3. Do not update the Cloudflare Workers frontend until the team approves switching over.

---

## 8. How to Deploy (After Approval)

Option A — **Using `render.yaml` Blueprint**:
1. Push your reviewed branch to GitHub (verify `backend/.env` is not tracked).
2. In Render Dashboard -> **New + -> Blueprint**, select your repository (`render.yaml` configures `rootDir: backend`, build, start, and `/health` automatically).
3. Enter all `sync: false` secret values prompted by Render and click **Apply**.

Option B — **Manual Web Service**:
1. Render Dashboard -> **New + -> Web Service** -> select your repo.
2. Fill in **Root Directory**, **Build Command**, **Start Command**, and **Health Check Path** from Sections 3–4.
3. Add all environment variables from Section 5 and click **Create Web Service**.

---

## 9. Verifying the Health Endpoint and API

Once Render reports **Live**, run read-only checks against your temporary Render URL (`https://<your-service>.onrender.com`):

1. **Service Health**:
   - `GET https://<your-service>.onrender.com/health`
   - Expected HTTP `200`: `{"status": "ok", "service": "TNV News API", "environment": "production", "database": "configured", ...}`
2. **Swagger API Documentation**:
   - Open `https://<your-service>.onrender.com/docs` (and `/redoc`, `/openapi.json`).
3. **Read-Only Database Connectivity**:
   - `GET https://<your-service>.onrender.com/api/v1/districts?limit=50` -> Expected `200` with `"total": 38`
   - `GET https://<your-service>.onrender.com/api/v1/categories?limit=50` -> Expected `200` with `"total": 8`
   - `GET https://<your-service>.onrender.com/api/v1/news` -> Expected `200`
   - `GET https://<your-service>.onrender.com/api/v1/epaper` -> Expected `200`
4. **CORS Header Check** (verify Cloudflare origin header is echoed cleanly):
   ```bash
   curl -i -X OPTIONS "https://<your-service>.onrender.com/api/v1/news" \
     -H "Origin: https://tnv-news.haripriyaanand24.workers.dev" \
     -H "Access-Control-Request-Method: GET"
   ```
   Expected response header: `access-control-allow-origin: https://tnv-news.haripriyaanand24.workers.dev`.

---

## 10. Common Deployment Errors & Solutions

| Symptom | Cause | Fix |
|---|---|---|
| Startup fails with `ValidationError: JWT_SECRET_KEY must be a non-placeholder random secret...` | `JWT_SECRET_KEY` is still a template/default/short value with `APP_ENV=production` | Generate a fresh 48+ byte secret with `secrets.token_urlsafe(48)` and save it in Render Environment |
| Startup fails with `DEBUG must be false in production` | `DEBUG=true` left set while `APP_ENV=production` | Set `DEBUG=false` in Render Environment |
| Startup fails with `CORS_ORIGINS cannot contain wildcard '*'` | `CORS_ORIGINS=*` used in `production` | Set `CORS_ORIGINS=https://tnv-news.haripriyaanand24.workers.dev` |
| Startup fails with `TRUSTED_PROXY_HOSTS cannot contain wildcard '*'` | Wildcard `*` set in `TRUSTED_PROXY_HOSTS` | Remove `*`; keep `TRUST_PROXY_HEADERS=false` for temporary Render testing or configure explicit verified proxy IPs |
| Database timeout / `Network is unreachable` (`503`) | Direct `db.<ref>.supabase.co:5432` resolves to IPv6 on an IPv4 container | Switch `DATABASE_URL` to Supabase's **Transaction Pooler (port `6543`)** connection string |
| Article media upload returns `502` | `tnv-media` bucket has not been created in Supabase Storage yet | Create the `tnv-media` bucket in Supabase Storage when approved for live media uploads |

---

## 11. Stopping or Rolling Back the Temporary Deployment

Because the Cloudflare frontend (`https://tnv-news.haripriyaanand24.workers.dev`), Supabase database tables, and Supabase storage were not altered:

1. **Suspend temporarily**: Render Dashboard -> Service -> **Settings -> Suspend Web Service** (stops traffic immediately while preserving config).
2. **Delete completely**: Render Dashboard -> Service -> **Settings -> Delete Web Service** (removes the temporary Render URL and service with zero impact on Cloudflare or Supabase).
3. **Roll back a deploy**: Render Dashboard -> **Events / Deploys** -> select the prior green deploy and click **Rollback to this deploy**.
