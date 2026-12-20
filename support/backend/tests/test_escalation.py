"""Exercise public choices and internal calls against the same persisted case."""

from datetime import timedelta
from uuid import uuid4

import pytest

from .conftest import CUSTOMER, DELIVERED_ORDER, identifier
from .test_support import action, connect, create_case, create_conversation, ticket_payload

CUSTOMER_API = f"/api/v1/customers/{CUSTOMER}"


def customer_message(client, conv, text):
    result = client.post(
        f"{CUSTOMER_API}/conversations/{conv['id']}/messages",
        json={"client_message_id": str(uuid4()), "content": text},
    )
    assert result.status_code == 200, result.text
    return result.json()["conversation"]


def request_person(client, conv, text, intent="request"):
    conv = customer_message(client, conv, text)
    result = client.post(
        f"/api/v1/internal/conversations/{conv['id']}/context",
        json={
            "customer_id": str(CUSTOMER),
            "order_id": conv["order_id"],
            "issue_type": conv["issue_type"],
            "expected_version": conv["version"],
            "human_request": intent,
            "source_message_id": conv["messages"][-1]["id"],
        },
    )
    assert result.status_code == 200, result.text
    return result.json()


def internal_connect(client, conv):
    return client.post(
        "/api/v1/internal/handoffs",
        json={
            "customer_id": str(CUSTOMER),
            "conversation_id": conv["id"],
            "expected_version": conv["version"],
            "operation_key": str(uuid4()),
            "reason": "customer_requested",
            "summary": "Request for live assistance.",
        },
    )


def test_deadline_rechecked_and_wait_never_queues(support_client, support_clock):
    client = support_client
    case, conv = create_case(client)
    url = f"{CUSTOMER_API}/conversations/{conv['id']}"
    assert case["remaining_minutes"] == 1440
    assert not conv["escalation_eligible"]
    assert connect(client, conv).status_code == 409
    assert internal_connect(client, conv).status_code == 409
    assert action(client, case, "live").status_code == 409
    support_clock[0] += timedelta(hours=24, seconds=-1)
    assert action(client, case, "claim").json()["response_status"] == "pending"
    receipt = action(client, case, "updates", content="Thank you for getting in touch.").json()
    assert receipt["response_due_at"] == case["response_due_at"]
    assert receipt["remaining_minutes"] == 1
    assert not client.get(url).json()["escalation_eligible"]
    support_clock[0] += timedelta(seconds=1)
    expired = client.get(url).json()
    assert expired["mode"] == "ai" and expired["escalation_reason"] == "response_overdue"
    assert internal_connect(client, expired).status_code == 409
    payload = {"choice": "wait", "request_id": str(uuid4())}
    waiting = client.post(url + "/choice", json=payload).json()
    assert waiting["mode"] == "ai" and waiting["can_send_message"]
    assert client.post(url + "/choice", json=payload).json() == waiting
    assert connect(client, waiting).json()["mode"] == "waiting_for_human"


def test_public_progress_revokes_stale_connect_and_preserves_ai(support_client, support_clock):
    case, conv = create_case(support_client)
    support_clock[0] += timedelta(days=1)
    assert support_client.get(f"{CUSTOMER_API}/conversations/{conv['id']}").json()[
        "escalation_eligible"
    ]
    note = "The carrier has found the package and will rescan it."
    update = action(support_client, case, "updates", content=note, meaningful=True).json()
    assert update["response_status"] == "updated" and update["progress_summary"] == note
    assert update["response_due_at"] == case["response_due_at"]
    assert not update["conversation"]["escalation_eligible"]
    assert connect(support_client, conv).status_code == 409
    again = customer_message(support_client, conv, "Can I ask another question?")
    assert again["mode"] == "ai" and again["messages"][-2]["content"] == note
    assert action(support_client, case, "resolve", resolution="Delivered").status_code == 200
    reopened = support_client.post(
        f"{CUSTOMER_API}/tickets/{case['id']}/reopen", json={"request_id": str(uuid4())}
    ).json()
    assert reopened["response_status"] == "pending" and not reopened["escalation_eligible"]
    assert reopened["response_due_at"] != case["response_due_at"]


def test_urgent_review_offers_but_does_not_connect(support_client):
    case, _ = create_case(support_client)
    reviewed = action(
        support_client, case, "updates", content="We need to review this urgently.", urgent=True
    ).json()
    assert reviewed["conversation"]["escalation_reason"] == "urgent_review"
    assert reviewed["conversation"]["mode"] == "ai"


def test_first_request_and_insistence_are_distinct_and_message_bound(support_client):
    conv = create_conversation(support_client, issue="other")
    invalid = request_person(support_client, conv, "Where is my order?")
    assert not invalid["request_state"]
    first = request_person(support_client, invalid, "I would like a human")
    assert first["request_state"] == "asked" and not first["escalation_eligible"]
    assert internal_connect(support_client, first).status_code == 409
    repeated = request_person(support_client, first, "Connect me now")
    assert repeated["escalation_reason"] == "customer_insisted"
    assert internal_connect(support_client, repeated).json()["mode"] == "waiting_for_human"


def test_refusal_after_ticket_can_skip_hidden_button(support_client):
    case, conv = create_case(support_client)
    refusal = request_person(support_client, conv, "I can't wait any longer", "refuse_wait")
    assert refusal["escalation_reason"] == "customer_insisted"
    result = internal_connect(support_client, refusal).json()
    assert result["ticket_id"] == case["id"] and result["mode"] == "waiting_for_human"


def test_first_request_on_pending_ticket_explains_window_before_connect(support_client):
    _, conv = create_case(support_client)
    first = request_person(support_client, conv, "I want a person")
    assert first["escalation_reason"] == "customer_requested" and first["mode"] == "ai"
    assert internal_connect(support_client, first).status_code == 409
    cancelled = customer_message(support_client, first, "I'll wait")
    assert not cancelled["escalation_eligible"]
    assert connect(support_client, cancelled).status_code == 409


@pytest.mark.parametrize("cancel", [True, False])
def test_explicit_same_case_request_can_be_withdrawn_during_checks(support_client, cancel):
    client = support_client
    conv = create_conversation(client, DELIVERED_ORDER, "delivered_not_received")
    conv = request_person(client, conv, "My package never arrived. I need a human.")
    conv = customer_message(client, conv, "I haven't checked yet")

    def confirm(view):
        return client.post(
            "/api/v1/internal/tickets",
            json={
                **ticket_payload(view),
                "checks_confirmed": True,
                "source_message_id": view["messages"][-1]["id"],
            },
        )

    assert confirm(conv).status_code == 422
    conv = customer_message(client, conv, "Yes, but don't connect me" if cancel else "Yes")
    view = confirm(conv).json()["conversation"]
    assert view["escalation_eligible"]
    assert internal_connect(client, view).status_code == (409 if cancel else 200)


@pytest.mark.parametrize("issue", ["missing_item", "delivered_not_received"])
def test_confirmed_checks_offer_without_consent_and_supply_handoff_context(support_client, issue):
    conv = create_conversation(support_client, DELIVERED_ORDER, issue)
    conv = customer_message(support_client, conv, "Yes, I checked")
    payload = {
        **ticket_payload(conv),
        "checks_confirmed": True,
        "source_message_id": conv["messages"][-1]["id"],
    }
    if issue == "missing_item":
        assert support_client.post("/api/v1/internal/tickets", json=payload).status_code == 422
        payload.update(
            subject_kind="order_item", order_item_id=str(identifier(f"item:{DELIVERED_ORDER}"))
        )
    response = support_client.post("/api/v1/internal/tickets", json=payload)
    assert response.status_code == 200, response.text
    created = response.json()
    view = created["conversation"]
    assert view["escalation_reason"] == issue and view["mode"] == "ai"
    assert internal_connect(support_client, view).status_code == 409
    pending = connect(support_client, view).json()
    assert pending["mode"] == "waiting_for_human" and not pending["handoff_summary"]
    operator = support_client.get(f"/api/v1/tickets/{pending['ticket_id']}").json()["conversation"]
    assert "TEST-ORDER" in operator["handoff_summary"]
    assert operator["completed_checks"][0]["result"] == "customer_confirmed"


def test_payment_concern_requires_an_actual_report(support_client):
    conv = create_conversation(support_client, DELIVERED_ORDER, "payment_fraud")
    for text, expected in [
        ("Where is my order?", 422),
        ("There is an unauthorized charge on my card", 200),
    ]:
        conv = customer_message(support_client, conv, text)
        payload = {**ticket_payload(conv), "source_message_id": conv["messages"][-1]["id"]}
        result = support_client.post("/api/v1/internal/tickets", json=payload)
        assert result.status_code == expected, result.text
    view = result.json()["conversation"]
    assert view["escalation_reason"] == "payment_fraud" and view["mode"] == "ai"
