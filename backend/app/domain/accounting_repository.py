from uuid import UUID

from sqlalchemy import text
from sqlalchemy.engine import Connection
from sqlalchemy.exc import DBAPIError

SUPPORTED_SOURCE_TYPES = frozenset(
    {"SALES_INVOICE", "SUPPLIER_INVOICE", "PAYMENT_RECEIPT", "CREDIT_DEBIT_NOTE"}
)


def _safe_db_error_reason(exc: DBAPIError) -> str:
    orig = getattr(exc, "orig", None)
    message = str(orig or exc).strip().splitlines()[0] if orig or exc else "Generation blocked"
    return message[:240]


def generate_queued_invoice(connection: Connection, company_id: UUID, kind: str, source_id: UUID):
    # Preserve the operational transaction if accounting configuration is incomplete.
    try:
        with connection.begin_nested():
            connection.execute(
                text("SELECT public.generate_invoice_journal(:company, :kind, :source)"),
                {"company": company_id, "kind": kind, "source": source_id},
            ).scalar_one()
    except DBAPIError:
        return "PENDING_ACCOUNTING"
    return "JOURNAL_GENERATED"


def try_generate_queued_source(
    connection: Connection, company_id: UUID, kind: str, source_id: UUID
) -> dict[str, str | None]:
    if kind not in SUPPORTED_SOURCE_TYPES:
        return {
            "source_type": kind,
            "source_id": str(source_id),
            "status": "UNSUPPORTED_SOURCE",
            "journal_id": None,
            "reason": f"Unsupported source type: {kind}",
        }
    try:
        with connection.begin_nested():
            journal_id = connection.execute(
                text("SELECT public.accounting_generate_source_journal(:company, :kind, :source)"),
                {"company": company_id, "kind": kind, "source": source_id},
            ).scalar_one()
    except DBAPIError as exc:
        return {
            "source_type": kind,
            "source_id": str(source_id),
            "status": "PENDING_ACCOUNTING",
            "journal_id": None,
            "reason": _safe_db_error_reason(exc),
        }
    return {
        "source_type": kind,
        "source_id": str(source_id),
        "status": "JOURNAL_GENERATED",
        "journal_id": str(journal_id),
        "reason": None,
    }


def generate_queued_source(connection: Connection, company_id: UUID, kind: str, source_id: UUID):
    return try_generate_queued_source(connection, company_id, kind, source_id)["status"]


def post_sales_invoice(connection: Connection, company_id: UUID, invoice_id: UUID):
    return generate_queued_invoice(connection, company_id, "SALES_INVOICE", invoice_id)


def post_customer_payment(connection: Connection, company_id: UUID, receipt_id: UUID):
    return generate_queued_source(connection, company_id, "PAYMENT_RECEIPT", receipt_id)


def post_credit_debit_note(connection: Connection, company_id: UUID, note_id: UUID):
    return generate_queued_source(connection, company_id, "CREDIT_DEBIT_NOTE", note_id)


def retry_pending_sources(
    connection: Connection,
    company_id: UUID,
    *,
    source_type: str | None = None,
    limit: int = 200,
) -> list[dict[str, str | None]]:
    params: dict[str, object] = {"company": company_id, "limit": max(1, min(int(limit), 500))}
    filter_sql = ""
    if source_type:
        if source_type not in SUPPORTED_SOURCE_TYPES:
            raise ValueError(f"Unsupported source type: {source_type}")
        filter_sql = "AND q.source_type = :source_type"
        params["source_type"] = source_type

    rows = (
        connection.execute(
            text(
                f"""
                SELECT q.source_type, q.source_id
                FROM public.accounting_source_queue q
                WHERE q.company_id = :company
                  AND q.journal_id IS NULL
                  {filter_sql}
                ORDER BY q.queued_at, q.source_type, q.source_id
                LIMIT :limit
                """
            ),
            params,
        )
        .mappings()
        .all()
    )
    results = []
    for row in rows:
        results.append(
            try_generate_queued_source(
                connection, company_id, row["source_type"], row["source_id"]
            )
        )
    return results
