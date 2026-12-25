"""Support lifecycle checks use the real database and never reset shared schemas."""

from datetime import timedelta
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from support_api.models import Handoff, Message, Notification, Ticket, TicketEvent

from .conftest import (
    CUSTOMER,
    LATE_ORDER,
    ONTIME_ORDER,
    OTHER_CUSTOMER,
    REFUND_ORDER,
    identifier,
)


def create_conversation(client: TestClient, order=LATE_ORDER, issue="delivery_delay") -> dict:
    response = client.post(
        f"/api/v1/customers/{CUSTOMER}/conversations",
        json={"order_id": str(order), "issue_type": issue},
    )
    assert response.status_code == 200, response.text
    return response.json()


def ticket_payload(conv: dict, key=None):
    return {
        "customer_id": str(CUSTOMER),
        "conversation_id": conv["id"],
        "order_id": conv["order_id"],
        "issue_type": conv["issue_type"],
        "subject_kind": "order",
        "title": "Test support case",
        "description": "Fictional issue needs investigation.",
        "operation_key": str(key or uuid4()),
        "expected_version": conv["version"],
    }


def create_case(client: TestClient, order=LATE_ORDER, issue="delivery_delay") -> tuple[dict, dict]:
    conv = create_conversation(client, order, issue)
    response = client.post("/api/v1/internal/tickets", json=ticket_payload(conv))
    assert response.status_code == 200, response.text
    return response.json()["ticket"], response.json()["conversation"]


def connect(client: TestClient, conv: dict, key=None):
    return client.post(
        f"/api/v1/customers/{CUSTOMER}/conversations/{conv['id']}/choice",
        json={"choice": "connect", "request_id": str(key or uuid4())},
    )


def action(client: TestClient, ticket: dict, kind: str, **extra):
    return client.post(
        f"/api/v1/tickets/{ticket['id']}/{kind}", json={"request_id": str(uuid4()), **extra}
    )


def test_customer_messages_are_retry_safe_and_scoped(support_client: TestClient) -> None:
    conv = create_conversation(support_client)
    path = f"/api/v1/customers/{CUSTOMER}/conversations/{conv['id']}/messages"
    payload = {"content": "Where is my order?", "client_message_id": str(uuid4())}
    first = support_client.post(path, json=payload)
    second = support_client.post(path, json=payload)
    assert first.status_code == second.status_code == 200
    assert second.json()["reused"] is True
    assert len(second.json()["conversation"]["messages"]) == 1
    stale = {**payload, "client_message_id": str(uuid4()), "expected_version": conv["version"]}
    assert support_client.post(path, json=stale).status_code == 409
    retry = {**payload, "expected_version": conv["version"]}
    assert support_client.post(path, json=retry).json()["reused"] is True
    assert (
        support_client.post(path, json={**payload, "content": "Different message"}).status_code
        == 409
    )
    assert (
        support_client.get(
            f"/api/v1/customers/{OTHER_CUSTOMER}/conversations/{conv['id']}"
        ).status_code
        == 404
    )


def test_order_and_item_pickers_resume_only_the_saved_question(support_client):
    client = support_client
    root = f"/api/v1/customers/{CUSTOMER}/conversations"
    general = client.post(root, json={"resume": True}).json()
    question = "Where is my shirt?"
    saved = client.post(
        f"{root}/{general['id']}/messages",
        json={
            "client_message_id": str(uuid4()),
            "content": question,
        },
    ).json()["conversation"]

    def prompt(view, kind):
        response = client.post(
            f"/api/v1/internal/conversations/{view['id']}/assistant",
            json={
                "customer_id": str(CUSTOMER),
                "client_message_id": str(uuid4()),
                "expected_version": view["version"],
                "content": "Choose one.",
                "selection": kind,
            },
        )
        assert response.status_code == 200
        return response.json()

    general = prompt(saved, "order")
    order = create_conversation(client)
    target = f"{root}/{order['id']}"
    selection = {
        "expected_version": order["version"],
        "item_id": None,
        "prompt_id": general["messages"][-1]["id"],
    }
    first = client.post(target + "/selection", json=selection)
    assert first.status_code == 200, first.text
    assert first.json()["message"]["content"] == question
    replay = client.post(target + "/selection", json=selection).json()
    assert replay["reused"] and replay["message"]["id"] == first.json()["message"]["id"]
    assert client.post(root, json={"resume": True}).json() == general
    view = prompt(replay["conversation"], "item")
    item = str(identifier(f"item:{LATE_ORDER}"))
    payload = {
        "expected_version": view["version"],
        "item_id": item,
        "prompt_id": view["messages"][-1]["id"],
    }
    invalid = {**payload, "item_id": str(identifier(f"item:{ONTIME_ORDER}"))}
    assert client.post(target + "/selection", json=invalid).status_code == 422
    selected = client.post(target + "/selection", json=payload).json()
    assert selected["message"]["content"] == question
    view = client.post(root, json={"resume": True, "order_id": order["order_id"]}).json()
    assert view["id"] == order["id"] and view["selected_order_item_id"] == item
    assert view["messages"][-2]["selection"] == "scope_changed"
    assert view["messages"][-1]["sender_type"] == "customer"
    clear = {"item_id": None, "expected_version": view["version"]}
    cleared = client.post(target + "/selection", json=clear).json()
    assert cleared["message"] is None
    assert cleared["conversation"]["selected_order_item_id"] is None
    assert client.post(target + "/selection", json=clear).status_code == 409


def test_selection_rejects_stale_foreign_and_fabricated_questions(support_client):
    client = support_client
    root = f"/api/v1/customers/{CUSTOMER}/conversations"
    dest = create_conversation(client)
    target = f"{root}/{dest['id']}/selection"
    data = {"expected_version": dest["version"], "item_id": None}
    assert client.post(target, json={**data, "content": "Injected text"}).status_code == 422
    for customer in (OTHER_CUSTOMER, CUSTOMER):
        source = client.post(f"/api/v1/customers/{customer}/conversations", json={}).json()
        path = f"/api/v1/customers/{customer}/conversations/{source['id']}/messages"
        saved = client.post(
            path, json={"client_message_id": str(uuid4()), "content": "Help"}
        ).json()
        picker = client.post(
            f"/api/v1/internal/conversations/{source['id']}/assistant",
            json={
                "customer_id": str(customer),
                "client_message_id": str(uuid4()),
                "content": "Choose",
                "expected_version": saved["conversation"]["version"],
                "selection": "order",
            },
        ).json()
        client.post(path, json={"client_message_id": str(uuid4()), "content": "Another question"})
        out = client.post(target, json={**data, "prompt_id": picker["messages"][-1]["id"]})
        assert out.status_code == (404 if customer == OTHER_CUSTOMER else 409)
    assert not client.get(f"{root}/{dest['id']}").json()["messages"]


def test_payment_redaction_persists_and_retries_with_contacts_preserved(
    support_client: TestClient, support_session: Session
) -> None:
    conv = create_conversation(support_client)
    message_path = f"/api/v1/customers/{CUSTOMER}/conversations/{conv['id']}/messages"
    raw = "Email customer@example.com; card 4111111111111111; CVV: 123"
    payload = {"content": raw, "client_message_id": str(uuid4())}
    first = support_client.post(message_path, json=payload)
    second = support_client.post(message_path, json=payload)
    assert first.status_code == second.status_code == 200
    assert second.json()["reused"] is True
    persisted = support_session.scalar(
        select(Message).where(Message.client_message_id == payload["client_message_id"])
    )
    assert "4111" not in persisted.content and "123" not in persisted.content
    assert "customer@example.com" in persisted.content

    current = second.json()["conversation"]
    created = support_client.post(
        "/api/v1/internal/tickets",
        json={
            **ticket_payload(current),
            "title": raw,
            "description": raw,
        },
    )
    assert created.status_code == 200
    case_id = created.json()["ticket"]["id"]
    update_payload = {"request_id": str(uuid4()), "content": raw}
    for _ in range(2):
        update = support_client.post(f"/api/v1/tickets/{case_id}/updates", json=update_payload)
        assert update.status_code == 200
    saved = support_session.get(Ticket, UUID(case_id))
    assert (
        "4111" not in saved.title + saved.description
        and "customer@example.com" in saved.description
    )
    events = support_session.scalars(
        select(TicketEvent).where(TicketEvent.ticket_id == case_id)
    ).all()
    assert all("4111" not in str(row.details) + row.summary for row in events)


def test_ticket_creation_replay_and_subject_dedup(
    support_client: TestClient, support_session: Session
) -> None:
    conv = create_conversation(support_client)
    payload = ticket_payload(conv)
    first = support_client.post("/api/v1/internal/tickets", json=payload).json()
    replay = support_client.post("/api/v1/internal/tickets", json=payload).json()
    assert first["action"] == replay["action"] == "created"
    assert first["ticket"]["id"] == replay["ticket"]["id"]
    current = first["conversation"]
    reused = support_client.post("/api/v1/internal/tickets", json=ticket_payload(current)).json()
    assert reused["action"] == "reused"
    assert (
        support_session.scalar(
            select(func.count()).select_from(Ticket).where(Ticket.customer_id == CUSTOMER)
        )
        == 1
    )
    assert (
        support_client.get(
            f"/api/v1/customers/{OTHER_CUSTOMER}/tickets/{first['ticket']['id']}"
        ).status_code
        == 404
    )


def test_source_deadline_and_subject_are_validated(support_client: TestClient) -> None:
    conv = create_conversation(support_client, ONTIME_ORDER)
    assert (
        support_client.post("/api/v1/internal/tickets", json=ticket_payload(conv)).status_code
        == 422
    )
    invalid = {**ticket_payload(conv), "subject_kind": "shipment", "shipment_id": str(uuid4())}
    assert support_client.post("/api/v1/internal/tickets", json=invalid).status_code == 422


def test_context_cannot_force_an_offer_and_is_versioned(support_client: TestClient) -> None:
    conv = create_conversation(support_client)
    payload = {
        "customer_id": str(CUSTOMER),
        "order_id": conv["order_id"],
        "issue_type": "delivery_delay",
        "expected_version": conv["version"],
        "escalation_choice": "offered",
    }
    response = support_client.post(
        f"/api/v1/internal/conversations/{conv['id']}/context", json=payload
    )
    assert response.status_code == 422
    del payload["escalation_choice"]
    response = support_client.post(
        f"/api/v1/internal/conversations/{conv['id']}/context", json=payload
    )
    assert response.status_code == 200
    assert not response.json()["escalation_eligible"]
    assert (
        support_client.post(
            f"/api/v1/internal/conversations/{conv['id']}/context", json=payload
        ).status_code
        == 409
    )


def test_waiting_blocks_spam_and_retries_do_not_reset_timer(
    support_client: TestClient, support_session: Session, support_clock
) -> None:
    _, conv = create_case(support_client)
    key = uuid4()
    support_clock[0] += timedelta(hours=24)
    pending = connect(support_client, conv, key).json()
    again = connect(support_client, pending, key).json()
    assert pending["mode"] == "waiting_for_human" and pending["can_send_message"] is False
    assert pending["wait_expires_at"] == again["wait_expires_at"]
    assert (
        support_client.post(
            f"/api/v1/customers/{CUSTOMER}/conversations/{conv['id']}/messages",
            json={"content": "Still waiting", "client_message_id": str(uuid4())},
        ).status_code
        == 409
    )
    assert (
        support_session.scalar(
            select(func.count())
            .select_from(Handoff)
            .where(Handoff.conversation_id == identifier("unused"))
        )
        == 0
    )
    assert len(again["messages"]) == len(pending["messages"])
    duplicate = create_conversation(support_client)
    assert duplicate["id"] == conv["id"] and duplicate["can_send_message"] is False


def test_timeout_is_persisted_once_and_keeps_case(
    support_client: TestClient, support_clock
) -> None:
    case, conv = create_case(support_client)
    support_clock[0] += timedelta(hours=24)
    pending = connect(support_client, conv).json()
    support_clock[0] += timedelta(seconds=3)
    url = f"/api/v1/customers/{CUSTOMER}/conversations/{conv['id']}"
    first = support_client.get(url).json()
    second = support_client.get(url).json()
    assert first["mode"] == "follow_up" and first["can_send_message"] is False
    assert first["ticket_id"] == case["id"]
    assert first["wait_expires_at"] == pending["wait_expires_at"]
    assert len(first["messages"]) == len(second["messages"])
    updates = support_client.get(f"/api/v1/customers/{CUSTOMER}/tickets/{case['id']}").json()[
        "events"
    ]
    assert sum(item["event_type"] == "live_wait_expired" for item in updates) == 1


def test_manual_review_is_not_a_live_assignment(support_client: TestClient, support_clock) -> None:
    case, conv = create_case(support_client)
    support_clock[0] += timedelta(hours=24)
    connect(support_client, conv)
    response = action(support_client, case, "claim")
    assert response.status_code == 200
    assert response.json()["status"] == "in_review"
    assert response.json()["conversation"]["mode"] == "waiting_for_human"


def test_human_chat_and_stale_ai_rejection(support_client: TestClient, support_clock) -> None:
    case, conv = create_case(support_client)
    support_clock[0] += timedelta(hours=24)
    pending = connect(support_client, conv).json()
    live = action(support_client, case, "live")
    assert live.status_code == 200 and live.json()["conversation"]["can_send_message"] is True
    stale = support_client.post(
        f"/api/v1/internal/conversations/{conv['id']}/assistant",
        json={
            "customer_id": str(CUSTOMER),
            "content": "Late AI answer",
            "citations": [],
            "client_message_id": str(uuid4()),
            "expected_version": pending["version"],
        },
    )
    assert stale.status_code == 409
    sent = support_client.post(
        f"/api/v1/customers/{CUSTOMER}/conversations/{conv['id']}/messages",
        json={"content": "Hello agent", "client_message_id": str(uuid4())},
    )
    assert sent.status_code == 200 and sent.json()["conversation"]["mode"] == "human"
    replied = action(support_client, case, "updates", content="I am looking into this now.")
    assert replied.status_code == 200
    assert replied.json()["conversation"]["messages"][-1]["sender_type"] == "agent"


def test_only_one_live_conversation_and_release(support_client: TestClient, support_clock) -> None:
    first, conv1 = create_case(support_client)
    second, conv2 = create_case(support_client, REFUND_ORDER, "refund_delay")
    support_clock[0] += timedelta(hours=24)
    connect(support_client, conv1)
    connect(support_client, conv2)
    assert action(support_client, first, "live").status_code == 200
    assert action(support_client, second, "live").status_code == 409
    assert action(support_client, first, "end-live").status_code == 200
    assert action(support_client, second, "live").status_code == 200


def test_async_updates_resolution_and_same_ticket_reopen(
    support_client: TestClient, support_clock
) -> None:
    case, conv = create_case(support_client)
    support_clock[0] += timedelta(hours=24)
    connect(support_client, conv)
    assert (
        action(support_client, case, "updates", content="Investigation is continuing.").status_code
        == 200
    )
    resolved = action(
        support_client,
        case,
        "resolve",
        resolution="The fictional issue has been reviewed and resolved.",
    )
    assert resolved.status_code == 200 and resolved.json()["status"] == "resolved"
    assert resolved.json()["conversation"]["mode"] == "closed"
    notifications = support_client.get(f"/api/v1/customers/{CUSTOMER}/notifications").json()
    assert any(item["type"] == "agent_reply" for item in notifications["items"])
    assert any(item["type"] == "ticket_resolved" for item in notifications["items"])
    reopened = support_client.post(
        f"/api/v1/customers/{CUSTOMER}/tickets/{case['id']}/reopen",
        json={"request_id": str(uuid4())},
    )
    assert reopened.status_code == 200 and reopened.json()["ticket_id"] == case["id"]
    assert reopened.json()["mode"] == "ai"
    assert len(reopened.json()["messages"]) > len(conv["messages"])


def test_active_ticket_reopen_does_not_unlock_pending_chat(
    support_client: TestClient, support_clock
) -> None:
    case, conv = create_case(support_client)
    support_clock[0] += timedelta(hours=24)
    connect(support_client, conv)
    response = support_client.post(
        f"/api/v1/customers/{CUSTOMER}/tickets/{case['id']}/reopen",
        json={"request_id": str(uuid4())},
    )
    assert response.status_code == 200
    assert (
        response.json()["mode"] == "waiting_for_human"
        and response.json()["can_send_message"] is False
    )


def test_operator_update_replay_creates_one_message(
    support_client: TestClient, support_session: Session
) -> None:
    case, _ = create_case(support_client)
    payload = {"request_id": str(uuid4()), "content": "Only one public update."}
    path = f"/api/v1/tickets/{case['id']}/updates"
    first = support_client.post(path, json=payload)
    second = support_client.post(path, json=payload)
    assert first.status_code == second.status_code == 200
    assert (
        support_session.scalar(
            select(func.count()).select_from(Message).where(Message.content == payload["content"])
        )
        == 1
    )
    assert (
        support_client.post(path, json={**payload, "content": "Different update"}).status_code
        == 409
    )


def test_notification_recipient_scope_and_internal_event_filter(
    support_client: TestClient, support_session: Session
) -> None:
    case, _ = create_case(support_client)
    notification = support_session.scalar(
        select(Notification).where(Notification.customer_id == CUSTOMER)
    )
    assert (
        support_client.post(
            f"/api/v1/customers/{OTHER_CUSTOMER}/notifications/{notification.id}/read"
        ).status_code
        == 404
    )
    assert (
        support_client.post(
            f"/api/v1/customers/{CUSTOMER}/notifications/{notification.id}/read"
        ).status_code
        == 200
    )
    support_session.add(
        TicketEvent(
            ticket_id=case["id"],
            event_type="note",
            actor_type="system",
            visibility="internal",
            summary="Private test note",
            details={},
            operation_key=uuid4(),
        )
    )
    support_session.flush()
    customer = support_client.get(f"/api/v1/customers/{CUSTOMER}/tickets/{case['id']}").json()
    operator = support_client.get(f"/api/v1/tickets/{case['id']}").json()
    assert all(item["summary"] != "Private test note" for item in customer["events"])
    assert any(item["summary"] == "Private test note" for item in operator["events"])
