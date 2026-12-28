from decimal import Decimal

import pytest

from app.domain.ocr_parsers import (
    ReviewStatus,
    calculate_jtex_unit_cost,
    ceil_rupee,
    compute_gbtl_handwritten_settlement,
    parse_jtex_existing_stock_taka,
    parse_raymond_sample_cover,
    parse_raymond_sample_label,
    parse_raymond_taka_label,
    parse_siyaram_taka_label,
    parse_valiant_rate_sheet,
    parse_valiant_taka_label,
    reconcile_siyaram_invoice_and_challan,
    verify_raymond_q_to_taka_match,
)
from app.domain.ocr_service import OcrIngestionError, dispatch_ocr_parse


def test_raymond_sample_and_taka_mismatch_flagged():
    sample = parse_raymond_sample_label(
        "Q.NO. 2YC0312235\nBLACK X WHITE\n100% COTTON\n58 inches\nWHS: Rs. 959/-\nMRP: Rs. 1349/-"
    )
    assert sample.extracted["q_prefix_code"] == "2YC"
    assert sample.extracted["q_match_number_raw"] == "0312235"
    assert sample.extracted["range_colour_text"] == "BLACK X WHITE"
    assert sample.extracted["quality_text"] == "100% COTTON"
    assert sample.extracted["whs_price_value"] == "959"
    assert "mrp" not in sample.extracted  # MRP must not be stored

    taka = parse_raymond_taka_label("SB88693009\n1312235-01\n13.60")
    assert taka.extracted["taka_match_number"] == "1312235"
    assert taka.extracted["barcode_raw"] == "SB88693009"

    matched, issue = verify_raymond_q_to_taka_match(
        sample.extracted["q_match_number_raw"], taka.extracted["taka_match_number"]
    )
    assert matched is False
    assert issue is not None and issue.code == "Q_TAKA_MISMATCH"


def test_raymond_cover_ordering_hint():
    not_ordered = parse_raymond_sample_cover("SHIRTING\n4819")
    assert not_ordered.extracted["cover_design_number"] == "4819"
    assert not_ordered.extracted["sample_procurement_state_hint"] == "NOT_ORDERED"

    ordered_hint = parse_raymond_sample_cover("SHIRTING")
    assert ordered_hint.extracted["cover_number_present"] is False
    assert (
        ordered_hint.extracted["sample_procurement_state_hint"]
        == "ORDERED_HINT_PENDING_VERIFICATION"
    )


def test_valiant_taka_and_rate_sheet():
    taka = parse_valiant_taka_label(
        "LYCRA LEXUS\nDESIGN: 052001\nSHADE: 200\nMTRS.: 10.40\nWIDTH: 147 CMS"
    )
    assert taka.extracted["design_number_raw"] == "052001"
    assert taka.extracted["taka_shade_number_raw"] == "200"
    assert taka.extracted["length_value"] == "10.40"

    sheet = parse_valiant_rate_sheet(
        "14 November 2026\n24 LYCRA CHINOS 198.00\n25 LYCRA CLASS 185.00",
        known_valiant_qualities={"LYCRA CHINOS": "q-1"},
    )
    rows = {r["source_quality_name_normalized"]: r for r in sheet.extracted["rows"]}
    assert rows["LYCRA CHINOS"]["rate_value"] == "198.00"
    assert rows["LYCRA CHINOS"]["match_status"] == "EXACT_MATCH"
    assert rows["LYCRA CLASS"]["match_status"] == "UNMATCHED"


def test_siyaram_cadini_vs_exotica_and_reconciliation():
    std = parse_siyaram_taka_label(
        "GLAMOUR CS-00123\nSHADE: 00123\nGRADE: FRESH\n12.80 m\nHSN: 520842\nCIR No.: 50009311",
        brand="CADINI",
    )
    assert std.extracted["shade_number"] == "00123"
    assert std.extracted["grade"] == "FRESH"
    assert std.extracted["hsn_code"] == "520842"

    exotica = parse_siyaram_taka_label(
        "MARQUEE\nSHADE: 108\n9.60 m\nC/R 1141793",
        brand="CADINI EXOTICA",
    )
    assert exotica.extracted["shade_number"] == "108"
    assert "grade" not in exotica.extracted

    issues = reconcile_siyaram_invoice_and_challan(
        invoice_qty_m=Decimal("92.400"),
        challan_rows=[
            {"shade": "00116", "total_mtrs": "46.2", "batch": "B1"},
            {"shade": "00116", "total_mtrs": "46.2", "batch": "B2"},
        ],
        tax_components={"CGST": Decimal("639.08"), "SGST": Decimal("639.08")},
        displayed_total_tax=Decimal("1278.16"),
        taxable_value=Decimal("25562.46"),
        printed_invoice_total=Decimal("26841.00"),
    )
    assert issues == []


def test_gbtl_grado_settlement_base_mismatch_flagged():
    res = compute_gbtl_handwritten_settlement(
        printed_invoice_gross=Decimal("78321.02"),
        handwritten_starting_base=Decimal("78430.02"),
        steps=[
            {"type": "DISCOUNT", "mode": "AMOUNT", "value": "1135.64", "label": "Scheme discount"},
            {"type": "ADDITION", "mode": "AMOUNT", "value": "427.12", "label": "Insurance"},
            {"type": "DISCOUNT", "mode": "PERCENT", "value": "5", "label": "Less 5%"},
            {"type": "DISCOUNT", "mode": "PERCENT", "value": "2", "label": "Less 2%"},
            {"type": "TAX", "mode": "PERCENT", "value": "5", "label": "GST"},
        ],
        handwritten_final_payable=Decimal("75977.00"),
    )
    assert res.review_status == ReviewStatus.NEEDS_REVIEW
    assert any(i.code == "SETTLEMENT_BASE_MISMATCH" for i in res.issues)
    assert res.extracted["computed_payable"] == "75977.00"


def test_jtex_cost_rule_and_closed_mill_block():
    cost, base, issues = calculate_jtex_unit_cost("261000")
    assert base == "261"
    assert cost == Decimal("238.62")
    assert issues == []

    taka = parse_jtex_existing_stock_taka(
        "481253/02\nDREAM DRIFT-171\nSERIES: 179000\n9.60\nHSN: 520811"
    )
    assert taka.extracted["roll_number"] == "481253/02"
    assert taka.extracted["onboarding_only"] is True

    with pytest.raises(OcrIngestionError):
        dispatch_ocr_parse(
            mill="J-TEX",
            document_type="TAKA_LABEL",
            raw_text="SERIES: 261000",
            context={"workflow_context": "NEW_PROCUREMENT"},
        )


def test_ceiling_rupee_rounding():
    rounded, adj = ceil_rupee(Decimal("26840.62"))
    assert rounded == Decimal("26841.00")
    assert adj == Decimal("0.38")