import re
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class MillOcrParser:
    mill_name: str

    def extract(self, raw_text: str) -> dict[str, Any]:
        normalized = " ".join(raw_text.split())
        confidence = {}
        fields: dict[str, Any] = {"mill": self.mill_name, "raw_text": normalized}
        fields.update(_extract_common_document_fields(normalized, confidence))
        if self.mill_name == "Raymond":
            fields["supplier_identifier"] = "Modern Creation"
            confidence["supplier_identifier"] = 0.95
            fields["design_number"] = _find_field(normalized, "design")
            confidence["design_number"] = 0.85 if fields["design_number"] else 0.0
            fields["territory"] = _find_territory(normalized)
            confidence["territory"] = 0.90 if fields["territory"] else 0.0
        elif self.mill_name in {"Valiant", "Jtex", "Cadini"}:
            fields["identifier_type"] = "style"
            fields["style"] = _find_field(normalized, "style")
            confidence["style"] = 0.85 if fields["style"] else 0.0
        else:
            fields["identifier_type"] = "design"
            fields["design_number"] = _find_field(normalized, "design")
            confidence["design_number"] = 0.85 if fields["design_number"] else 0.0
        fields["_confidence"] = confidence
        return fields
    
    
def _extract_common_document_fields(text: str, confidence: dict[str, float]) -> dict[str, Any]:
    fields: dict[str, Any] = {}
    patterns = {
        "shade": (
            r"\b(?:shade|colour|color)\s*[:\-]?\s*"
            r"([A-Za-z0-9][A-Za-z0-9 /_-]*?)"
            r"(?=\s+(?:grade|quality|hsn)\b|$)"
        ),
        "grade": (
            r"\bgrade\s*[:\-]?\s*([A-Z0-9][A-Z0-9 /_-]*?)"
            r"(?=\s+(?:quality|hsn|gst)\b|$)"
        ),
        "quality": (
            r"\b(?:quality|style name)\s*[:\-]?\s*"
            r"([A-Za-z0-9][A-Za-z0-9 &/-]*?)"
            r"(?=\s+(?:hsn|gst|quantity|metres)\b|$)"
        ),
        "hsn": r"\bHSN(?:\s*CODE)?\s*[:\-]?\s*(\d{4,8})",
        "gst": r"\bGST\s*[:\-]?\s*(\d+(?:\.\d+)?)\s*%",
        "bill_number": r"\b(?:bill|invoice)\s*(?:no\.?|number|#)?\s*[:\-]?\s*([A-Z0-9][A-Z0-9/-]*)",
        "challan_number": (
            r"\b(?:challan|delivery challan)\s*(?:no\.?|number|#)?"
            r"\s*[:\-]?\s*([A-Z0-9][A-Z0-9/-]*)"
        ),
        "invoice_date": r"\b(?:invoice|bill)\s*date\s*[:\-]?\s*(\d{1,2}[\/.-]\d{1,2}[\/.-]\d{2,4})",
        "quantity": r"\b(?:quantity|qty)\s*[:\-]?\s*(\d+(?:\.\d+)?)",
        "metres": r"\b(?:metres?|meters?|mts?)\s*[:\-]?\s*(\d+(?:\.\d+)?)",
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
    match = next(
        (
            territory
            for territory in territories
            if re.search(rf"\b{territory}\b", text, re.I)
        ),
        None,
    )
    return match


def _find_field(text: str, field_name: str) -> str | None:
    for token in text.replace(",", " ").replace(":", " ").split():
        if token.upper() == field_name.upper():
            continue
    upper = text.upper()
    marker = field_name.upper()
    position = upper.find(marker)
    if position < 0:
        return None
    tail = text[position + len(marker) :].lstrip(" :-")
    return tail.split()[0] if tail else None


def parse_mill_document(mill_name: str, raw_text: str) -> dict[str, Any]:
    return MillOcrParser(mill_name=mill_name).extract(raw_text)
