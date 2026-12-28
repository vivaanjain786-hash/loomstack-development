"""LoomStack deterministic, versioned OCR parsers for all 5 canonical mills.

Invariants enforced:
- Never silently invent values or overwrite raw OCR text.
- Preserve identifiers (Q numbers, design numbers, shade numbers, HSN/SAC) as str.
- Use Decimal for all money/metres/rates; apply upward whole-rupee rounding on payables.
- Flag every mismatch, ambiguity, or low-confidence extraction as NEEDS_REVIEW.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from decimal import ROUND_CEILING, ROUND_HALF_UP, Decimal, InvalidOperation
from enum import StrEnum
from typing import Any


class ReviewStatus(StrEnum):
    EXTRACTED = "EXTRACTED"
    NEEDS_REVIEW = "NEEDS_REVIEW"
    VERIFIED = "VERIFIED"
    REJECTED = "REJECTED"


class DocumentType(StrEnum):
    SAMPLE_LABEL = "SAMPLE_LABEL"
    SAMPLE_BOOK_COVER = "SAMPLE_BOOK_COVER"
    TAKA_LABEL = "TAKA_LABEL"
    RATE_SHEET = "RATE_SHEET"
    SUPPLIER_INVOICE = "SUPPLIER_INVOICE"
    DELIVERY_CHALLAN = "DELIVERY_CHALLAN"
    SETTLEMENT_NOTE = "SETTLEMENT_NOTE"


@dataclass
class ParseIssue:
    code: str
    field: str
    message: str
    severity: str = "WARNING"  # WARNING | ERROR


@dataclass
class ParseResult:
    mill: str
    brand: str | None
    document_type: str
    rule_version: str
    raw_text: str
    extracted: dict[str, Any]
    review_status: ReviewStatus
    issues: list[ParseIssue] = field(default_factory=list)
    confidence: Decimal | None = None


# ---------------------------------------------------------------------------
# Shared Utilities
# ---------------------------------------------------------------------------


def compute_file_sha256(file_bytes: bytes) -> str:
    return hashlib.sha256(file_bytes).hexdigest()


def normalize_match_key(value: str) -> str:
    """Exact safe normalization for mill-scoped matching (trim + collapse spaces + upper)."""
    return re.sub(r"\s+", " ", value.strip()).upper()


def parse_decimal(raw: str | None) -> Decimal | None:
    if not raw:
        return None
    cleaned = raw.replace(",", "").replace("Rs.", "").replace("Rs", "").replace("/-", "").strip()
    try:
        return Decimal(cleaned)
    except InvalidOperation:
        return None


def ceil_rupee(amount: Decimal) -> tuple[Decimal, Decimal]:
    """Business rule (BR-BILL-003): round payable upward to next whole rupee.

    Returns (rounded_payable, rounding_adjustment).
    """
    rounded = amount.to_integral_value(rounding=ROUND_CEILING)
    adjustment = (rounded - amount).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return rounded.quantize(Decimal("0.01")), adjustment


def reconcile_tax_components(
    components: dict[str, Decimal],
    displayed_total_tax: Decimal | None,
    tolerance: Decimal = Decimal("0.05"),
) -> tuple[Decimal, ParseIssue | None]:
    """Sum CGST/SGST/IGST once and reconcile with displayed total tax. Never double-count."""
    computed = sum(components.values(), Decimal("0.00")).quantize(Decimal("0.01"))
    if displayed_total_tax is not None:
        diff = abs(computed - displayed_total_tax)
        if diff > tolerance:
            return computed, ParseIssue(
                code="TAX_TOTAL_MISMATCH",
                field="total_tax",
                message=(
                    f"Component tax sum ({computed}) differs from displayed total tax "
                    f"({displayed_total_tax}) by {diff}."
                ),
                severity="ERROR",
            )
    return computed, None


# ---------------------------------------------------------------------------
# 1. RAYMOND (Sample Label, Cover, Taka Label, Q-to-Taka Match, Modern Creation Invoice)
# ---------------------------------------------------------------------------

RAYMOND_RULE_VERSION = "raymond-v1.0.0"

_Q_NO_RE = re.compile(r"Q\.?\s*NO\.?\s*[:\-]?\s*([A-Z0-9]+)", re.IGNORECASE)
_Q_PREFIX_RE = re.compile(r"^([A-Z]{3}|\d[A-Z]{2})(\d+)$", re.IGNORECASE)
_WHS_RE = re.compile(
    r"WHS?\s*[:\-]?\s*(?:Rs\.?\s*)?([0-9,]+(?:\.[0-9]{1,2}|/[0-9\-]{1,2})?)", re.IGNORECASE
)
_WIDTH_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(INCH(?:ES)?|CMS?|CM)\b", re.IGNORECASE)
_COMPOSITION_RE = re.compile(r"(\d{1,3}%\s*[A-Z][A-Z\s/\-]+)", re.IGNORECASE)
_TAKA_NO_RE = re.compile(r"\b(\d{5,10})-(\d{1,3})\b")
_RAYMOND_BARCODE_RE = re.compile(r"\b([A-Z]{2}\d{6,12})\b")


def parse_raymond_sample_label(raw_text: str, barcode_raw: str | None = None) -> ParseResult:
    """Parse Raymond sample label. Explicitly excludes MRP; preserves WHS, range/colour, quality."""
    issues: list[ParseIssue] = []
    lines = [ln.strip() for ln in raw_text.splitlines() if ln.strip()]

    q_number_raw: str | None = None
    q_prefix_code: str | None = None
    q_match_number_raw: str | None = None

    q_match = _Q_NO_RE.search(raw_text)
    if q_match:
        q_number_raw = q_match.group(1).upper()
        prefix_match = _Q_PREFIX_RE.match(q_number_raw)
        if prefix_match:
            q_prefix_code = prefix_match.group(1).upper()
            q_match_number_raw = prefix_match.group(2)  # preserves leading zeros
        else:
            issues.append(
                ParseIssue(
                    code="Q_PREFIX_UNRECOGNIZED",
                    field="q_number_raw",
                    message=(
                        f"Q number '{q_number_raw}' does not match "
                        "3-letter or 1-digit+2-letter prefix pattern."
                    ),
                    severity="WARNING",
                )
            )
    else:
        issues.append(
            ParseIssue(
                "Q_NUMBER_MISSING", "q_number_raw", "Q.NO. not found on Raymond label.", "ERROR"
            )
        )

    # Range / colour range (e.g., POLARIS or BLACK X WHITE) sits right after Q.NO. line
    range_colour_text: str | None = None
    for idx, ln in enumerate(lines):
        if _Q_NO_RE.search(ln) and idx + 1 < len(lines):
            candidate = lines[idx + 1]
            if not _COMPOSITION_RE.search(candidate) and not _WHS_RE.search(candidate):
                range_colour_text = candidate
            break

    # Quality (business term for composition line e.g. 100% COTTON)
    comp_match = _COMPOSITION_RE.search(raw_text)
    quality_text = comp_match.group(1).strip() if comp_match else None

    # Width
    width_value: Decimal | None = None
    width_unit: str | None = None
    w_match = _WIDTH_RE.search(raw_text)
    if w_match:
        width_value = parse_decimal(w_match.group(1))
        unit_raw = w_match.group(2).upper()
        width_unit = "INCH" if unit_raw.startswith("INCH") else "CM"

    # WHS wholesale price (never store MRP)
    whs_price_raw: str | None = None
    whs_price_value: Decimal | None = None
    whs_match = _WHS_RE.search(raw_text)
    if whs_match:
        whs_price_raw = whs_match.group(0).strip()
        token = whs_match.group(1)
        if "/" in token and not token.endswith("/-"):
            issues.append(
                ParseIssue(
                    code="WHS_PRICE_AMBIGUOUS",
                    field="whs_price_value",
                    message=(
                        f"Ambiguous printed WHS price '{whs_price_raw}'; "
                        "manual confirmation required."
                    ),
                    severity="WARNING",
                )
            )
        else:
            whs_price_value = parse_decimal(token)

    extracted = {
        "q_number_raw": q_number_raw,
        "q_prefix_code": q_prefix_code,
        "q_match_number_raw": q_match_number_raw,
        "range_colour_text": range_colour_text,
        "quality_text": quality_text,
        "width_value": str(width_value) if width_value is not None else None,
        "width_unit": width_unit,
        "whs_price_raw": whs_price_raw,
        "whs_price_value": str(whs_price_value) if whs_price_value is not None else None,
        "currency": "INR" if whs_price_value is not None else None,
        "barcode_raw": barcode_raw,
    }
    status = ReviewStatus.NEEDS_REVIEW if issues else ReviewStatus.EXTRACTED
    return ParseResult(
        mill="Raymond",
        brand="Raymond",
        document_type=DocumentType.SAMPLE_LABEL.value,
        rule_version=RAYMOND_RULE_VERSION,
        raw_text=raw_text,
        extracted=extracted,
        review_status=status,
        issues=issues,
    )


def parse_raymond_sample_cover(raw_text: str) -> ParseResult:
    """Raymond outside-cover rule: handwritten number => NOT_ORDERED; no number => ORDERED_HINT."""
    issues: list[ParseIssue] = []
    category_match = re.search(r"\b(SHIRTING|SUITING|TROUSERING)\b", raw_text, re.IGNORECASE)
    category_tab = category_match.group(1).upper() if category_match else None

    # Strip known printed tab text before looking for handwritten cover number (3-6 digits)
    cleaned = re.sub(
        r"\b(SHIRTING|SUITING|TROUSERING|RAYMOND)\b", "", raw_text, flags=re.IGNORECASE
    )
    num_matches = re.findall(r"\b(\d{3,6})\b", cleaned)
    cover_design_number = num_matches[0] if len(num_matches) == 1 else None
    if len(num_matches) > 1:
        issues.append(
            ParseIssue(
                code="MULTIPLE_COVER_NUMBERS",
                field="cover_design_number",
                message=f"Multiple candidate numbers found on cover: {num_matches}.",
                severity="WARNING",
            )
        )

    cover_number_present = cover_design_number is not None
    # Status hint only; never creates inventory on its own
    sample_procurement_state_hint = (
        "NOT_ORDERED" if cover_number_present else "ORDERED_HINT_PENDING_VERIFICATION"
    )

    return ParseResult(
        mill="Raymond",
        brand="Raymond",
        document_type=DocumentType.SAMPLE_BOOK_COVER.value,
        rule_version=RAYMOND_RULE_VERSION,
        raw_text=raw_text,
        extracted={
            "cover_design_number": cover_design_number,
            "cover_number_present": cover_number_present,
            "category_tab": category_tab,
            "sample_procurement_state_hint": sample_procurement_state_hint,
        },
        review_status=ReviewStatus.NEEDS_REVIEW if issues else ReviewStatus.EXTRACTED,
        issues=issues,
    )


def parse_raymond_taka_label(raw_text: str, barcode_raw: str | None = None) -> ParseResult:
    """Parse physical Raymond taka label. Strips trailing -NN suffix for taka_match_number."""
    issues: list[ParseIssue] = []
    taka_number_raw: str | None = None
    taka_match_number: str | None = None

    taka_match = _TAKA_NO_RE.search(raw_text)
    if taka_match:
        taka_number_raw = taka_match.group(0)
        taka_match_number = taka_match.group(1)  # trailing -01 stripped
    else:
        issues.append(
            ParseIssue("TAKA_NUMBER_MISSING", "taka_number_raw", "Taka number not found.", "ERROR")
        )

    # External Raymond reference barcode (not used for Q-to-taka matching)
    if not barcode_raw:
        bc_match = _RAYMOND_BARCODE_RE.search(raw_text)
        barcode_raw = bc_match.group(1) if bc_match else None

    length_match = re.search(
        r"(?:MTRS?\.?|LEN(?:GTH)?)\s*[:\-]?\s*(\d+\.\d{1,3})\b", raw_text, re.IGNORECASE
    )
    if not length_match:
        # Fallback: standalone decimal metres value like 13.60
        length_match = re.search(r"\b(\d{1,3}\.\d{2})\b", raw_text)
    length_value = parse_decimal(length_match.group(1)) if length_match else None

    return ParseResult(
        mill="Raymond",
        brand="Raymond",
        document_type=DocumentType.TAKA_LABEL.value,
        rule_version=RAYMOND_RULE_VERSION,
        raw_text=raw_text,
        extracted={
            "taka_number_raw": taka_number_raw,
            "taka_match_number": taka_match_number,
            "barcode_raw": barcode_raw,
            "length_value": str(length_value) if length_value is not None else None,
            "length_unit": "METRE" if length_value is not None else None,
        },
        review_status=ReviewStatus.NEEDS_REVIEW if issues else ReviewStatus.EXTRACTED,
        issues=issues,
    )


def verify_raymond_q_to_taka_match(
    q_match_number_raw: str | None,
    taka_match_number: str | None,
) -> tuple[bool, ParseIssue | None]:
    """Authoritative exact match rule: strip Q prefix and strip taka -NN suffix; exact compare."""
    if not q_match_number_raw or not taka_match_number:
        return False, ParseIssue(
            code="Q_TAKA_INCOMPLETE",
            field="q_to_taka_match",
            message="Both Q match number and taka match number are required for verification.",
            severity="ERROR",
        )
    if q_match_number_raw == taka_match_number:
        return True, None
    return False, ParseIssue(
        code="Q_TAKA_MISMATCH",
        field="q_to_taka_match",
        message=(
            f"Exact Q-to-taka mismatch: Q='{q_match_number_raw}' vs Taka='{taka_match_number}'. "
            "Do not auto-correct; route to NEEDS_REVIEW."
        ),
        severity="ERROR",
    )


def validate_modern_creation_invoice(
    header: dict[str, Any],
    lines: list[dict[str, Any]],
    hsn_summary: list[dict[str, Any]],
    totals: dict[str, Any],
) -> list[ParseIssue]:
    """Multi-page Modern Creation (Raymond dealer) tax invoice arithmetic & HSN validation."""
    issues: list[ParseIssue] = []

    if header.get("is_continued") and not header.get("all_pages_captured"):
        issues.append(
            ParseIssue(
                code="INVOICE_INCOMPLETE_PAGES",
                field="page_count",
                message=(
                    "Multi-page invoice is marked continued; "
                    "capture all pages before verification."
                ),
                severity="ERROR",
            )
        )

    line_qty_sum = sum(
        (parse_decimal(str(ln.get("quantity", "0"))) or Decimal("0") for ln in lines), Decimal("0")
    )
    line_amt_sum = sum(
        (parse_decimal(str(ln.get("amount", "0"))) or Decimal("0") for ln in lines), Decimal("0")
    )

    taxable_subtotal = parse_decimal(str(totals.get("taxable_subtotal", "")))
    igst_amount = parse_decimal(str(totals.get("igst_amount", "0"))) or Decimal("0")
    round_off = parse_decimal(str(totals.get("round_off", "0"))) or Decimal("0")
    printed_total = parse_decimal(str(totals.get("invoice_total", "")))
    total_qty = parse_decimal(str(totals.get("total_quantity", "")))

    if total_qty is not None and abs(line_qty_sum - total_qty) > Decimal("0.01"):
        issues.append(
            ParseIssue(
                "QTY_SUM_MISMATCH",
                "total_quantity",
                f"Lines={line_qty_sum} vs Total={total_qty}",
                "ERROR",
            )
        )

    if taxable_subtotal is not None and abs(line_amt_sum - taxable_subtotal) > Decimal("0.05"):
        issues.append(
            ParseIssue(
                "SUBTOTAL_MISMATCH",
                "taxable_subtotal",
                f"Lines={line_amt_sum} vs Subtotal={taxable_subtotal}",
                "ERROR",
            )
        )

    if taxable_subtotal is not None and printed_total is not None:
        computed_total = (taxable_subtotal + igst_amount + round_off).quantize(Decimal("0.01"))
        if abs(computed_total - printed_total) > Decimal("0.01"):
            issues.append(
                ParseIssue(
                    "INVOICE_TOTAL_MISMATCH",
                    "invoice_total",
                    f"Computed={computed_total} vs Printed={printed_total}",
                    "ERROR",
                )
            )

    if hsn_summary:
        hsn_qty = sum(
            (parse_decimal(str(h.get("quantity", "0"))) or Decimal("0") for h in hsn_summary),
            Decimal("0"),
        )
        hsn_taxable = sum(
            (parse_decimal(str(h.get("taxable_value", "0"))) or Decimal("0") for h in hsn_summary),
            Decimal("0"),
        )
        if total_qty is not None and abs(hsn_qty - total_qty) > Decimal("0.01"):
            issues.append(
                ParseIssue(
                    "HSN_QTY_MISMATCH",
                    "hsn_summary",
                    f"HSN qty={hsn_qty} vs Total={total_qty}",
                    "ERROR",
                )
            )
        if taxable_subtotal is not None and abs(hsn_taxable - taxable_subtotal) > Decimal("0.05"):
            issues.append(
                ParseIssue(
                    "HSN_TAXABLE_MISMATCH",
                    "hsn_summary",
                    f"HSN taxable={hsn_taxable} vs Subtotal={taxable_subtotal}",
                    "ERROR",
                )
            )

    return issues


# ---------------------------------------------------------------------------
# 2. VALIANT (Sample Book Shades, Taka Label, Quality-Rate Sheet)
# ---------------------------------------------------------------------------

VALIANT_RULE_VERSION = "valiant-v1.0.0"

_VALIANT_SHADE_RE = re.compile(r"\b(D\.?\s*NO\.?\s*)?(\d{2,5})\b", re.IGNORECASE)


def parse_valiant_taka_label(raw_text: str) -> ParseResult:
    """Parse Valiant taka label (DESIGN, SHADE, MTRS., WIDTH). Ignores mill QR code."""
    issues: list[ParseIssue] = []
    lines = [ln.strip() for ln in raw_text.splitlines() if ln.strip()]

    design_match = re.search(r"DESIGN\s*[:\-]?\s*([A-Z0-9\-]+)", raw_text, re.IGNORECASE)
    shade_match = re.search(r"SHADE\s*[:\-]?\s*([A-Z0-9\-]+)", raw_text, re.IGNORECASE)
    mtrs_match = re.search(r"MTRS?\.?\s*[:\-]?\s*(\d+(?:\.\d+)?)", raw_text, re.IGNORECASE)
    width_match = re.search(
        r"WIDTH\s*[:\-]?\s*(\d+(?:\.\d+)?)\s*(CMS?|CM|INCH(?:ES)?)?", raw_text, re.IGNORECASE
    )

    # Design/range name is typically the header line before DESIGN (e.g. LYCRA LEXUS)
    design_name_raw: str | None = None
    for ln in lines:
        if not re.search(r"\b(DESIGN|SHADE|MTRS?|WIDTH|QR)\b", ln, re.IGNORECASE):
            design_name_raw = ln
            break

    if not design_match:
        issues.append(
            ParseIssue(
                "VALIANT_DESIGN_MISSING",
                "design_number_raw",
                "DESIGN number not found on Valiant taka.",
                "ERROR",
            )
        )
    if not mtrs_match:
        issues.append(
            ParseIssue(
                "VALIANT_MTRS_MISSING", "length_value", "MTRS. not found on Valiant taka.", "ERROR"
            )
        )

    width_unit = None
    if width_match:
        u = (width_match.group(2) or "CM").upper()
        width_unit = "INCH" if u.startswith("INCH") else "CM"

    return ParseResult(
        mill="Valiant",
        brand="Valiant",
        document_type=DocumentType.TAKA_LABEL.value,
        rule_version=VALIANT_RULE_VERSION,
        raw_text=raw_text,
        extracted={
            "design_name_raw": design_name_raw,
            "design_name_normalized": normalize_match_key(design_name_raw)
            if design_name_raw
            else None,
            "design_number_raw": design_match.group(1) if design_match else None,
            "taka_shade_number_raw": shade_match.group(1) if shade_match else None,
            "length_value": str(parse_decimal(mtrs_match.group(1))) if mtrs_match else None,
            "length_unit": "METRE" if mtrs_match else None,
            "width_value": str(parse_decimal(width_match.group(1))) if width_match else None,
            "width_unit": width_unit,
        },
        review_status=ReviewStatus.NEEDS_REVIEW if issues else ReviewStatus.EXTRACTED,
        issues=issues,
    )


def parse_valiant_sample_shades(raw_text: str, design_name_raw: str) -> ParseResult:
    """Parse Valiant sample-book shade labels (D.NO. 993 grouped OR numeric 32 individual)."""
    shades: list[dict[str, Any]] = []
    for match in _VALIANT_SHADE_RE.finditer(raw_text):
        prefix = match.group(1).strip().upper() if match.group(1) else None
        val = match.group(2)
        shades.append(
            {
                "shade_number_raw": match.group(0).strip(),
                "shade_label_prefix_raw": prefix,
                "shade_number_value": val,
                # Presentation mode requires layout/human verification (GROUPED_SET vs INDIVIDUAL)
                "presentation_mode": "UNKNOWN",
            }
        )

    issues = []
    if not shades:
        issues.append(
            ParseIssue(
                "NO_SHADES_DETECTED", "shades", "No Valiant shade identifiers detected.", "WARNING"
            )
        )

    return ParseResult(
        mill="Valiant",
        brand="Valiant",
        document_type=DocumentType.SAMPLE_LABEL.value,
        rule_version=VALIANT_RULE_VERSION,
        raw_text=raw_text,
        extracted={
            "design_name_raw": design_name_raw,
            "design_name_normalized": normalize_match_key(design_name_raw),
            "shades": shades,
        },
        # Grouping vs individual swatches always requires human check.
        review_status=ReviewStatus.NEEDS_REVIEW,
        issues=issues,
    )


def parse_valiant_rate_sheet(
    raw_text: str, known_valiant_qualities: dict[str, str] | None = None
) -> ParseResult:
    """Parse Valiant Quality-Rate sheet (S.No., Quality, Rate).

    Exact normalized match within Valiant only.
    """
    issues: list[ParseIssue] = []
    date_match = re.search(r"(\d{1,2}[\-/ ]\w{3,9}[\-/ ]\d{2,4})", raw_text)
    source_document_date = date_match.group(1) if date_match else None

    # Matches rows like: "24  LYCRA CHINOS  198.00" (supports 3-column repeating sheet layout)
    row_re = re.compile(
        r"(?<!\d)(\d{1,3})\s+([A-Z][A-Z0-9 \-/&]{2,40}?)\s+(\d{2,5}(?:\.\d{2})?)(?=\s|$)",
        re.IGNORECASE,
    )
    rows: list[dict[str, Any]] = []
    seen_qualities: set[str] = set()

    for m in row_re.finditer(raw_text):
        sno = m.group(1)
        quality_raw = m.group(2).strip()
        quality_norm = normalize_match_key(quality_raw)
        rate = parse_decimal(m.group(3))

        if quality_norm in seen_qualities:
            match_status = "AMBIGUOUS"
            issues.append(
                ParseIssue(
                    "DUPLICATE_QUALITY_ROW",
                    quality_raw,
                    f"Duplicate quality '{quality_raw}' in rate sheet.",
                    "WARNING",
                )
            )
        elif known_valiant_qualities is not None:
            match_status = "EXACT_MATCH" if quality_norm in known_valiant_qualities else "UNMATCHED"
        else:
            match_status = "UNMATCHED"

        seen_qualities.add(quality_norm)
        rows.append(
            {
                "source_serial_number": sno,
                "source_quality_name_raw": quality_raw,
                "source_quality_name_normalized": quality_norm,
                "rate_value": str(rate) if rate is not None else None,
                "currency": "INR",
                "rate_unit": None,  # Explicitly nullable until business confirms basis
                "match_status": match_status,
            }
        )

    if not rows:
        issues.append(
            ParseIssue(
                "NO_RATE_ROWS",
                "rows",
                "No S.No./Quality/Rate rows parsed from Valiant sheet.",
                "ERROR",
            )
        )

    return ParseResult(
        mill="Valiant",
        brand="Valiant",
        document_type=DocumentType.RATE_SHEET.value,
        rule_version=VALIANT_RULE_VERSION,
        raw_text=raw_text,
        extracted={
            "source_document_date": source_document_date,
            "rows": rows,
        },
        # Approval always required before publishing price list.
        review_status=ReviewStatus.NEEDS_REVIEW,
        issues=issues,
    )


# ---------------------------------------------------------------------------
# 3. SIYARAM (CADINI vs CADINI EXOTICA — Separate Brand Profiles)
# ---------------------------------------------------------------------------

SIYARAM_RULE_VERSION = "siyaram-v1.0.0"


def parse_siyaram_taka_label(
    raw_text: str, brand: str, barcode_raw: str | None = None
) -> ParseResult:
    """Brand-scoped SIYARAM taka parser. `brand` must be 'CADINI' or 'CADINI EXOTICA'."""
    brand_norm = normalize_match_key(brand)
    if brand_norm not in {"CADINI", "CADINI EXOTICA"}:
        return ParseResult(
            mill="Cadini",
            brand=brand,
            document_type=DocumentType.TAKA_LABEL.value,
            rule_version=SIYARAM_RULE_VERSION,
            raw_text=raw_text,
            extracted={},
            review_status=ReviewStatus.NEEDS_REVIEW,
            issues=[
                ParseIssue(
                    "UNKNOWN_SIYARAM_BRAND",
                    "brand",
                    f"Brand must be CADINI or CADINI EXOTICA, got '{brand}'.",
                    "ERROR",
                )
            ],
        )

    issues: list[ParseIssue] = []
    shade_match = re.search(r"SHADE\s*[:\-]?\s*([0-9A-Z]+)", raw_text, re.IGNORECASE)
    len_match = re.search(
        r"(?:LEN(?:GTH)?|MTRS?\.?)\s*[:\-]?\s*(\d+(?:\.\d+)?)\s*m?", raw_text, re.IGNORECASE
    )
    if not len_match:
        len_match = re.search(r"\b(\d{1,3}\.\d{2})\s*m\b", raw_text, re.IGNORECASE)

    # Extract quality_name cleanly (strip trailing -SHADE if printed together like GLAMOUR CS-00123)
    lines = [ln.strip() for ln in raw_text.splitlines() if ln.strip()]
    quality_name: str | None = None
    for ln in lines:
        if not re.search(r"\b(SHADE|GRADE|HSN|CIR|C/R|LEN|MTR|DRY WASH|100%)\b", ln, re.IGNORECASE):
            quality_name = re.sub(r"-\d{3,6}$", "", ln).strip()
            break

    extracted: dict[str, Any] = {
        "parent_company": "SIYARAM",
        "brand": brand_norm,
        "quality_name": quality_name,
        "shade_number": shade_match.group(1) if shade_match else None,  # preserve leading zeros
        "length_m": str(parse_decimal(len_match.group(1))) if len_match else None,
        "barcode_raw": barcode_raw,
    }

    if brand_norm == "CADINI":
        hsn_match = re.search(r"HSN\s*(?:CODE)?\s*[:\-]?\s*(\d{4,8})", raw_text, re.IGNORECASE)
        grade_match = re.search(r"GRADE\s*[:\-]?\s*([A-Z]+)", raw_text, re.IGNORECASE)
        cir_match = re.search(r"CIR\s*(?:NO\.?)?\s*[:\-]?\s*([A-Z0-9]+)", raw_text, re.IGNORECASE)
        extracted.update(
            {
                "hsn_code": hsn_match.group(1) if hsn_match else None,
                "grade": grade_match.group(1).upper() if grade_match else None,
                "cir_number": cir_match.group(1) if cir_match else None,
            }
        )
        if not extracted["hsn_code"]:
            issues.append(
                ParseIssue(
                    "CADINI_HSN_MISSING",
                    "hsn_code",
                    "HSN code not found on CADINI standard taka.",
                    "WARNING",
                )
            )
    else:
        # CADINI EXOTICA: grade not required; retain C/R reference if present
        cr_match = re.search(
            r"C/R\s*(?:NO\.?|REF\.?)?\s*[:\-]?\s*([A-Z0-9]+)", raw_text, re.IGNORECASE
        )
        extracted["cr_reference"] = cr_match.group(1) if cr_match else None

    if not extracted["shade_number"]:
        issues.append(
            ParseIssue("SHADE_MISSING", "shade_number", "Shade number not detected.", "ERROR")
        )
    if not extracted["length_m"]:
        issues.append(
            ParseIssue("LENGTH_MISSING", "length_m", "Length in metres not detected.", "ERROR")
        )

    return ParseResult(
        mill="Cadini",
        brand=brand_norm,
        document_type=DocumentType.TAKA_LABEL.value,
        rule_version=SIYARAM_RULE_VERSION,
        raw_text=raw_text,
        extracted=extracted,
        review_status=ReviewStatus.NEEDS_REVIEW if issues else ReviewStatus.EXTRACTED,
        issues=issues,
    )


def reconcile_siyaram_invoice_and_challan(
    invoice_qty_m: Decimal,
    challan_rows: list[dict[str, Any]],
    tax_components: dict[str, Decimal],
    displayed_total_tax: Decimal,
    taxable_value: Decimal,
    printed_invoice_total: Decimal,
) -> list[ParseIssue]:
    """Reconcile Siyaram Tax Invoice against Fabric Delivery Challan.

    Preserves repeated shades without collapsing them.
    """
    issues: list[ParseIssue] = []

    challan_total_m = sum(
        (parse_decimal(str(r.get("total_mtrs", "0"))) or Decimal("0") for r in challan_rows),
        Decimal("0"),
    )
    if abs(invoice_qty_m - challan_total_m) > Decimal("0.01"):
        issues.append(
            ParseIssue(
                code="CHALLAN_INVOICE_QTY_MISMATCH",
                field="quantity_m",
                message=(
                    f"Invoice metres ({invoice_qty_m}) != "
                    f"Challan aggregate metres ({challan_total_m})."
                ),
                severity="ERROR",
            )
        )

    # Detect duplicate batch IDs (repeated shades are allowed, duplicate batch IDs are flagged)
    batches = [r.get("batch") for r in challan_rows if r.get("batch")]
    if len(batches) != len(set(batches)):
        issues.append(
            ParseIssue(
                "DUPLICATE_BATCH_ID",
                "batch",
                "Duplicate batch identifier detected in challan.",
                "WARNING",
            )
        )

    total_tax, tax_issue = reconcile_tax_components(tax_components, displayed_total_tax)
    if tax_issue:
        issues.append(tax_issue)

    expected_rounded, _ = ceil_rupee(taxable_value + total_tax)
    if expected_rounded != printed_invoice_total:
        issues.append(
            ParseIssue(
                code="PAYABLE_ROUNDING_MISMATCH",
                field="printed_invoice_total",
                message=(
                    f"Expected upward-rounded total {expected_rounded} "
                    f"vs printed {printed_invoice_total}."
                ),
                severity="WARNING",
            )
        )

    return issues


# ---------------------------------------------------------------------------
# 4. GRADO / GBTL LIMITED (Paired Printed Invoice + Handwritten Settlement Note)
# ---------------------------------------------------------------------------

GRADO_RULE_VERSION = "grado-gbtl-v1.0.0"


def compute_gbtl_handwritten_settlement(
    printed_invoice_gross: Decimal,
    handwritten_starting_base: Decimal,
    steps: list[dict[str, Any]],
    handwritten_final_payable: Decimal | None = None,
) -> ParseResult:
    """Recompute sequential handwritten discount/addition/tax steps for GBTL/GRADO bills.

    Each step dict: {
        "type": "DISCOUNT" | "ADDITION" | "TAX",
        "mode": "PERCENT" | "AMOUNT",
        "value": "5" | "1135.64",
        "label": "...",
    }
    """
    issues: list[ParseIssue] = []
    if abs(printed_invoice_gross - handwritten_starting_base) > Decimal("0.01"):
        issues.append(
            ParseIssue(
                code="SETTLEMENT_BASE_MISMATCH",
                field="handwritten_starting_base",
                message=(
                    f"Handwritten starting base ({handwritten_starting_base}) differs from printed "
                    f"invoice gross ({printed_invoice_gross}). Do not auto-approve."
                ),
                severity="ERROR",
            )
        )

    current = handwritten_starting_base
    computed_steps: list[dict[str, Any]] = []

    for idx, step in enumerate(steps, start=1):
        s_type = step["type"].upper()
        s_mode = step["mode"].upper()
        val = parse_decimal(str(step["value"]))
        if val is None:
            issues.append(
                ParseIssue(
                    "INVALID_STEP_VALUE", f"steps[{idx}]", f"Invalid numeric value: {step}", "ERROR"
                )
            )
            continue

        base_before = current
        if s_mode == "PERCENT":
            delta = (current * val / Decimal("100")).quantize(
                Decimal("0.01"), rounding=ROUND_HALF_UP
            )
        else:
            delta = val.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

        if s_type == "DISCOUNT":
            current = (current - delta).quantize(Decimal("0.01"))
        elif s_type in {"ADDITION", "TAX"}:
            current = (current + delta).quantize(Decimal("0.01"))
        else:
            issues.append(
                ParseIssue(
                    "UNKNOWN_STEP_TYPE",
                    f"steps[{idx}]",
                    f"Unsupported step type '{s_type}'.",
                    "ERROR",
                )
            )
            continue

        computed_steps.append(
            {
                "sequence": idx,
                "type": s_type,
                "mode": s_mode,
                "rate_or_value": str(val),
                "base_amount": str(base_before),
                "delta_amount": str(delta),
                "resulting_amount": str(current),
                "label": step.get("label"),
            }
        )

    rounded_payable, rounding_adj = ceil_rupee(current)

    if handwritten_final_payable is not None and abs(
        rounded_payable - handwritten_final_payable
    ) > Decimal("0.05"):
        issues.append(
            ParseIssue(
                code="SETTLEMENT_TOTAL_MISMATCH",
                field="handwritten_final_payable",
                message=(
                    f"Computed upward-rounded payable ({rounded_payable}) != "
                    f"handwritten ({handwritten_final_payable})."
                ),
                severity="ERROR",
            )
        )

    return ParseResult(
        mill="GRADO",
        brand="GRADO",
        document_type=DocumentType.SETTLEMENT_NOTE.value,
        rule_version=GRADO_RULE_VERSION,
        raw_text=str(steps),
        extracted={
            "legal_supplier": "GBTL Limited",
            "printed_invoice_gross": str(printed_invoice_gross),
            "handwritten_starting_base": str(handwritten_starting_base),
            "computed_steps": computed_steps,
            "pre_rounding_payable": str(current),
            "rounding_adjustment": str(rounding_adj),
            "computed_payable": str(rounded_payable),
            "handwritten_final_payable": str(handwritten_final_payable)
            if handwritten_final_payable is not None
            else None,
        },
        # Handwritten settlements always require human confirmation.
        review_status=ReviewStatus.NEEDS_REVIEW,
        issues=issues,
    )


# ---------------------------------------------------------------------------
# 5. J-TEX (Closed to New Supply — Existing Stock Onboarding & Cost Rule)
# ---------------------------------------------------------------------------

JTEX_RULE_VERSION = "jtex-v1.0.0"


def calculate_jtex_unit_cost(
    series_raw: str,
) -> tuple[Decimal | None, str | None, list[ParseIssue]]:
    """Confirmed J-TEX cost rule: (3- or 4-digit leading base + 30) * 0.82.

    Zero-padded series (e.g., '261000' -> base 261 -> (261 + 30) * 0.82 = 238.62).
    Flags ambiguous 3- vs 4-digit interpretations for human review.
    """
    issues: list[ParseIssue] = []
    digits = re.sub(r"\D", "", series_raw)
    if len(digits) < 4:
        issues.append(
            ParseIssue(
                "JTEX_SERIES_TOO_SHORT",
                "series_number",
                f"Series '{series_raw}' too short.",
                "ERROR",
            )
        )
        return None, None, issues

    stripped = digits.rstrip("0")
    if len(stripped) == 3:
        base_str = stripped
        # If series has >= 4 digits and 4th digit is 0, a 4-digit base
        # ending in 0 is also plausible when the prefix is small.
        if len(digits) >= 5 and int(stripped) < 150:
            issues.append(
                ParseIssue(
                    code="JTEX_BASE_AMBIGUOUS",
                    field="series_number",
                    message=(
                        f"Series '{series_raw}' could be 3-digit ({stripped}) "
                        f"or 4-digit ({stripped}0); verify manually."
                    ),
                    severity="WARNING",
                )
            )
    elif len(stripped) == 4:
        base_str = stripped
    else:
        # e.g., stripped length 2 like '260000' -> could be 260 or 2600
        base_str = digits[:3]
        issues.append(
            ParseIssue(
                code="JTEX_BASE_AMBIGUOUS",
                field="series_number",
                message=(
                    f"Zero-padded series '{series_raw}' has ambiguous base "
                    f"(3-digit '{digits[:3]}' vs 4-digit '{digits[:4]}')."
                ),
                severity="WARNING",
            )
        )

    base = Decimal(base_str)
    cost = ((base + Decimal("30")) * Decimal("0.82")).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP
    )
    return cost, base_str, issues


def parse_jtex_existing_stock_taka(raw_text: str) -> ParseResult:
    """Parse J-TEX taka label for existing-stock onboarding only.

    J-TEX is closed to new procurement.
    """
    issues: list[ParseIssue] = []

    roll_match = re.search(r"\b(\d{5,8}/\d{1,3})\b", raw_text)
    series_match = re.search(
        r"(?:SERIES|SR\.?\s*NO\.?)?\s*[:\-]?\s*(\d{5,7})\b", raw_text, re.IGNORECASE
    )
    hsn_match = re.search(r"HSN\s*[:\-]?\s*(\d{4,8})", raw_text, re.IGNORECASE)
    mtrs_match = re.search(
        r"(?:MTRS?\.?|LEN(?:GTH)?)\s*[:\-]?\s*(\d+(?:\.\d+)?)", raw_text, re.IGNORECASE
    )
    if not mtrs_match:
        mtrs_match = re.search(r"\b(\d{1,3}\.\d{2})\b", raw_text)

    # Style/design name e.g. DREAM DRIFT-171
    style_match = re.search(r"\b([A-Z][A-Z ]{2,25}-\d{2,4})\b", raw_text)

    series_raw = series_match.group(1) if series_match else None
    unit_cost: Decimal | None = None
    extracted_base: str | None = None
    if series_raw:
        unit_cost, extracted_base, cost_issues = calculate_jtex_unit_cost(series_raw)
        issues.extend(cost_issues)
    else:
        issues.append(
            ParseIssue(
                "JTEX_SERIES_MISSING",
                "series_number",
                "Series number not found on J-TEX taka.",
                "ERROR",
            )
        )

    return ParseResult(
        mill="Jtex",
        brand="J-TEX",
        document_type=DocumentType.TAKA_LABEL.value,
        rule_version=JTEX_RULE_VERSION,
        raw_text=raw_text,
        extracted={
            "roll_number": roll_match.group(1) if roll_match else None,
            "style_name": style_match.group(1) if style_match else None,
            "series_number_raw": series_raw,
            "extracted_cost_base": extracted_base,
            "calculated_unit_cost_per_m": str(unit_cost) if unit_cost is not None else None,
            "pricing_rule_version": JTEX_RULE_VERSION,
            "length_m": str(parse_decimal(mtrs_match.group(1))) if mtrs_match else None,
            "hsn_code": hsn_match.group(1) if hsn_match else None,
            "onboarding_only": True,
        },
        review_status=ReviewStatus.NEEDS_REVIEW if issues else ReviewStatus.EXTRACTED,
        issues=issues,
    )
