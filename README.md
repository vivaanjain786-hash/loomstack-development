# LoomStack

LoomStack is a textile ERP for managing fabric samples, mill purchases, roll inventory, sales and accounts across multiple companies. Staff can follow a fabric order from procurement through receiving, reservation, billing and dispatch. Customers can browse a published catalogue and submit enquiries.

**Development status** — The repository includes business APIs, web workflows and a Flutter client. Database reconciliation, isolation testing and deployment validation are still in progress. See [implementation status](docs/IMPLEMENTATION_STATUS.md) for recorded results and outstanding work.

## Repository map

| Directory | Contents |
| --- | --- |
| [backend/app](backend/app) | Flask API, SQLAlchemy database access, business rules, authentication and tenant context |
| [backend/integrations](backend/integrations) | Gmail processing and WhatsApp notification workers |
| [backend/migrations](backend/migrations) | Alembic revisions, migration tracking and target checks |
| [backend/tests](backend/tests) | Workflow tests and opt-in PostgreSQL integration tests |
| [web](web) | Next.js and TypeScript staff workspace, customer portal and public catalogue |
| [mobile](mobile) | Flutter client with image capture, OCR and local storage |
| [docs](docs) | Architecture, implementation reports and deployment procedures |

## Business workflows

- **Catalogue and sales** — Manage fabric designs, publish products, collect enquiries, approve orders and reserve stock.
- **Procurement and stock** — Create mill orders, record goods receipts, track individual rolls or takas and calculate availability.
- **Billing and fulfilment** — Issue company-specific invoices, track dispatch and delivery, and process returns and credit or debit notes.
- **Accounting** — Manage the chart of accounts, journal entries and accounting periods.
- **Automation** — Parse mill documents with OCR and process notifications through [Gmail and WhatsApp](docs/GMAIL_WHATSAPP_AUTOMATION.md). External services require separate configuration.

See the [API routes](backend/app/routes) and [web workflow components](web/src/components) for implementation details.

## Local development

Start each section from the repository root in a separate terminal. Use a development database and keep credentials out of version control.

### Backend

Use Python 3.12. On macOS or Linux, run

```sh
cd backend
python3.12 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp -n ../.env.example .env
```

On Windows PowerShell, run

```powershell
Set-Location backend
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
if (!(Test-Path .env)) { Copy-Item ..\.env.example .env }
```

Edit `backend/.env` using [.env.example](.env.example) as a reference. Set a private `SECRET_KEY`. For database workflows, configure `DATABASE_URL` with the restricted `loomstack_app` role and use the `DATABASE_CONTEXT_SIGNING_KEY` provisioned for that environment. Keep privileged migration credentials separate from the application.

```sh
flask --app wsgi run --debug
```

Open [liveness](http://localhost:5000/api/v1/health/live) to check that Flask is running. [Readiness](http://localhost:5000/api/v1/health/ready) also checks database connectivity. Neither check validates the full business schema or company isolation.

### Web

Install Node.js with npm, then run

```sh
cd web
npm ci
npm run dev
```

Open [localhost:3000](http://localhost:3000). The Next.js API proxy defaults to `http://localhost:5000`. Set `LOOMSTACK_API_URL` in `web/.env.local` if Flask runs elsewhere.

### Mobile

With the Flutter SDK and a device or emulator available, run

```sh
cd mobile
flutter pub get
flutter run --dart-define=API_BASE_URL=http://10.0.2.2:5000
```

The example uses the Android emulator's host address. For other devices, supply a reachable API URL. Pass `--dart-define=LOOMSTACK_TENANT_ID=<tenant-uuid>` when the environment requires a tenant ID.

## Checks

| Working directory | Commands |
| --- | --- |
| `backend/` with the virtual environment active | `ruff check .` and `pytest` |
| `web/` | `npm run lint` and `npm run build` |
| `mobile/` | `flutter analyze` and `flutter test` |

The [backend CI workflow](.github/workflows/backend.yml) runs Ruff and pytest. PostgreSQL isolation tests require a dedicated validation target, restricted roles and synthetic fixtures. Review the [integration tests](backend/tests/test_postgres_security_integration.py) before enabling them.

## Database and release precautions

The existing Neon validation branch tracks applied changes in `public.schema_migrations`. The Alembic revisions in this repository do not establish which changes are deployed. Review the [migration guide](backend/migrations/README.md) and [reconciliation report](docs/NEON_RECONCILIATION_REPORT.md) before changing the schema.

- Verify the target branch, database and role before running any database operation.
- Never use the owner role for application traffic or call `db.create_all()` against the existing schema.
- Do not stamp or upgrade the existing database until its migration baseline has been reconciled and approved.
- Verify row-level security, signed transaction context and company/customer isolation with the restricted runtime role before release.

See [database security](docs/DATABASE_SECURITY.md) and [Neon deployment](docs/NEON_DEPLOYMENT.md) for validation and deployment steps.
