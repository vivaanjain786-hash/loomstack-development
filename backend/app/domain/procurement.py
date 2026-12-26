from __future__ import annotations

from decimal import Decimal
from typing import Any

TAKA_METRES = Decimal("1.6")
ROLL_METRES = Decimal("2.5")
FROZEN_MILLS = frozenset({"Cadini", "Jtex"})
CANONICAL_MILLS = frozenset({"Valiant", "Cadini", "Jtex", "Raymond", "Grado"})


def purchase_validation_error(
    *,
    mill_name: str,
    supplier_name: str,
    design_number: str | None,
    design_name: str | None,
    design_mill_name: str,
    relationship_approved: bool,
) -> str | None:
    if mill_name not in CANONICAL_MILLS:
        return "Unknown canonical mill"
    if mill_name in FROZEN_MILLS:
        return "New Cadini/Jtex procurement is prohibited"
    if design_mill_name != mill_name:
        return "Fabric design belongs to a different mill"
    if mill_name in {"Raymond", "Grado"} and not design_number:
        return f"{mill_name} purchases require the canonical design number"
    if mill_name in {"Valiant", "Jtex", "Cadini"} and not (design_name or design_number):
        return f"{mill_name} purchases require a design/style identifier"
    if mill_name == "Raymond" and (
        supplier_name.strip().casefold() != "modern creation" or not relationship_approved
    ):
        return "Raymond purchases must use the approved Modern Creation relationship"
    return None


def validate_receipt_quantities(line: dict[str, Any]) -> str | None:
    count_fields = (
        "physical_taka_count",
        "physical_roll_count",
        "accepted_taka_count",
        "accepted_roll_count",
        "rejected_taka_count",
        "rejected_roll_count",
    )
    counts: dict[str, int] = {}
    for field in count_fields:
        value = line.get(field, 0)
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            return f"{field} must be a non-negative integer"
        counts[field] = value
    if counts["physical_taka_count"] != (
        counts["accepted_taka_count"] + counts["rejected_taka_count"]
    ):
        return "Physical taka count must equal accepted plus rejected takas"
    if counts["physical_roll_count"] != (
        counts["accepted_roll_count"] + counts["rejected_roll_count"]
    ):
        return "Physical roll count must equal accepted plus rejected rolls"
    accepted_metres = line.get("accepted_metres")
    if accepted_metres is not None:
        try:
            accepted = Decimal(str(accepted_metres))
        except Exception:
            return "accepted_metres must be numeric"
        expected = (
            Decimal(counts["accepted_taka_count"]) * TAKA_METRES
            + Decimal(counts["accepted_roll_count"]) * ROLL_METRES
        )
        if not accepted.is_finite() or accepted < 0 or accepted != expected:
            return f"accepted_metres must match the 1.6m taka and 2.5m roll increments ({expected})"
    return None


def validate_purchase_quantity(line: dict[str, Any]) -> str | None:
    for field in ("requested_taka_count", "requested_roll_count"):
        value = line.get(field, 0)
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            return f"{field} must be a non-negative integer"
    metres = line.get("requested_metres")
    if metres is not None:
        try:
            parsed_metres = Decimal(str(metres))
            if not parsed_metres.is_finite() or parsed_metres <= 0:
                return "requested_metres must be positive"
        except Exception:
            return "requested_metres must be numeric"
    if not metres and not line.get("requested_taka_count") and not line.get("requested_roll_count"):
        return "A positive metres, taka or roll quantity is required"
    if line.get("unit_code", "TAKA") not in {"TAKA", "ROLL", "METRE"}:
        return "unit_code must be TAKA, ROLL or METRE"
    return None


def discrepancy_flags(
    *,
    ordered_takas: int,
    ordered_rolls: int,
    physical_takas: int,
    physical_rolls: int,
    accepted_takas: int,
    accepted_rolls: int,
    rejected_takas: int,
    rejected_rolls: int,
    design_matches: bool,
) -> tuple[str, ...]:
    flags = []
    if physical_takas < ordered_takas or physical_rolls < ordered_rolls:
        flags.append("SHORTAGE")
    if physical_takas > ordered_takas or physical_rolls > ordered_rolls:
        flags.append("EXCESS")
    if rejected_takas or rejected_rolls:
        flags.append("DAMAGED_OR_REJECTED")
    if not design_matches:
        flags.append("INCORRECT_DESIGN")
    if accepted_takas + accepted_rolls == 0 and (physical_takas + physical_rolls):
        flags.append("NOT_ACCEPTED")
    return tuple(flags)
