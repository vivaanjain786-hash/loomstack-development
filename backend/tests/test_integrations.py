import io

from pypdf import PdfWriter

from app.domain.integrations import parse_mill_document
from app.domain.ocr import extract_text_from_document


def test_raymond_parser_preserves_modern_creation_territory():
    parsed = parse_mill_document(
        "Raymond",
        "Modern Creation Design 4821 Maharashtra",
    )
    assert parsed["supplier_identifier"] == "Modern Creation"
    assert parsed["territory"] == "Maharashtra"
    assert parsed["design_number"] == "4821"


def test_valiant_parser_uses_style_identifier():
    parsed = parse_mill_document("Valiant", "Valiant Style VX-42")
    assert parsed["identifier_type"] == "style"
    assert parsed["style"] == "VX-42"


def test_grado_parser_uses_design_identifier():
    parsed = parse_mill_document("Grado", "Grado Design G-900")
    assert parsed["identifier_type"] == "design"
    assert parsed["design_number"] == "G-900"


def test_parser_extracts_bill_challan_quantity_and_tax_fields():
    parsed = parse_mill_document(
        "Valiant",
        "Valiant Style VX-42 Bill No: INV-9001 Challan No CH-77 "
        "Shade: Blue Grade: A Quality: Cotton Silk HSN 521143 GST 5% "
        "Quantity 12 Metres 480 Rate 145 Discount 2%",
    )
    assert parsed["style"] == "VX-42"
    assert parsed["bill_number"] == "INV-9001"
    assert parsed["challan_number"] == "CH-77"
    assert parsed["shade"] == "Blue"
    assert parsed["grade"] == "A"
    assert parsed["quality"] == "Cotton Silk"
    assert parsed["hsn"] == "521143"
    assert parsed["gst"] == "5"
    assert parsed["quantity"] == "12"
    assert parsed["metres"] == "480"
    assert parsed["rate"] == "145"
    assert parsed["discount"] == "2"
    assert parsed["_confidence"]["hsn"] == 0.78


def test_digital_pdf_text_extraction():
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    stream = io.BytesIO()
    writer.write(stream)
    text, confidences, engine, error = extract_text_from_document(
        stream.getvalue(),
        "application/pdf",
        provider="tesseract",
        language="eng",
    )
    assert text == ""
    assert confidences == {}
    assert engine == "pypdf"
    assert error is None


def test_whatsapp_webhook_requires_configured_secret(client):
    response = client.post(
        "/api/v1/webhooks/whatsapp",
        json={"provider_message_id": "wamid.test", "notification_id": "not-used"},
    )
    assert response.status_code == 401


def test_gmail_webhook_requires_configured_secret(client):
    response = client.post(
        "/api/v1/webhooks/gmail",
        json={"provider_message_id": "gmail.test"},
    )
    assert response.status_code == 401
