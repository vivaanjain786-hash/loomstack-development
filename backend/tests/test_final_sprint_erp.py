"""Tests for provisional accounting policies, adapters, extended APIs, and Tally staging."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from unittest.mock import MagicMock
from uuid import uuid4

import pytest

from app import create_app
from app.domain.integration_adapters import (
    SandboxEmailAdapter,
    SandboxGstVerificationAdapter,
    SandboxWhatsAppAdapter,
    provider_readiness_matrix,
)
from app.domain.provisional_accounting import (
    PROVISIONAL_POLICY_DEFAULTS,
    build_cogs_journal,
    build_excess_credit_note_refund_journal,
    build_itc_reclassification_journal,
    build_supplier_payment_journal,
    compute_weighted_average_cost,
    generate_indian_financial_year_periods,
    select_payment_ledger_code,
)


def test_provisional_policies_are_explicitly_not_ca_approved():
    assert PROVISIONAL_POLICY_DEFAULTS["ca_approved"] is False
    assert PROVISIONAL_POLICY_DEFAULTS["policy_status"] == "PROVISIONAL_PENDING_CA_REVIEW"
    assert PROVISIONAL_POLICY_DEFAULTS["accounting_basis"] == "ACCRUAL"
    assert PROVISIONAL_POLICY_DEFAULTS["inventory_valuation_method"] == "WEIGHTED_AVERAGE"


def test_payment_mode_ledger_selection_with_receipt_clearing_fallback():
    assert select_payment_ledger_code("CASH") == ("1120", "CASH")
    assert select_payment_ledger_code("upi") == ("1130", "BANK")
    assert select_payment_ledger_code("NEFT") == ("1130", "BANK")
    assert select_payment_ledger_code(None) == ("1110", "RECEIPT_CLEARING")
    assert select_payment_ledger_code("UNKNOWN") == ("1110", "RECEIPT_CLEARING")


def test_indian_financial_year_generates_april_to_march_12_months():
    fy_start, fy_end, months = generate_indian_financial_year_periods(2026)
    assert fy_start == date(2026, 4, 1)
    assert fy_end == date(2027, 3, 31)
    assert len(months) == 12
    assert months[0]["starts_on"] == date(2026, 4, 1)
    assert months[-1]["ends_on"] == date(2027, 3, 31)


def test_weighted_average_cost_handles_empty_and_multiple_lots():
    empty = compute_weighted_average_cost([])
    assert empty.average_unit_cost == Decimal("0.0000")
    val = compute_weighted_average_cost(
        [(Decimal("10"), Decimal("100")), (Decimal("30"), Decimal("140"))]
    )
    assert val.total_qty == Decimal("40")
    assert val.total_value == Decimal("5200.00")
    assert val.average_unit_cost == Decimal("130.0000")
    with pytest.raises(ValueError):
        compute_weighted_average_cost([(Decimal("-1"), Decimal("100"))])


def test_itc_reclassification_refund_liability_supplier_payment_and_cogs():
    cid, sid = uuid4(), uuid4()
    j_elig = build_itc_reclassification_journal(
        company_id=cid,
        supplier_invoice_id=sid,
        target_status="ELIGIBLE",
        cgst=Decimal("90.00"),
        sgst=Decimal("90.00"),
        igst=Decimal("0.00"),
        account_mapping={},
    )
    assert j_elig.debit_total == j_elig.credit_total == Decimal("180.00")

    j_inel = build_itc_reclassification_journal(
        company_id=cid,
        supplier_invoice_id=sid,
        target_status="INELIGIBLE",
        cgst=Decimal("0.00"),
        sgst=Decimal("0.00"),
        igst=Decimal("180.00"),
        account_mapping={},
    )
    assert j_inel.debit_total == j_inel.credit_total == Decimal("180.00")

    j_ref = build_excess_credit_note_refund_journal(
        company_id=cid, note_id=sid, excess_amount=Decimal("250.00")
    )
    assert j_ref.debit_total == j_ref.credit_total == Decimal("250.00")

    j_sp = build_supplier_payment_journal(
        company_id=cid, payment_id=sid, amount=Decimal("500.00"), payment_mode="CASH"
    )
    assert {line.account_code for line in j_sp.lines} == {"2100", "1120"}

    j_cogs = build_cogs_journal(
        company_id=cid, dispatch_or_invoice_id=sid, cost_amount=Decimal("300.00")
    )
    assert j_cogs.debit_total == j_cogs.credit_total == Decimal("300.00")
    j_ret = build_cogs_journal(
        company_id=cid, dispatch_or_invoice_id=sid, cost_amount=Decimal("100.00"), is_return=True
    )
    assert j_ret.lines[0].account_code == "1300" and j_ret.lines[0].debit == Decimal("100.00")


def test_sandbox_adapters_never_claim_live_delivery(monkeypatch):
    monkeypatch.delenv("SMTP_HOST", raising=False)
    monkeypatch.delenv("GMAIL_OAUTH_CREDENTIALS", raising=False)
    monkeypatch.delenv("GMAIL_SEND_TOKEN_FILE", raising=False)
    monkeypatch.delenv("GMAIL_SENDER_EMAIL", raising=False)
    monkeypatch.delenv("WHATSAPP_ACCESS_TOKEN", raising=False)
    monkeypatch.delenv("GST_PROVIDER_API_KEY", raising=False)

    email_out = SandboxEmailAdapter().send(
        destination="a@b.in", subject="s", body="b", idempotency_key="k1"
    )
    assert email_out.mode == "SANDBOX" and email_out.status == "NOT_CONFIGURED"

    wa_out = SandboxWhatsAppAdapter().send(
        destination="+919820123456", subject="s", body="b", idempotency_key="k2"
    )
    assert wa_out.mode == "SANDBOX" and wa_out.status == "NOT_CONFIGURED"

    gst_out = SandboxGstVerificationAdapter().verify_gstin(
        gstin="27ABCDE1234F1Z5", idempotency_key="k3"
    )
    assert gst_out.mode == "SANDBOX" and gst_out.status == "NOT_CONFIGURED"

    matrix = provider_readiness_matrix()
    assert matrix["email"]["statutory_or_live_delivery"] is False
    assert matrix["tally_migration"]["mode"] == "STAGING_ONLY_HISTORICAL_IMPORT"


def test_extended_endpoints_executive_summary_and_tally_template():
    uid, cid, tid = uuid4(), uuid4(), uuid4()

    class _Res:
        def __init__(self, scalar=None, rows=None):
            self._s = scalar
            self._r = rows or []

        def scalar_one(self):
            return self._s

        def scalar_one_or_none(self):
            return self._s

        def mappings(self):
            return self

        def one_or_none(self):
            return self._r[0] if self._r else None

    class _Conn:
        is_active = True

        def in_transaction(self):
            return True

        def begin(self):
            return self

        def begin_nested(self):
            cm = MagicMock()
            cm.__enter__ = lambda s: s
            cm.__exit__ = lambda s, *a: False
            return cm

        def commit(self):
            pass

        def rollback(self):
            pass

        def close(self):
            pass

        def execute(self, stmt, params=None):
            s = " ".join(str(stmt).split())
            if "set_config" in s:
                return _Res("ok")
            if "FROM public.app_user" in s or "loomstack_auth_get_user_state" in s:
                return _Res("ACTIVE")
            if "FROM public.user_company_access" in s:
                return _Res(1)
            if "pg_backend_pid" in s:
                return _Res(101)
            if "accounting_has_capability" in s:
                return _Res(True)
            if "FROM public.accounting_policy_config" in s:
                return _Res(rows=[])
            return _Res(scalar=Decimal("0.00"))

    class _Eng:
        def connect(self):
            return _Conn()

        def dispose(self):
            pass

    app = create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "test-secret",
            "AUTHENTICATE_REQUEST": lambda: str(uid),
        }
    )
    app.extensions["loomstack_engine"] = _Eng()
    headers = {"X-Company-Id": str(cid), "X-Tenant-Id": str(tid)}
    client = app.test_client()

    pol = client.get("/api/v1/accounting/v2/policy-config", headers=headers)
    assert pol.status_code == 200
    assert pol.get_json()["policy_status"] == "PROVISIONAL_PENDING_CA_REVIEW"
    assert pol.get_json()["ca_approved"] is False

    es = client.get("/api/v1/dashboard/executive-summary", headers=headers)
    assert es.status_code == 200
    assert es.get_json()["policy_status"] == "PROVISIONAL_PENDING_CA_REVIEW"

    tpl = client.get("/api/v1/tally/templates/CUSTOMERS", headers=headers)
    assert tpl.status_code == 200
    assert tpl.get_json()["historical_migration_only"] is True

    prov = client.get("/api/v1/integrations/providers", headers=headers)
    assert prov.status_code == 200
    assert "providers" in prov.get_json()
