# TNV News — Python FastAPI Backend

Modular REST API backend for the **TNV News (Tamil Nadu Volunteers)** platform built with FastAPI, SQLAlchemy 2.0 (async), Alembic, JWT authentication (`HS256`), Argon2id password hashing, Supabase PostgreSQL, and Supabase Storage.

## Local Setup (Windows PowerShell)

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
# Edit backend/.env with your Supabase PostgreSQL, Supabase Storage, and JWT secrets
alembic upgrade head
python -m app.db.seed
uvicorn app.main:app --reload --port 8000
```

## Verification & Tests

```powershell
cd backend
.\.venv\Scripts\pytest.exe -v
```

## Core Endpoints

- Health check: `http://127.0.0.1:8000/health`
- Swagger UI: `http://127.0.0.1:8000/docs`
- ReDoc: `http://127.0.0.1:8000/redoc`
- API prefix: `/api/v1`
