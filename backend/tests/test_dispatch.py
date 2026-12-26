from app.domain.dispatch import delivery_status_error, dispatch_quantity_error


def test_partial_taka_roll_and_metre_dispatch_quantities_are_supported():
    assert dispatch_quantity_error(1, 0, 0) is None
    assert dispatch_quantity_error(0, 1, 0) is None
    assert dispatch_quantity_error(0, 0, "2.5") is None


def test_dispatch_rejects_empty_or_negative_quantities():
    assert dispatch_quantity_error(0, 0, 0)
    assert dispatch_quantity_error(-1, 0, 0)
    assert dispatch_quantity_error(0, 0, "NaN")


def test_delivery_status_requires_final_dispatch():
    assert delivery_status_error("DRAFT", "DELIVERED")
    assert delivery_status_error("FINAL", "DELIVERED") is None
    assert delivery_status_error("FINAL", "UNKNOWN")
