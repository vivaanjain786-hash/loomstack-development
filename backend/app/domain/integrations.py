"""Versioned deterministic OCR parsers for LoomStack's five canonical mills.

Canonical mills: Valiant, Cadini (SIYARAM parent -> CADINI / CADINI EXOTICA),
Jtex (closed to new supply; existing-stock onboarding only), Raymond (dealer:
Modern Creation, Maharashtra-only), Grado (legal supplier: GBTL Limited).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from app.domain.ocr_parsers import (
    calculate_jtex_unit_cost as _canonical_jtex_unit_cost,
)
from app.domain.ocr_parsers import (
    ceil_rupee,
    normalize_match_key,
    parse_decimal,
)
from app.domain.ocr_parsers import (
    verify_raymond_q_to_taka_match as _canonical_verify_raymond_match,
)

CLOSED_NEW_SUPPLY_MILLS = {"Jtex", "Cadbury"}

_Q_NO_RE = re.compile(r"Q\.?\s*NO\.?\s*[:\-]?\s*([A-Z0-9]+)", re.IGNORECASE)
_Q_PREFIX_RE = re.compile(r"^([A-Z]{3}|\d[A-Z]{2})(\d+)$", re.IGNORECASE)
_WHS_RE = re.compile(
    r"WHS?\s*[:\-]?\s*(?:Rs\.?\s*)?([0-9,]+(?:\.[0-9]{1,2}|/[0-9\-]{1,2})?)",
    re.IGNORECASE,
)
_WIDTH_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(INCH(?:ES)?|CMS?|CM)\b", re.IGNORECASE)
_COMPOSITION_RE = re.compile(r"(\d{1,3}%\s*[A-Z][A-Z\s/\-]+)", re.IGNORECASE)
_TAKA_NO_RE = re.compile(r"\b(\d{5,10})-(\d{1,3})\b")
_RAYMOND_BARCODE_RE = re.compile(r"\b([A-Z]{2}\d{6,12})\b")


def verify_raymond_q_to_taka_match(
    q_match_number_raw: str | None,
    taka_match_number: str | None,
) -> tuple[bool, str | None]:
    """Exact match after stripping Q prefix and taka trailing -NN suffix (BR-40/BR-46)."""
    matched, issue = _canonical_verify_raymond_match(q_match_number_raw, taka_match_number)
    return matched, issue.message if issue else None


def calculate_jtex_unit_cost(
    series_raw: str,
) -> tuple[Decimal | None, str | None, list[dict[str, str]]]:
    """Confirmed J-TEX cost rule: (3- or 4-digit leading base + 30) * 0.82."""
    cost, base_str, issues = _canonical_jtex_unit_cost(series_raw)
    return (
        cost,
        base_str,
        [
            {"code": issue.code, "field": issue.field, "message": issue.message}
            for issue in issues
        ],
    )


@dataclass(frozen=True)
class MillOcrParser:
    mill_name: str
    document_type: str = "GENERIC"
    brand: str | None = None
    barcode_raw: str | None = None

    def extract(self, raw_text: str) -> dict[str, Any]:
        normalized = " ".join(raw_text.split())
        confidence: dict[str, float] = {}
        issues: list[dict[str, str]] = []
        doc_type = (self.document_type or "GENERIC").upper().strip()

        fields: dict[str, Any] = {
            "mill": self.mill_name,
            "brand": self.brand,
            "document_type": doc_type,
            "raw_text": raw_text,
            "barcode_raw": self.barcode_raw,
        }
        fields.update(_extract_common_document_fields(normalized, confidence))

        if self.mill_name == "Raymond":
            _parse_raymond(raw_text, normalized, doc_type, fields, confidence, issues)
        elif self.mill_name == "Valiant":
            _parse_valiant(raw_text, normalized, doc_type, fields, confidence, issues)
        elif self.mill_name == "Cadini":
            _parse_siyaram_cadini(raw_text, self.brand, fields, confidence, issues)
        elif self.mill_name == "Jtex":
            _parse_jtex(raw_text, fields, confidence, issues)
        elif self.mill_name == "Grado":
            _parse_grado(normalized, fields, confidence, issues)

        fields["_issues"] = issues
        fields["_needs_review"] = bool(issues) or doc_type in {
            "RATE_SHEET",
            "SETTLEMENT_NOTE",
        }
        fields["_confidence"] = confidence
        return fields


def _parse_raymond(
    raw_text: str,
    normalized: str,
    doc_type: str,
    fields: dict[str, Any],
    confidence: dict[str, float],
    issues: list[dict[str, str]],
) -> None:
    fields["supplier_identifier"] = "Modern Creation"
    fields["territory"] = _find_territory(normalized) or "Maharashtra"
    confidence["supplier_identifier"] = 0.95
    confidence["territory"] = 0.90

    if doc_type == "SAMPLE_BOOK_COVER":
        cat = re.search(r"\b(SHIRTING|SUITING|TROUSERING)\b", raw_text, re.IGNORECASE)
        fields["category_tab"] = cat.group(1).upper() if cat else None
        cleaned = re.sub(
            r"\b(SHIRTING|SUITING|TROUSERING|RAYMOND)\b",
            "",
            raw_text,
            flags=re.IGNORECASE,
        )
        nums = re.findall(r"\b(\d{3,6})\b", cleaned)
        fields["cover_design_number"] = nums[0] if len(nums) == 1 else None
        fields["cover_number_present"] = fields["cover_design_number"] is not None
        fields["sample_procurement_state_hint"] = (
            "NOT_ORDERED"
            if fields["cover_number_present"]
            else "ORDERED_HINT_PENDING_VERIFICATION"
        )
        if len(nums) > 1:
            issues.append(
                {
                    "code": "MULTIPLE_COVER_NUMBERS",
                    "field": "cover_design_number",
                    "message": f"Multiple numbers: {nums}",
                }
            )
        return

    # Q.NO. extraction (preserve leading zeros; never store MRP)
    q_match = _Q_NO_RE.search(raw_text)
    if q_match:
        q_raw = q_match.group(1).upper()
        fields["q_number_raw"] = q_raw
        p_match = _Q_PREFIX_RE.match(q_raw)
        if p_match:
            fields["q_prefix_code"] = p_match.group(1).upper()
            fields["q_match_number_raw"] = p_match.group(2)
            confidence["q_match_number_raw"] = 0.92
        else:
            issues.append(
                {
                    "code": "Q_PREFIX_UNRECOGNIZED",
                    "field": "q_number_raw",
                    "message": f"Unexpected Q prefix in '{q_raw}'",
                }
            )

    # Range/colour range (e.g. POLARIS, BLACK X WHITE) and Quality (e.g. 100% COTTON)
    lines = [ln.strip() for ln in raw_text.splitlines() if ln.strip()]
    for idx, ln in enumerate(lines):
        if _Q_NO_RE.search(ln) and idx + 1 < len(lines):
            cand = lines[idx + 1]
            if not _COMPOSITION_RE.search(cand) and not _WHS_RE.search(cand):
                fields["range_colour_text"] = cand
            break

    comp = _COMPOSITION_RE.search(raw_text)
    if comp:
        fields["quality_text"] = comp.group(1).strip()
        confidence["quality_text"] = 0.88

    whs = _WHS_RE.search(raw_text)
    if whs:
        fields["whs_price_raw"] = whs.group(0).strip()
        token = whs.group(1)
        if "/" in token and not token.endswith("/-"):
            issues.append(
                {
                    "code": "WHS_PRICE_AMBIGUOUS",
                    "field": "whs_price_value",
                    "message": f"Ambiguous WHS price '{whs.group(0)}'",
                }
            )
            confidence["whs_price_value"] = 0.40
        else:
            val = parse_decimal(token)
            fields["whs_price_value"] = str(val) if val is not None else None
            confidence["whs_price_value"] = 0.90 if val is not None else 0.0

    # Physical taka number (strip trailing -01) & external Raymond barcode
    taka_m = _TAKA_NO_RE.search(raw_text)
    if taka_m:
        fields["taka_number_raw"] = taka_m.group(0)
        fields["taka_match_number"] = taka_m.group(1)
        confidence["taka_match_number"] = 0.92

    if not fields.get("barcode_raw"):
        bc = _RAYMOND_BARCODE_RE.search(raw_text)
        if bc:
            fields["barcode_raw"] = bc.group(1)

    w_match = _WIDTH_RE.search(raw_text)
    if w_match:
        fields["width_value"] = str(parse_decimal(w_match.group(1)))
        fields["width_unit"] = (
            "INCH" if w_match.group(2).upper().startswith("INCH") else "CM"
        )

    if not fields.get("design_number"):
        fields["design_number"] = _find_field(normalized, "design")
        confidence["design_number"] = 0.85 if fields["design_number"] else 0.0


def _parse_valiant(
    raw_text: str,
    normalized: str,
    doc_type: str,
    fields: dict[str, Any],
    confidence: dict[str, float],
    issues: list[dict[str, str]],
) -> None:
    fields["identifier_type"] = "style"

    if doc_type == "RATE_SHEET":
        date_m = re.search(r"(\d{1,2}[\-/ ]\w{3,9}[\-/ ]\d{2,4})", raw_text)
        fields["source_document_date"] = date_m.group(1) if date_m else None
        row_re = re.compile(
            r"(?<!\d)(\d{1,3})\s+([A-Z][A-Z0-9 \-/&]{2,40}?)\s+(\d{2,5}(?:\.\d{2})?)(?=\s|$)",
            re.IGNORECASE,
        )
        rows = []
        seen: set[str] = set()
        for m in row_re.finditer(raw_text):
            if date_m and date_m.start() <= m.start() <= date_m.end():
                continue
            q_raw = m.group(2).strip()
            q_norm = normalize_match_key(q_raw)
            if q_norm in seen:
                issues.append(
                    {
                        "code": "DUPLICATE_QUALITY_ROW",
                        "field": "rate_sheet_rows",
                        "message": f"Duplicate quality '{q_raw}'",
                    }
                )
            seen.add(q_norm)
            rows.append(
                {
                    "source_serial_number": m.group(1),
                    "source_quality_name_raw": q_raw,
                    "source_quality_name_normalized": q_norm,
                    "rate_value": str(parse_decimal(m.group(3))),
                    "currency": "INR",
                    "rate_unit": None,
                }
            )
        fields["rate_sheet_rows"] = rows
        confidence["rate_sheet_rows"] = 0.85 if rows else 0.0
        if not rows:
            issues.append(
                {
                    "code": "NO_RATE_ROWS",
                    "field": "rate_sheet_rows",
                    "message": "No rate rows parsed",
                }
            )
        return

    explicit_style = _find_field(normalized, "style")
    if explicit_style:
        fields["style"] = explicit_style
        confidence["style"] = 0.85

    lines = [ln.strip() for ln in raw_text.splitlines() if ln.strip()]
    for ln in lines:
        if not re.search(
            r"\b(DESIGN|SHADE|MTRS?|WIDTH|QR|STYLE|BILL|CHALLAN)\b", ln, re.IGNORECASE
        ):
            fields["design_name_raw"] = ln
            fields["design_name_normalized"] = normalize_match_key(ln)
            if not fields.get("style"):
                fields["style"] = ln
                confidence["style"] = 0.88
            break

    design_m = re.search(r"DESIGN\s*[:\-]?\s*([A-Z0-9\-]+)", raw_text, re.IGNORECASE)
    if design_m:
        fields["design_number"] = design_m.group(1)
        confidence["design_number"] = 0.90

    shade_m = re.search(r"SHADE\s*[:\-]?\s*([A-Z0-9\-]+)", raw_text, re.IGNORECASE)
    if shade_m:
        fields["taka_shade_number_raw"] = shade_m.group(1)
        fields["shade"] = shade_m.group(1)
        confidence["shade"] = 0.90

    w_m = re.search(
        r"WIDTH\s*[:\-]?\s*(\d+(?:\.\d+)?)\s*(CMS?|CM|INCH(?:ES)?)?",
        raw_text,
        re.IGNORECASE,
    )
    if w_m:
        fields["width_value"] = str(parse_decimal(w_m.group(1)))
        u = (w_m.group(2) or "CM").upper()
        fields["width_unit"] = "INCH" if u.startswith("INCH") else "CM"


def _parse_siyaram_cadini(
    raw_text: str,
    brand: str | None,
    fields: dict[str, Any],
    confidence: dict[str, float],
    issues: list[dict[str, str]],
) -> None:
    fields["parent_company"] = "SIYARAM"
    fields["identifier_type"] = "style"
    brand_norm = normalize_match_key(brand) if brand else "CADINI"
    if brand_norm not in {"CADINI", "CADINI EXOTICA"}:
        issues.append(
            {
                "code": "UNKNOWN_SIYARAM_BRAND",
                "field": "brand",
                "message": f"Expected CADINI or CADINI EXOTICA, got '{brand}'",
            }
        )
    fields["brand"] = brand_norm

    lines = [ln.strip() for ln in raw_text.splitlines() if ln.strip()]
    for ln in lines:
        if not re.search(
            r"\b(SHADE|GRADE|HSN|CIR|C/R|LEN|MTR|DRY WASH|100%)\b", ln, re.IGNORECASE
        ):
            fields["quality_name"] = re.sub(r"-\d{3,6}$", "", ln).strip()
            fields["style"] = fields["quality_name"]
            confidence["style"] = 0.85
            break

    if brand_norm == "CADINI":
        cir_m = re.search(
            r"CIR\s*(?:NO\.?)?\s*[:\-]?\s*([A-Z0-9]+)", raw_text, re.IGNORECASE
        )
        if cir_m:
            fields["cir_number"] = cir_m.group(1)
    else:
        cr_m = re.search(
            r"C/R\s*(?:NO\.?|REF\.?)?\s*[:\-]?\s*([A-Z0-9]+)", raw_text, re.IGNORECASE
        )
        if cr_m:
            fields["cr_reference"] = cr_m.group(1)


def _parse_jtex(
    raw_text: str,
    fields: dict[str, Any],
    confidence: dict[str, float],
    issues: list[dict[str, str]],
) -> None:
    fields["identifier_type"] = "style"
    fields["onboarding_only"] = True  # Closed to new supply (BR-MILL-004)

    roll_m = re.search(r"\b(\d{5,8}/\d{1,3})\b", raw_text)
    if roll_m:
        fields["roll_number"] = roll_m.group(1)
        confidence["roll_number"] = 0.90

    style_m = re.search(r"\b([A-Z][A-Z ]{2,25}-\d{2,4})\b", raw_text)
    if style_m:
        fields["style"] = style_m.group(1)
        confidence["style"] = 0.88

    series_m = re.search(
        r"(?:SERIES|SR\.?\s*NO\.?)?\s*[:\-]?\s*(\d{5,7})\b", raw_text, re.IGNORECASE
    )
    if series_m:
        series_raw = series_m.group(1)
        fields["series_number_raw"] = series_raw
        cost, base, cost_issues = calculate_jtex_unit_cost(series_raw)
        fields["extracted_cost_base"] = base
        fields["calculated_unit_cost_per_m"] = str(cost) if cost is not None else None
        fields["pricing_rule_version"] = "jtex-v1.0.0"
        confidence["calculated_unit_cost_per_m"] = 0.85 if not cost_issues else 0.50
        issues.extend(cost_issues)


def _parse_grado(
    normalized: str,
    fields: dict[str, Any],
    confidence: dict[str, float],
    issues: list[dict[str, str]],
) -> None:
    fields["legal_supplier"] = "GBTL Limited"
    fields["mill_canonical"] = "GRADO"
    fields["identifier_type"] = "design"
    fields["design_number"] = _find_field(normalized, "design")
    confidence["design_number"] = 0.85 if fields["design_number"] else 0.0
    if "settlement" in normalized.lower() or "less" in normalized.lower():
        fields["requires_paired_settlement_review"] = True
        issues.append(
            {
                "code": "PAIRED_SETTLEMENT_REQUIRED",
                "field": "settlement",
                "message": (
                    "GRADO/GBTL bills require verifying printed invoice + "
                    "handwritten settlement note together."
                ),
            }
        )


def _extract_common_document_fields(
    text: str, confidence: dict[str, float]
) -> dict[str, Any]:
    fields: dict[str, Any] = {}
    patterns = {
        "shade": (
            r"\b(?:shade|colour|color)\s*[:\-]?\s*"
            r"([A-Za-z0-9][A-Za-z0-9 /_-]*?)"
            r"(?=\s+(?:grade|quality|hsn|mtrs?|width)\b|$)"
        ),
        "grade": (
            r"\bgrade\s*[:\-]?\s*([A-Z0-9][A-Z0-9 /_-]*?)"
            r"(?=\s+(?:quality|hsn|gst|cir)\b|$)"
        ),
        "quality": (
            r"\b(?:quality|style name)\s*[:\-]?\s*"
            r"([A-Za-z0-9][A-Za-z0-9 &/-]*?)"
            r"(?=\s+(?:hsn|gst|quantity|metres)\b|$)"
        ),
        "hsn": r"\bHSN(?:\s*/\s*SAC|\s*CODE)?\s*[:\-]?\s*(\d{4,8})",
        "gst": r"\b(?:I|C|S)?GST\s*[:\-]?\s*(\d+(?:\.\d+)?)\s*%",
        "bill_number": (
            r"\b(?:bill|invoice)\s*(?:no\.?|number|#)?\s*[:\-]?\s*"
            r"([A-Z0-9][A-Z0-9/-]*)"
        ),
        "challan_number": (
            r"\b(?:challan|delivery challan|packing slip)\s*(?:no\.?|number|#)?"
            r"\s*[:\-]?\s*([A-Z0-9][A-Z0-9/-]*)"
        ),
        "invoice_date": (
            r"\b(?:invoice|bill)\s*date\s*[:\-]?\s*"
            r"(\d{1,2}[\/.-]\d{1,2}[\/.-]\d{2,4})"
        ),
        "quantity": r"\b(?:quantity|qty)\s*[:\-]?\s*(\d+(?:\.\d+)?)",
        "metres": r"\b(?:metres?|meters?|mtrs?\.?|mts?)\s*[:\-]?\s*(\d+(?:\.\d+)?)",
        "rate": r"\b(?:rate|rs\.?\/mtr)\s*[:\-]?\s*(?:rs\.?\s*)?(\d+(?:\.\d+)?)",
        "discount": r"\b(?:discount|disc\.?)\s*[:\-]?\s*(\d+(?:\.\d+)?)\s*(?:%|percent)?",
    }
    for field, pattern in patterns.items():
        match = re.search(pattern, text, re.IGNORECASE)
        if not match:
            confidence[field] = 0.0
            continue
        value = match.group(1).strip(" -")
        fields[field] = value
        confidence[field] = 0.78
    return fields


def _find_territory(text: str) -> str | None:
    territories = (
        "Maharashtra",
        "Gujarat",
        "Rajasthan",
        "Delhi",
        "Uttar Pradesh",
        "West Bengal",
        "Tamil Nadu",
        "Telangana",
        "Karnataka",
    )
    return next(
        (t for t in territories if re.search(rf"\b{t}\b", text, re.I)),
        None,
    )


def _find_field(text: str, field_name: str) -> str | None:
    upper = text.upper()
    marker = field_name.upper()
    position = upper.find(marker)
    if position < 0:
        return None
    tail = text[position + len(marker) :].lstrip(" :-")
    return tail.split()[0] if tail else None


def parse_mill_document(
    mill_name: str,
    raw_text: str,
    *,
    document_type: str = "GENERIC",
    brand: str | None = None,
    barcode_raw: str | None = None,
) -> dict[str, Any]:
    return MillOcrParser(
        mill_name=mill_name,
        document_type=document_type,
        brand=brand,
        barcode_raw=barcode_raw,
    ).extract(raw_text)


__all__ = [
    "CLOSED_NEW_SUPPLY_MILLS",
    "MillOcrParser",
    "calculate_jtex_unit_cost",
    "ceil_rupee",
    "normalize_match_key",
    "parse_decimal",
    "parse_mill_document",
    "verify_raymond_q_to_taka_match",
]