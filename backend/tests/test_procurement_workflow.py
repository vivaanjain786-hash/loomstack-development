from app.domain.procurement import (
    discrepancy_flags,
    purchase_validation_error,
    validate_receipt_quantities,
)


def test_raymond_requires_modern_creation_and_design_number():
    values = {
        "mill_name": "Raymond",
        "supplier_name": "Modern Creation",
        "design_number": "4821",
        "design_name": None,
        "design_mill_name": "Raymond",
        "relationship_approved": True,
    }
    assert purchase_validation_error(**values) is None
    assert purchase_validation_error(**{**values, "supplier_name": "Other Dealer"})
    assert purchase_validation_error(**{**values, "design_number": None})


def test_frozen_mills_and_cross_mill_design_are_rejected():
    values = {
        "mill_name": "Jtex",
        "supplier_name": "Dealer",
        "design_number": "J-1",
        "design_name": "J style",
        "design_mill_name": "Jtex",
        "relationship_approved": False,
    }
    assert "prohibited" in purchase_validation_error(**values)
    assert "different mill" in purchase_validation_error(**{**values, "mill_name": "Valiant"})


def test_receipt_quantities_require_counts_and_taka_roll_metre_increments():
    receipt = {
        "physical_taka_count": 2,
        "accepted_taka_count": 1,
        "rejected_taka_count": 1,
        "physical_roll_count": 1,
        "accepted_roll_count": 1,
        "rejected_roll_count": 0,
        "accepted_metres": "4.1",
    }
    assert validate_receipt_quantities(receipt) is None
    assert "4.1" in validate_receipt_quantities({**receipt, "accepted_metres": "4.0"})
    assert "accepted plus rejected" in validate_receipt_quantities(
        {**receipt, "physical_taka_count": 3}
    )


def test_receipt_discrepancies_are_explicit_and_never_marked_as_acceptance():
    flags = discrepancy_flags(
        ordered_takas=4,
        ordered_rolls=1,
        physical_takas=3,
        physical_rolls=2,
        accepted_takas=2,
        accepted_rolls=1,
        rejected_takas=1,
        rejected_rolls=1,
        design_matches=False,
    )
    assert flags == ("SHORTAGE", "EXCESS", "DAMAGED_OR_REJECTED", "INCORRECT_DESIGN")
