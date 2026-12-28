from pathlib import Path

import pytest

VERSIONS_DIR = Path("migrations/versions")

SIGNED_RLS_MIGRATIONS = [
    "20261226_03_accounting_journal.py",
    "20261226_04_dispatch_tracking.py",
    "20261226_05_company_document_ownership.py",
    "20261226_06_chart_of_accounts.py",
    "20261226_07_accounting_period_controls.py",
    "20261226_08_digital_catalogue.py",
    "20261226_09_gmail_whatsapp_automation.py",
]


@pytest.mark.parametrize("filename", SIGNED_RLS_MIGRATIONS)
def test_migrations_use_signed_context_and_repeatable_policies(filename: str):
    source = (VERSIONS_DIR / filename).read_text(encoding="utf-8")
    assert "public.loomstack_context_is_valid()" in source
    assert "tenant_user_access" in source
    assert "user_company_access" in source
    assert "TO loomstack_app" in source
    assert "DROP POLICY IF EXISTS" in source
    assert "FORCE ROW LEVEL SECURITY" in source


def test_roll_and_dispatch_constraints_are_repeatable():
    m01 = (VERSIONS_DIR / "20261226_01_procurement_roll_quantities.py").read_text(
        encoding="utf-8"
    )
    m04 = (VERSIONS_DIR / "20261226_04_dispatch_tracking.py").read_text(
        encoding="utf-8"
    )
    assert "pg_constraint" in m01
    assert "pg_constraint" in m04
    assert "Orphaned lr_record rows" in m04


def test_document_backfill_uses_strict_uuid_regex():
    m05 = (VERSIONS_DIR / "20261226_05_company_document_ownership.py").read_text(
        encoding="utf-8"
    )
    assert "[0-9a-fA-F-]{36}" not in m05
    assert "[0-9a-fA-F]{8}-[0-9a-fA-F]{4}" in m05


def test_catalogue_migration_does_not_bypass_inventory_rls():
    m08 = (VERSIONS_DIR / "20261226_08_digital_catalogue.py").read_text(
        encoding="utf-8"
    )
    assert "CREATE POLICY catalogue_inventory_public_company" not in m08
    assert "DROP POLICY IF EXISTS catalogue_inventory_public_company" in m08
    assert "status = 'PUBLISHED'" in m08
    assert "FUNCTION public.catalogue_public_availability" in m08
    assert "SECURITY DEFINER" in m08
    assert "REVOKE ALL ON FUNCTION public.catalogue_public_availability" in m08
    assert "GRANT EXECUTE ON FUNCTION public.catalogue_public_availability" in m08
