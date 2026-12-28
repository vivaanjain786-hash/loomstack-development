import re

from app.routes.catalogue import _sanitize_public_specifications


def test_catalogue_blueprints_are_registered(app):
    rules = {rule.rule for rule in app.url_map.iter_rules()}
    assert "/api/v1/public/catalogue/<slug>" in rules
    assert "/api/v1/catalogue/products/publish" in rules
    assert "/api/v1/catalogue/products/<uuid:product_id>/images" in rules
    assert "/api/v1/catalogue/products/<uuid:product_id>/images/<uuid:image_id>" in rules
    assert "/api/v1/catalogue/enquiries/<uuid:enquiry_id>/convert" in rules


def test_catalogue_migration_source_is_reviewable():
    from pathlib import Path

    source = Path("migrations/versions/20261226_08_digital_catalogue.py").read_text()
    assert "catalogue_product" in source
    assert "catalogue_enquiry" in source
    assert "catalogue_quotation" in source
    assert "catalogue_favourite" in source
    assert "FORCE ROW LEVEL SECURITY" in source


def test_public_specifications_strip_internal_cost_and_margin_keys():
    sanitized = _sanitize_public_specifications(
        {
            "composition": "100% Cotton",
            "width_cm": 147,
            "cost": 180,
            "unit_cost": 180,
            "margin": "22%",
            "internal_notes": "Negotiate rate",
            "purchase_rate": 175,
        }
    )
    assert sanitized == {"composition": "100% Cotton", "width_cm": 147}


def test_gstin_format_validation_shape():
    assert re.fullmatch(
        r"[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][1-9A-Z]Z[0-9A-Z]",
        "27ABCDE1234F1Z5",
    )
