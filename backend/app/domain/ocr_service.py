"""Company-scoped OCR ingestion, deduplication, and human-review orchestration."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import asdict
from datetime import UTC, datetime
from typing import Any

from app.domain.ocr_parsers import (
    DocumentType,
    ParseIssue,
    ParseResult,
    ReviewStatus,
    normalize_match_key,
    parse_jtex_existing_stock_taka,
    parse_raymond_sample_cover,
    parse_raymond_sample_label,
    parse_raymond_taka_label,
    parse_siyaram_taka_label,
    parse_valiant_rate_sheet,
    parse_valiant_sample_shades,
    parse_valiant_taka_label,
)

CLOSED_NEW_SUPPLY_MILLS = {"JTEX", "J-TEX", "JTX", "CADBURY"}


class OcrIngestionError(ValueError):
    """Raised when company context, mill context, or business policy is violated."""


def dispatch_ocr_parse(
    *,
    mill: str,
    document_type: str,
    raw_text: str,
    brand: str | None = None,
    barcode_raw: str | None = None,
    context: dict[str, Any] | None = None,
) -> ParseResult:
    """Route raw on-device OCR text to the verified mill/brand deterministic parser."""
    ctx = context or {}
    mill_key = normalize_match_key(mill)
    doc_type = DocumentType(document_type)

    # Enforce closed-mill policy for new procurement documents.
    if mill_key in CLOSED_NEW_SUPPLY_MILLS and ctx.get("workflow_context") == "NEW_PROCUREMENT":
        raise OcrIngestionError(
            f"Mill '{mill}' is closed to new supply. "
            "Only existing-stock onboarding is permitted."
        )

    if mill_key == "RAYMOND":
        if doc_type == DocumentType.SAMPLE_LABEL:
            return parse_raymond_sample_label(raw_text, barcode_raw=barcode_raw)
        if doc_type == DocumentType.SAMPLE_BOOK_COVER:
            return parse_raymond_sample_cover(raw_text)
        if doc_type == DocumentType.TAKA_LABEL:
            return parse_raymond_taka_label(raw_text, barcode_raw=barcode_raw)

    if mill_key == "VALIANT":
        if doc_type == DocumentType.TAKA_LABEL:
            return parse_valiant_taka_label(raw_text)
        if doc_type == DocumentType.SAMPLE_LABEL:
            return parse_valiant_sample_shades(
                raw_text,
                design_name_raw=ctx.get("design_name_raw", ""),
            )
        if doc_type == DocumentType.RATE_SHEET:
            return parse_valiant_rate_sheet(
                raw_text,
                known_valiant_qualities=ctx.get("known_qualities"),
            )

    if mill_key in {"CADINI", "SIYARAM"} and doc_type == DocumentType.TAKA_LABEL:
        return parse_siyaram_taka_label(
            raw_text,
            brand=brand or "",
            barcode_raw=barcode_raw,
        )

    if mill_key in {"JTEX", "J-TEX", "JTX"} and doc_type == DocumentType.TAKA_LABEL:
        return parse_jtex_existing_stock_taka(raw_text)

    # Fallback: preserve raw OCR cleanly and route to manual review (never guess).
    return ParseResult(
        mill=mill,
        brand=brand,
        document_type=doc_type.value,
        rule_version="generic-fallback-v1.0.0",
        raw_text=raw_text,
        extracted={"barcode_raw": barcode_raw},
        review_status=ReviewStatus.NEEDS_REVIEW,
        issues=[
            ParseIssue(
                code="NO_SPECIFIC_PARSER",
                field="mill",
                message=(
                    f"No automated parser configured for mill='{mill}', "
                    f"doc_type='{doc_type.value}'."
                ),
                severity="WARNING",
            )
        ],
    )


def ingest_ocr_document(
    *,
    company_id: str,
    actor_user_id: str,
    mill: str,
    document_type: str,
    file_sha256: str,
    source_photo_reference: str,
    raw_text: str,
    brand: str | None = None,
    barcode_raw: str | None = None,
    device_confidence: float | None = None,
    context: dict[str, Any] | None = None,
    find_existing_by_hash: Callable[[str, str], dict[str, Any] | None] | None = None,
    save_extraction_record: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Idempotent OCR ingestion entrypoint."""
    if not company_id:
        raise OcrIngestionError("company_id is mandatory for all OCR ingestion requests.")
    if not mill:
        raise OcrIngestionError(
            "Verified mill context is required; never infer mill from OCR text alone."
        )

    # Exact duplicate guard via SHA-256 within the same company.
    if find_existing_by_hash:
        existing = find_existing_by_hash(company_id, file_sha256)
        if existing:
            return {"duplicate": True, "record": existing}

    parsed = dispatch_ocr_parse(
        mill=mill,
        document_type=document_type,
        raw_text=raw_text,
        brand=brand,
        barcode_raw=barcode_raw,
        context=context,
    )

    record = {
        "company_id": company_id,
        "mill": parsed.mill,
        "brand": parsed.brand,
        "document_type": parsed.document_type,
        "file_sha256": file_sha256,
        "source_photo_reference": source_photo_reference,
        "rule_version": parsed.rule_version,
        "ocr_raw_text": parsed.raw_text,  # Immutable source evidence.
        "extracted_fields": parsed.extracted,
        "corrected_fields": None,
        "issues": [asdict(i) for i in parsed.issues],
        "device_confidence": device_confidence,
        "review_status": parsed.review_status.value,
        "created_by": actor_user_id,
        "created_at": datetime.now(UTC).isoformat(),
        "verified_by": None,
        "verified_at": None,
    }

    if save_extraction_record:
        record = save_extraction_record(record)
    return {"duplicate": False, "record": record}


def apply_human_review(
    *,
    existing_record: dict[str, Any],
    reviewer_user_id: str,
    decision: str,  # "VERIFIED" | "REJECTED"
    corrected_fields: dict[str, Any] | None = None,
    correction_notes: str | None = None,
) -> dict[str, Any]:
    """Record human verification/corrections while preserving original OCR output."""
    if decision not in {ReviewStatus.VERIFIED.value, ReviewStatus.REJECTED.value}:
        raise OcrIngestionError("Review decision must be VERIFIED or REJECTED.")

    original = existing_record.get("extracted_fields") or {}
    diffs = []
    if corrected_fields:
        for k, new_val in corrected_fields.items():
            old_val = original.get(k)
            if old_val != new_val:
                diffs.append(
                    {
                        "field": k,
                        "original_value": old_val,
                        "corrected_value": new_val,
                    }
                )

    updated = dict(existing_record)
    updated["corrected_fields"] = corrected_fields
    updated["correction_diffs"] = diffs
    updated["correction_notes"] = correction_notes
    updated["review_status"] = decision
    updated["verified_by"] = reviewer_user_id
    updated["verified_at"] = datetime.now(UTC).isoformat()
    return updated


__all__ = [
    "CLOSED_NEW_SUPPLY_MILLS",
    "OcrIngestionError",
    "apply_human_review",
    "dispatch_ocr_parse",
    "ingest_ocr_document",
]
