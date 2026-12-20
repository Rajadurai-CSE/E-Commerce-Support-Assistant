"""Transactional support behavior. Every transition is explicit and auditable."""

from datetime import UTC, datetime, timedelta
from math import ceil
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

from ecommerce_guardrails import redact_payment, sanitize_value
from fastapi import HTTPException
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from support_api import escalation
from support_api.commerce_client import CommerceClient
from support_api.config import Settings
from support_api.models import (
    Agent,
    Conversation,
    Handoff,
    Message,
    Notification,
    Ticket,
    TicketEvent,
)
from support_api.schemas import (
    AssistantMessage,
    ConversationCreate,
    ConversationView,
    HandoffCreate,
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


def conversation(
    session: Session, identifier: UUID, customer_id: UUID | None = None
) -> Conversation:
    value = session.get(Conversation, identifier)
    if value is None or (customer_id is not None and value.customer_id != customer_id):
        fail("not_found", "Conversation was not found.", 404)
    return value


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
        citations=sanitize_value(citations or []),
        agent_id=DEFAULT_AGENT_ID if sender == "agent" else None,
    )
    session.add(message)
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
    value: Ticket,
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
                Notification.customer_id == value.customer_id
            )
        )
        or 0
    ) + 1
    session.add(
        Notification(
            customer_id=value.customer_id,
            sequence=sequence,
            ticket_id=value.id,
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
        conv.mode = "follow_up"
        message = append_message(
            session,
            conv,
            "system",
            "A live support agent is not available right now. "
            "Your ticket remains queued for follow-up. "
            "We will notify you here when support posts an update.",
        )
        value = ticket(session, handoff.ticket_id)
        item = event(
            session,
            value,
            "live_wait_expired",
            "Live waiting ended; the ticket remains queued.",
            key=uuid5(NAMESPACE_URL, f"support-timeout:{handoff.id}"),
        )
        notify(
            session,
            value,
            conv,
            "ticket_updated",
            "Your request remains queued for support follow-up.",
            str(item.id),
            message,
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
    query = select(Conversation).where(
        Conversation.customer_id == customer_id,
        Conversation.order_id == payload.order_id,
        Conversation.mode.in_(["waiting_for_human", "follow_up", "human"]),
    )
    if payload.issue_type:
        query = query.where(Conversation.issue_type == payload.issue_type)
    existing = session.scalar(query.order_by(Conversation.created_at.desc()).limit(1))
    if existing:
        return conversation_view(session, settings, existing)
    value = Conversation(
        customer_id=customer_id,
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
) -> dict:
    content = redact_payment(content)
    serialize(session)
    conv = conversation(session, identifier, customer_id)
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
    if conv.mode not in {"ai", "human"}:
        fail(
            "conversation_read_only",
            "This conversation is pending support or closed. Track its status here.",
        )
    if conv.mode == "ai" and escalation.declines_connection(content):
        conv.request_state, conv.human_request_id = None, None
        conv.escalation_choice = "not_offered"
    message = append_message(session, conv, "customer", content, client_id=message_id)
    return {
        "message": MessageView.model_validate(message),
        "conversation": conversation_view(session, settings, conv),
        "reused": False,
    }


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
    conv = conversation(session, identifier, payload.customer_id)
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
    if payload.human_request:
        source = current_customer_message(session, conv, payload.source_message_id)
        if conv.human_request_id != source.id:
            state = escalation.request_state(conv, payload.human_request, source.content)
            if state:
                conv.request_state, conv.human_request_id = state, source.id
                if state == "requested":
                    conv.escalation_choice, conv.choice_offered_at = "offered", now()
    conv.version += 1
    return conversation_view(session, settings, conv)


def assistant_message(
    session: Session, settings: Settings, identifier: UUID, payload: AssistantMessage
) -> ConversationView:
    serialize(session)
    conv = conversation(session, identifier, payload.customer_id)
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
    if payload.checks_confirmed:
        delivered = [row for row in order["shipments"] if row["status"] == "delivered"]
        if payload.issue_type == "missing_item":
            if payload.subject_kind != "order_item" or not any(
                str(item["order_item_id"]) == str(identifier)
                for row in delivered
                for item in row.get("items", [])
            ):
                fail("invalid_subject", "Choose an item in a delivered parcel.", 422)
        elif (
            payload.issue_type != "delivered_not_received"
            or payload.subject_kind != "order"
            or not delivered
        ):
            fail("invalid_subject", "A delivered parcel is required.", 422)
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


def create_ticket(
    session: Session, settings: Settings, commerce: CommerceClient, payload: TicketCreate
) -> dict:
    serialize(session)
    conv = conversation(session, payload.conversation_id, payload.customer_id)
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
    subject_key, source = validate_subject(commerce, payload, conv)
    priority = None
    if payload.checks_confirmed or payload.issue_type == "payment_fraud":
        message = current_customer_message(session, conv, payload.source_message_id)
        if payload.issue_type == "payment_fraud":
            if not escalation.fraud_report(message.content):
                fail("unverified_report", "Please describe the suspected payment issue.", 422)
            priority = "payment_fraud"
        elif payload.issue_type in {"missing_item", "delivered_not_received"}:
            if not escalation.confirms_checks(message.content):
                fail("checks_unverified", "Please confirm completion of the checks.", 422)
            priority = payload.issue_type
    if conv.ticket_id and conv.issue_type != payload.issue_type:
        fail("conversation_scope_fixed", "Start another conversation for a different issue.")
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
    if priority:
        value.priority_reason = priority
        # A prior explicit request can carry through the checks for this same issue.
        if conv.request_state == "asked" and payload.checks_confirmed:
            conv.human_request_id = message.id
    elif conv.request_state == "asked":
        conv.request_state = "requested"
        conv.escalation_choice, conv.choice_offered_at = "offered", now()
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
    conv = conversation(session, payload.conversation_id, payload.customer_id)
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
    reason = escalation.eligibility(conv, linked, now())
    if not reason:
        fail("escalation_unavailable", "Human support is not available for this case yet.")
    if not from_choice:
        if reason == "customer_requested" or conv.request_state not in {
            "insisted",
            "requested",
            "asked",
        }:
            fail("consent_required", "The customer must request a connection.")
        current_customer_message(session, conv, conv.human_request_id)
    if conv.ticket_id is None:
        create_ticket(
            session,
            settings,
            commerce,
            TicketCreate(
                customer_id=conv.customer_id,
                conversation_id=conv.id,
                order_id=conv.order_id,
                issue_type="other",
                subject_kind="order" if conv.order_id else "general",
                title="Human support requested",
                description=payload.summary,
                operation_key=uuid5(NAMESPACE_URL, f"handoff-case:{payload.operation_key}"),
                expected_version=conv.version,
            ),
        )
    value = ticket(session, conv.ticket_id)
    another = session.scalar(
        select(Handoff).where(
            Handoff.ticket_id == value.id, Handoff.status.in_(["queued", "assigned"])
        )
    )
    if another and another.conversation_id != conv.id:
        return conversation_view(session, settings, conversation(session, another.conversation_id))
    queued_at = now()
    checks = []
    if value.priority_reason in {"missing_item", "delivered_not_received"}:
        checks = [
            {"check": "brief_delivery_or_missing_item_checks", "result": "customer_confirmed"}
        ]
    context = value.commerce_context
    parts = [value.ticket_number, value.title, value.description]
    for field in (
        "order_number",
        "tracking_number",
        "shipment_id",
        "item",
        "order_item_id",
        "refund_reference",
        "refund_id",
    ):
        if context.get(field):
            parts.append(f"{field.replace('_', ' ')} {context[field]}")
    if value.progress_summary:
        parts.append(value.progress_summary)
    parts.extend([reason.replace("_", " "), payload.summary])
    session.add(
        Handoff(
            conversation_id=conv.id,
            ticket_id=value.id,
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
        "Your request is queued for a support agent. Please wait here; "
        "you can track this ticket while we look for live support.",
    )
    event(
        session,
        value,
        "handoff_requested",
        "Customer requested a human support agent.",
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
) -> ConversationView:
    serialize(session)
    conv = conversation(session, identifier, customer_id)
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
    previous = session.scalar(
        select(Message).where(Message.conversation_id == conv.id, Message.client_message_id == key)
    )
    if previous:
        if previous.sender_type != "system":
            fail("idempotency_conflict", "Request ID belongs to another message.")
        return conversation_view(session, settings, conv)
    if (
        conv.mode != "ai"
        or conv.ticket_id is None
        or not escalation.eligibility(conv, ticket(session, conv.ticket_id, customer_id), now())
    ):
        fail("invalid_choice", "Waiting is available while an AI support case is open.")
    conv.escalation_choice, conv.choice_selected_at = "wait", now()
    conv.request_state, conv.human_request_id = None, None
    append_message(
        session,
        conv,
        "system",
        "You chose to wait for a ticket update. We will notify you here when support posts one.",
        client_id=key,
    )
    return conversation_view(session, settings, conv)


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
    if action == "live":
        busy = session.scalar(
            select(Handoff).where(Handoff.status == "assigned", Handoff.conversation_id != conv.id)
        )
        if busy:
            fail("live_slot_busy", "Finish the active live conversation before starting another.")
        handoff = active_handoff(session, conv)
        if handoff is None or handoff.status != "queued":
            fail("consent_required", "Live chat requires a customer request.")
        handoff.status, handoff.assigned_agent_id, handoff.assigned_at = (
            "assigned",
            DEFAULT_AGENT_ID,
            now(),
        )
        conv.mode, conv.closed_at = "human", None
        message = append_message(
            session,
            conv,
            "system",
            "A support agent has joined this conversation. You can send messages now.",
        )
        kind, summary, notification = (
            "live_started",
            "Support started a live conversation.",
            "agent_assigned",
        )
    elif action == "updates":
        if urgent and not value.priority_reason:
            value.priority_reason = "urgent_review"
        if meaningful:
            value.progress_at, value.progress_summary = now(), content
        message = append_message(session, conv, "agent", content)
        kind, summary, notification = "note", "Support posted a public update.", "agent_reply"
    elif action == "end-live":
        handoff = active_handoff(session, conv)
        if not handoff or handoff.status != "assigned":
            fail("invalid_state", "There is no live conversation to end.")
        handoff.status, handoff.ended_at = "completed", now()
        conv.mode = "follow_up"
        message = append_message(
            session,
            conv,
            "system",
            "Live chat has ended while support investigates. Your ticket stays open; "
            "updates will appear here.",
        )
        kind, summary = "live_session_ended", "Live chat ended; investigation continues."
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
