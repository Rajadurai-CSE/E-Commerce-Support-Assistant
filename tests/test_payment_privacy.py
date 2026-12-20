"""Real LangChain middleware at storage, provider, logs, and validation boundaries."""

import importlib
import json
from uuid import uuid4

import pytest
from ecommerce_guardrails import redact_payment, sanitize_input, sanitize_value
from fastapi.testclient import TestClient

CARD = "4111 1111 1111 1111"  # Public payment-provider test PAN, never a real payment method.


@pytest.mark.parametrize(
    "text",
    [
        CARD,
        CARD.replace(" ", "-"),
        CARD.replace(" ", ""),
        "４１１１ １１１１ １１１１ １１１１",
        "4111\u200b111111111111",
    ],
)
def test_card_is_redacted_with_real_middleware(text):
    output = redact_payment(text)
    assert "4111" not in output and "REDACTED" in output


@pytest.mark.parametrize(
    "label,value",
    [
        ("card number", "4111111111111112"),
        ("CVV", "123"),
        ("CVC", "456"),
        ("card PIN", "1234"),
        ("payment OTP", "123456"),
    ],
)
def test_contextual_payment_credentials_are_redacted(label, value):
    result = redact_payment(f"{label}: {value}; please help")
    assert value not in result and label in result and "please help" in result


def test_contacts_ip_references_and_masked_cards_are_preserved():
    text = (
        "Mira, mira@example.com, +91 9876543210, 12 Main Road, 10.0.0.1, "
        "ORD-123456, SUP-TEST, card ending 1234, ****-****-****-1234, amount 123.45"
    )
    assert redact_payment(text) == text
    assert redact_payment("There are 123 items and my order is 4567") == (
        "There are 123 items and my order is 4567"
    )


def test_normalization_is_idempotent_and_recursive_payload_is_copied():
    payload = {"history": [{"content": f"\x00Email a@example.com\nCard: {CARD}"}], "count": 2}
    result = sanitize_value(payload)
    assert payload["history"][0]["content"].endswith(CARD)
    assert CARD not in json.dumps(result) and "a@example.com" in json.dumps(result)
    assert sanitize_value(result) == result
    assert sanitize_input("\x00Hello\tthere\n\ufeff") == "Hello\tthere"


def test_support_contracts_redact_before_service_calls():
    from support_api.schemas import (
        AssistantMessage,
        CustomerMessage,
        HandoffCreate,
        TicketCreate,
        Update,
    )

    customer_id, conversation_id = uuid4(), uuid4()
    values = [
        CustomerMessage(content=f"a@example.com {CARD}", client_message_id=uuid4()),
        AssistantMessage(
            content=CARD, client_message_id=uuid4(), customer_id=customer_id, expected_version=1
        ),
        Update(content=CARD, request_id=uuid4()),
        TicketCreate(
            customer_id=customer_id,
            conversation_id=conversation_id,
            issue_type="other",
            subject_kind="general",
            title=CARD,
            description=CARD,
            operation_key=uuid4(),
            expected_version=1,
        ),
        HandoffCreate(
            customer_id=customer_id,
            conversation_id=conversation_id,
            reason="customer_requested",
            summary=CARD,
            operation_key=uuid4(),
            expected_version=1,
        ),
    ]
    assert all(CARD not in value.model_dump_json() for value in values)
    assert "a@example.com" in values[0].content


@pytest.mark.parametrize("package", ["ecommerce_api", "support_api"])
def test_normalized_empty_input_is_rejected(package):
    from pydantic import ValidationError

    schema = importlib.import_module(
        package + (".ai.routes" if package == "ecommerce_api" else ".schemas")
    )
    message_type = schema.MessageCreate if package == "ecommerce_api" else schema.CustomerMessage
    with pytest.raises(ValidationError):
        message_type(content="\x00\ufeff", client_message_id=uuid4())


@pytest.mark.parametrize("package", ["ecommerce_api", "support_api"])
def test_logs_redact_payment_but_keep_email(package, tmp_path):
    settings = importlib.import_module(package + ".config").Settings(environment="test")
    logs = importlib.import_module(package + ".logging_config")
    # Redaction happens before length limits, including when a PAN crosses the cut.
    assert "4111" not in logs.safe_text("x" * 10 + CARD + " a@example.com", settings, 15)
    assert "a@example.com" in logs.safe_text(CARD + " a@example.com", settings)


@pytest.mark.parametrize("package", ["ecommerce_api", "support_api"])
def test_validation_errors_never_echo_rejected_request_payment(package):
    config = importlib.import_module(package + ".config").Settings(environment="test", log_file="")
    app = importlib.import_module(package + ".main").create_app(config)
    get_session = importlib.import_module(package + ".database").get_session
    app.dependency_overrides[get_session] = lambda: None
    path = f"/api/v1/customers/{uuid4()}/conversations/{uuid4()}/messages"
    with TestClient(app) as client:
        response = client.post(path, json={"content": CARD * 800, "client_message_id": "invalid"})
    assert response.status_code == 422
    assert "4111" not in response.text and "input" not in response.text
