"""Exercise public choices and internal calls against the same persisted case."""

from datetime import timedelta
from uuid import uuid4

import pytest

from .conftest import CUSTOMER, DELIVERED_ORDER, LATE_ORDER, identifier
from .test_support import action, connect, create_case, create_conversation, ticket_payload

CUSTOMER_API = f"/api/v1/customers/{CUSTOMER}"


def customer_message(client, conv, text):
    result = client.post(
        f"{CUSTOMER_API}/conversations/{conv['id']}/messages",
        json={"client_message_id": str(uuid4()), "content": text},
    )
    assert result.status_code == 200, result.text
    return result.json()["conversation"]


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


def propose_live(client, reason="payment_fraud", order=None, existing=None):
    conv = (
        existing
        or client.post(
            f"{CUSTOMER_API}/conversations", json={"order_id": str(order) if order else None}
        ).json()
    )
    conv = customer_message(client, conv, "I need help")
    response = client.post(
        "/api/v1/internal/handoffs",
        json={
            "customer_id": str(CUSTOMER),
            "conversation_id": conv["id"],
            "expected_version": conv["version"],
            "source_message_id": conv["messages"][-1]["id"],
            "operation_key": str(uuid4()),
            "reason": reason,
            "summary": "Reported issue",
        },
    )
    return response


def test_item_switch_invalidates_previous_confirmation(support_client):
    offered = propose_live(support_client, "delivered_not_received", DELIVERED_ORDER).json()
    assert offered["confirmation_id"]
    view = support_client.post(
        f"{CUSTOMER_API}/conversations/{offered['id']}/selection",
        json={
            "expected_version": offered["version"],
            "item_id": str(identifier(f"item:{DELIVERED_ORDER}")),
        },
    ).json()["conversation"]
    assert not view["confirmation_id"] and view["mode"] == "ai"
    assert choose(support_client, offered, "confirm").status_code == 409


def choose(client, conv, choice, key=None):
    return client.post(
        f"{CUSTOMER_API}/conversations/{conv['id']}/choice",
        json={
            "choice": choice,
            "request_id": str(key or uuid4()),
            "confirmation_id": conv["confirmation_id"],
            "handoff_id": conv["handoff_id"],
        },
    )


@pytest.mark.parametrize(
    "reason",
    [
        "payment_fraud",
        "account_compromise",
        "unauthorized_order",
        "delivered_not_received",
        "customer_requested",
        "suspected_fraud",
    ],
)
def test_direct_handoff_needs_scoped_choice_and_no_ticket(support_client, reason):
    client = support_client
    order = DELIVERED_ORDER if reason in {"delivered_not_received", "unauthorized_order"} else None
    offered = propose_live(client, reason, order).json()
    assert offered["confirmation_action"] == "handoff" and offered["mode"] == "ai"
    assert offered["confirmation_question"] and not offered["ticket_id"]
    assert (
        choose(client, {**offered, "confirmation_id": str(uuid4())}, "confirm").status_code == 409
    )
    assert not client.get("/api/v1/handoffs").json()["items"]
    key = uuid4()
    queued = choose(client, offered, "confirm", key).json()
    assert queued["mode"] == "waiting_for_human" and queued["ticket_id"] is None
    assert choose(client, offered, "confirm", key).json() == queued
    assert choose(client, offered, "confirm").status_code == 409
    (row,) = client.get("/api/v1/handoffs").json()["items"]
    assert row["id"] == queued["handoff_id"] and row["reason"] == reason
    base = "/api/v1/handoffs/" + row["id"]
    details = client.get(base).json()["conversation"]
    assert details["completed_checks"][0]["check"] == reason
    for name, mode in [("live", "human"), ("updates", "human"), ("end-live", "closed")]:
        payload = {"request_id": str(uuid4())}
        if name == "updates":
            payload["content"] = "How can I help?"
        response = client.post(base + "/" + name, json=payload)
        assert response.status_code == 200, response.text
        assert response.json()["conversation"]["mode"] == mode
        assert client.post(base + "/" + name, json=payload).json() == response.json()
    assert not client.get("/api/v1/handoffs").json()["total"]
    assert not client.get("/api/v1/tickets").json()["total"]


def test_live_order_checks_and_overdue_eligibility(support_client):
    client = support_client
    assert propose_live(client, "delivered_not_received", LATE_ORDER).status_code == 422
    assert propose_live(client, "unauthorized_order").status_code == 422
    case, conv = create_case(client)
    assert propose_live(client, "overdue_ticket", existing=conv).status_code == 409
    offered = propose_live(client, "customer_requested", existing=conv).json()
    assert choose(client, offered, "confirm").json()["ticket_id"] == case["id"]
    assert client.get("/api/v1/tickets").json()["total"] == 1


def test_new_message_supersedes_choice_and_decline_never_queues(support_client):
    pending = propose_live(support_client).json()
    path = f"{CUSTOMER_API}/conversations/{pending['id']}/messages"
    response = support_client.post(
        path,
        json={
            "content": "Show order details",
            "expected_version": pending["version"],
            "client_message_id": str(uuid4()),
        },
    )
    assert (
        response.status_code == 409 and response.json()["detail"]["code"] == "verification_pending"
    )
    assert (
        support_client.get(path.removesuffix("/messages")).json()["confirmation_id"]
        == pending["confirmation_id"]
    )
    customer_message(support_client, pending, "Yes, actually I recognize it")
    assert choose(support_client, pending, "confirm").status_code == 409
    pending = propose_live(support_client).json()
    assert choose(support_client, pending, "decline").json()["confirmation_id"] is None
    assert choose(support_client, pending, "confirm").status_code == 409
    assert not support_client.get("/api/v1/handoffs").json()["total"]


@pytest.mark.parametrize("choice", ["cancel", "keep_waiting", "ticket"])
def test_timeout_is_exclusive_and_retry_safe(support_client, support_clock, choice):
    client = support_client
    queued = choose(client, propose_live(client).json(), "confirm").json()
    assert choose(client, queued, "ticket").status_code == 409
    support_clock[0] += timedelta(seconds=3)
    key = uuid4()
    result = choose(client, queued, choice, key)
    assert result.status_code == 200, result.text
    view = result.json()
    assert choose(client, queued, choice, key).json() == view
    assert bool(view["ticket_id"]) == (choice == "ticket")
    assert bool(view["handoff_id"]) == (choice == "keep_waiting")
    assert client.get("/api/v1/tickets").json()["total"] == int(choice == "ticket")
    if choice == "keep_waiting":
        assert view["wait_expires_at"] > queued["wait_expires_at"]


@pytest.mark.parametrize(
    "issue", ["missing_item", "wrong_product", "damaged_product", "duplicate_payment"]
)
def test_item_and_payment_reports_require_verified_choice(support_client, issue):
    client = support_client
    conv = customer_message(client, create_conversation(client, DELIVERED_ORDER, issue), "Issue")
    payload = {**ticket_payload(conv), "source_message_id": conv["messages"][-1]["id"]}
    if issue != "duplicate_payment":
        payload.update(
            subject_kind="order_item", order_item_id=str(identifier(f"item:{DELIVERED_ORDER}"))
        )
    assert (
        client.post(
            "/api/v1/internal/tickets", json={**payload, "checks_confirmed": True}
        ).status_code
        == 422
    )
    response = client.post("/api/v1/internal/tickets", json=payload)
    assert response.status_code == 200, response.text
    verify = response.json()["conversation"]
    assert verify["confirmation_action"] == "ticket" and not verify["ticket_id"]
    result = choose(client, verify, "confirm")
    assert result.status_code == 200, result.text
    assert result.json()["ticket_id"] and not result.json()["handoff_id"]
    assert not client.get("/api/v1/handoffs").json()["items"]


def test_fraud_cannot_be_opened_as_a_ticket(support_client):
    conv = create_conversation(support_client, DELIVERED_ORDER, "payment_fraud")
    assert (
        support_client.post("/api/v1/internal/tickets", json=ticket_payload(conv)).status_code
        == 422
    )
