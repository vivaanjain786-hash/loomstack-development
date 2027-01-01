import csv
import io
from datetime import date
from decimal import Decimal
from uuid import UUID

from flask import Blueprint, Response, jsonify, request
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.domain.accounting import (
    VALID_ACCOUNT_CLASSIFICATIONS,
    ageing_bucket,
    parse_money,
)
from app.domain.accounting_repository import (
    SUPPORTED_SOURCE_TYPES,
    retry_pending_sources,
    try_generate_queued_source,
)
from app.security.tenant_context import (
    get_db_connection,
    get_security_context,
    require_internal_company,
)

accounting_bp = Blueprint("accounting", __name__)

POLICY_ROLES = {
    "SALES_INVOICE": {
        "receivables",
        "revenue",
        "cgst_payable",
        "sgst_payable",
        "igst_payable",
        "rounding_gain",
        "rounding_loss",
    },
    "SUPPLIER_INVOICE": {
        "payables",
        "purchase",
        "cgst_input_itc",
        "sgst_input_itc",
        "igst_input_itc",
        "ineligible_itc",
        "pending_itc_review",
        "rounding_gain",
        "rounding_loss",
    },
    "PAYMENT_RECEIPT": {"bank", "receivables", "unapplied_receipts"},
    "CREDIT_DEBIT_NOTE": {
        "receivables",
        "credit_note_adjustment",
        "debit_note_adjustment",
        "cgst_payable",
        "sgst_payable",
        "igst_payable",
        "rounding_gain",
        "rounding_loss",
    },
}

REQUIRED_POLICY_ROLES = {
    "SALES_INVOICE": {"receivables", "revenue"},
    "SUPPLIER_INVOICE": {"payables", "purchase"},
    "PAYMENT_RECEIPT": {"bank", "receivables"},
    "CREDIT_DEBIT_NOTE": {"receivables"},
}


def _json_value(value):
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, UUID):
        return str(value)
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return value


def _json_row(row) -> dict:
    return {key: _json_value(val) for key, val in dict(row).items()}


def _canonical_context(capability: str):
    context = get_security_context()
    connection = get_db_connection()
    allowed = connection.execute(
        text("SELECT public.accounting_has_capability(:company, :capability)"),
        {"company": context.company_id, "capability": capability},
    ).scalar_one()
    return context, connection, bool(allowed)


def _denied():
    return jsonify(error={"code": "FORBIDDEN", "message": "Accounting capability required"}), 403


def _parse_date_arg(name: str) -> tuple[date | None, str | None]:
    raw = str(request.args.get(name, "")).strip()
    if not raw:
        return None, None
    try:
        return date.fromisoformat(raw), None
    except ValueError:
        return None, f"{name} must be an ISO date (YYYY-MM-DD)"


def _journal_date_filter(alias: str, params: dict) -> tuple[str, str | None]:
    from_date, err = _parse_date_arg("from_date")
    if err:
        return "", err
    to_date, err = _parse_date_arg("to_date")
    if err:
        return "", err
    clauses = []
    if from_date is not None:
        clauses.append(f"{alias}.accounting_date >= :from_date")
        params["from_date"] = from_date
    if to_date is not None:
        clauses.append(f"{alias}.accounting_date <= :to_date")
        params["to_date"] = to_date
    if from_date and to_date and to_date < from_date:
        return "", "to_date cannot precede from_date"
    return (" AND " + " AND ".join(clauses)) if clauses else "", None


def _compute_trial_balance(connection, company_id: UUID):
    params: dict = {"company": company_id}
    date_sql, err = _journal_date_filter("j", params)
    if err:
        return None, err
    rows = connection.execute(
        text(
            f"""
            SELECT
              a.account_id,
              a.code AS account_code,
              a.name AS account_name,
              g.classification AS account_type,
              COALESCE(SUM(l.debit), 0) AS debit,
              COALESCE(SUM(l.credit), 0) AS credit
            FROM public.journal_entry_line l
            JOIN public.journal_entry j USING (company_id, journal_id)
            JOIN public.ledger_account a USING (company_id, account_id)
            JOIN public.account_group g USING (company_id, group_id)
            WHERE l.company_id = :company
              AND j.status = 'POSTED'
              {date_sql}
            GROUP BY a.account_id, a.code, a.name, g.classification
            HAVING COALESCE(SUM(l.debit), 0) <> 0 OR COALESCE(SUM(l.credit), 0) <> 0
            ORDER BY a.code
            """
        ),
        params,
    ).mappings()
    accounts = []
    debit_total = Decimal("0.00")
    credit_total = Decimal("0.00")
    for row in rows:
        debit = Decimal(str(row["debit"]))
        credit = Decimal(str(row["credit"]))
        debit_total += debit
        credit_total += credit
        accounts.append(_json_row(row))
    return (
        {
            "accounts": accounts,
            "debit_total": str(debit_total),
            "credit_total": str(credit_total),
            "balanced": debit_total == credit_total,
            "source_of_truth": "CANONICAL_POSTED_JOURNALS",
        },
        None,
    )


def _compute_profit_and_loss(connection, company_id: UUID):
    params: dict = {"company": company_id}
    date_sql, err = _journal_date_filter("j", params)
    if err:
        return None, err
    rows = connection.execute(
        text(
            f"""
            SELECT
              g.classification AS account_type,
              a.account_id,
              a.code AS account_code,
              a.name AS account_name,
              COALESCE(SUM(l.debit), 0) AS debit,
              COALESCE(SUM(l.credit), 0) AS credit
            FROM public.journal_entry_line l
            JOIN public.journal_entry j USING (company_id, journal_id)
            JOIN public.ledger_account a USING (company_id, account_id)
            JOIN public.account_group g USING (company_id, group_id)
            WHERE l.company_id = :company
              AND j.status = 'POSTED'
              AND g.classification IN ('INCOME', 'EXPENSE')
              {date_sql}
            GROUP BY g.classification, a.account_id, a.code, a.name
            ORDER BY g.classification, a.code
            """
        ),
        params,
    ).mappings()
    income = []
    expenses = []
    income_total = Decimal("0.00")
    expense_total = Decimal("0.00")
    for row in rows:
        debit = Decimal(str(row["debit"]))
        credit = Decimal(str(row["credit"]))
        net = credit - debit if row["account_type"] == "INCOME" else debit - credit
        item = {
            "account_id": str(row["account_id"]),
            "account_code": row["account_code"],
            "account_name": row["account_name"],
            "debit": str(debit),
            "credit": str(credit),
            "net": str(net),
        }
        if row["account_type"] == "INCOME":
            income.append(item)
            income_total += net
        else:
            expenses.append(item)
            expense_total += net
    return (
        {
            "income": income,
            "expenses": expenses,
            "income_total": str(income_total),
            "expense_total": str(expense_total),
            "net_profit": str(income_total - expense_total),
            "source_of_truth": "CANONICAL_POSTED_JOURNALS",
        },
        None,
    )


def _compute_balance_sheet(connection, company_id: UUID):
    as_of, err = _parse_date_arg("as_of")
    if err:
        return None, err
    params: dict = {"company": company_id}
    date_sql = ""
    if as_of is not None:
        date_sql = "AND j.accounting_date <= :as_of"
        params["as_of"] = as_of
    rows = connection.execute(
        text(
            f"""
            SELECT
              g.classification AS account_type,
              a.account_id,
              a.code AS account_code,
              a.name AS account_name,
              COALESCE(SUM(l.debit), 0) AS debit,
              COALESCE(SUM(l.credit), 0) AS credit
            FROM public.journal_entry_line l
            JOIN public.journal_entry j USING (company_id, journal_id)
            JOIN public.ledger_account a USING (company_id, account_id)
            JOIN public.account_group g USING (company_id, group_id)
            WHERE l.company_id = :company
              AND j.status = 'POSTED'
              {date_sql}
            GROUP BY g.classification, a.account_id, a.code, a.name
            ORDER BY g.classification, a.code
            """
        ),
        params,
    ).mappings()
    report: dict[str, list[dict]] = {
        "ASSET": [],
        "CONTRA_ASSET": [],
        "LIABILITY": [],
        "EQUITY": [],
    }
    totals = {k: Decimal("0.00") for k in report}
    income_net = Decimal("0.00")
    expense_net = Decimal("0.00")
    for row in rows:
        acct_type = row["account_type"]
        debit = Decimal(str(row["debit"]))
        credit = Decimal(str(row["credit"]))
        if acct_type == "INCOME":
            income_net += credit - debit
            continue
        if acct_type == "EXPENSE":
            expense_net += debit - credit
            continue
        net = debit - credit if acct_type == "ASSET" else credit - debit
        totals[acct_type] += net
        report[acct_type].append(
            {
                "account_id": str(row["account_id"]),
                "account_code": row["account_code"],
                "account_name": row["account_name"],
                "net": str(net),
            }
        )
    net_assets = totals["ASSET"] - totals["CONTRA_ASSET"]
    unclosed_profit = income_net - expense_net
    rhs = totals["LIABILITY"] + totals["EQUITY"] + unclosed_profit
    return (
        {
            "as_of": as_of.isoformat() if as_of else None,
            "assets": report["ASSET"],
            "contra_assets": report["CONTRA_ASSET"],
            "liabilities": report["LIABILITY"],
            "equity": report["EQUITY"],
            "asset_total": str(net_assets),
            "gross_asset_total": str(totals["ASSET"]),
            "contra_asset_total": str(totals["CONTRA_ASSET"]),
            "liability_total": str(totals["LIABILITY"]),
            "equity_total": str(totals["EQUITY"]),
            "unclosed_net_profit": str(unclosed_profit),
            "balanced": net_assets == rhs,
            "source_of_truth": "CANONICAL_POSTED_JOURNALS",
        },
        None,
    )


def _compute_cash_flow(connection, company_id: UUID):
    params: dict = {"company": company_id}
    date_sql, err = _journal_date_filter("j", params)
    if err:
        return None, err
    bank_rows = (
        connection.execute(
            text(
                """
                SELECT cba.bank_account_id, cba.name, cba.account_kind,
                       cba.ledger_account_id, la.code AS account_code
                FROM public.cash_bank_account cba
                JOIN public.ledger_account la
                  ON la.company_id = cba.company_id AND la.account_id = cba.ledger_account_id
                WHERE cba.company_id = :company
                ORDER BY la.code
                """
            ),
            {"company": company_id},
        )
        .mappings()
        .all()
    )
    account_ids = [row["ledger_account_id"] for row in bank_rows]
    if not account_ids:
        mapped_bank = connection.execute(
            text(
                """
                SELECT m.account_id, a.code AS account_code, a.name
                FROM public.accounting_source_mapping m
                JOIN public.ledger_account a USING (company_id, account_id)
                WHERE m.company_id = :company
                  AND m.source_type = 'PAYMENT_RECEIPT'
                  AND m.account_role = 'bank'
                """
            ),
            {"company": company_id},
        ).mappings().one_or_none()
        if mapped_bank is None:
            return (
                {
                    "configured": False,
                    "accounts": [],
                    "inflows": "0.00",
                    "outflows": "0.00",
                    "net": "0.00",
                    "source_of_truth": "CANONICAL_POSTED_JOURNALS",
                },
                None,
            )
        account_ids = [mapped_bank["account_id"]]
        bank_rows = [
            {
                "bank_account_id": None,
                "name": mapped_bank["name"],
                "account_kind": "BANK",
                "ledger_account_id": mapped_bank["account_id"],
                "account_code": mapped_bank["account_code"],
            }
        ]

    params["account_ids"] = account_ids
    totals_by_account = {
        row["account_id"]: row
        for row in connection.execute(
            text(
                f"""
                SELECT l.account_id,
                       COALESCE(SUM(l.debit), 0) AS inflows,
                       COALESCE(SUM(l.credit), 0) AS outflows
                FROM public.journal_entry_line l
                JOIN public.journal_entry j USING (company_id, journal_id)
                WHERE l.company_id = :company
                  AND j.status = 'POSTED'
                  AND l.account_id = ANY(:account_ids)
                  {date_sql}
                GROUP BY l.account_id
                """
            ),
            params,
        ).mappings()
    }
    inflow_total = Decimal("0.00")
    outflow_total = Decimal("0.00")
    account_details = []
    for acct in bank_rows:
        agg = totals_by_account.get(acct["ledger_account_id"])
        inflows = Decimal(str(agg["inflows"])) if agg else Decimal("0.00")
        outflows = Decimal(str(agg["outflows"])) if agg else Decimal("0.00")
        inflow_total += inflows
        outflow_total += outflows
        account_details.append(
            {
                "bank_account_id": _json_value(acct["bank_account_id"]),
                "account_id": str(acct["ledger_account_id"]),
                "account_code": acct["account_code"],
                "name": acct["name"],
                "account_kind": acct["account_kind"],
                "inflows": str(inflows),
                "outflows": str(outflows),
                "net": str(inflows - outflows),
            }
        )
    return (
        {
            "configured": True,
            "accounts": account_details,
            "bank_account_code": account_details[0]["account_code"],
            "inflows": str(inflow_total),
            "outflows": str(outflow_total),
            "net": str(inflow_total - outflow_total),
            "source_of_truth": "CANONICAL_POSTED_JOURNALS",
        },
        None,
    )


def _compute_general_ledger(connection, company_id: UUID):
    params: dict = {"company": company_id}
    date_sql, err = _journal_date_filter("j", params)
    if err:
        return None, err
    account_code = str(request.args.get("account_code", "")).strip()
    account_id_raw = str(request.args.get("account_id", "")).strip()
    acct_sql = ""
    if account_code:
        acct_sql += " AND a.code = :account_code"
        params["account_code"] = account_code
    if account_id_raw:
        try:
            params["account_id"] = UUID(account_id_raw)
        except ValueError:
            return None, "account_id must be a valid UUID"
        acct_sql += " AND a.account_id = :account_id"

    rows = connection.execute(
        text(
            f"""
            SELECT
              j.journal_id, j.accounting_date, j.voucher_type, j.source_key,
              j.narration, j.created_at,
              l.line_no, a.account_id, a.code AS account_code, a.name AS account_name,
              a.normal_side, l.debit, l.credit
            FROM public.journal_entry j
            JOIN public.journal_entry_line l USING (company_id, journal_id)
            JOIN public.ledger_account a USING (company_id, account_id)
            WHERE j.company_id = :company
              AND j.status = 'POSTED'
              {date_sql}
              {acct_sql}
            ORDER BY j.accounting_date, j.journal_id, l.line_no
            LIMIT 2000
            """
        ),
        params,
    ).mappings()
    running: dict[str, Decimal] = {}
    result = []
    for row in rows:
        item = _json_row(row)
        debit = Decimal(str(row["debit"]))
        credit = Decimal(str(row["credit"]))
        code = row["account_code"]
        delta = debit - credit if row["normal_side"] == "DEBIT" else credit - debit
        running[code] = running.get(code, Decimal("0.00")) + delta
        item["running_balance"] = str(running[code])
        result.append(item)
    return result, None


def _compute_ageing(connection, company_id: UUID, kind: str):
    as_of, err = _parse_date_arg("as_of")
    if err:
        return None, err
    if as_of is None:
        as_of = date.today()
    if kind == "receivable":
        sql = """
            SELECT r.receivable_id AS item_id, r.invoice_id AS document_id,
                   si.invoice_number AS document_number,
                   si.customer_account_id AS party_id,
                   r.due_date, r.original_amount, r.allocated_amount,
                   r.adjustment_amount, r.outstanding_amount
            FROM public.accounting_effective_receivable_balance r
            JOIN public.sales_invoice si
              ON si.company_id = r.company_id AND si.invoice_id = r.invoice_id
            WHERE r.company_id = :company AND r.outstanding_amount <> 0
            ORDER BY r.due_date NULLS LAST, r.receivable_id
        """
    else:
        sql = """
            SELECT p.payable_id AS item_id, p.supplier_invoice_id AS document_id,
                   si.invoice_number AS document_number,
                   si.supplier_id AS party_id,
                   p.due_date, p.original_amount, p.allocated_amount,
                   0::numeric(20,2) AS adjustment_amount, p.outstanding_amount
            FROM public.accounting_effective_payable_balance p
            JOIN public.supplier_invoice si
              ON si.company_id = p.company_id
             AND si.supplier_invoice_id = p.supplier_invoice_id
            WHERE p.company_id = :company AND p.outstanding_amount <> 0
            ORDER BY p.due_date NULLS LAST, p.payable_id
        """
    rows = connection.execute(text(sql), {"company": company_id}).mappings()
    buckets = {
        "CURRENT": Decimal("0.00"),
        "1_30": Decimal("0.00"),
        "31_60": Decimal("0.00"),
        "61_90": Decimal("0.00"),
        "90_PLUS": Decimal("0.00"),
    }
    items = []
    total = Decimal("0.00")
    for row in rows:
        outstanding = Decimal(str(row["outstanding_amount"]))
        bucket = ageing_bucket(row["due_date"], as_of)
        buckets[bucket] += outstanding
        total += outstanding
        entry = _json_row(row)
        entry["bucket"] = bucket
        items.append(entry)
    return (
        {
            "as_of": as_of.isoformat(),
            "total_outstanding": str(total),
            "buckets": {k: str(v) for k, v in buckets.items()},
            "items": items,
            "source_of_truth": "CANONICAL_POSTED_SUBLEDGER",
        },
        None,
    )


def _compute_gst_summary(connection, company_id: UUID):
    params: dict = {"company": company_id}
    date_sql, err = _journal_date_filter("j", params)
    if err:
        return None, err
    mappings = connection.execute(
        text(
            """
            SELECT source_type, account_role, account_id
            FROM public.accounting_source_mapping
            WHERE company_id = :company
              AND account_role IN (
                'cgst_payable', 'sgst_payable', 'igst_payable',
                'cgst_input_itc', 'sgst_input_itc', 'igst_input_itc',
                'ineligible_itc', 'pending_itc_review'
              )
            """
        ),
        {"company": company_id},
    ).mappings().all()
    if not mappings:
        return (
            {
                "configured": False,
                "output_gst": {"CGST": "0.00", "SGST": "0.00", "IGST": "0.00", "total": "0.00"},
                "note_adjustments": {
                    "CGST": "0.00", "SGST": "0.00", "IGST": "0.00", "total": "0.00"
                },
                "input_gst_eligible_itc": {
                    "CGST": "0.00", "SGST": "0.00", "IGST": "0.00", "total": "0.00"
                },
                "input_gst_ineligible_itc": "0.00",
                "input_gst_pending_review": "0.00",
                "net_gst_payable": "0.00",
                "source_of_truth": "CANONICAL_POSTED_JOURNALS",
            },
            None,
        )

    role_accounts: dict[tuple[str, str], UUID] = {
        (row["source_type"], row["account_role"]): row["account_id"] for row in mappings
    }

    def _sum_for(source_type: str, role: str, voucher_types: list[str], side: str) -> Decimal:
        account_id = role_accounts.get((source_type, role))
        if account_id is None:
            return Decimal("0.00")
        expr = "l.credit - l.debit" if side == "CREDIT" else "l.debit - l.credit"
        q_params = {**params, "account_id": account_id, "vtypes": voucher_types}
        val = connection.execute(
            text(
                f"""
                SELECT COALESCE(SUM({expr}), 0)
                FROM public.journal_entry_line l
                JOIN public.journal_entry j USING (company_id, journal_id)
                WHERE l.company_id = :company
                  AND j.status = 'POSTED'
                  AND l.account_id = :account_id
                  AND j.voucher_type = ANY(:vtypes)
                  {date_sql}
                """
            ),
            q_params,
        ).scalar_one()
        return Decimal(str(val))

    out_cgst = _sum_for("SALES_INVOICE", "cgst_payable", ["SALES_INVOICE"], "CREDIT")
    out_sgst = _sum_for("SALES_INVOICE", "sgst_payable", ["SALES_INVOICE"], "CREDIT")
    out_igst = _sum_for("SALES_INVOICE", "igst_payable", ["SALES_INVOICE"], "CREDIT")

    note_cgst = _sum_for(
        "CREDIT_DEBIT_NOTE", "cgst_payable", ["CREDIT_NOTE", "DEBIT_NOTE"], "CREDIT"
    )
    note_sgst = _sum_for(
        "CREDIT_DEBIT_NOTE", "sgst_payable", ["CREDIT_NOTE", "DEBIT_NOTE"], "CREDIT"
    )
    note_igst = _sum_for(
        "CREDIT_DEBIT_NOTE", "igst_payable", ["CREDIT_NOTE", "DEBIT_NOTE"], "CREDIT"
    )

    in_cgst = _sum_for("SUPPLIER_INVOICE", "cgst_input_itc", ["SUPPLIER_INVOICE"], "DEBIT")
    in_sgst = _sum_for("SUPPLIER_INVOICE", "sgst_input_itc", ["SUPPLIER_INVOICE"], "DEBIT")
    in_igst = _sum_for("SUPPLIER_INVOICE", "igst_input_itc", ["SUPPLIER_INVOICE"], "DEBIT")
    ineligible = _sum_for("SUPPLIER_INVOICE", "ineligible_itc", ["SUPPLIER_INVOICE"], "DEBIT")
    pending_review = _sum_for(
        "SUPPLIER_INVOICE", "pending_itc_review", ["SUPPLIER_INVOICE"], "DEBIT"
    )

    out_total = out_cgst + out_sgst + out_igst
    note_total = note_cgst + note_sgst + note_igst
    eligible_total = in_cgst + in_sgst + in_igst
    net_payable = (out_total + note_total) - eligible_total

    return (
        {
            "configured": True,
            "output_gst": {
                "CGST": str(out_cgst),
                "SGST": str(out_sgst),
                "IGST": str(out_igst),
                "total": str(out_total),
            },
            "note_adjustments": {
                "CGST": str(note_cgst),
                "SGST": str(note_sgst),
                "IGST": str(note_igst),
                "total": str(note_total),
            },
            "input_gst_eligible_itc": {
                "CGST": str(in_cgst),
                "SGST": str(in_sgst),
                "IGST": str(in_igst),
                "total": str(eligible_total),
            },
            "input_gst_ineligible_itc": str(ineligible),
            "input_gst_pending_review": str(pending_review),
            "net_gst_payable": str(net_payable),
            "source_of_truth": "CANONICAL_POSTED_JOURNALS",
        },
        None,
    )


def _export_csv(connection, company_id: UUID):
    params: dict = {"company": company_id}
    date_sql, err = _journal_date_filter("j", params)
    if err:
        return None, err
    include_unposted = str(request.args.get("include_unposted", "false")).lower() == "true"
    voucher_type = str(request.args.get("voucher_type", "")).strip().upper()
    filters = ""
    if not include_unposted:
        filters += " AND j.status = 'POSTED'"
    if voucher_type:
        filters += " AND j.voucher_type = :voucher_type"
        params["voucher_type"] = voucher_type
    rows = connection.execute(
        text(
            f"""
            SELECT
              j.journal_id, j.accounting_date, j.voucher_type, j.source_key,
              j.origin, j.status, j.narration, j.created_by, j.approved_by, j.posted_by,
              l.line_no, a.code AS account_code, a.name AS account_name,
              g.classification AS account_type, l.debit, l.credit
            FROM public.journal_entry j
            JOIN public.journal_entry_line l USING (company_id, journal_id)
            JOIN public.ledger_account a USING (company_id, account_id)
            JOIN public.account_group g USING (company_id, group_id)
            WHERE j.company_id = :company
              {filters}
              {date_sql}
            ORDER BY j.accounting_date, j.journal_id, l.line_no
            """
        ),
        params,
    ).mappings()
    stream = io.StringIO(newline="")
    writer = csv.writer(stream)
    writer.writerow(
        [
            "journal_id",
            "accounting_date",
            "voucher_type",
            "source_key",
            "origin",
            "status",
            "narration",
            "created_by",
            "approved_by",
            "posted_by",
            "line_no",
            "account_code",
            "account_name",
            "account_type",
            "debit",
            "credit",
        ]
    )
    for row in rows:
        writer.writerow(
            [
                row["journal_id"],
                row["accounting_date"],
                row["voucher_type"],
                row["source_key"],
                row["origin"],
                row["status"],
                row["narration"] or "",
                row["created_by"] or "",
                row["approved_by"] or "",
                row["posted_by"] or "",
                row["line_no"],
                row["account_code"],
                row["account_name"],
                row["account_type"],
                row["debit"],
                row["credit"],
            ]
        )
    return (
        Response(
            stream.getvalue(),
            mimetype="text/csv",
            headers={"Content-Disposition": "attachment; filename=loomstack-accounting.csv"},
        ),
        None,
    )


def _create_canonical_draft(connection, company_id: UUID, payload: dict):
    try:
        period = UUID(str(payload["period_id"]))
        day = date.fromisoformat(str(payload["accounting_date"]))
        key = str(payload["idempotency_key"]).strip()
        if not key or len(key) > 128:
            raise ValueError("Invalid key")
        lines = []
        for item in payload["lines"]:
            account = UUID(str(item["account_id"]))
            debit = parse_money(item.get("debit", 0), field="debit")
            credit = parse_money(item.get("credit", 0), field="credit")
            if (debit > 0) == (credit > 0):
                raise ValueError("Each line must have exactly one positive debit or credit")
            lines.append((account, debit, credit))
        if len(lines) < 2 or len(lines) > 500:
            raise ValueError("Invalid line count")
        if sum((x[1] for x in lines), Decimal("0.00")) != sum(
            (x[2] for x in lines), Decimal("0.00")
        ):
            raise ValueError("Unbalanced journal")
    except (KeyError, ValueError, TypeError, AttributeError):
        return (
            jsonify(
                error={
                    "code": "VALIDATION_ERROR",
                    "message": "Valid period, date, key and balanced lines required",
                }
            ),
            400,
        )
    journal = connection.execute(
        text(
            """
            INSERT INTO public.journal_entry(
                company_id, period_id, accounting_date, voucher_type,
                source_key, origin, narration
            )
            VALUES (:company, :period, :day, 'MANUAL', :key, 'NATIVE', :narration)
            ON CONFLICT (company_id, source_key) DO NOTHING
            RETURNING journal_id
            """
        ),
        {
            "company": company_id,
            "period": period,
            "day": day,
            "key": "manual:" + key,
            "narration": str(payload.get("narration") or payload.get("description") or ""),
        },
    ).scalar_one_or_none()
    if journal is None:
        return (
            jsonify(error={"code": "DUPLICATE_KEY", "message": "Journal key already exists"}),
            409,
        )
    for number, (account, debit, credit) in enumerate(lines, 1):
        connection.execute(
            text(
                """
                INSERT INTO public.journal_entry_line(
                    company_id, journal_id, line_no, account_id, debit, credit
                )
                VALUES (:company, :journal, :number, :account, :debit, :credit)
                """
            ),
            {
                "company": company_id,
                "journal": journal,
                "number": number,
                "account": account,
                "debit": debit,
                "credit": credit,
            },
        )
    return jsonify(journal_id=str(journal), status="DRAFT"), 201


def _request_reversal_helper(connection, company_id: UUID, journal_id: UUID, payload: dict):
    try:
        period = UUID(str(payload.get("period_id")))
        accounting_date = date.fromisoformat(str(payload.get("accounting_date")))
        reason = str(payload.get("reason") or "").strip()
        if not reason:
            raise ValueError("Missing reason")
    except (ValueError, TypeError):
        return (
            jsonify(
                error={
                    "code": "VALIDATION_ERROR",
                    "message": "period_id, accounting_date and reason are required",
                }
            ),
            400,
        )
    try:
        with connection.begin_nested():
            reversal_id = connection.execute(
                text(
                    "SELECT public.request_journal_reversal("
                    ":company, :journal, :period, :day, :reason)"
                ),
                {
                    "company": company_id,
                    "journal": journal_id,
                    "period": period,
                    "day": accounting_date,
                    "reason": reason,
                },
            ).scalar_one()
    except DBAPIError:
        return (
            jsonify(
                error={
                    "code": "REVERSAL_BLOCKED",
                    "message": "Journal must be posted and not already reversed",
                }
            ),
            409,
        )
    return jsonify({"journal_id": str(reversal_id), "status": "DRAFT"}), 201


# ---------------------------------------------------------------------------
# Canonical v2 API endpoints
# ---------------------------------------------------------------------------


@accounting_bp.get("/accounting/v2/capabilities")
@require_internal_company
def canonical_capabilities():
    context = get_security_context()
    connection = get_db_connection()
    all_caps = ("READ", "DRAFT", "APPROVE", "POST", "REVERSE", "CONFIGURE", "RECONCILE")
    granted = []
    for cap in all_caps:
        ok = connection.execute(
            text("SELECT public.accounting_has_capability(:company, :capability)"),
            {"company": context.company_id, "capability": cap},
        ).scalar_one()
        if ok:
            granted.append(cap)
    return jsonify(
        {
            "user_id": str(context.user_id),
            "company_id": str(context.company_id),
            "tenant_id": str(context.tenant_id) if context.tenant_id else None,
            "capabilities": granted,
        }
    )


@accounting_bp.get("/accounting/v2/customer-balances")
@require_internal_company
def canonical_customer_balances():
    context, connection, allowed = _canonical_context("READ")
    if not allowed:
        return _denied()
    rows = connection.execute(
        text(
            """
            SELECT
              cca.customer_account_id,
              COALESCE(cca.display_name, cca.customer_account_id::text) AS customer_name,
              COALESCE(ar.posted_outstanding, 0::numeric(20,2)) AS outstanding_amount,
              COALESCE(ar.open_invoices, 0) AS open_invoices,
              COALESCE(adv.unapplied_advance, 0::numeric(20,2)) AS unapplied_advance
            FROM public.customer_company_account cca
            LEFT JOIN (
              SELECT
                si.company_id,
                si.customer_account_id,
                SUM(r.outstanding_amount) AS posted_outstanding,
                COUNT(*) FILTER (WHERE r.outstanding_amount <> 0) AS open_invoices
              FROM public.accounting_effective_receivable_balance r
              JOIN public.sales_invoice si
                ON si.company_id = r.company_id AND si.invoice_id = r.invoice_id
              WHERE r.company_id = :company
              GROUP BY si.company_id, si.customer_account_id
            ) ar
              ON ar.company_id = cca.company_id
             AND ar.customer_account_id = cca.customer_account_id
            LEFT JOIN (
              SELECT
                pr.company_id,
                pr.customer_account_id,
                SUM(pr.amount - COALESCE(pa.allocated, 0)) AS unapplied_advance
              FROM public.payment_receipt pr
              LEFT JOIN (
                SELECT company_id, payment_receipt_id, SUM(amount) AS allocated
                FROM public.payment_allocation
                WHERE company_id = :company AND reversed_at IS NULL
                GROUP BY company_id, payment_receipt_id
              ) pa
                ON pa.company_id = pr.company_id
               AND pa.payment_receipt_id = pr.payment_receipt_id
              WHERE pr.company_id = :company AND pr.status = 'POSTED'
              GROUP BY pr.company_id, pr.customer_account_id
            ) adv
              ON adv.company_id = cca.company_id
             AND adv.customer_account_id = cca.customer_account_id
            WHERE cca.company_id = :company
              AND (
                COALESCE(ar.posted_outstanding, 0) <> 0
                OR COALESCE(adv.unapplied_advance, 0) <> 0
              )
            ORDER BY COALESCE(ar.posted_outstanding, 0) DESC, customer_name
            """
        ),
        {"company": context.company_id},
    ).mappings()
    return jsonify([_json_row(row) for row in rows])


@accounting_bp.get("/accounting/v2/account-groups")
@require_internal_company
def canonical_list_account_groups():
    context, connection, allowed = _canonical_context("READ")
    if not allowed:
        return _denied()
    rows = connection.execute(
        text(
            """
            SELECT group_id, code, name, classification, parent_group_id
            FROM public.account_group
            WHERE company_id = :company
            ORDER BY code
            """
        ),
        {"company": context.company_id},
    ).mappings()
    return jsonify([_json_row(row) for row in rows])


@accounting_bp.post("/accounting/v2/account-groups")
@require_internal_company
def canonical_create_account_group():
    context, connection, allowed = _canonical_context("CONFIGURE")
    if not allowed:
        return _denied()
    payload = request.get_json(silent=True) or {}
    code = str(payload.get("code", "")).strip()
    name = str(payload.get("name", "")).strip()
    classification = str(payload.get("classification", "")).strip().upper()
    parent_group_id = payload.get("parent_group_id")
    if not code or not name or classification not in VALID_ACCOUNT_CLASSIFICATIONS:
        return jsonify(
            error={
                "code": "VALIDATION_ERROR",
                "message": "code, name and valid classification are required",
            }
        ), 400
    try:
        parent_uuid = UUID(str(parent_group_id)) if parent_group_id else None
    except ValueError:
        return jsonify(
            error={"code": "VALIDATION_ERROR", "message": "Invalid parent_group_id"}
        ), 400
    row = (
        connection.execute(
            text(
                """
                INSERT INTO public.account_group(
                    company_id, code, name, classification, parent_group_id
                )
                VALUES (:company, :code, :name, :classification, :parent)
                ON CONFLICT (company_id, code) DO NOTHING
                RETURNING group_id, code, name, classification, parent_group_id
                """
            ),
            {
                "company": context.company_id,
                "code": code,
                "name": name,
                "classification": classification,
                "parent": parent_uuid,
            },
        )
        .mappings()
        .one_or_none()
    )
    if row is None:
        return jsonify(error={"code": "DUPLICATE_CODE", "message": "Group code exists"}), 409
    return jsonify(_json_row(row)), 201


@accounting_bp.get("/accounting/v2/accounts")
@require_internal_company
def canonical_accounts():
    context, connection, allowed = _canonical_context("READ")
    if not allowed:
        return _denied()
    rows = connection.execute(
        text(
            """
            SELECT a.account_id, a.group_id, a.code AS account_code, a.name AS account_name,
                   g.classification AS account_type, a.normal_side AS balance_nature, a.active
            FROM public.ledger_account a
            JOIN public.account_group g USING (company_id, group_id)
            WHERE a.company_id = :company
            ORDER BY a.code
            """
        ),
        {"company": context.company_id},
    ).mappings()
    return jsonify([_json_row(row) for row in rows])


@accounting_bp.post("/accounting/v2/accounts")
@require_internal_company
def canonical_create_account():
    context, connection, allowed = _canonical_context("CONFIGURE")
    if not allowed:
        return _denied()
    payload = request.get_json(silent=True) or {}
    code = str(payload.get("account_code") or payload.get("code") or "").strip()
    name = str(payload.get("account_name") or payload.get("name") or "").strip()
    normal_side = str(payload.get("balance_nature") or payload.get("normal_side") or "").upper()
    group_id = payload.get("group_id")
    if not code or not name or normal_side not in {"DEBIT", "CREDIT"} or not group_id:
        return jsonify(
            error={
                "code": "VALIDATION_ERROR",
                "message": "group_id, code, name and DEBIT/CREDIT normal_side are required",
            }
        ), 400
    try:
        group_uuid = UUID(str(group_id))
    except ValueError:
        return jsonify(error={"code": "VALIDATION_ERROR", "message": "Invalid group_id"}), 400
    row = (
        connection.execute(
            text(
                """
                INSERT INTO public.ledger_account(
                    company_id, group_id, code, name, normal_side, active
                )
                VALUES (:company, :group, :code, :name, :side, TRUE)
                ON CONFLICT (company_id, code) DO NOTHING
                RETURNING account_id, group_id, code AS account_code,
                          name AS account_name, normal_side AS balance_nature, active
                """
            ),
            {
                "company": context.company_id,
                "group": group_uuid,
                "code": code,
                "name": name,
                "side": normal_side,
            },
        )
        .mappings()
        .one_or_none()
    )
    if row is None:
        return jsonify(
            error={"code": "ACCOUNT_CODE_EXISTS", "message": "Account code already exists"}
        ), 409
    return jsonify(_json_row(row)), 201


@accounting_bp.get("/accounting/v2/bank-accounts")
@require_internal_company
def canonical_list_bank_accounts():
    context, connection, allowed = _canonical_context("READ")
    if not allowed:
        return _denied()
    rows = connection.execute(
        text(
            """
            SELECT b.bank_account_id, b.ledger_account_id, b.name, b.account_kind,
                   a.code AS account_code
            FROM public.cash_bank_account b
            JOIN public.ledger_account a
              ON a.company_id = b.company_id AND a.account_id = b.ledger_account_id
            WHERE b.company_id = :company
            ORDER BY b.name
            """
        ),
        {"company": context.company_id},
    ).mappings()
    return jsonify([_json_row(row) for row in rows])


@accounting_bp.post("/accounting/v2/bank-accounts")
@require_internal_company
def canonical_create_bank_account():
    context, connection, allowed = _canonical_context("CONFIGURE")
    if not allowed:
        return _denied()
    payload = request.get_json(silent=True) or {}
    name = str(payload.get("name", "")).strip()
    account_kind = str(payload.get("account_kind", "")).strip().upper()
    try:
        ledger_account_id = UUID(str(payload["ledger_account_id"]))
    except (KeyError, ValueError, TypeError):
        return jsonify(
            error={"code": "VALIDATION_ERROR", "message": "Valid ledger_account_id is required"}
        ), 400
    if not name or account_kind not in {"CASH", "BANK"}:
        return jsonify(
            error={"code": "VALIDATION_ERROR", "message": "name and CASH/BANK kind are required"}
        ), 400
    try:
        with connection.begin_nested():
            row = (
                connection.execute(
                    text(
                        """
                        INSERT INTO public.cash_bank_account(
                            company_id, ledger_account_id, name, account_kind
                        )
                        VALUES (:company, :ledger, :name, :kind)
                        RETURNING bank_account_id, ledger_account_id, name, account_kind
                        """
                    ),
                    {
                        "company": context.company_id,
                        "ledger": ledger_account_id,
                        "name": name,
                        "kind": account_kind,
                    },
                )
                .mappings()
                .one()
            )
    except DBAPIError:
        return jsonify(
            error={"code": "INVALID_BANK_ACCOUNT", "message": "Ledger account invalid or mapped"}
        ), 409
    return jsonify(_json_row(row)), 201


@accounting_bp.get("/accounting/v2/financial-years")
@require_internal_company
def canonical_list_financial_years():
    context, connection, allowed = _canonical_context("READ")
    if not allowed:
        return _denied()
    rows = connection.execute(
        text(
            """
            SELECT year_id, starts_on, ends_on
            FROM public.financial_year
            WHERE company_id = :company
            ORDER BY starts_on DESC
            """
        ),
        {"company": context.company_id},
    ).mappings()
    return jsonify([_json_row(row) for row in rows])


@accounting_bp.post("/accounting/v2/financial-years")
@require_internal_company
def canonical_create_financial_year():
    context, connection, allowed = _canonical_context("CONFIGURE")
    if not allowed:
        return _denied()
    payload = request.get_json(silent=True) or {}
    try:
        starts_on = date.fromisoformat(str(payload["starts_on"]))
        ends_on = date.fromisoformat(str(payload["ends_on"]))
        if ends_on < starts_on:
            raise ValueError("Invalid range")
    except (KeyError, ValueError, TypeError):
        return jsonify(
            error={"code": "VALIDATION_ERROR", "message": "Valid starts_on and ends_on required"}
        ), 400
    try:
        with connection.begin_nested():
            row = (
                connection.execute(
                    text(
                        """
                        INSERT INTO public.financial_year(company_id, starts_on, ends_on)
                        VALUES (:company, :starts_on, :ends_on)
                        RETURNING year_id, starts_on, ends_on
                        """
                    ),
                    {"company": context.company_id, "starts_on": starts_on, "ends_on": ends_on},
                )
                .mappings()
                .one()
            )
    except DBAPIError:
        return jsonify(
            error={"code": "OVERLAPPING_YEAR", "message": "Financial year overlaps existing year"}
        ), 409
    return jsonify(_json_row(row)), 201


@accounting_bp.get("/accounting/v2/periods")
@require_internal_company
def canonical_periods():
    context, connection, allowed = _canonical_context("READ")
    if not allowed:
        return _denied()
    rows = connection.execute(
        text(
            """
            SELECT period_id, year_id, starts_on, ends_on, status
            FROM public.accounting_period
            WHERE company_id = :company
            ORDER BY starts_on DESC
            """
        ),
        {"company": context.company_id},
    ).mappings()
    return jsonify([_json_row(row) for row in rows])


def _create_canonical_period(connection, company_id: UUID, payload: dict):
    try:
        year_id = UUID(str(payload["year_id"]))
        starts_on = date.fromisoformat(str(payload["starts_on"]))
        ends_on = date.fromisoformat(str(payload["ends_on"]))
        if ends_on < starts_on:
            raise ValueError("Invalid range")
    except (KeyError, ValueError, TypeError):
        return jsonify(
            error={
                "code": "VALIDATION_ERROR",
                "message": "Valid year_id, starts_on and ends_on are required",
            }
        ), 400
    try:
        with connection.begin_nested():
            row = (
                connection.execute(
                    text(
                        """
                        INSERT INTO public.accounting_period(
                            company_id, year_id, starts_on, ends_on
                        )
                        VALUES (:company, :year_id, :starts_on, :ends_on)
                        RETURNING period_id, year_id, starts_on, ends_on, status
                        """
                    ),
                    {
                        "company": company_id,
                        "year_id": year_id,
                        "starts_on": starts_on,
                        "ends_on": ends_on,
                    },
                )
                .mappings()
                .one()
            )
    except DBAPIError:
        return jsonify(
            error={
                "code": "INVALID_PERIOD",
                "message": "Period overlaps existing period or lies outside financial year",
            }
        ), 409
    return jsonify(_json_row(row)), 201


@accounting_bp.post("/accounting/v2/periods")
@require_internal_company
def canonical_create_period():
    context, connection, allowed = _canonical_context("CONFIGURE")
    if not allowed:
        return _denied()
    return _create_canonical_period(
        connection, context.company_id, request.get_json(silent=True) or {}
    )


@accounting_bp.post("/accounting/v2/periods/<uuid:period_id>/status")
@require_internal_company
def canonical_update_period_status(period_id):
    context, connection, allowed = _canonical_context("CONFIGURE")
    if not allowed:
        return _denied()
    payload = request.get_json(silent=True) or {}
    status = str(payload.get("status", "")).strip().upper()
    if status not in {"OPEN", "SOFT_CLOSED", "LOCKED"}:
        return jsonify(
            error={
                "code": "VALIDATION_ERROR",
                "message": "status must be OPEN, SOFT_CLOSED, or LOCKED",
            }
        ), 400
    if status in {"SOFT_CLOSED", "LOCKED"}:
        pending_count = connection.execute(
            text(
                """
                SELECT COUNT(*) FROM public.accounting_source_queue
                WHERE company_id = :company AND journal_id IS NULL
                """
            ),
            {"company": context.company_id},
        ).scalar_one()
        if pending_count:
            return jsonify(
                error={
                    "code": "PENDING_SOURCES_BLOCK",
                    "message": f"{pending_count} pending source(s) must be resolved before closing",
                }
            ), 409
        trial, _ = _compute_trial_balance(connection, context.company_id)
        if not trial["balanced"]:
            return jsonify(
                error={"code": "UNBALANCED_LEDGER", "message": "Trial balance is not balanced"}
            ), 409
    try:
        with connection.begin_nested():
            row = (
                connection.execute(
                    text(
                        """
                        UPDATE public.accounting_period
                        SET status = :status
                        WHERE company_id = :company AND period_id = :period_id
                        RETURNING period_id, year_id, starts_on, ends_on, status
                        """
                    ),
                    {"company": context.company_id, "period_id": period_id, "status": status},
                )
                .mappings()
                .one_or_none()
            )
    except DBAPIError:
        return jsonify(
            error={"code": "PERIOD_LOCKED", "message": "Locked period cannot be reopened"}
        ), 409
    if row is None:
        return jsonify(error={"code": "NOT_FOUND", "message": "Accounting period not found"}), 404
    return jsonify(_json_row(row))


@accounting_bp.get("/accounting/v2/mappings")
@require_internal_company
def canonical_list_mappings():
    context, connection, allowed = _canonical_context("READ")
    if not allowed:
        return _denied()
    rows = connection.execute(
        text(
            """
            SELECT m.source_type, m.account_role, m.account_id,
                   a.code AS account_code, a.name AS account_name, a.active
            FROM public.accounting_source_mapping m
            JOIN public.ledger_account a USING (company_id, account_id)
            WHERE m.company_id = :company
            ORDER BY m.source_type, m.account_role
            """
        ),
        {"company": context.company_id},
    ).mappings()
    return jsonify([_json_row(row) for row in rows])


@accounting_bp.post("/accounting/v2/mappings")
@require_internal_company
def canonical_upsert_mapping():
    context, connection, allowed = _canonical_context("CONFIGURE")
    if not allowed:
        return _denied()
    payload = request.get_json(silent=True) or {}
    source_type = str(payload.get("source_type", "")).strip().upper()
    account_role = str(payload.get("account_role", "")).strip()
    if source_type not in SUPPORTED_SOURCE_TYPES or account_role not in POLICY_ROLES.get(
        source_type, set()
    ):
        return jsonify(
            error={
                "code": "VALIDATION_ERROR",
                "message": "Unsupported source_type or account_role",
            }
        ), 400
    try:
        account_id = UUID(str(payload["account_id"]))
    except (KeyError, ValueError, TypeError):
        return jsonify(error={"code": "VALIDATION_ERROR", "message": "Invalid account_id"}), 400
    active = connection.execute(
        text(
            """
            SELECT active FROM public.ledger_account
            WHERE company_id = :company AND account_id = :account_id
            """
        ),
        {"company": context.company_id, "account_id": account_id},
    ).scalar_one_or_none()
    if not active:
        return jsonify(
            error={"code": "INVALID_ACCOUNT", "message": "Active company ledger account required"}
        ), 404
    connection.execute(
        text(
            """
            INSERT INTO public.accounting_source_mapping(
                company_id, source_type, account_role, account_id
            )
            VALUES (:company, :source_type, :account_role, :account_id)
            ON CONFLICT (company_id, source_type, account_role)
            DO UPDATE SET account_id = EXCLUDED.account_id
            """
        ),
        {
            "company": context.company_id,
            "source_type": source_type,
            "account_role": account_role,
            "account_id": account_id,
        },
    )
    return jsonify(
        source_type=source_type, account_role=account_role, account_id=str(account_id)
    ), 200


@accounting_bp.get("/accounting/v2/journals")
@require_internal_company
def canonical_journals():
    context, connection, allowed = _canonical_context("READ")
    if not allowed:
        return _denied()
    params: dict = {"company": context.company_id}
    date_sql, err = _journal_date_filter("j", params)
    if err:
        return jsonify(error={"code": "VALIDATION_ERROR", "message": err}), 400
    extra = ""
    status = str(request.args.get("status", "")).strip().upper()
    if status:
        extra += " AND j.status = :status"
        params["status"] = status
    voucher_type = str(request.args.get("voucher_type", "")).strip().upper()
    if voucher_type:
        extra += " AND j.voucher_type = :voucher_type"
        params["voucher_type"] = voucher_type
    rows = connection.execute(
        text(
            f"""
            SELECT j.journal_id, j.period_id, j.accounting_date, j.voucher_type,
                   j.source_key, j.origin, j.status, j.narration,
                   j.created_by, j.approved_by, j.posted_by, j.created_at
            FROM public.journal_entry j
            WHERE j.company_id = :company
              {extra}
              {date_sql}
            ORDER BY j.accounting_date DESC, j.journal_id DESC
            LIMIT 200
            """
        ),
        params,
    ).mappings()
    return jsonify([_json_row(row) for row in rows])


@accounting_bp.get("/accounting/v2/journals/<uuid:journal_id>")
@require_internal_company
def canonical_journal_detail(journal_id):
    context, connection, allowed = _canonical_context("READ")
    if not allowed:
        return _denied()
    header = (
        connection.execute(
            text(
                """
                SELECT journal_id, period_id, accounting_date, voucher_type,
                       source_key, origin, status, narration,
                       created_by, approved_by, posted_by, created_at
                FROM public.journal_entry
                WHERE company_id = :company AND journal_id = :journal
                """
            ),
            {"company": context.company_id, "journal": journal_id},
        )
        .mappings()
        .one_or_none()
    )
    if header is None:
        return jsonify(error={"code": "NOT_FOUND", "message": "Journal not found"}), 404
    lines = connection.execute(
        text(
            """
            SELECT l.line_no, l.account_id, a.code AS account_code,
                   a.name AS account_name, l.debit, l.credit
            FROM public.journal_entry_line l
            JOIN public.ledger_account a USING (company_id, account_id)
            WHERE l.company_id = :company AND l.journal_id = :journal
            ORDER BY l.line_no
            """
        ),
        {"company": context.company_id, "journal": journal_id},
    ).mappings()
    reversal = (
        connection.execute(
            text(
                """
                SELECT original_journal_id, reversal_journal_id, reason, authorized_by
                FROM public.journal_reversal_link
                WHERE company_id = :company
                  AND (original_journal_id = :journal OR reversal_journal_id = :journal)
                """
            ),
            {"company": context.company_id, "journal": journal_id},
        )
        .mappings()
        .one_or_none()
    )
    data = _json_row(header)
    data["lines"] = [_json_row(line) for line in lines]
    data["reversal_link"] = _json_row(reversal) if reversal else None
    return jsonify(data)


@accounting_bp.post("/accounting/v2/journals")
@require_internal_company
def canonical_create_draft():
    context, connection, allowed = _canonical_context("DRAFT")
    if not allowed:
        return _denied()
    return _create_canonical_draft(
        connection, context.company_id, request.get_json(silent=True) or {}
    )


@accounting_bp.post("/accounting/v2/journals/<uuid:journal_id>/<action>")
@require_internal_company
def canonical_transition(journal_id, action):
    transitions = {
        "submit": ("DRAFT", "SUBMITTED", "DRAFT"),
        "approve": ("SUBMITTED", "APPROVED", "APPROVE"),
        "post": ("APPROVED", "POSTED", "POST"),
    }
    if action not in transitions:
        return jsonify(error={"code": "INVALID_ACTION", "message": "Unknown action"}), 400
    old, new, capability = transitions[action]
    context, connection, allowed = _canonical_context(capability)
    if action == "submit" and not allowed:
        _, _, allowed = _canonical_context("REVERSE")
    if not allowed:
        return _denied()
    try:
        with connection.begin_nested():
            row = (
                connection.execute(
                    text(
                        """
                        UPDATE public.journal_entry
                        SET status = :new
                        WHERE company_id = :company AND journal_id = :journal AND status = :old
                        RETURNING journal_id, status
                        """
                    ),
                    {"company": context.company_id, "journal": journal_id, "old": old, "new": new},
                )
                .mappings()
                .one_or_none()
            )
    except DBAPIError:
        return jsonify(
            error={
                "code": "TRANSITION_BLOCKED",
                "message": "Check maker-checker, period, balance, and control-account guards",
            }
        ), 409
    if row is None:
        return jsonify(
            error={"code": "INVALID_STATE", "message": "Journal unavailable for transition"}
        ), 409
    return jsonify(_json_row(row))


@accounting_bp.post("/accounting/v2/journals/<uuid:journal_id>/request-reversal")
@require_internal_company
def canonical_reversal(journal_id):
    context, connection, allowed = _canonical_context("REVERSE")
    if not allowed:
        return _denied()
    return _request_reversal_helper(
        connection, context.company_id, journal_id, request.get_json(silent=True) or {}
    )


@accounting_bp.get("/accounting/v2/trial-balance")
@require_internal_company
def canonical_trial_balance():
    context, connection, allowed = _canonical_context("READ")
    if not allowed:
        return _denied()
    data, err = _compute_trial_balance(connection, context.company_id)
    if err:
        return jsonify(error={"code": "VALIDATION_ERROR", "message": err}), 400
    return jsonify(data)


@accounting_bp.get("/accounting/v2/profit-and-loss")
@require_internal_company
def canonical_profit_and_loss():
    context, connection, allowed = _canonical_context("READ")
    if not allowed:
        return _denied()
    data, err = _compute_profit_and_loss(connection, context.company_id)
    if err:
        return jsonify(error={"code": "VALIDATION_ERROR", "message": err}), 400
    return jsonify(data)


@accounting_bp.get("/accounting/v2/balance-sheet")
@require_internal_company
def canonical_balance_sheet():
    context, connection, allowed = _canonical_context("READ")
    if not allowed:
        return _denied()
    data, err = _compute_balance_sheet(connection, context.company_id)
    if err:
        return jsonify(error={"code": "VALIDATION_ERROR", "message": err}), 400
    return jsonify(data)


@accounting_bp.get("/accounting/v2/cash-flow")
@require_internal_company
def canonical_cash_flow():
    context, connection, allowed = _canonical_context("READ")
    if not allowed:
        return _denied()
    data, err = _compute_cash_flow(connection, context.company_id)
    if err:
        return jsonify(error={"code": "VALIDATION_ERROR", "message": err}), 400
    return jsonify(data)


@accounting_bp.get("/accounting/v2/general-ledger")
@require_internal_company
def canonical_general_ledger():
    context, connection, allowed = _canonical_context("READ")
    if not allowed:
        return _denied()
    data, err = _compute_general_ledger(connection, context.company_id)
    if err:
        return jsonify(error={"code": "VALIDATION_ERROR", "message": err}), 400
    return jsonify(data)


@accounting_bp.get("/accounting/v2/gst-summary")
@require_internal_company
def canonical_gst_summary():
    context, connection, allowed = _canonical_context("READ")
    if not allowed:
        return _denied()
    data, err = _compute_gst_summary(connection, context.company_id)
    if err:
        return jsonify(error={"code": "VALIDATION_ERROR", "message": err}), 400
    return jsonify(data)


@accounting_bp.get("/accounting/v2/export")
@require_internal_company
def canonical_export():
    context, connection, allowed = _canonical_context("READ")
    if not allowed:
        return _denied()
    resp, err = _export_csv(connection, context.company_id)
    if err:
        return jsonify(error={"code": "VALIDATION_ERROR", "message": err}), 400
    return resp


def _canonical_outstanding(kind: str):
    context, connection, allowed = _canonical_context("READ")
    if not allowed:
        return _denied()
    if kind == "receivable":
        sql = """
            SELECT receivable_id, invoice_id, journal_id, due_date,
                   original_amount, allocated_amount, adjustment_amount, outstanding_amount
            FROM public.accounting_effective_receivable_balance
            WHERE company_id = :company
            ORDER BY due_date NULLS LAST, receivable_id
        """
    else:
        sql = """
            SELECT payable_id, supplier_invoice_id, journal_id, due_date,
                   original_amount, allocated_amount, outstanding_amount
            FROM public.accounting_effective_payable_balance
            WHERE company_id = :company
            ORDER BY due_date NULLS LAST, payable_id
        """
    rows = connection.execute(text(sql), {"company": context.company_id}).mappings()
    return jsonify([_json_row(row) for row in rows])


@accounting_bp.get("/accounting/v2/receivables")
@require_internal_company
def canonical_receivables():
    return _canonical_outstanding("receivable")


@accounting_bp.get("/accounting/v2/payables")
@require_internal_company
def canonical_payables():
    return _canonical_outstanding("payable")


@accounting_bp.get("/accounting/v2/ageing/receivables")
@require_internal_company
def canonical_receivables_ageing():
    context, connection, allowed = _canonical_context("READ")
    if not allowed:
        return _denied()
    data, err = _compute_ageing(connection, context.company_id, "receivable")
    if err:
        return jsonify(error={"code": "VALIDATION_ERROR", "message": err}), 400
    return jsonify(data)


@accounting_bp.get("/accounting/v2/ageing/payables")
@require_internal_company
def canonical_payables_ageing():
    context, connection, allowed = _canonical_context("READ")
    if not allowed:
        return _denied()
    data, err = _compute_ageing(connection, context.company_id, "payable")
    if err:
        return jsonify(error={"code": "VALIDATION_ERROR", "message": err}), 400
    return jsonify(data)


@accounting_bp.get("/accounting/v2/sources")
@require_internal_company
def canonical_sources():
    context, connection, allowed = _canonical_context("READ")
    if not allowed:
        return _denied()
    params: dict = {"company": context.company_id}
    filters = ""
    source_type = str(request.args.get("source_type", "")).strip().upper()
    if source_type:
        if source_type not in SUPPORTED_SOURCE_TYPES:
            return jsonify(error={"code": "INVALID_SOURCE_TYPE"}), 400
        filters += " AND q.source_type = :source_type"
        params["source_type"] = source_type
    state = str(request.args.get("status", "")).strip().lower()
    if state == "pending":
        filters += " AND q.journal_id IS NULL"
    elif state == "generated":
        filters += " AND q.journal_id IS NOT NULL"
    elif state == "posted":
        filters += " AND j.status = 'POSTED'"
    rows = connection.execute(
        text(
            f"""
            SELECT q.source_type, q.source_id, q.queued_at, q.journal_id, j.status
            FROM public.accounting_source_queue q
            LEFT JOIN public.journal_entry j USING (company_id, journal_id)
            WHERE q.company_id = :company
              {filters}
            ORDER BY q.queued_at, q.source_id
            LIMIT 200
            """
        ),
        params,
    ).mappings()
    return jsonify([_json_row(row) for row in rows])


@accounting_bp.post("/accounting/v2/sources/<kind>/<uuid:source_id>/generate")
@require_internal_company
def canonical_generate_source(kind, source_id):
    context, connection, allowed = _canonical_context("DRAFT")
    if not allowed:
        return _denied()
    kind = kind.upper()
    if kind not in SUPPORTED_SOURCE_TYPES:
        return jsonify(error={"code": "INVALID_SOURCE_TYPE"}), 400
    outcome = try_generate_queued_source(connection, context.company_id, kind, source_id)
    if outcome["status"] != "JOURNAL_GENERATED":
        return (
            jsonify(
                error={
                    "code": "GENERATION_BLOCKED",
                    "message": outcome["reason"]
                    or "Check source, period, verification, and account mappings",
                }
            ),
            409,
        )
    return jsonify(journal_id=outcome["journal_id"], status="DRAFT"), 200


@accounting_bp.post("/accounting/v2/sources/retry")
@require_internal_company
def canonical_retry_sources():
    context, connection, allowed = _canonical_context("DRAFT")
    if not allowed:
        return _denied()
    payload = request.get_json(silent=True) or {}
    source_type = str(payload.get("source_type") or "").strip().upper() or None
    if source_type and source_type not in SUPPORTED_SOURCE_TYPES:
        return jsonify(error={"code": "INVALID_SOURCE_TYPE"}), 400
    limit = payload.get("limit", 200)
    results = retry_pending_sources(
        connection, context.company_id, source_type=source_type, limit=limit
    )
    generated = sum(1 for item in results if item["status"] == "JOURNAL_GENERATED")
    pending = len(results) - generated
    return jsonify(updated=results, generated_count=generated, pending_count=pending)


# ---------------------------------------------------------------------------
# Backward-compatible /accounting/* routes backed strictly by canonical tables
# ---------------------------------------------------------------------------


@accounting_bp.get("/accounting/journals")
@require_internal_company(permission=("accounting", "read"))
def list_accounting_journals():
    context, connection, allowed = _canonical_context("READ")
    if not allowed:
        return _denied()
    rows = connection.execute(
        text(
            """
            SELECT journal_id, period_id, accounting_date, voucher_type,
                   source_key, origin, status, narration, created_at,
                   created_by, approved_by, posted_by
            FROM public.journal_entry
            WHERE company_id = :company
            ORDER BY accounting_date DESC, journal_id DESC
            LIMIT 200
            """
        ),
        {"company": context.company_id},
    ).mappings()
    result = []
    for row in rows:
        entry = _json_row(row)
        lines = connection.execute(
            text(
                """
                SELECT l.line_no, a.code AS account_code, l.account_id, l.debit, l.credit
                FROM public.journal_entry_line l
                JOIN public.ledger_account a USING (company_id, account_id)
                WHERE l.company_id = :company AND l.journal_id = :journal
                ORDER BY l.line_no
                """
            ),
            {"company": context.company_id, "journal": row["journal_id"]},
        ).mappings()
        entry["lines"] = [_json_row(line) for line in lines]
        result.append(entry)
    return jsonify(result)


@accounting_bp.post("/accounting/policies/<event_type>")
@require_internal_company(permission=("accounting", "write"))
def set_accounting_policy(event_type):
    context, connection, allowed = _canonical_context("CONFIGURE")
    if not allowed:
        return _denied()
    event_type = event_type.upper()
    if event_type in {"CUSTOMER_PAYMENT"}:
        source_type = "PAYMENT_RECEIPT"
    elif event_type in {"CREDIT_NOTE", "DEBIT_NOTE"}:
        source_type = "CREDIT_DEBIT_NOTE"
    else:
        source_type = event_type
    allowed_roles = POLICY_ROLES.get(source_type)
    payload = request.get_json(silent=True) or {}
    account_mapping = payload.get("account_mapping")
    if allowed_roles is None or not isinstance(account_mapping, dict):
        return jsonify(
            error={
                "code": "VALIDATION_ERROR",
                "message": "A supported event type and account mapping are required",
            }
        ), 400
    normalized = {str(key): str(value).strip() for key, value in account_mapping.items()}
    required = REQUIRED_POLICY_ROLES[source_type]
    if any(not normalized.get(role) for role in required):
        return jsonify(
            error={
                "code": "ACCOUNT_MAPPING_INCOMPLETE",
                "message": "Every required account role for this event type must be mapped",
            }
        ), 400
    resolved: dict[str, UUID] = {}
    for role, ref in normalized.items():
        if not ref or role not in allowed_roles:
            continue
        account_id = connection.execute(
            text(
                """
                SELECT account_id FROM public.ledger_account
                WHERE company_id = :company
                  AND active = TRUE
                  AND (code = :ref OR account_id::text = :ref)
                """
            ),
            {"company": context.company_id, "ref": ref},
        ).scalar_one_or_none()
        if account_id is None:
            return jsonify(
                error={
                    "code": "INVALID_ACCOUNT",
                    "message": f"Active ledger account not found for role {role}",
                }
            ), 404
        resolved[role] = account_id
    for role, account_id in resolved.items():
        connection.execute(
            text(
                """
                INSERT INTO public.accounting_source_mapping(
                    company_id, source_type, account_role, account_id
                )
                VALUES (:company, :source_type, :role, :account_id)
                ON CONFLICT (company_id, source_type, account_role)
                DO UPDATE SET account_id = EXCLUDED.account_id
                """
            ),
            {
                "company": context.company_id,
                "source_type": source_type,
                "role": role,
                "account_id": account_id,
            },
        )
    return jsonify(
        {
            "event_type": event_type,
            "source_type": source_type,
            "account_mapping": {k: str(v) for k, v in resolved.items()},
            "status": "APPROVED",
        }
    )


@accounting_bp.post("/accounting/post-pending")
@require_internal_company(permission=("accounting", "write"))
def post_pending_accounting():
    context, connection, allowed = _canonical_context("DRAFT")
    if not allowed:
        return _denied()
    updated = retry_pending_sources(connection, context.company_id)
    return jsonify({"updated": updated})


@accounting_bp.get("/accounting/accounts")
@require_internal_company(permission=("accounting", "read"))
def list_accounting_accounts():
    context, connection, allowed = _canonical_context("READ")
    if not allowed:
        return _denied()
    rows = connection.execute(
        text(
            """
            SELECT a.account_id, a.group_id, a.code AS account_code, a.name AS account_name,
                   g.classification AS account_type, a.normal_side AS balance_nature, a.active
            FROM public.ledger_account a
            JOIN public.account_group g USING (company_id, group_id)
            WHERE a.company_id = :company
            ORDER BY a.code
            """
        ),
        {"company": context.company_id},
    ).mappings()
    return jsonify([_json_row(row) for row in rows])


@accounting_bp.post("/accounting/accounts")
@require_internal_company(permission=("accounting", "write"))
def create_accounting_account():
    context, connection, allowed = _canonical_context("CONFIGURE")
    if not allowed:
        return _denied()
    payload = request.get_json(silent=True) or {}
    account_code = str(payload.get("account_code", "")).strip()
    account_name = str(payload.get("account_name", "")).strip()
    account_type = str(payload.get("account_type", "")).strip().upper()
    balance_nature = str(payload.get("balance_nature", "")).strip().upper()
    group_id_raw = payload.get("group_id")
    if not account_code or not account_name:
        return jsonify(
            error={
                "code": "VALIDATION_ERROR",
                "message": "account_code and account_name are required",
            }
        ), 400
    if balance_nature not in {"DEBIT", "CREDIT"}:
        return jsonify(error={"code": "VALIDATION_ERROR", "message": "Invalid balance_nature"}), 400
    if group_id_raw:
        try:
            group_id = UUID(str(group_id_raw))
        except ValueError:
            return jsonify(error={"code": "VALIDATION_ERROR", "message": "Invalid group_id"}), 400
    else:
        if account_type not in VALID_ACCOUNT_CLASSIFICATIONS:
            return jsonify(
                error={"code": "VALIDATION_ERROR", "message": "group_id or valid account_type"}
            ), 400
        group_id = connection.execute(
            text(
                """
                SELECT group_id FROM public.account_group
                WHERE company_id = :company AND classification = :classification
                ORDER BY code LIMIT 1
                """
            ),
            {"company": context.company_id, "classification": account_type},
        ).scalar_one_or_none()
        if group_id is None:
            return jsonify(
                error={
                    "code": "GROUP_NOT_FOUND",
                    "message": "Create an account group for this classification first",
                }
            ), 409
    row = (
        connection.execute(
            text(
                """
                INSERT INTO public.ledger_account(
                    company_id, group_id, code, name, normal_side, active
                )
                VALUES (:company, :group_id, :code, :name, :side, TRUE)
                ON CONFLICT (company_id, code) DO NOTHING
                RETURNING account_id, group_id, code AS account_code,
                          name AS account_name, normal_side AS balance_nature, active
                """
            ),
            {
                "company": context.company_id,
                "group_id": group_id,
                "code": account_code,
                "name": account_name,
                "side": balance_nature,
            },
        )
        .mappings()
        .one_or_none()
    )
    if row is None:
        return jsonify(
            error={"code": "ACCOUNT_CODE_EXISTS", "message": "Account code already exists"}
        ), 409
    data = _json_row(row)
    data["account_type"] = account_type or None
    return jsonify(data), 201


@accounting_bp.get("/accounting/trial-balance")
@require_internal_company(permission=("accounting", "read"))
def accounting_trial_balance():
    context, connection, allowed = _canonical_context("READ")
    if not allowed:
        return _denied()
    data, err = _compute_trial_balance(connection, context.company_id)
    if err:
        return jsonify(error={"code": "VALIDATION_ERROR", "message": err}), 400
    return jsonify(data)


@accounting_bp.post("/accounting/journals/<uuid:journal_id>/reverse")
@require_internal_company(permission=("accounting", "approve"))
def reverse_accounting_journal(journal_id):
    context, connection, allowed = _canonical_context("REVERSE")
    if not allowed:
        return _denied()
    return _request_reversal_helper(
        connection, context.company_id, journal_id, request.get_json(silent=True) or {}
    )


@accounting_bp.post("/accounting/journals/manual")
@require_internal_company(permission=("accounting", "write"))
def post_manual_journal():
    context, connection, allowed = _canonical_context("DRAFT")
    if not allowed:
        return _denied()
    return _create_canonical_draft(
        connection, context.company_id, request.get_json(silent=True) or {}
    )


@accounting_bp.post("/accounting/periods")
@require_internal_company(permission=("accounting", "write"))
def open_accounting_period():
    context, connection, allowed = _canonical_context("CONFIGURE")
    if not allowed:
        return _denied()
    return _create_canonical_period(
        connection, context.company_id, request.get_json(silent=True) or {}
    )


@accounting_bp.post("/accounting/periods/<financial_year>/close")
@require_internal_company(permission=("accounting", "approve"))
def close_accounting_period(financial_year):
    context, connection, allowed = _canonical_context("CONFIGURE")
    if not allowed:
        return _denied()
    try:
        period_id = UUID(str(financial_year))
    except ValueError:
        return jsonify(
            error={
                "code": "VALIDATION_ERROR",
                "message": "Provide canonical accounting period_id UUID to close",
            }
        ), 400
    pending_count = connection.execute(
        text(
            """
            SELECT COUNT(*) FROM public.accounting_source_queue
            WHERE company_id = :company AND journal_id IS NULL
            """
        ),
        {"company": context.company_id},
    ).scalar_one()
    if pending_count:
        return jsonify(
            error={
                "code": "PENDING_JOURNAL_BLOCK",
                "message": f"{pending_count} pending source(s) must be generated or resolved",
            }
        ), 409
    trial, _ = _compute_trial_balance(connection, context.company_id)
    if not trial["balanced"]:
        return jsonify(
            error={"code": "UNBALANCED_LEDGER", "message": "Trial balance is not balanced"}
        ), 409
    try:
        with connection.begin_nested():
            row = (
                connection.execute(
                    text(
                        """
                        UPDATE public.accounting_period
                        SET status = 'SOFT_CLOSED'
                        WHERE company_id = :company AND period_id = :period_id
                        RETURNING period_id, status
                        """
                    ),
                    {"company": context.company_id, "period_id": period_id},
                )
                .mappings()
                .one_or_none()
            )
    except DBAPIError:
        return jsonify(
            error={"code": "ALREADY_CLOSED", "message": "Period is locked"}
        ), 409
    if row is None:
        return jsonify(error={"code": "NOT_FOUND", "message": "Accounting period not found"}), 404
    return jsonify(_json_row(row))


@accounting_bp.get("/accounting/profit-and-loss")
@require_internal_company(permission=("accounting", "read"))
def profit_and_loss():
    context, connection, allowed = _canonical_context("READ")
    if not allowed:
        return _denied()
    data, err = _compute_profit_and_loss(connection, context.company_id)
    if err:
        return jsonify(error={"code": "VALIDATION_ERROR", "message": err}), 400
    return jsonify(data)


@accounting_bp.get("/accounting/balance-sheet")
@require_internal_company(permission=("accounting", "read"))
def balance_sheet():
    context, connection, allowed = _canonical_context("READ")
    if not allowed:
        return _denied()
    data, err = _compute_balance_sheet(connection, context.company_id)
    if err:
        return jsonify(error={"code": "VALIDATION_ERROR", "message": err}), 400
    return jsonify(data)


@accounting_bp.get("/accounting/cash-flow")
@require_internal_company(permission=("accounting", "read"))
def cash_flow():
    context, connection, allowed = _canonical_context("READ")
    if not allowed:
        return _denied()
    data, err = _compute_cash_flow(connection, context.company_id)
    if err:
        return jsonify(error={"code": "VALIDATION_ERROR", "message": err}), 400
    return jsonify(data)


@accounting_bp.get("/accounting/general-ledger")
@require_internal_company(permission=("accounting", "read"))
def general_ledger():
    context, connection, allowed = _canonical_context("READ")
    if not allowed:
        return _denied()
    data, err = _compute_general_ledger(connection, context.company_id)
    if err:
        return jsonify(error={"code": "VALIDATION_ERROR", "message": err}), 400
    return jsonify(data)


@accounting_bp.get("/accounting/export")
@require_internal_company(permission=("accounting", "read"))
def export_accounting():
    context, connection, allowed = _canonical_context("READ")
    if not allowed:
        return _denied()
    resp, err = _export_csv(connection, context.company_id)
    if err:
        return jsonify(error={"code": "VALIDATION_ERROR", "message": err}), 400
    return resp
