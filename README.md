# LoomStack — development starter

This repository is a **starter foundation**, not a completed textile ERP or production security certification.

## Stack
- Backend: Python 3.12+, Flask, SQLAlchemy 2, Alembic, PostgreSQL (Neon-compatible)
- Web: Next.js + TypeScript
- Mobile: Flutter + Dart
- Tests/lint: pytest, Ruff
- Local development: Docker Compose (optional PostgreSQL)

## Important database safety rules
1. The application must use the restricted `loomstack_app` role, never the Neon owner/admin role.
2. Do not run `db.create_all()` or automatically create/alter tables.
3. The existing Neon development schema must be inspected and mapped before adding application migrations.
4. RLS is enabled on the current development schema but policies and trusted tenant context must be verified before application CRUD is enabled. Until then, the API intentionally contains no business-data endpoints.
5. Never put database credentials in source control. Use `.env` locally and a secret manager in deployment.

## Backend quick start
```bash
cd backend
python -m venv .venv
# Windows PowerShell:
.venv\Scripts\Activate.ps1
# macOS/Linux:
# source .venv/bin/activate
pip install -r requirements.txt
copy ..\\.env.example .env   # Windows; edit DATABASE_URL and SECRET_KEY
# macOS/Linux: cp ../.env.example .env
flask --app wsgi run --debug
```

Endpoints:
- `GET /api/v1/health/live` — process liveness
- `GET /api/v1/health/ready` — database connectivity check (requires DATABASE_URL)

Run tests:
```bash
pytest
ruff check .
```

## Web quick start
```bash
cd web
npm install
npm run dev
```

## Mobile quick start
Install Flutter SDK, then:
```bash
cd mobile
flutter pub get
flutter run
```

## Before connecting to the existing Neon database
- Confirm the development branch and database name.
- Create/use only the restricted application role.
- Set the connection string in a local `.env` file.
- Verify current RLS policies, grants, role attributes, functions and triggers.
- Do not run Alembic upgrade until a baseline/reconciliation plan has been reviewed.
- Add tenant context and RLS policy tests before exposing any business endpoints.

## Planned implementation order
1. Reconcile existing schema with ERD-01 and DB-00.
2. Implement authentication/session lifecycle.
3. Implement trusted transaction-local user/company context and RLS policies.
4. Add identity/company modules and negative isolation tests.
5. Implement master data, procurement, receiving and inventory.
6. Implement sales, billing, dispatch and accounting.
7. Complete OCR/offline sync and external integrations.
8. Production deployment and recovery testing.

See `docs/` for the architecture and implementation gates.
