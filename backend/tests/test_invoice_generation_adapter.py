"""Invoice generation adapter regression tests."""
from unittest.mock import MagicMock
from uuid import uuid4

import pytest
from sqlalchemy.exc import DBAPIError

from app.domain.accounting_repository import generate_queued_invoice, post_sales_invoice


@pytest.mark.parametrize("kind", ["SALES_INVOICE", "SUPPLIER_INVOICE"])
def test_invoice_generation_uses_canonical_function(kind):
    connection = MagicMock()
    company, source = uuid4(), uuid4()
    connection.execute.return_value.scalar_one.return_value = uuid4()
    assert generate_queued_invoice(connection, company, kind, source) == "JOURNAL_GENERATED"
    statement, params = connection.execute.call_args.args
    assert "public.generate_invoice_journal" in str(statement)
    assert params == {"company": company, "kind": kind, "source": source}
    connection.begin_nested.assert_called_once()


@pytest.mark.parametrize("kind", ["SALES_INVOICE", "SUPPLIER_INVOICE"])
def test_invoice_generation_failure_preserves_queue(kind):
    connection = MagicMock()
    connection.execute.side_effect = DBAPIError("SELECT", {}, Exception("blocked"))
    assert generate_queued_invoice(
        connection, uuid4(), kind, uuid4()
    ) == "PENDING_ACCOUNTING"
    connection.rollback.assert_not_called()


def test_sales_adapter_no_legacy_write():
    connection = MagicMock()
    assert post_sales_invoice(connection, uuid4(), uuid4()) == "JOURNAL_GENERATED"
    assert connection.execute.call_count == 1
    assert "generate_invoice_journal" in str(connection.execute.call_args.args[0])
