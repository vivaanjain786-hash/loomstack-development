"""Operational security hardening tests (static + opt-in live Neon)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from test_postgres_security_integration import (
    RUN_POSTGRES_INTEGRATION,
    _set_signed_context,
)
from test_postgres_security_integration import postgres_engine as postgres_engine  # noqa: F401

REPO_ROOT = Path(__file__).resolve().parents[2]
HARDENING_SQL = REPO_ROOT / "docs" / "database" / "20270101_operational_security_hardening.sql"
OPERATIONAL_TABLES = (
    "sales_invoice",
    "supplier_invoice",
    "payment_receipt",
    "payment_allocation",
    "credit_debit_note",
)


def test_hardening_sql_covers_all_five_operational_tables_and_least_privilege():
    sql = HARDENING_SQL.read_text(encoding="utf-8")
    for table in OPERATIONAL_TABLES:
        assert f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY;" in sql
        assert (
            f"REVOKE INSERT, UPDATE, DELETE, TRUNCATE ON public.{table} FROM loomstack_app;" in sql
        )
        assert f"ON public.{table}" in sql
    # Payment tables are strictly append-only from loomstack_app.
    assert re.search(r"GRANT\s+UPDATE[^;]*ON\s+public\.payment_receipt", sql, re.I) is None
    assert re.search(r"GRANT\s+UPDATE[^;]*ON\s+public\.payment_allocation", sql, re.I) is None
    # DELETE/TRUNCATE never granted back.
    assert re.search(r"GRANT\s+[^;]*\bDELETE\b[^;]*TO\s+loomstack_app", sql, re.I) is None
    assert re.search(r"GRANT\s+[^;]*\bTRUNCATE\b[^;]*TO\s+loomstack_app", sql, re.I) is None
    # Active company + tenant + signed context predicates used.
    assert "public.loomstack_context_is_valid()" in sql
    assert "user_company_access" in sql
    assert "tenant_user_access" in sql
    # Customer portal read-only SELECT preserved for sales_invoice & payment_allocation.
    assert "sales_invoice_customer_select" in sql
    assert "payment_allocation_customer_select" in sql
    # Immutability triggers installed for all non-note tables (note already guarded).
    for fn in (
        "guard_sales_invoice_immutability",
        "guard_supplier_invoice_immutability",
        "guard_payment_receipt_immutability",
        "guard_payment_allocation_immutability",
    ):
        assert f"CREATE TRIGGER {fn}" in sql


def test_no_flask_route_deletes_from_operational_financial_tables():
    routes_root = REPO_ROOT / "backend" / "app" / "routes"
    hits = []
    for path in routes_root.glob("*.py"):
        content = path.read_text(encoding="utf-8")
        for table in OPERATIONAL_TABLES:
            if re.search(rf"DELETE\s+FROM\s+public\.{table}\b", content, re.I):
                hits.append(f"{path.name}: DELETE {table}")
    assert hits == []


def test_every_api_v1_route_has_security_context_or_is_allowlisted():
    from app import create_app

    app = create_app({"TESTING": True, "SECRET_KEY": "test-secret"})
    allowlist = {
        "health.live",
        "health.ready",
        "auth.login",
        "auth.register_customer",
        "auth.pending_registration_status",
        "auth.pending_registration_resend",
        "auth.pending_registration_verify",
        "auth.pending_registration_change_contact",
        "auth.pending_registration_complete",
        "auth.activate_account",
        "auth.forgot_password",
        "auth.reset_password",
        "auth.provider_status",
        "integrations.whatsapp_webhook",
        "integrations.gmail_webhook",
        "catalogue.public_home",
        "catalogue.public_products",
        "catalogue.public_product",
        "catalogue.public_categories",
        "catalogue.public_settings",
        "catalogue.public_submit_enquiry",
        "catalogue.public_catalogue_image",
    }
    missing = []
    for rule in app.url_map.iter_rules():
        if not rule.rule.startswith("/api/v1/") or rule.endpoint in allowlist:
            continue
        view = app.view_functions[rule.endpoint]
        if not getattr(view, "_loomstack_security_context", False):
            missing.append(f"{rule.rule} -> {rule.endpoint}")
    assert missing == []


@pytest.mark.skipif(not RUN_POSTGRES_INTEGRATION, reason="Live validation opt-in required")
def test_live_unsigned_context_cannot_read_operational_tables(postgres_engine):  # noqa: F811
    with postgres_engine.connect() as conn, conn.begin():
        for table in OPERATIONAL_TABLES:
            assert conn.execute(text(f"SELECT count(*) FROM public.{table}")).scalar_one() == 0


@pytest.mark.skipif(not RUN_POSTGRES_INTEGRATION, reason="Live validation opt-in required")
def test_live_cross_company_isolation_on_operational_tables(postgres_engine):  # noqa: F811
    from test_accounting_postgres_integration import CHECKER, COMPANY, MAKER, TENANT

    with postgres_engine.connect() as conn:
        tx = conn.begin()
        try:
            _set_signed_context(
                conn,
                user_id=MAKER,
                tenant_id=TENANT,
                company_id=COMPANY,
                customer_account_id="",
                principal_type="internal",
            )
            for table in OPERATIONAL_TABLES:
                foreign_count = conn.execute(
                    text(f"SELECT count(*) FROM public.{table} WHERE company_id <> :cid"),
                    {"cid": COMPANY},
                ).scalar_one()
                assert foreign_count == 0
            # Verify unauthorized cross-company insert fails under RLS.
            with pytest.raises(DBAPIError):
                with conn.begin_nested():
                    conn.execute(
                        text(
                            "INSERT INTO public.payment_receipt("
                            "payment_receipt_id, company_id, customer_account_id, "
                            "receipt_date, amount, payment_mode, status) "
                            "VALUES (gen_random_uuid(), gen_random_uuid(), gen_random_uuid(), "
                            "CURRENT_DATE, 10, 'BANK', 'RECORDED')"
                        )
                    )
            assert CHECKER != MAKER
        finally:
            tx.rollback()


@pytest.mark.skipif(not RUN_POSTGRES_INTEGRATION, reason="Live validation opt-in required")
def test_live_duplicate_source_queue_and_journal_idempotency(postgres_engine):  # noqa: F811
    from test_accounting_postgres_integration import COMPANY, MAKER, TENANT

    with postgres_engine.connect() as conn:
        tx = conn.begin()
        try:
            _set_signed_context(
                conn,
                user_id=MAKER,
                tenant_id=TENANT,
                company_id=COMPANY,
                customer_account_id="",
                principal_type="internal",
            )
            # Duplicate source_key on journal_entry is blocked by unique constraint.
            token = conn.execute(text("SELECT gen_random_uuid()::text")).scalar_one()
            yr = conn.execute(
                text(
                    "INSERT INTO public.financial_year(company_id, starts_on, ends_on) "
                    "VALUES (:cid, '2097-01-01', '2097-12-31') RETURNING year_id"
                ),
                {"cid": COMPANY},
            ).scalar_one()
            pid = conn.execute(
                text(
                    "INSERT INTO public.accounting_period(company_id, year_id, starts_on, ends_on) "
                    "VALUES (:cid, :yr, '2097-01-01', '2097-12-31') RETURNING period_id"
                ),
                {"cid": COMPANY, "yr": yr},
            ).scalar_one()
            conn.execute(
                text(
                    "INSERT INTO public.journal_entry("
                    "company_id, period_id, accounting_date, voucher_type, source_key, origin) "
                    "VALUES (:cid, :pid, '2097-01-10', 'TEST', :k, 'NATIVE')"
                ),
                {"cid": COMPANY, "pid": pid, "k": f"dup:{token}"},
            )
            with pytest.raises(DBAPIError):
                with conn.begin_nested():
                    conn.execute(
                        text(
                            "INSERT INTO public.journal_entry("
                            "company_id, period_id, accounting_date, voucher_type, "
                            "source_key, origin) "
                            "VALUES (:cid, :pid, '2097-01-10', 'TEST', :k, 'NATIVE')"
                        ),
                        {"cid": COMPANY, "pid": pid, "k": f"dup:{token}"},
                    )
        finally:
            tx.rollback()
