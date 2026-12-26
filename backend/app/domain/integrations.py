from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class MillOcrParser:
    mill_name: str

    def extract(self, raw_text: str) -> dict[str, Any]:
        normalized = " ".join(raw_text.split())
        if self.mill_name == "Raymond":
            return {
                "supplier_identifier": "Modern Creation",
                "design_identifier": _find_field(normalized, "design"),
                "territory": "Maharashtra",
                "raw_text": normalized,
            }
        if self.mill_name in {"Valiant", "Jtex", "Cadini", "Grado"}:
            identifier_key = (
                "style" if self.mill_name in {"Valiant", "Jtex", "Cadini"} else "design"
            )
            return {
                "identifier_type": identifier_key,
                "identifier": _find_field(normalized, identifier_key),
                "raw_text": normalized,
            }
        raise ValueError("Unsupported mill OCR parser.")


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
