"""End-to-end Flask API contract & workflow smoke tests for canonical accounting."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from unittest.mock import MagicMock
from uuid import UUID, uuid4

import pytest
from flask import Flask

from app import create_app


class _FakeResult:
    def __init__(self, *, scalar=None, rows=None):
        self._scalar = scalar
        self._rows = rows if rows is not None else []

    def scalar_one(self):
        if self._scalar is None:
            return self._rows[0] if self._rows else None
        return self._scalar

    def scalar_one_or_none(self):
        return self._scalar

    def one_or_none(self):
        return self._rows[0] if self._rows else None

    def one(self):
        return self._rows[0]

    def mappings(self):
        return self

    def all(self):
        return self._rows

    def __iter__(self):
        return iter(self._rows)


class _ScriptedConnection:
    """Minimal SQLAlchemy Connection stand-in routing queries by SQL substring."""

    def __init__(self, handler):
        self._handler = handler
        self._in_tx = True
        self.calls: list[tuple[str, dict]] = []

    def in_transaction(self):
        return self._in_tx

    def begin(self):
        self._in_tx = True
        return self

    def begin_nested(self):
        ctx = MagicMock()
        ctx.__enter__ = lambda s: s
        ctx.__exit__ = lambda s, *a: False
        return ctx

    def commit(self):
        self._in_tx = False

    def rollback(self):
        self._in_tx = False

    def close(self):
        self._in_tx = False

    def execute(self, statement, params=None):
        sql = " ".join(str(statement).split())
        p = dict(params or {})
        self.calls.append((sql, p))
        if "SELECT set_config(" in sql:
            return _FakeResult(scalar="ok")
        if "SELECT status FROM public.app_user" in sql or "loomstack_auth_get_user_state" in sql:
            return _FakeResult(scalar="ACTIVE")
        if "FROM public.user_company_access" in sql:
            return _FakeResult(scalar=1)
        if "FROM public.user_role" in sql:
            return _FakeResult(scalar=1)
        if "SELECT pg_backend_pid()" in sql:
            return _FakeResult(scalar=4242)
        return self._handler(sql, p)


class _FakeEngine:
    def __init__(self, conn: _ScriptedConnection):
        self._conn = conn

    def connect(self):
        return self._conn

    def dispose(self):
        pass


def _make_client(
    handler,
    *,
    user_id: UUID | None = None,
    company_id: UUID | None = None,
    tenant_id: UUID | None = None,
) -> tuple[Flask, object, dict[str, str], _ScriptedConnection]:
    uid = user_id or uuid4()
    cid = company_id or uuid4()
    tid = tenant_id or uuid4()
    conn = _ScriptedConnection(handler)
    app = create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "test-secret",
            "AUTHENTICATE_REQUEST": lambda: str(uid),
        }
    )
    app.extensions["loomstack_engine"] = _FakeEngine(conn)
    headers = {
        "X-Company-Id": str(cid),
        "X-Tenant-Id": str(tid),
    }
    return app, app.test_client(), headers, conn


def test_capabilities_endpoint_returns_granted_flags():
    uid, cid, tid = uuid4(), uuid4(), uuid4()

    def handler(sql, params):
        if "accounting_has_capability" in sql:
            return _FakeResult(scalar=params["capability"] in {"READ", "DRAFT", "APPROVE"})
        return _FakeResult(scalar=0)

    _, client, headers, _ = _make_client(handler, user_id=uid, company_id=cid, tenant_id=tid)
    resp = client.get("/api/v1/accounting/v2/capabilities", headers=headers)
    assert resp.status_code == 200
    body = resp.get_json()
    assert body["user_id"] == str(uid)
    assert body["company_id"] == str(cid)
    assert body["tenant_id"] == str(tid)
    assert body["capabilities"] == ["READ", "DRAFT", "APPROVE"]


def test_missing_capability_returns_403_on_canonical_endpoints():
    def handler(sql, params):
        if "accounting_has_capability" in sql:
            return _FakeResult(scalar=False)
        return _FakeResult(scalar=0)

    _, client, headers, _ = _make_client(handler)
    assert client.get("/api/v1/accounting/v2/trial-balance", headers=headers).status_code == 403
    assert (
        client.post("/api/v1/accounting/v2/journals", headers=headers, json={}).status_code == 403
    )
    assert client.post(
        "/api/v1/accounting/v2/sources/retry", headers=headers, json={}
    ).status_code == 403
    assert client.get("/api/v1/accounting/v2/export", headers=headers).status_code == 403


def test_reports_gst_ageing_customer_balances_and_csv_export():
    acc1, acc2, inv_id, cust_id = uuid4(), uuid4(), uuid4(), uuid4()

    def handler(sql, params):
        if "accounting_has_capability" in sql:
            return _FakeResult(scalar=True)
        if (
            "COALESCE(SUM(l.debit), 0) AS debit" in sql
            and "g.classification AS account_type" in sql
        ):
            if "IN ('INCOME', 'EXPENSE')" in sql:
                return _FakeResult(
                    rows=[
                        {
                            "account_type": "INCOME",
                            "account_id": acc1,
                            "account_code": "4000",
                            "account_name": "Sales",
                            "debit": Decimal("0.00"),
                            "credit": Decimal("1000.00"),
                        },
                        {
                            "account_type": "EXPENSE",
                            "account_id": acc2,
                            "account_code": "5000",
                            "account_name": "Purchases",
                            "debit": Decimal("400.00"),
                            "credit": Decimal("0.00"),
                        },
                    ]
                )
            return _FakeResult(
                rows=[
                    {
                        "account_id": acc1,
                        "account_code": "1200",
                        "account_name": "Receivables",
                        "account_type": "ASSET",
                        "debit": Decimal("1180.00"),
                        "credit": Decimal("0.00"),
                    },
                    {
                        "account_id": acc2,
                        "account_code": "4000",
                        "account_name": "Sales",
                        "account_type": "INCOME",
                        "debit": Decimal("0.00"),
                        "credit": Decimal("1000.00"),
                    },
                    {
                        "account_id": uuid4(),
                        "account_code": "2210",
                        "account_name": "GST Output",
                        "account_type": "LIABILITY",
                        "debit": Decimal("0.00"),
                        "credit": Decimal("180.00"),
                    },
                ]
            )
        if "FROM public.cash_bank_account cba" in sql:
            return _FakeResult(rows=[])
        if "FROM public.accounting_source_mapping m" in sql and "PAYMENT_RECEIPT" in sql:
            return _FakeResult(scalar=None)
        if "FROM public.accounting_source_mapping" in sql and "cgst_payable" in sql:
            return _FakeResult(rows=[])
        if (
            "FROM public.accounting_effective_receivable_balance r" in sql
            and "si.invoice_number" in sql
        ):
            return _FakeResult(
                rows=[
                    {
                        "item_id": uuid4(),
                        "document_id": inv_id,
                        "document_number": "INV-001",
                        "party_id": cust_id,
                        "due_date": date(2027, 1, 1),
                        "original_amount": Decimal("1180.00"),
                        "allocated_amount": Decimal("180.00"),
                        "adjustment_amount": Decimal("0.00"),
                        "outstanding_amount": Decimal("1000.00"),
                    }
                ]
            )
        if "FROM public.accounting_effective_payable_balance p" in sql:
            return _FakeResult(rows=[])
        if "FROM public.customer_company_account cca" in sql:
            return _FakeResult(
                rows=[
                    {
                        "customer_account_id": cust_id,
                        "customer_name": "Acme Textiles",
                        "outstanding_amount": Decimal("1000.00"),
                        "open_invoices": 1,
                        "unapplied_advance": Decimal("250.00"),
                    }
                ]
            )
        if "FROM public.journal_entry j" in sql and "l.line_no" in sql:
            return _FakeResult(
                rows=[
                    {
                        "journal_id": uuid4(),
                        "accounting_date": date(2027, 1, 1),
                        "voucher_type": "SALES_INVOICE",
                        "source_key": "sales_invoice:1",
                        "origin": "NATIVE",
                        "status": "POSTED",
                        "narration": "Sale",
                        "created_by": uuid4(),
                        "approved_by": uuid4(),
                        "posted_by": uuid4(),
                        "line_no": 1,
                        "account_id": acc1,
                        "account_code": "1200",
                        "account_name": "Receivables",
                        "account_type": "ASSET",
                        "normal_side": "DEBIT",
                        "debit": Decimal("1180.00"),
                        "credit": Decimal("0.00"),
                    }
                ]
            )
        return _FakeResult(rows=[])

    _, client, headers, _ = _make_client(handler)

    tb = client.get("/api/v1/accounting/v2/trial-balance", headers=headers)
    assert tb.status_code == 200 and tb.get_json()["balanced"] is True

    pl = client.get("/api/v1/accounting/v2/profit-and-loss", headers=headers)
    assert pl.status_code == 200 and pl.get_json()["net_profit"] == "600.00"

    bs = client.get("/api/v1/accounting/v2/balance-sheet", headers=headers)
    assert bs.status_code == 200 and bs.get_json()["balanced"] is True

    cf = client.get("/api/v1/accounting/v2/cash-flow", headers=headers)
    assert cf.status_code == 200 and cf.get_json()["configured"] is False

    gst = client.get("/api/v1/accounting/v2/gst-summary", headers=headers)
    assert gst.status_code == 200
    assert gst.get_json()["source_of_truth"] == "CANONICAL_POSTED_JOURNALS"

    ar = client.get("/api/v1/accounting/v2/ageing/receivables?as_of=2027-02-15", headers=headers)
    assert ar.status_code == 200
    assert ar.get_json()["total_outstanding"] == "1000.00"
    assert ar.get_json()["buckets"]["31_60"] == "1000.00"

    cb = client.get("/api/v1/accounting/v2/customer-balances", headers=headers)
    assert cb.status_code == 200 and cb.get_json()[0]["customer_name"] == "Acme Textiles"

    gl = client.get("/api/v1/accounting/v2/general-ledger", headers=headers)
    assert gl.status_code == 200 and gl.get_json()[0]["running_balance"] == "1180.00"

    csv_resp = client.get("/api/v1/accounting/v2/export", headers=headers)
    assert csv_resp.status_code == 200
    assert "text/csv" in csv_resp.mimetype
    assert b"journal_id,accounting_date,voucher_type" in csv_resp.data


def test_source_generation_retry_and_invalid_type_contracts():
    src_ok, jid = uuid4(), uuid4()

    def handler(sql, params):
        if "accounting_has_capability" in sql:
            return _FakeResult(scalar=True)
        if "accounting_generate_source_journal" in sql:
            return _FakeResult(scalar=jid)
        if "FROM public.accounting_source_queue q" in sql:
            return _FakeResult(rows=[{"source_type": "CREDIT_DEBIT_NOTE", "source_id": src_ok}])
        return _FakeResult(rows=[])

    _, client, headers, _ = _make_client(handler)

    bad = client.post(
        f"/api/v1/accounting/v2/sources/UNKNOWN/{uuid4()}/generate",
        headers=headers,
    )
    assert bad.status_code == 400 and bad.get_json()["error"]["code"] == "INVALID_SOURCE_TYPE"

    gen = client.post(
        f"/api/v1/accounting/v2/sources/CREDIT_DEBIT_NOTE/{src_ok}/generate",
        headers=headers,
    )
    assert gen.status_code == 200
    assert gen.get_json() == {"journal_id": str(jid), "status": "DRAFT"}

    retry = client.post(
        "/api/v1/accounting/v2/sources/retry",
        headers=headers,
        json={"source_type": "CREDIT_DEBIT_NOTE"},
    )
    assert retry.status_code == 200
    assert retry.get_json()["generated_count"] == 1
    assert retry.get_json()["pending_count"] == 0


def test_period_close_blocks_pending_sources_and_succeeds_when_clean():
    pid = uuid4()
    pending = {"count": 2}

    def handler(sql, params):
        if "accounting_has_capability" in sql:
            return _FakeResult(scalar=True)
        if "SELECT COUNT(*) FROM public.accounting_source_queue" in sql:
            return _FakeResult(scalar=pending["count"])
        if "COALESCE(SUM(l.debit), 0) AS debit" in sql:
            return _FakeResult(rows=[])
        if "UPDATE public.accounting_period" in sql:
            return _FakeResult(
                rows=[
                    {
                        "period_id": pid,
                        "year_id": uuid4(),
                        "starts_on": date(2026, 4, 1),
                        "ends_on": date(2027, 3, 31),
                        "status": "SOFT_CLOSED",
                    }
                ]
            )
        return _FakeResult(rows=[])

    _, client, headers, _ = _make_client(handler)

    blocked = client.post(
        f"/api/v1/accounting/v2/periods/{pid}/status",
        headers=headers,
        json={"status": "SOFT_CLOSED"},
    )
    assert blocked.status_code == 409
    assert blocked.get_json()["error"]["code"] == "PENDING_SOURCES_BLOCK"

    pending["count"] = 0
    ok = client.post(
        f"/api/v1/accounting/v2/periods/{pid}/status",
        headers=headers,
        json={"status": "SOFT_CLOSED"},
    )
    assert ok.status_code == 200
    assert ok.get_json()["status"] == "SOFT_CLOSED"


def test_journal_transition_and_reversal_validation():
    jid, rev_id, pid = uuid4(), uuid4(), uuid4()

    def handler(sql, params):
        if "accounting_has_capability" in sql:
            return _FakeResult(scalar=True)
        if "UPDATE public.journal_entry" in sql:
            return _FakeResult(rows=[{"journal_id": jid, "status": params["new"]}])
        if "request_journal_reversal" in sql:
            return _FakeResult(scalar=rev_id)
        return _FakeResult(rows=[])

    _, client, headers, _ = _make_client(handler)

    for action, expected in (("submit", "SUBMITTED"), ("approve", "APPROVED"), ("post", "POSTED")):
        resp = client.post(f"/api/v1/accounting/v2/journals/{jid}/{action}", headers=headers)
        assert resp.status_code == 200 and resp.get_json()["status"] == expected

    bad_action = client.post(f"/api/v1/accounting/v2/journals/{jid}/delete", headers=headers)
    assert bad_action.status_code == 400

    bad_rev = client.post(
        f"/api/v1/accounting/v2/journals/{jid}/request-reversal",
        headers=headers,
        json={"reason": ""},
    )
    assert bad_rev.status_code == 400

    rev = client.post(
        f"/api/v1/accounting/v2/journals/{jid}/request-reversal",
        headers=headers,
        json={"period_id": str(pid), "accounting_date": "2027-01-15", "reason": "Audit reversal"},
    )
    assert rev.status_code == 201 and rev.get_json()["journal_id"] == str(rev_id)


@pytest.mark.parametrize("bad_date", ["2027-13-01", "not-a-date"])
def test_date_filter_validation_returns_400(bad_date):
    def handler(sql, params):
        if "accounting_has_capability" in sql:
            return _FakeResult(scalar=True)
        return _FakeResult(rows=[])

    _, client, headers, _ = _make_client(handler)
    resp = client.get(f"/api/v1/accounting/v2/trial-balance?from_date={bad_date}", headers=headers)
    assert resp.status_code == 400
