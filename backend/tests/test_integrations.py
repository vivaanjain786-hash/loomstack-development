from app.domain.integrations import parse_mill_document


def test_raymond_parser_preserves_modern_creation_territory():
    parsed = parse_mill_document(
        "Raymond",
        "Modern Creation Design 4821 Maharashtra",
    )
    assert parsed["supplier_identifier"] == "Modern Creation"
    assert parsed["territory"] == "Maharashtra"
    assert parsed["design_identifier"] == "4821"


def test_valiant_parser_uses_style_identifier():
    parsed = parse_mill_document("Valiant", "Valiant Style VX-42")
    assert parsed["identifier_type"] == "style"
    assert parsed["identifier"] == "VX-42"


def test_grado_parser_uses_design_identifier():
    parsed = parse_mill_document("Grado", "Grado Design G-900")
    assert parsed["identifier_type"] == "design"
    assert parsed["identifier"] == "G-900"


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
