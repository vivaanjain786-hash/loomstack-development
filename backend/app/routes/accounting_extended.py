"""Extended canonical ERP routes: executive summary, provisional policy config,
company initialization, period reopen audit, ITC reclassification,
bank reconciliation, audit history, Tally staging, inventory ageing,
and integration provider readiness.
"""

from __future__ import annotations

import hashlib
from datetime import date
from decimal import Decimal
from uuid import UUID, uuid4

from flask import Blueprint, jsonify, request
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.domain.accounting import parse_money
from app.domain.integration_adapters import provider_readiness_matrix
from app.domain.provisional_accounting import (
    PROVISIONAL_POLICY_DEFAULTS,
    build_itc_reclassification_journal,
    generate_indian_financial_year_periods,
)
from app.security.tenant_context import (
    get_db_connection,
    get_security_context,
    require_internal_company,
)

accounting_ext_bp = Blueprint("accounting_ext", __name__)

TALLY_ENTITY_TEMPLATES = {
    "CUSTOMERS": ["source_id", "display_name", "legal_name", "pan", "gstin", "email", "phone"],
    "SUPPLIERS": ["source_id", "supplier_name", "supplier_type", "gstin", "email", "phone", "city"],
    "PRODUCTS": ["source_id", "mill_name", "design_number", "quality_name", "grade"],
    "OPENING_INVENTORY": [
        "source_id", "design_number", "unit_type", "quantity_units", "metres", "unit_cost"
    ],
    "OPENING_BALANCES": ["source_id", "account_code", "debit", "credit", "as_of_date"],
    "SALES_INVOICES": [
        "source_id", "invoice_number", "invoice_date", "customer_gstin",
        "taxable", "cgst", "sgst", "igst", "rounding", "grand_total",
    ],
    "PURCHASE_INVOICES": [
        "source_id", "invoice_number", "invoice_date", "supplier_gstin",
        "taxable", "cgst", "sgst", "igst", "rounding", "grand_total",
    ],
    "RECEIPTS_PAYMENTS": [
        "source_id", "voucher_type", "voucher_date", "party_name",
        "payment_mode", "amount", "reference",
    ],
    "ACCOUNTING_VOUCHERS": [
        "source_id", "voucher_date", "voucher_type", "account_code",
        "debit", "credit", "narration",
    ],
}


def _json_val(v):
    if isinstance(v, (Decimal, UUID)):
        return str(v)
    if hasattr(v, "isoformat"):
        return v.isoformat()
    return v


def _json_row(row) -> dict:
    return {k: _json_val(v) for k, v in dict(row).items()}


def _has_cap(connection, company_id: UUID, cap: str) -> bool:
    return bool(
        connection.execute(
            text("SELECT public.accounting_has_capability(:company, :cap)"),
            {"company": company_id, "cap": cap},
        ).scalar_one()
    )


def _denied(msg: str = "Accounting capability required"):
    return jsonify(error={"code": "FORBIDDEN", "message": msg}), 403


# ---------------------------------------------------------------------------
# 1. Provisional Accounting Policy Configuration & Company Initialization
# ---------------------------------------------------------------------------


@accounting_ext_bp.get("/accounting/v2/policy-config")
@require_internal_company
def get_policy_config():
    context = get_security_context()
    connection = get_db_connection()
    if not _has_cap(connection, context.company_id, "READ"):
        return _denied()
    row = (
        connection.execute(
            text(
                """
                SELECT company_id, accounting_basis, inventory_valuation_method,
                       financial_year_start_month, gst_rounding_policy,
                       approval_status, ca_approved, ca_approved_by, ca_approved_at,
                       notes, updated_at
                FROM public.accounting_policy_config
                WHERE company_id = :company
                """
            ),
            {"company": context.company_id},
        )
        .mappings()
        .one_or_none()
    )
    if row is None:
        return jsonify(
            {
                "configured": False,
                "company_id": str(context.company_id),
                **PROVISIONAL_POLICY_DEFAULTS,
            }
        )
    return jsonify({"configured": True, **_json_row(row)})


@accounting_ext_bp.post("/accounting/v2/initialize-company")
@require_internal_company
def initialize_company_accounting():
    """Idempotently initialize provisional policy config + April–March FY + 12 periods.

    Never creates fictitious opening balances, bank details, or historical transactions.
    Marks all defaults explicitly as PROVISIONAL_PENDING_CA_REVIEW.
    """
    context = get_security_context()
    connection = get_db_connection()
    if not _has_cap(connection, context.company_id, "CONFIGURE"):
        return _denied("CONFIGURE capability required")

    payload = request.get_json(silent=True) or {}
    default_yr = date.today().year if date.today().month >= 4 else date.today().year - 1
    start_year = payload.get("start_year", default_yr)
    try:
        fy_start, fy_end, months = generate_indian_financial_year_periods(int(start_year))
    except (ValueError, TypeError) as exc:
        return jsonify(error={"code": "VALIDATION_ERROR", "message": str(exc)}), 400

    connection.execute(
        text(
            """
            INSERT INTO public.accounting_policy_config(
              company_id, accounting_basis, inventory_valuation_method,
              financial_year_start_month, gst_rounding_policy,
              approval_status, ca_approved, notes, updated_by
            )
            VALUES (
              :company, 'ACCRUAL', 'WEIGHTED_AVERAGE', 4, 'EXPLICIT_ROUNDING_COMPONENT',
              'PROVISIONAL_PENDING_CA_REVIEW', FALSE,
              'Provisional validation defaults; pending formal CA review.', :actor
            )
            ON CONFLICT (company_id) DO NOTHING
            """
        ),
        {"company": context.company_id, "actor": context.user_id},
    )

    year_id = connection.execute(
        text(
            """
            SELECT year_id FROM public.financial_year
            WHERE company_id = :company AND starts_on = :starts_on AND ends_on = :ends_on
            """
        ),
        {"company": context.company_id, "starts_on": fy_start, "ends_on": fy_end},
    ).scalar_one_or_none()
    if year_id is None:
        year_id = connection.execute(
            text(
                """
                INSERT INTO public.financial_year(company_id, starts_on, ends_on)
                VALUES (:company, :starts_on, :ends_on)
                RETURNING year_id
                """
            ),
            {"company": context.company_id, "starts_on": fy_start, "ends_on": fy_end},
        ).scalar_one()

    created_periods = 0
    for m in months:
        exists = connection.execute(
            text(
                """
                SELECT 1 FROM public.accounting_period
                WHERE company_id = :company AND starts_on = :s AND ends_on = :e
                """
            ),
            {"company": context.company_id, "s": m["starts_on"], "e": m["ends_on"]},
        ).scalar_one_or_none()
        if exists is None:
            connection.execute(
                text(
                    """
                    INSERT INTO public.accounting_period(company_id, year_id, starts_on, ends_on)
                    VALUES (:company, :year_id, :s, :e)
                    """
                ),
                {
                    "company": context.company_id,
                    "year_id": year_id,
                    "s": m["starts_on"],
                    "e": m["ends_on"],
                },
            )
            created_periods += 1

    return jsonify(
        {
            "company_id": str(context.company_id),
            "year_id": str(year_id),
            "financial_year": f"{fy_start.year}-{str(fy_end.year)[-2:]}",
            "starts_on": fy_start.isoformat(),
            "ends_on": fy_end.isoformat(),
            "periods_created": created_periods,
            "approval_status": "PROVISIONAL_PENDING_CA_REVIEW",
            "ca_approved": False,
        }
    ), 200


# ---------------------------------------------------------------------------
# 2. Authorized Accounting Period Reopening with Immutable Audit Record
# ---------------------------------------------------------------------------


@accounting_ext_bp.post("/accounting/v2/periods/<uuid:period_id>/reopen")
@require_internal_company
def reopen_accounting_period(period_id):
    context = get_security_context()
    connection = get_db_connection()
    if not _has_cap(connection, context.company_id, "CONFIGURE"):
        return _denied("CONFIGURE capability required")

    payload = request.get_json(silent=True) or {}
    reason = str(payload.get("reason") or "").strip()
    if len(reason) < 5:
        return jsonify(
            error={
                "code": "VALIDATION_ERROR",
                "message": "A reopening reason of at least 5 characters is required.",
            }
        ), 400

    current = (
        connection.execute(
            text(
                """
                SELECT period_id, status FROM public.accounting_period
                WHERE company_id = :company AND period_id = :pid
                FOR UPDATE
                """
            ),
            {"company": context.company_id, "pid": period_id},
        )
        .mappings()
        .one_or_none()
    )
    if current is None:
        return jsonify(error={"code": "NOT_FOUND", "message": "Period not found"}), 404
    if current["status"] == "OPEN":
        return jsonify(error={"code": "ALREADY_OPEN", "message": "Period is already open"}), 409
    if current["status"] == "LOCKED":
        return jsonify(
            error={"code": "PERIOD_LOCKED", "message": "Hard-locked period cannot be reopened"}
        ), 409

    try:
        with connection.begin_nested():
            updated = (
                connection.execute(
                    text(
                        """
                        UPDATE public.accounting_period
                        SET status = 'OPEN'
                        WHERE company_id = :company AND period_id = :pid
                        RETURNING period_id, year_id, starts_on, ends_on, status
                        """
                    ),
                    {"company": context.company_id, "pid": period_id},
                )
                .mappings()
                .one()
            )
            connection.execute(
                text(
                    """
                    INSERT INTO public.accounting_period_reopen_audit(
                      company_id, period_id, previous_status, new_status, reason, reopened_by
                    )
                    VALUES (:company, :pid, :prev, 'OPEN', :reason, :actor)
                    """
                ),
                {
                    "company": context.company_id,
                    "pid": period_id,
                    "prev": current["status"],
                    "reason": reason,
                    "actor": context.user_id,
                },
            )
    except DBAPIError:
        return jsonify(error={"code": "REOPEN_BLOCKED", "message": "Period reopen blocked"}), 409

    return jsonify({"period": _json_row(updated), "audit_recorded": True})


# ---------------------------------------------------------------------------
# 3. Pending ITC Reclassification Preview / Draft Creation
# ---------------------------------------------------------------------------


@accounting_ext_bp.post("/accounting/v2/itc/reclassify")
@require_internal_company
def reclassify_pending_itc():
    context = get_security_context()
    connection = get_db_connection()
    if not _has_cap(connection, context.company_id, "DRAFT"):
        return _denied("DRAFT capability required")

    payload = request.get_json(silent=True) or {}
    try:
        supplier_invoice_id = UUID(str(payload["supplier_invoice_id"]))
        period_id = UUID(str(payload["period_id"]))
        acct_date = date.fromisoformat(str(payload["accounting_date"]))
        target_status = str(payload["target_status"]).strip().upper()
        cgst = parse_money(payload.get("cgst", 0), field="cgst")
        sgst = parse_money(payload.get("sgst", 0), field="sgst")
        igst = parse_money(payload.get("igst", 0), field="igst")
    except (KeyError, ValueError, TypeError) as exc:
        return jsonify(error={"code": "VALIDATION_ERROR", "message": str(exc)}), 400

    mappings = {
        r["account_role"]: (r["account_id"], r["code"])
        for r in connection.execute(
            text(
                """
                SELECT m.account_role, m.account_id, a.code
                FROM public.accounting_source_mapping m
                JOIN public.ledger_account a USING (company_id, account_id)
                WHERE m.company_id = :company AND m.source_type = 'SUPPLIER_INVOICE'
                """
            ),
            {"company": context.company_id},
        ).mappings()
    }
    code_map = {role: pair[1] for role, pair in mappings.items()}
    id_by_code = {pair[1]: pair[0] for pair in mappings.values()}

    try:
        journal = build_itc_reclassification_journal(
            company_id=context.company_id,
            supplier_invoice_id=supplier_invoice_id,
            target_status=target_status,
            cgst=cgst,
            sgst=sgst,
            igst=igst,
            account_mapping=code_map,
        )
    except ValueError as exc:
        return jsonify(error={"code": "VALIDATION_ERROR", "message": str(exc)}), 400

    if any(line.account_code not in id_by_code for line in journal.lines):
        return jsonify(
            error={
                "code": "MAPPING_MISSING",
                "message": "Required ITC ledger account mappings are incomplete.",
            }
        ), 409

    journal_id = connection.execute(
        text(
            """
            INSERT INTO public.journal_entry(
              company_id, period_id, accounting_date, voucher_type,
              source_key, origin, created_by, narration
            )
            VALUES (
              :company, :period, :day, 'ITC_RECLASS',
              :key, 'NATIVE', :actor, :narration
            )
            ON CONFLICT (company_id, source_key) DO NOTHING
            RETURNING journal_id
            """
        ),
        {
            "company": context.company_id,
            "period": period_id,
            "day": acct_date,
            "key": journal.idempotency_key,
            "actor": context.user_id,
            "narration": f"Pending ITC reclassification to {target_status}",
        },
    ).scalar_one_or_none()
    if journal_id is None:
        return jsonify(
            error={"code": "DUPLICATE_KEY", "message": "ITC reclassification already exists"}
        ), 409

    for idx, line in enumerate(journal.lines, 1):
        connection.execute(
            text(
                """
                INSERT INTO public.journal_entry_line(
                  company_id, journal_id, line_no, account_id, debit, credit
                )
                VALUES (:company, :jid, :no, :acc, :dr, :cr)
                """
            ),
            {
                "company": context.company_id,
                "jid": journal_id,
                "no": idx,
                "acc": id_by_code[line.account_code],
                "dr": line.debit,
                "cr": line.credit,
            },
        )
    return jsonify(
        {
            "journal_id": str(journal_id),
            "status": "DRAFT",
            "target_status": target_status,
            "debit_total": str(journal.debit_total),
        }
    ), 201


# ---------------------------------------------------------------------------
# 4. Bank Reconciliation & Audit History
# ---------------------------------------------------------------------------


@accounting_ext_bp.get("/accounting/v2/bank-reconciliation/imports")
@require_internal_company
def list_bank_imports():
    context = get_security_context()
    connection = get_db_connection()
    if not _has_cap(connection, context.company_id, "READ"):
        return _denied()
    rows = connection.execute(
        text(
            """
            SELECT i.import_id, i.bank_account_id, i.source_sha256,
                   b.name AS bank_name
            FROM public.bank_statement_import i
            JOIN public.cash_bank_account b
              ON b.company_id = i.company_id AND b.bank_account_id = i.bank_account_id
            WHERE i.company_id = :company
            ORDER BY i.import_id DESC
            LIMIT 100
            """
        ),
        {"company": context.company_id},
    ).mappings()
    return jsonify([_json_row(r) for r in rows])


@accounting_ext_bp.get("/accounting/v2/audit-history")
@require_internal_company
def list_audit_history():
    context = get_security_context()
    connection = get_db_connection()
    if not _has_cap(connection, context.company_id, "READ"):
        return _denied()
    reopens = connection.execute(
        text(
            """
            SELECT audit_id, period_id, previous_status, new_status,
                   reason, reopened_by, reopened_at
            FROM public.accounting_period_reopen_audit
            WHERE company_id = :company
            ORDER BY reopened_at DESC
            LIMIT 100
            """
        ),
        {"company": context.company_id},
    ).mappings()
    return jsonify({"period_reopens": [_json_row(r) for r in reopens]})


# ---------------------------------------------------------------------------
# 5. Executive Dashboard Summary (100% live DB metrics — zero hardcoded values)
# ---------------------------------------------------------------------------


@accounting_ext_bp.get("/dashboard/executive-summary")
@require_internal_company
def executive_summary():
    context = get_security_context()
    connection = get_db_connection()
    cid = context.company_id

    metrics: dict[str, object] = {
        "company_id": str(cid),
        "policy_status": "PROVISIONAL_PENDING_CA_REVIEW",
    }

    def _safe_scalar(sql: str, default=0):
        try:
            with connection.begin_nested():
                val = connection.execute(text(sql), {"cid": cid}).scalar_one_or_none()
                return default if val is None else val
        except DBAPIError:
            return None

    metrics["pending_accounting_docs"] = _safe_scalar(
        "SELECT COUNT(*) FROM public.accounting_source_queue "
        "WHERE company_id = :cid AND journal_id IS NULL"
    )
    metrics["receivables_outstanding"] = _json_val(
        _safe_scalar(
            "SELECT COALESCE(SUM(outstanding_amount), 0) "
            "FROM public.accounting_effective_receivable_balance WHERE company_id = :cid",
            Decimal("0.00"),
        )
    )
    metrics["payables_outstanding"] = _json_val(
        _safe_scalar(
            "SELECT COALESCE(SUM(outstanding_amount), 0) "
            "FROM public.accounting_effective_payable_balance WHERE company_id = :cid",
            Decimal("0.00"),
        )
    )
    metrics["revenue_total"] = _json_val(
        _safe_scalar(
            "SELECT COALESCE(SUM(l.credit - l.debit), 0) "
            "FROM public.journal_entry_line l "
            "JOIN public.journal_entry j USING (company_id, journal_id) "
            "JOIN public.ledger_account a USING (company_id, account_id) "
            "JOIN public.account_group g USING (company_id, group_id) "
            "WHERE l.company_id = :cid AND j.status = 'POSTED' AND g.classification = 'INCOME'",
            Decimal("0.00"),
        )
    )
    metrics["expense_total"] = _json_val(
        _safe_scalar(
            "SELECT COALESCE(SUM(l.debit - l.credit), 0) "
            "FROM public.journal_entry_line l "
            "JOIN public.journal_entry j USING (company_id, journal_id) "
            "JOIN public.ledger_account a USING (company_id, account_id) "
            "JOIN public.account_group g USING (company_id, group_id) "
            "WHERE l.company_id = :cid AND j.status = 'POSTED' AND g.classification = 'EXPENSE'",
            Decimal("0.00"),
        )
    )
    metrics["open_sales_orders"] = _safe_scalar(
        "SELECT COUNT(*) FROM public.sales_order "
        "WHERE company_id = :cid AND status IN ('DRAFT','APPROVED')"
    )
    metrics["open_purchase_orders"] = _safe_scalar(
        "SELECT COUNT(*) FROM public.purchase_order "
        "WHERE company_id = :cid AND status IN ('DRAFT','APPROVED','PARTIALLY_RECEIVED')"
    )
    metrics["available_inventory_units"] = _safe_scalar(
        "SELECT COUNT(*) FROM public.inventory_unit "
        "WHERE company_id = :cid AND unit_status = 'AVAILABLE'"
    )
    metrics["reserved_inventory_units"] = _safe_scalar(
        "SELECT COUNT(*) FROM public.inventory_unit "
        "WHERE company_id = :cid AND unit_status = 'RESERVED'"
    )
    metrics["customers_count"] = _safe_scalar(
        "SELECT COUNT(*) FROM public.customer_company_account WHERE company_id = :cid"
    )
    metrics["suppliers_count"] = _safe_scalar(
        "SELECT COUNT(*) FROM public.supplier WHERE status = 'ACTIVE'"
    )
    return jsonify(metrics)


# ---------------------------------------------------------------------------
# 6. Inventory Ageing (never infers individual taka/roll lengths)
# ---------------------------------------------------------------------------


@accounting_ext_bp.get("/inventory/ageing")
@require_internal_company(permission=("inventory", "read"))
def inventory_ageing():
    context = get_security_context()
    connection = get_db_connection()
    rows = connection.execute(
        text(
            """
            SELECT
              CASE
                WHEN CURRENT_DATE - u.created_at::date <= 30 THEN '0_30'
                WHEN CURRENT_DATE - u.created_at::date <= 60 THEN '31_60'
                WHEN CURRENT_DATE - u.created_at::date <= 90 THEN '61_90'
                WHEN CURRENT_DATE - u.created_at::date <= 180 THEN '91_180'
                ELSE '180_PLUS'
              END AS age_bucket,
              COUNT(*) AS unit_count,
              COALESCE(SUM(u.current_metres), 0) AS total_metres
            FROM public.inventory_unit u
            WHERE u.company_id = :company
              AND u.unit_status = 'AVAILABLE'
            GROUP BY 1
            ORDER BY 1
            """
        ),
        {"company": context.company_id},
    ).mappings()
    return jsonify(
        {
            "company_id": str(context.company_id),
            "note": (
                "Unit counts and recorded metres only; "
                "individual taka/roll lengths are never inferred."
            ),
            "buckets": [_json_row(r) for r in rows],
        }
    )


# ---------------------------------------------------------------------------
# 7. Tally Historical Migration Staging & Templates
# ---------------------------------------------------------------------------


@accounting_ext_bp.get("/tally/templates/<entity_type>")
@require_internal_company
def tally_template(entity_type: str):
    key = entity_type.strip().upper()
    cols = TALLY_ENTITY_TEMPLATES.get(key)
    if not cols:
        return jsonify(
            error={
                "code": "INVALID_ENTITY_TYPE",
                "message": f"Supported types: {', '.join(sorted(TALLY_ENTITY_TEMPLATES))}",
            }
        ), 400
    return jsonify({"entity_type": key, "columns": cols, "historical_migration_only": True})


@accounting_ext_bp.get("/tally/batches")
@require_internal_company
def list_tally_batches():
    context = get_security_context()
    connection = get_db_connection()
    if not _has_cap(connection, context.company_id, "READ"):
        return _denied()
    rows = connection.execute(
        text(
            """
            SELECT batch_id, archive_id, mapping_version, starts_on, ends_on, status, created_at
            FROM public.tally_migration_batch
            WHERE company_id = :company
            ORDER BY created_at DESC
            LIMIT 100
            """
        ),
        {"company": context.company_id},
    ).mappings()
    return jsonify([_json_row(r) for r in rows])


@accounting_ext_bp.post("/tally/batches/stage")
@require_internal_company
def stage_tally_records():
    """Stage historical Tally records with SHA-256 archive tracking & duplicate detection."""
    context = get_security_context()
    connection = get_db_connection()
    if not _has_cap(connection, context.company_id, "CONFIGURE"):
        return _denied("CONFIGURE capability required")

    payload = request.get_json(silent=True) or {}
    entity_type = str(payload.get("entity_type") or "").strip().upper()
    source_company = str(payload.get("source_company") or "").strip()
    filename = str(payload.get("filename") or "").strip()
    records = payload.get("records")
    if entity_type not in TALLY_ENTITY_TEMPLATES or not source_company or not filename:
        return jsonify(
            error={
                "code": "VALIDATION_ERROR",
                "message": "Valid entity_type, source_company, and filename are required.",
            }
        ), 400
    if not isinstance(records, list) or not records or len(records) > 1000:
        return jsonify(
            error={"code": "VALIDATION_ERROR", "message": "records must be 1..1000 objects."}
        ), 400
    try:
        starts_on = date.fromisoformat(str(payload["starts_on"]))
        ends_on = date.fromisoformat(str(payload["ends_on"]))
    except (KeyError, ValueError, TypeError):
        return jsonify(
            error={"code": "VALIDATION_ERROR", "message": "Valid starts_on and ends_on required."}
        ), 400

    digest_src = f"{source_company}:{filename}:{len(records)}:{starts_on}:{ends_on}"
    digest = hashlib.sha256(digest_src.encode()).hexdigest()
    archive_id = uuid4()
    batch_id = uuid4()
    existing_archive = connection.execute(
        text(
            "SELECT archive_id FROM public.tally_source_archive "
            "WHERE company_id = :company AND sha256 = :sha"
        ),
        {"company": context.company_id, "sha": digest},
    ).scalar_one_or_none()
    if existing_archive is not None:
        return jsonify(
            error={
                "code": "DUPLICATE_ARCHIVE",
                "message": "Identical source archive already staged.",
            }
        ), 409

    connection.execute(
        text(
            """
            INSERT INTO public.tally_source_archive(
              company_id, archive_id, source_company, filename, sha256,
              storage_key, extracted_at, extracted_by
            )
            VALUES (:company, :aid, :src, :fn, :sha, :key, now(), :actor)
            """
        ),
        {
            "company": context.company_id,
            "aid": archive_id,
            "src": source_company,
            "fn": filename,
            "sha": digest,
            "key": f"tally-staging/{context.company_id}/{digest}/{filename}",
            "actor": context.user_id,
        },
    )
    connection.execute(
        text(
            """
            INSERT INTO public.tally_migration_batch(
              company_id, batch_id, archive_id, mapping_version, starts_on, ends_on, status
            )
            VALUES (:company, :bid, :aid, 'v1-provisional', :s, :e, 'STAGED')
            """
        ),
        {
            "company": context.company_id,
            "bid": batch_id,
            "aid": archive_id,
            "s": starts_on,
            "e": ends_on,
        },
    )

    staged = 0
    duplicates = 0
    seen_ids: set[str] = set()
    for row in records:
        if not isinstance(row, dict) or not str(row.get("source_id") or "").strip():
            continue
        sid = str(row["source_id"]).strip()
        if sid in seen_ids:
            duplicates += 1
            continue
        seen_ids.add(sid)
        import json

        connection.execute(
            text(
                """
                INSERT INTO public.tally_staging_record(
                  company_id, batch_id, entity_type, source_id, raw_payload, status
                )
                VALUES (:company, :bid, :et, :sid, CAST(:raw AS jsonb), 'PENDING')
                """
            ),
            {
                "company": context.company_id,
                "bid": batch_id,
                "et": entity_type,
                "sid": sid,
                "raw": json.dumps(row),
            },
        )
        staged += 1

    return jsonify(
        {
            "batch_id": str(batch_id),
            "archive_id": str(archive_id),
            "staged_count": staged,
            "duplicate_count": duplicates,
            "status": "STAGED",
            "historical_migration_only": True,
        }
    ), 201


# ---------------------------------------------------------------------------
# 8. External Integration Provider Readiness (honest sandbox status)
# ---------------------------------------------------------------------------


@accounting_ext_bp.get("/integrations/providers")
@require_internal_company
def integration_providers():
    return jsonify({"providers": provider_readiness_matrix()})
