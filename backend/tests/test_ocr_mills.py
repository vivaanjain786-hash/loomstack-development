from decimal import Decimal

from app.domain.integrations import (
    calculate_jtex_unit_cost,
    ceil_rupee,
    parse_mill_document,
    verify_raymond_q_to_taka_match,
)


def test_raymond_sample_cover_and_q_taka_mismatch():
    sample = parse_mill_document(
        "Raymond",
        "Q.NO. 2YC0312235\nBLACK X WHITE\n100% COTTON\n58 inches\nWHS: Rs. 959/-\nMRP: Rs. 1349/-",
        document_type="SAMPLE_LABEL",
    )
    assert sample["q_prefix_code"] == "2YC"
    assert sample["q_match_number_raw"] == "0312235"
    assert sample["range_colour_text"] == "BLACK X WHITE"
    assert sample["quality_text"] == "100% COTTON"
    assert sample["whs_price_value"] == "959"

    taka = parse_mill_document(
        "Raymond",
        "SB88693009\n1312235-01\n13.60",
        document_type="TAKA_LABEL",
    )
    assert taka["taka_match_number"] == "1312235"
    matched, err = verify_raymond_q_to_taka_match(
        sample["q_match_number_raw"],
        taka["taka_match_number"],
    )
    assert matched is False and err is not None

    cover = parse_mill_document("Raymond", "SHIRTING\n4819", document_type="SAMPLE_BOOK_COVER")
    assert cover["cover_design_number"] == "4819"
    assert cover["sample_procurement_state_hint"] == "NOT_ORDERED"


def test_valiant_taka_and_rate_sheet():
    taka = parse_mill_document(
        "Valiant",
        "LYCRA LEXUS\nDESIGN: 052001\nSHADE: 200\nMTRS.: 10.40\nWIDTH: 147 CMS",
        document_type="TAKA_LABEL",
    )
    assert taka["design_number"] == "052001"
    assert taka["taka_shade_number_raw"] == "200"

    sheet = parse_mill_document(
        "Valiant",
        "14 November 2026\n24 LYCRA CHINOS 198.00\n25 LYCRA CLASS 185.00",
        document_type="RATE_SHEET",
    )
    assert len(sheet["rate_sheet_rows"]) == 2
    assert sheet["rate_sheet_rows"][0]["source_quality_name_normalized"] == "LYCRA CHINOS"
    assert sheet["rate_sheet_rows"][0]["rate_value"] == "198.00"


def test_siyaram_cadini_vs_exotica():
    std = parse_mill_document(
        "Cadini",
        "GLAMOUR CS-00123\nSHADE: 00123\nGRADE: FRESH\n12.80 m\nHSN: 520842\nCIR No.: 50009311",
        brand="CADINI",
    )
    assert std["brand"] == "CADINI"
    assert std["cir_number"] == "50009311"

    exo = parse_mill_document(
        "Cadini",
        "MARQUEE\nSHADE: 108\n9.60 m\nC/R 1141793",
        brand="CADINI EXOTICA",
    )
    assert exo["brand"] == "CADINI EXOTICA"
    assert exo["cr_reference"] == "1141793"


def test_jtex_cost_rule_and_ceiling_rounding():
    cost, base, issues = calculate_jtex_unit_cost("261000")
    assert base == "261"
    assert cost == Decimal("238.62")
    assert issues == []

    rounded, adj = ceil_rupee(Decimal("26840.62"))
    assert rounded == Decimal("26841.00")
    assert adj == Decimal("0.38")