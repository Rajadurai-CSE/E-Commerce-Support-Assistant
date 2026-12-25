"""Transactional support behavior. Every transition is explicit and auditable."""

from datetime import UTC, datetime, timedelta
from math import ceil
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

from ecommerce_guardrails import redact_payment, sanitize_value
from fastapi import HTTPException
from sqlalchemy import delete, func, select, text
from sqlalchemy.orm import Session

from support_api import escalation
from support_api.commerce_client import CommerceClient
from support_api.config import Settings
from support_api.models import (
    Agent,
    ChatCleanup,
    Conversation,
    Handoff,
    Message,
    Notification,
    Ticket,
    TicketEvent,
)
from support_api.schemas import (
    AssistantMessage,
    ChatSelection,
    ConversationCreate,
    ConversationView,
    HandoffCreate,
    HandoffView,
    InternalContext,
    MessageView,
    TicketCreate,
    TicketView,
)

DEFAULT_AGENT_ID = uuid5(NAMESPACE_URL, "ecommerce-rag-ai:support:default-agent")


def now() -> datetime:
    return datetime.now(UTC)


def fail(code: str, message: str, status: int = 409) -> None:
    raise HTTPException(status, detail={"code": code, "message": message})


def serialize(session: Session) -> None:
    # A single operator and small demo queue need one short transaction lock, not a broker.
    session.execute(text("SELECT pg_advisory_xact_lock(7812403)"))


def is_general_chat(conv: Conversation) -> bool:
    return (
        conv.mode == "ai"
        and conv.order_id is None
        and conv.ticket_id is None
        and conv.request_state is None
    )


def inactivity_cutoff(settings: Settings) -> datetime:
    return now() - timedelta(hours=settings.general_chat_retention_hours)


def conversation(
    session: Session, settings: Settings, identifier: UUID, customer_id: UUID | None = None
) -> Conversation:
    value = session.get(Conversation, identifier)
    if value is None or (customer_id is not None and value.customer_id != customer_id):
        fail("not_found", "Conversation was not found.", 404)
    # Reads, retries and late model publications cannot revive an expired thread.
    if is_general_chat(value) and (
        value.last_customer_message_at or value.created_at
    ) <= inactivity_cutoff(settings):
        fail("chat_expired", "This general chat expired. Start a new chat.", 410)
    return value


def delete_general_chats(session: Session, identifiers: list[UUID]) -> None:
    """Called under the Support transaction lock after validating the chat scope."""
    if not identifiers:
        return
    # A cancelled queue request can be left behind in a resumed AI chat.
    session.execute(
        delete(Handoff).where(
            Handoff.conversation_id.in_(identifiers),
            Handoff.ticket_id.is_(None),
            Handoff.status == "cancelled",
        )
    )
    session.execute(delete(Message).where(Message.conversation_id.in_(identifiers)))
    session.execute(delete(Conversation).where(Conversation.id.in_(identifiers)))
    session.add_all(ChatCleanup(conversation_id=key) for key in identifiers)
    session.flush()


def expire_general_chats(
    session: Session, settings: Settings, customer_id: UUID | None = None
) -> None:
    """Expire a customer's old chats on access, or a bounded scheduled batch."""
    activity = func.coalesce(Conversation.last_customer_message_at, Conversation.created_at)
    expired = select(Conversation.id).where(
        Conversation.order_id.is_(None),
        Conversation.ticket_id.is_(None),
        Conversation.mode == "ai",
        Conversation.request_state.is_(None),
        activity <= inactivity_cutoff(settings),
    )
    if customer_id is not None:
        expired = expired.where(Conversation.customer_id == customer_id)
    else:
        expired = expired.order_by(activity, Conversation.id).limit(
            settings.general_chat_cleanup_batch_size
        )
    delete_general_chats(session, list(session.scalars(expired)))


def clear_general_chat(
    session: Session, settings: Settings, customer_id: UUID, identifier: UUID, expected_version: int
) -> ConversationView:
    serialize(session)
    value = conversation(session, settings, identifier, customer_id)
    if not is_general_chat(value):
        fail("protected_chat", "Only an AI general chat can be cleared.")
    check_ai(value, expected_version)
    delete_general_chats(session, [identifier])
    # Allocate a fresh LangGraph thread, even if a previous general chat still exists.
    fresh = Conversation(customer_id=customer_id, created_at=now())
    session.add(fresh)
    return conversation_view(session, settings, fresh)


def ticket(session: Session, identifier: UUID, customer_id: UUID | None = None) -> Ticket:
    value = session.get(Ticket, identifier)
    if value is None or (customer_id is not None and value.customer_id != customer_id):
        fail("not_found", "Ticket was not found.", 404)
    return value


def check_ai(value: Conversation, expected_version: int) -> None:
    if value.mode != "ai" or value.version != expected_version:
        fail("stale_conversation", "Conversation state changed. Reload it before responding.")


def append_message(
    session: Session,
    value: Conversation,
    sender: str,
    content: str,
    *,
    client_id: UUID | None = None,
    citations: list | None = None,
    selection: str | None = None,
) -> Message:
    sequence = (
        session.scalar(
            select(func.max(Message.sequence)).where(Message.conversation_id == value.id)
        )
        or 0
    ) + 1
    message = Message(
        conversation_id=value.id,
        sequence=sequence,
        sender_type=sender,
        content=redact_payment(content),
        client_message_id=client_id,
        selection=selection,
        citations=sanitize_value(citations or []),
        agent_id=DEFAULT_AGENT_ID if sender == "agent" else None,
    )
    session.add(message)
    if sender == "customer":
        value.last_customer_message_at = now()
    value.version += 1
    session.flush()
    return message


def event(
    session: Session,
    value: Ticket,
    kind: str,
    summary: str,
    *,
    key: UUID | None = None,
    actor: str = "system",
    details: dict | None = None,
) -> TicketEvent:
    item = TicketEvent(
        ticket_id=value.id,
        event_type=kind,
        summary=redact_payment(summary),
        operation_key=key or uuid4(),
        actor_type=actor,
        actor_agent_id=DEFAULT_AGENT_ID if actor == "agent" else None,
        visibility="customer",
        details=sanitize_value(details or {}),
    )
    session.add(item)
    value.version += 1
    session.flush()
    return item


def notify(
    session: Session,
    value: Ticket | None,
    conv: Conversation,
    kind: str,
    content: str,
    key: str,
    message: Message | None = None,
) -> None:
    if session.scalar(select(Notification.id).where(Notification.dedupe_key == key)):
        return
    sequence = (
        session.scalar(
            select(func.max(Notification.sequence)).where(
                Notification.customer_id == conv.customer_id
            )
        )
        or 0
    ) + 1
    session.add(
        Notification(
            customer_id=conv.customer_id,
            sequence=sequence,
            ticket_id=value.id if value else None,
            conversation_id=conv.id,
            message_id=message.id if message else None,
            type=kind,
            text=redact_payment(content),
            dedupe_key=key,
        )
    )
    session.flush()


def active_handoff(session: Session, conv: Conversation) -> Handoff | None:
    return session.scalar(
        select(Handoff).where(
            Handoff.conversation_id == conv.id, Handoff.status.in_(["queued", "assigned"])
        )
    )


def expire_waiting(session: Session, settings: Settings, conv: Conversation) -> None:
    if conv.mode != "waiting_for_human":
        return
    handoff = active_handoff(session, conv)
    if (
        handoff
        and handoff.status == "queued"
        and handoff.wait_expires_at <= now()
        and handoff.timed_out_at is None
    ):
        handoff.timed_out_at = now()
        if handoff.ticket_id:
            event(
                session,
                ticket(session, handoff.ticket_id),
                "live_wait_expired",
                "Live wait expired. The customer can choose how to continue.",
            )
        conv.mode = "follow_up"
        append_message(
            session,
            conv,
            "system",
            "No agent has joined yet. Keep waiting, switch to a ticket, or cancel live support.",
        )


def conversation_view(
    session: Session, settings: Settings, value: Conversation, *, operator: bool = False
) -> ConversationView:
    expire_waiting(session, settings, value)
    session.flush()
    handoff = active_handoff(session, value)
    case = ticket(session, value.ticket_id, value.customer_id) if value.ticket_id else None
    at = now()
    reason = escalation.eligibility(value, case, at)
    return ConversationView(
        id=value.id,
        customer_id=value.customer_id,
        order_id=value.order_id,
        selected_order_item_id=value.selected_order_item_id,
        general_chat_retention_hours=settings.general_chat_retention_hours
        if is_general_chat(value)
        else None,
        issue_type=value.issue_type,
        ticket_id=value.ticket_id,
        mode=value.mode,
        version=value.version,
        escalation_choice=value.escalation_choice,
        escalation_eligible=bool(reason),
        escalation_reason=reason,
        request_state=value.request_state,
        response_status=escalation.response_status(case, at) if case else None,
        response_due_at=case.response_due_at if case else None,
        handoff_id=handoff.id if handoff else None,
        confirmation_id=(value.pending_action or {}).get("id"),
        confirmation_question=(value.pending_action or {}).get("question"),
        confirmation_action=(value.pending_action or {}).get("action"),
        handoff_summary=handoff.summary if operator and handoff else None,
        completed_checks=handoff.completed_checks if operator and handoff else [],
        can_send_message=value.mode in {"ai", "human"},
        wait_expires_at=handoff.wait_expires_at
        if handoff and value.mode in {"waiting_for_human", "follow_up"}
        else None,
        messages=list(
            session.scalars(
                select(Message)
                .where(Message.conversation_id == value.id)
                .order_by(Message.sequence)
            )
        ),
    )


def latest_conversation(session: Session, value: Ticket) -> Conversation | None:
    # A follow-up in another thread must not hide the customer's queued request.
    active = select(Handoff.conversation_id).where(
        Handoff.ticket_id == value.id, Handoff.status.in_(["queued", "assigned"])
    )
    return session.scalar(
        select(Conversation)
        .where(Conversation.ticket_id == value.id)
        .order_by(
            Conversation.id.in_(active).desc(), Conversation.created_at.desc(), Conversation.id
        )
        .limit(1)
    )


def ticket_view(
    session: Session, settings: Settings, value: Ticket, *, operator: bool = False
) -> TicketView:
    conv = latest_conversation(session, value)
    view = conversation_view(session, settings, conv, operator=operator) if conv else None
    events = select(TicketEvent).where(TicketEvent.ticket_id == value.id)
    if not operator:
        events = events.where(TicketEvent.visibility == "customer")
    session.flush()
    at = now()
    response = escalation.response_status(value, at)
    return TicketView(
        id=value.id,
        ticket_number=value.ticket_number,
        customer_id=value.customer_id,
        order_id=value.order_id,
        issue_type=value.issue_type,
        title=value.title,
        description=value.description,
        status=value.status,
        response_due_at=value.response_due_at,
        response_status=response,
        remaining_minutes=ceil((value.response_due_at - at).total_seconds() / 60)
        if response == "pending" and value.response_due_at
        else None,
        progress_at=value.progress_at,
        progress_summary=value.progress_summary,
        claimed_at=value.claimed_at,
        created_at=value.created_at,
        updated_at=value.updated_at,
        conversation_id=conv.id if conv else None,
        conversation=view,
        commerce_context=value.commerce_context,
        events=list(session.scalars(events.order_by(TicketEvent.created_at, TicketEvent.id))),
    )


def create_conversation(
    session: Session,
    settings: Settings,
    commerce: CommerceClient,
    customer_id: UUID,
    payload: ConversationCreate,
) -> ConversationView:
    serialize(session)
    commerce.get_customer(customer_id)
    if payload.order_id:
        commerce.get_order(customer_id, payload.order_id)
    else:
        expire_general_chats(session, settings, customer_id)
    query = select(Conversation).where(
        Conversation.customer_id == customer_id,
        Conversation.order_id == payload.order_id,
        Conversation.mode != "closed"
        if payload.resume
        else Conversation.mode.in_(["waiting_for_human", "follow_up", "human"]),
    )
    if payload.issue_type:
        query = query.where(Conversation.issue_type == payload.issue_type)
    existing = session.scalar(query.order_by(Conversation.created_at.desc()).limit(1))
    if existing:
        return conversation_view(session, settings, existing)
    value = Conversation(
        customer_id=customer_id,
        created_at=now(),
        order_id=payload.order_id,
        issue_type=payload.issue_type,
        mode="ai",
        escalation_choice="not_offered",
        version=1,
    )
    session.add(value)
    session.flush()
    return conversation_view(session, settings, value)


def customer_message(
    session: Session,
    settings: Settings,
    customer_id: UUID,
    identifier: UUID,
    content: str,
    message_id: UUID,
    *,
    expected_version: int | None = None,
) -> dict:
    content = redact_payment(content)
    serialize(session)
    conv = conversation(session, settings, identifier, customer_id)
    existing = session.scalar(
        select(Message).where(
            Message.conversation_id == identifier, Message.client_message_id == message_id
        )
    )
    if existing:
        if existing.sender_type != "customer" or existing.content != content:
            fail("idempotency_conflict", "This message ID was already used for another message.")
        return {
            "message": MessageView.model_validate(existing),
            "conversation": conversation_view(session, settings, conv),
            "reused": True,
        }
    expire_waiting(session, settings, conv)
    if expected_version is not None:
        check_ai(conv, expected_version)
        if conv.pending_action:
            fail("verification_pending", "Finish the current confirmation first.")
    if conv.mode not in {"ai", "human"}:
        fail(
            "conversation_read_only",
            "This conversation is pending support or closed. Track its status here.",
        )
    # Any new text supersedes a previous choice. Only the scoped UI action can commit it.
    replaced_confirmation = bool(conv.pending_action)
    conv.pending_action = None
    message = append_message(session, conv, "customer", content, client_id=message_id)
    return {
        "replaced_confirmation": replaced_confirmation,
        "message": MessageView.model_validate(message),
        "conversation": conversation_view(session, settings, conv),
        "reused": False,
    }


def select_chat_item(
    session: Session,
    settings: Settings,
    commerce: CommerceClient,
    customer_id: UUID,
    identifier: UUID,
    payload: ChatSelection,
) -> dict:
    """Change the focus within an order. Only a current picker can resume a question."""
    serialize(session)
    conv = conversation(session, settings, identifier, customer_id)
    if not conv.order_id:
        fail("order_required", "Open an order chat first.")
    question = None
    if payload.prompt_id:
        key = uuid5(NAMESPACE_URL, f"continue-question:{payload.prompt_id}")
        existing = session.scalar(
            select(Message).where(
                Message.conversation_id == identifier, Message.client_message_id == key
            )
        )
        if existing:
            if conv.selected_order_item_id != payload.item_id:
                fail("stale_prompt", "The selected item has changed. Please refresh the chat.")
            return {
                "conversation": conversation_view(session, settings, conv),
                "message": MessageView.model_validate(existing),
                "reused": True,
            }
        prompt = session.get(Message, payload.prompt_id)
        if (
            not prompt
            or prompt.sender_type != "assistant"
            or prompt.selection not in {"order", "item"}
        ):
            fail("invalid_prompt", "Please choose from the latest question.")
        source = conversation(session, settings, prompt.conversation_id, customer_id)
        if source.mode != "ai" or source.pending_action or conv.pending_action:
            fail("verification_pending", "Finish the current conversation or confirmation first.")
        if prompt.selection == "order":
            if source.order_id or payload.item_id:
                fail("invalid_prompt", "Choose an order from general chat.")
        elif source.id != conv.id or not payload.item_id:
            fail("invalid_prompt", "Choose an item from this order.")
        recent = list(
            session.scalars(
                select(Message)
                .where(Message.conversation_id == source.id)
                .order_by(Message.sequence.desc())
                .limit(2)
            )
        )
        if len(recent) != 2 or recent[0].id != prompt.id or recent[1].sender_type != "customer":
            fail("stale_prompt", "Please choose from the latest question.")
        question = recent[1].content

    check_ai(conv, payload.expected_version)
    order = commerce.get_order(customer_id, conv.order_id)
    item = next((row for row in order["items"] if row["id"] == str(payload.item_id)), None)
    if payload.item_id and not item:
        fail("invalid_item", "Choose an item on this order.", 422)
    if conv.selected_order_item_id != payload.item_id or question is not None:
        conv.selected_order_item_id = payload.item_id
        conv.pending_action = None
        conv.request_state, conv.human_request_id = None, None
        if not conv.ticket_id:
            conv.issue_type = None
        label = (item.get("title_snapshot") or "Selected item") if item else "Entire order"
        append_message(session, conv, "system", label, selection="scope_changed")
    if question is not None:
        return customer_message(
            session, settings, customer_id, identifier, question, key, expected_version=conv.version
        )
    return {"conversation": conversation_view(session, settings, conv), "message": None}


def current_customer_message(
    session: Session, conv: Conversation, message_id: UUID | None
) -> Message:
    latest = session.scalar(
        select(Message)
        .where(Message.conversation_id == conv.id)
        .order_by(Message.sequence.desc())
        .limit(1)
    )
    if not latest or latest.sender_type != "customer" or latest.id != message_id:
        fail("stale_request", "A current customer message is required.")
    return latest


def update_context(
    session: Session,
    settings: Settings,
    commerce: CommerceClient,
    identifier: UUID,
    payload: InternalContext,
) -> ConversationView:
    serialize(session)
    conv = conversation(session, settings, identifier, payload.customer_id)
    check_ai(conv, payload.expected_version)
    if conv.ticket_id and (
        conv.order_id != payload.order_id or conv.issue_type != payload.issue_type
    ):
        fail("conversation_scope_fixed", "Start a new conversation for another order or issue.")
    if conv.order_id is not None and conv.order_id != payload.order_id:
        fail("conversation_scope_fixed", "Start a new conversation for another order.")
    if payload.order_id:
        commerce.get_order(payload.customer_id, payload.order_id)
    if conv.order_id != payload.order_id or conv.issue_type != payload.issue_type:
        conv.request_state, conv.human_request_id = None, None
    conv.order_id, conv.issue_type = payload.order_id, payload.issue_type
    conv.pending_action = None
    conv.version += 1
    return conversation_view(session, settings, conv)


def assistant_message(
    session: Session, settings: Settings, identifier: UUID, payload: AssistantMessage
) -> ConversationView:
    serialize(session)
    conv = conversation(session, settings, identifier, payload.customer_id)
    existing = session.scalar(
        select(Message).where(
            Message.conversation_id == identifier,
            Message.client_message_id == payload.client_message_id,
        )
    )
    if existing:
        if existing.sender_type != "assistant" or existing.content != payload.content:
            fail("idempotency_conflict", "Assistant message ID was reused for another result.")
        return conversation_view(session, settings, conv)
    check_ai(conv, payload.expected_version)
    append_message(
        session,
        conv,
        "assistant",
        payload.content,
        client_id=payload.client_message_id,
        citations=payload.citations,
        selection=payload.selection,
    )
    return conversation_view(session, settings, conv)


def _deadline(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value.replace("Z", "+00:00")) if value else None


def validate_subject(
    commerce: CommerceClient, payload: TicketCreate, conv: Conversation
) -> tuple[str, dict]:
    if conv.order_id != payload.order_id:
        fail("invalid_scope", "Ticket order must match the conversation order.", 422)
    chosen = {
        "shipment": payload.shipment_id,
        "order_item": payload.order_item_id,
        "refund": payload.refund_id,
    }
    if any(identifier and kind != payload.subject_kind for kind, identifier in chosen.items()):
        fail("invalid_subject", "Supply only the identifier matching the ticket subject.", 422)
    if payload.subject_kind == "general":
        if payload.issue_type in {
            "delivery_delay",
            "refund_delay",
            "missing_item",
            "delivered_not_received",
        }:
            fail("invalid_subject", "This issue requires an owned order.", 422)
        if payload.order_id is not None:
            fail("invalid_subject", "An order-specific ticket requires an order subject.", 422)
        customer = commerce.get_customer(payload.customer_id)
        return f"general:{conv.id}", {
            "customer_name": customer.get("display_name"),
            "fetched_at": now().isoformat(),
        }
    if payload.order_id is None:
        fail("invalid_subject", "An order reference is required.", 422)
    order = commerce.get_order(payload.customer_id, payload.order_id)
    if str(order.get("customer_id")) != str(payload.customer_id):
        fail("invalid_scope", "Order does not belong to this customer.", 404)
    identifier = payload.order_id
    subject = order
    if payload.subject_kind != "order":
        identifier = chosen[payload.subject_kind]
        collection = {"shipment": "shipments", "order_item": "items", "refund": "refunds"}[
            payload.subject_kind
        ]
        subject = next(
            (item for item in order.get(collection, []) if str(item["id"]) == str(identifier)), None
        )
        if identifier is None or subject is None:
            fail("invalid_subject", "Ticket subject was not found in the selected order.", 422)
    if conv.selected_order_item_id and (
        payload.subject_kind != "order" or payload.issue_type in {"delivery_delay", "refund_delay"}
    ):
        selected = str(conv.selected_order_item_id)
        matches = (
            (payload.subject_kind == "order_item" and str(identifier) == selected)
            or (payload.subject_kind == "refund" and str(subject.get("order_item_id")) == selected)
            or (
                payload.subject_kind == "shipment"
                and any(str(row["order_item_id"]) == selected for row in subject.get("items", []))
            )
        )
        if not matches:
            fail("invalid_subject", "Choose a subject for the selected item.", 422)
    if payload.issue_type == "delivery_delay":
        if payload.subject_kind not in {"order", "shipment"}:
            fail("invalid_subject", "Choose the delayed order or shipment.", 422)
        deadline = _deadline(
            subject.get("promised_delivery_at") or order.get("promised_delivery_at")
        )
        if (
            order.get("status") in {"cancelled", "delivered"}
            or subject.get("status") == "delivered"
            or deadline is None
            or deadline >= now()
        ):
            fail("promise_not_missed", "The source does not show a missed delivery promise.", 422)
    if payload.issue_type == "refund_delay":
        if payload.subject_kind not in {"refund", "order"}:
            fail("invalid_subject", "Choose the delayed refund.", 422)
        candidates = [subject] if payload.subject_kind == "refund" else order.get("refunds", [])
        if not any(
            item.get("status") in {"pending", "processing"}
            and _deadline(item.get("promised_by")) is not None
            and _deadline(item["promised_by"]) < now()
            for item in candidates
        ):
            fail(
                "promise_not_missed",
                "The source does not show a missed pending refund promise.",
                422,
            )
    if payload.issue_type in {"missing_item", "wrong_product", "damaged_product"}:
        parcels = [
            row
            for row in order["shipments"]
            if any(str(item["order_item_id"]) == str(identifier) for item in row.get("items", []))
        ]
        if (
            payload.subject_kind != "order_item"
            or not parcels
            or any(row["status"] != "delivered" for row in parcels)
        ):
            fail("invalid_subject", "Choose an item from a delivered parcel.", 422)
    if payload.issue_type == "duplicate_payment" and (
        payload.subject_kind != "order" or order.get("payment_status") != "simulated_paid"
    ):
        fail("invalid_subject", "Select the order with the reported duplicate charge.", 422)
    customer = commerce.get_customer(payload.customer_id)
    return f"{payload.subject_kind}:{identifier}", {
        "customer_name": customer.get("display_name"),
        "customer_id": str(payload.customer_id),
        "order_id": str(payload.order_id),
        "order_number": order.get("order_number"),
        "status": order.get("status"),
        "shipment_id": str(payload.shipment_id) if payload.shipment_id else None,
        "tracking_number": subject.get("tracking_number"),
        "item": subject.get("title_snapshot"),
        "order_item_id": str(payload.order_item_id) if payload.order_item_id else None,
        "refund_id": str(payload.refund_id) if payload.refund_id else None,
        "refund_reference": subject.get("reference"),
        "fetched_at": now().isoformat(),
    }


def _reopen(
    session: Session, settings: Settings, value: Ticket, conv: Conversation, key: UUID
) -> None:
    value.status, value.resolved_at = "open", None
    value.claimed_by_agent_id, value.claimed_at = None, None
    old_deadline = value.response_due_at.isoformat() if value.response_due_at else None
    value.response_due_at = now() + timedelta(hours=settings.ticket_response_hours)
    value.progress_at, value.progress_summary, value.priority_reason = None, None, None
    conv.request_state, conv.human_request_id = None, None
    conv.choice_offered_at, conv.choice_selected_at = None, None
    conv.mode, conv.closed_at, conv.escalation_choice = "ai", None, "not_offered"
    conv.version += 1
    item = event(
        session,
        value,
        "reopened",
        "Customer reopened the same unresolved case.",
        key=key,
        actor="customer",
        details={"previous_response_due_at": old_deadline},
    )
    notify(
        session,
        value,
        conv,
        "ticket_reopened",
        f"{value.ticket_number} was reopened.",
        str(item.id),
    )


def propose(conv: Conversation, payload: TicketCreate | HandoffCreate, question: str) -> None:
    conv.version += 1
    conv.pending_action = {
        "id": str(uuid4()),
        "action": "ticket" if isinstance(payload, TicketCreate) else "handoff",
        "question": question,
        "payload": payload.model_dump(mode="json"),
        "order_id": str(conv.order_id),
    }


def create_ticket(
    session: Session,
    settings: Settings,
    commerce: CommerceClient,
    payload: TicketCreate,
    *,
    verified: bool = False,
    fallback: bool = False,
) -> dict:
    serialize(session)
    conv = conversation(session, settings, payload.conversation_id, payload.customer_id)
    previous = session.scalar(
        select(TicketEvent).where(TicketEvent.operation_key == payload.operation_key)
    )
    if previous:
        value = ticket(session, previous.ticket_id, payload.customer_id)
        if conv.ticket_id != value.id or previous.details.get("action") not in {
            "created",
            "reused",
            "reopened",
        }:
            fail("idempotency_conflict", "Operation key belongs to a different case.")
        return {
            "ticket": ticket_view(session, settings, value),
            "action": previous.details.get("action", "reused"),
            "conversation": conversation_view(session, settings, conv),
        }
    check_ai(conv, payload.expected_version)
    if conv.ticket_id and conv.issue_type != payload.issue_type:
        fail("conversation_scope_fixed", "Start another conversation for a different issue.")
    if session.scalar(select(Handoff.id).where(Handoff.operation_key == payload.operation_key)):
        fail("idempotency_conflict", "Operation key belongs to another support action.")
    if not fallback and payload.issue_type not in {
        "refund_delay",
        "delivery_delay",
        *escalation.TICKET_CHECKS,
    }:
        fail("invalid_route", "Use live assistance for this issue.", 422)
    if not fallback and not payload.order_id:
        fail("invalid_subject", "Select an order first.", 422)
    subject_key, source = validate_subject(commerce, payload, conv)
    question = escalation.TICKET_CHECKS.get(payload.issue_type)
    if question and not verified:
        current_customer_message(session, conv, payload.source_message_id)
        if source.get("item"):
            question = f"{source['item']} — {question}"
        propose(conv, payload, question)
        return {"action": "verify", "conversation": conversation_view(session, settings, conv)}
    conv.pending_action = None
    value = (
        ticket(session, conv.ticket_id, payload.customer_id)
        if conv.ticket_id
        else session.scalar(
            select(Ticket)
            .where(
                Ticket.customer_id == payload.customer_id,
                Ticket.issue_type == payload.issue_type,
                Ticket.subject_key.in_([subject_key, f"order:{payload.order_id}"]),
            )
            .order_by(Ticket.created_at.desc())
            .limit(1)
        )
    )
    if value and value.subject_key not in {subject_key, f"order:{payload.order_id}"}:
        fail("conversation_scope_fixed", "Start another conversation for a different subject.")
    action = "reused"
    if value is None:
        action = "created"
        value = Ticket(
            id=uuid4(),
            ticket_number="SUP-" + uuid4().hex[:12].upper(),
            customer_id=payload.customer_id,
            order_id=payload.order_id,
            issue_type=payload.issue_type,
            subject_kind=payload.subject_kind,
            subject_key=subject_key,
            shipment_id=payload.shipment_id,
            order_item_id=payload.order_item_id,
            refund_id=payload.refund_id,
            title=payload.title,
            description=payload.description,
            status="open",
            response_due_at=now() + timedelta(hours=settings.ticket_response_hours),
            commerce_context=sanitize_value(source),
            version=1,
        )
        session.add(value)
        session.flush()
    conv.ticket_id, conv.issue_type = value.id, payload.issue_type
    conv.version += 1
    if value.status == "resolved":
        action = "reopened"
        _reopen(session, settings, value, conv, payload.operation_key)
        previous = session.scalar(
            select(TicketEvent).where(TicketEvent.operation_key == payload.operation_key)
        )
        previous.details = {**previous.details, "action": action}
    else:
        item = event(
            session,
            value,
            "created" if action == "created" else "customer_follow_up",
            payload.description,
            key=payload.operation_key,
            actor="assistant",
            details={"action": action},
        )
        if action == "created":
            notify(
                session,
                value,
                conv,
                "ticket_created",
                f"Ticket {value.ticket_number} was created.",
                str(item.id),
            )
    if fallback and conv.issue_type in {
        "payment_fraud",
        "suspected_fraud",
        "account_compromise",
        "unauthorized_order",
        "delivered_not_received",
    }:
        value.priority_reason = conv.issue_type
    return {
        "ticket": ticket_view(session, settings, value),
        "action": action,
        "conversation": conversation_view(session, settings, conv),
    }


def request_handoff(
    session: Session,
    settings: Settings,
    commerce: CommerceClient,
    payload: HandoffCreate,
    *,
    from_choice: bool = False,
) -> ConversationView:
    serialize(session)
    conv = conversation(session, settings, payload.conversation_id, payload.customer_id)
    existing = session.scalar(select(Handoff).where(Handoff.operation_key == payload.operation_key))
    if existing:
        if existing.conversation_id != conv.id:
            fail("idempotency_conflict", "Operation key belongs to a different conversation.")
        return conversation_view(session, settings, conv)
    if session.scalar(
        select(TicketEvent.id).where(TicketEvent.operation_key == payload.operation_key)
    ):
        fail("idempotency_conflict", "Operation key belongs to another support action.")
    expire_waiting(session, settings, conv)
    if conv.mode in {"waiting_for_human", "follow_up", "human"}:
        return conversation_view(session, settings, conv)
    check_ai(conv, payload.expected_version)
    linked = ticket(session, conv.ticket_id, conv.customer_id) if conv.ticket_id else None
    reason = payload.reason
    if reason == "overdue_ticket" and (
        not linked or escalation.response_status(linked, now()) != "overdue"
    ):
        fail("escalation_unavailable", "The ticket response is not overdue.")
    question = escalation.LIVE_CHECKS[reason]
    if payload.shipment_id and reason != "delivered_not_received":
        fail("invalid_subject", "This reason does not accept a parcel.", 422)
    if reason in {"delivered_not_received", "unauthorized_order"}:
        if not conv.order_id:
            fail("invalid_subject", "Select an order first.", 422)
        order = commerce.get_order(conv.customer_id, conv.order_id)
        if str(order.get("customer_id")) != str(conv.customer_id):
            fail("invalid_scope", "Wrong order owner.", 404)
        if reason == "delivered_not_received":
            parcels = order["shipments"]
            if conv.selected_order_item_id:
                parcels = [
                    p
                    for p in parcels
                    if any(
                        str(row["order_item_id"]) == str(conv.selected_order_item_id)
                        for row in p.get("items", [])
                    )
                ]
            if payload.shipment_id:
                parcels = [p for p in parcels if str(p["id"]) == str(payload.shipment_id)]
            if len(parcels) != 1 or parcels[0]["status"] != "delivered":
                fail("invalid_subject", "Select a delivered parcel from this order.", 422)
            parcel = parcels[0]
            # Pin even the single-parcel default before the customer sees the question.
            payload = payload.model_copy(update={"shipment_id": UUID(str(parcel["id"]))})
            if parcel.get("tracking_number"):
                question = f"Parcel {parcel['tracking_number']} — {question}"
    if not from_choice:
        current_customer_message(session, conv, payload.source_message_id)
        propose(conv, payload, question)
        return conversation_view(session, settings, conv)
    if linked:
        another = session.scalar(
            select(Handoff).where(
                Handoff.ticket_id == linked.id, Handoff.status.in_(["queued", "assigned"])
            )
        )
        if another:
            return conversation_view(
                session, settings, conversation(session, settings, another.conversation_id)
            )
    else:
        conv.issue_type = reason
    queued_at = now()
    checks = [{"check": reason, "result": "customer_confirmed"}]
    parts = [payload.summary]
    if payload.shipment_id:
        checks[0]["shipment_id"] = str(payload.shipment_id)
        parts.append(parcel.get("tracking_number") or str(payload.shipment_id))
    if linked:
        parts.extend([linked.ticket_number, linked.title, linked.description])
        if linked.progress_summary:
            parts.append(linked.progress_summary)
    conv.pending_action = None
    session.add(
        Handoff(
            conversation_id=conv.id,
            ticket_id=conv.ticket_id,
            reason=reason,
            status="queued",
            summary=redact_payment(" · ".join(dict.fromkeys(parts))),
            completed_checks=checks,
            queued_at=queued_at,
            wait_expires_at=queued_at + timedelta(seconds=settings.live_wait_seconds),
            operation_key=payload.operation_key,
        )
    )
    conv.mode, conv.escalation_choice, conv.choice_selected_at = (
        "waiting_for_human",
        "connect",
        queued_at,
    )
    append_message(
        session,
        conv,
        "system",
        "Your request is queued for live support. You can cancel while waiting.",
        client_id=payload.operation_key,
    )
    if linked:
        event(
            session,
            linked,
            "handoff_requested",
            "Customer requested live support.",
            key=payload.operation_key,
        )
    return conversation_view(session, settings, conv)


def choose(
    session: Session,
    settings: Settings,
    commerce: CommerceClient,
    customer_id: UUID,
    identifier: UUID,
    choice: str,
    key: UUID,
    confirmation_id: UUID | None = None,
    handoff_id: UUID | None = None,
) -> ConversationView:
    serialize(session)
    conv = conversation(session, settings, identifier, customer_id)
    previous = session.scalar(
        select(Message).where(Message.conversation_id == conv.id, Message.client_message_id == key)
    )
    if previous:
        if previous.sender_type != "system":
            fail("idempotency_conflict", "Request ID belongs to another message.")
        return conversation_view(session, settings, conv)
    expire_waiting(session, settings, conv)
    if choice in {"keep_waiting", "ticket", "cancel"}:
        handoff = active_handoff(session, conv)
        if not handoff or handoff.id != handoff_id or handoff.status != "queued":
            fail("invalid_choice", "This live request is no longer waiting.")
        if choice != "cancel" and conv.mode != "follow_up":
            fail("invalid_choice", "The live wait has not expired.")
        if choice == "keep_waiting":
            handoff.timed_out_at = None
            handoff.wait_expires_at = now() + timedelta(seconds=settings.live_wait_seconds)
            conv.mode = "waiting_for_human"
            message = "You chose to keep waiting for live support."
        else:
            handoff.status, handoff.ended_at = "cancelled", now()
            conv.mode, conv.escalation_choice = "ai", "not_offered"
            message = "Live support was cancelled. You can continue chatting here."
            if choice == "ticket":
                if conv.ticket_id:
                    case = ticket(session, conv.ticket_id, customer_id)
                else:
                    # Cancel and convert in one transaction. Roll back both on failure.
                    issue = conv.issue_type or "other"
                    result = create_ticket(
                        session,
                        settings,
                        commerce,
                        TicketCreate(
                            customer_id=customer_id,
                            conversation_id=identifier,
                            order_id=conv.order_id,
                            issue_type=issue,
                            subject_kind="order" if conv.order_id else "general",
                            title=issue.replace("_", " ").capitalize(),
                            description=handoff.summary,
                            operation_key=key,
                            expected_version=conv.version,
                        ),
                        verified=True,
                        fallback=True,
                    )
                    case = result["ticket"]
                message = f"Live waiting ended. Follow up on ticket {case.ticket_number}."
    elif choice in {"confirm", "decline"}:
        pending = conv.pending_action
        if (
            conv.mode != "ai"
            or not pending
            or pending["id"] != str(confirmation_id)
            or pending["order_id"] != str(conv.order_id)
        ):
            fail("stale_request", "This verification is no longer pending.")
        conv.pending_action = None
        if choice == "decline":
            message = "No action was taken. You can continue chatting here."
        else:
            data = {**pending["payload"], "expected_version": conv.version, "operation_key": key}
            if pending["action"] == "handoff":
                return request_handoff(
                    session,
                    settings,
                    commerce,
                    HandoffCreate.model_validate(data),
                    from_choice=True,
                )
            result = create_ticket(
                session, settings, commerce, TicketCreate.model_validate(data), verified=True
            )
            number = result["ticket"].ticket_number
            message = f"Your ticket is {number}. You can track its status here."
    else:
        case = ticket(session, conv.ticket_id, customer_id) if conv.ticket_id else None
        if not escalation.eligibility(conv, case, now()) or conv.pending_action:
            fail("invalid_choice", "Live support is not currently offered.")
        if choice == "connect":
            return request_handoff(
                session,
                settings,
                commerce,
                HandoffCreate(
                    customer_id=customer_id,
                    conversation_id=identifier,
                    reason="customer_requested",
                    summary="Customer selected human support.",
                    operation_key=key,
                    expected_version=conv.version,
                ),
                from_choice=True,
            )
        conv.escalation_choice, conv.choice_selected_at = "wait", now()
        message = "You chose to wait for a ticket update."
    append_message(session, conv, "system", message, client_id=key)
    return conversation_view(session, settings, conv)


def handoff_view(session, settings, handoff: Handoff) -> HandoffView:
    view = HandoffView.model_validate(handoff)
    view.conversation = conversation_view(
        session, settings, conversation(session, settings, handoff.conversation_id), operator=True
    )
    return view


def operator_handoff(session, settings, identifier, action, key, content=None) -> HandoffView:
    serialize(session)
    handoff = session.get(Handoff, identifier)
    if not handoff:
        fail("not_found", "Live request was not found.", 404)
    conv = conversation(session, settings, handoff.conversation_id)
    existing = session.scalar(
        select(Message).where(Message.conversation_id == conv.id, Message.client_message_id == key)
    )
    if existing:
        recorded = session.scalar(
            select(Notification.id).where(
                Notification.dedupe_key == f"live:{handoff.id}:{action}:{key}"
            )
        )
        if not recorded or (action == "updates" and existing.content != content):
            fail("idempotency_conflict", "Request ID belongs to another message.")
        return handoff_view(session, settings, handoff)
    if session.get(Agent, DEFAULT_AGENT_ID) is None:
        fail("operator_not_configured", "Seed the default support operator first.", 503)
    if action == "live":
        if handoff.status != "queued" or conv.mode not in {"waiting_for_human", "follow_up"}:
            fail("invalid_state", "This request is no longer waiting.")
        if session.scalar(select(Handoff.id).where(Handoff.status == "assigned")):
            fail("live_slot_busy", "Finish the active chat first.")
        handoff.status, handoff.assigned_agent_id, handoff.assigned_at = (
            "assigned",
            DEFAULT_AGENT_ID,
            now(),
        )
        conv.mode = "human"
        content = "A support agent has joined. You can send messages now."
    elif handoff.status != "assigned" or conv.mode != "human":
        fail("invalid_state", "Start live chat first.")
    elif action == "end-live":
        handoff.status, handoff.ended_at = "completed", now()
        conv.mode = "ai" if conv.ticket_id else "closed"
        conv.closed_at = None if conv.ticket_id else now()
        content = "The live conversation has ended."
    message = append_message(
        session, conv, "agent" if action == "updates" else "system", content, client_id=key
    )
    case = ticket(session, handoff.ticket_id) if handoff.ticket_id else None
    kind, summary = {
        "live": ("agent_assigned", "A support agent joined your conversation."),
        "updates": ("agent_reply", "Support sent a message in your live chat."),
        "end-live": ("live_session_ended", "Your live conversation ended."),
    }[action]
    if case:
        event(session, case, kind, summary, key=key, actor="agent", details={"action": action})
    notify(session, case, conv, kind, summary, f"live:{handoff.id}:{action}:{key}", message)
    return handoff_view(session, settings, handoff)


def reopen_ticket(
    session: Session, settings: Settings, customer_id: UUID, identifier: UUID, key: UUID
) -> ConversationView:
    serialize(session)
    value = ticket(session, identifier, customer_id)
    conv = latest_conversation(session, value)
    if conv is None:
        fail("not_found", "Ticket conversation was not found.", 404)
    previous = session.scalar(select(TicketEvent).where(TicketEvent.operation_key == key))
    if previous and previous.ticket_id != value.id:
        fail("idempotency_conflict", "Operation key belongs to another ticket.")
    if previous or value.status != "resolved":
        return conversation_view(session, settings, conv)
    _reopen(session, settings, value, conv, key)
    append_message(
        session,
        conv,
        "system",
        "Your existing ticket has been reopened. Tell us what remains unresolved.",
    )
    return conversation_view(session, settings, conv)


def operator_action(
    session: Session,
    settings: Settings,
    identifier: UUID,
    action: str,
    key: UUID,
    content: str | None = None,
    *,
    meaningful: bool = False,
    urgent: bool = False,
) -> TicketView:
    content = redact_payment(content) if content is not None else None
    serialize(session)
    value = ticket(session, identifier)
    previous = session.scalar(select(TicketEvent).where(TicketEvent.operation_key == key))
    if previous:
        if (
            previous.ticket_id != value.id
            or previous.details.get("action") != action
            or previous.details.get("content") != content
            or previous.details.get("meaningful", False) != meaningful
            or previous.details.get("urgent", False) != urgent
        ):
            fail("idempotency_conflict", "Operation key was already used for another action.")
        return ticket_view(session, settings, value, operator=True)
    if value.status == "resolved":
        fail("ticket_resolved", "This ticket is resolved. Reopen it before further actions.")
    if session.get(Agent, DEFAULT_AGENT_ID) is None:
        fail("operator_not_configured", "Seed the default support operator first.", 503)
    conv = latest_conversation(session, value)
    if conv is None:
        fail("not_found", "Ticket conversation was not found.", 404)
    expire_waiting(session, settings, conv)
    value.claimed_by_agent_id = DEFAULT_AGENT_ID
    value.claimed_at = value.claimed_at or now()
    value.status = "in_review"
    kind, summary, notification = (
        "review_started",
        "Support picked up this ticket for review.",
        "ticket_updated",
    )
    message = None
    if action in {"live", "end-live"}:
        # Legacy ticket endpoints share the handoff state machine.
        handoff = active_handoff(session, conv)
        if not handoff:
            fail("consent_required", "Live chat requires a customer request.")
        operator_handoff(session, settings, handoff.id, action, key)
        return ticket_view(session, settings, value, operator=True)
    elif action == "updates":
        if urgent and not value.priority_reason:
            value.priority_reason = "urgent_review"
        if meaningful:
            value.progress_at, value.progress_summary = now(), content
        message = append_message(session, conv, "agent", content)
        kind, summary, notification = "note", "Support posted a public update.", "agent_reply"
    elif action == "resolve":
        value.status, value.resolved_at = "resolved", now()
        for linked in session.scalars(
            select(Conversation).where(Conversation.ticket_id == value.id)
        ):
            linked.mode, linked.closed_at = "closed", now()
            linked.version += 1
        for handoff in session.scalars(
            select(Handoff).where(
                Handoff.ticket_id == value.id, Handoff.status.in_(["queued", "assigned"])
            )
        ):
            handoff.status, handoff.ended_at = (
                ("completed" if handoff.status == "assigned" else "cancelled"),
                now(),
            )
        message = append_message(session, conv, "agent", content)
        kind, summary, notification = "resolved", "Support resolved this ticket.", "ticket_resolved"
    elif action != "claim":
        fail("invalid_action", "Unknown support action.", 422)
    item = event(
        session,
        value,
        kind,
        summary,
        key=key,
        actor="agent",
        details={"action": action, "content": content, "meaningful": meaningful, "urgent": urgent},
    )
    notify(session, value, conv, notification, summary, str(item.id), message)
    return ticket_view(session, settings, value, operator=True)
