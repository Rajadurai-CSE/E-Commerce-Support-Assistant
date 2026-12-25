"""Public operator routes, scoped customer views and validated internal actions."""

from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Body, Depends, Query, Request
from sqlalchemy import delete, func, select

from support_api import service
from support_api.commerce_client import Commerce
from support_api.config import Settings
from support_api.database import DatabaseSession
from support_api.models import ChatCleanup, Conversation, Handoff, Notification, Ticket
from support_api.schemas import (
    Action,
    AssistantMessage,
    ChatSelection,
    Choice,
    ClearChat,
    ConversationCreate,
    ConversationView,
    CustomerTurn,
    HandoffCreate,
    HandoffView,
    InternalContext,
    NotificationView,
    Page,
    Resolution,
    TicketCreate,
    TicketView,
    Update,
)

router = APIRouter(prefix="/api/v1")
Limit = Annotated[int, Query(ge=1, le=100)]
Offset = Annotated[int, Query(ge=0)]


def get_settings(request: Request) -> Settings:
    return request.app.state.settings


Configuration = Annotated[Settings, Depends(get_settings)]


@router.post(
    "/customers/{customer_id}/conversations",
    response_model=ConversationView,
    tags=["Customer conversations"],
)
def create_conversation(
    customer_id: UUID,
    payload: ConversationCreate,
    session: DatabaseSession,
    settings: Configuration,
    commerce: Commerce,
):
    return service.create_conversation(session, settings, commerce, customer_id, payload)


@router.get(
    "/customers/{customer_id}/conversations",
    response_model=Page[ConversationView],
    tags=["Customer conversations"],
)
def conversations(
    customer_id: UUID,
    session: DatabaseSession,
    settings: Configuration,
    limit: Limit = 20,
    offset: Offset = 0,
):
    service.serialize(session)
    service.expire_general_chats(session, settings, customer_id)
    query = (
        select(Conversation)
        .where(Conversation.customer_id == customer_id)
        .order_by(Conversation.created_at.desc(), Conversation.id)
    )
    total = session.scalar(select(func.count()).select_from(query.order_by(None).subquery())) or 0
    items = [
        service.conversation_view(session, settings, conv)
        for conv in session.scalars(query.limit(limit).offset(offset))
    ]
    return Page[ConversationView](items=items, total=total, limit=limit, offset=offset)


@router.get(
    "/customers/{customer_id}/conversations/{identifier}",
    response_model=ConversationView,
    tags=["Customer conversations"],
)
def customer_conversation(
    customer_id: UUID, identifier: UUID, session: DatabaseSession, settings: Configuration
):
    service.serialize(session)
    return service.conversation_view(
        session, settings, service.conversation(session, settings, identifier, customer_id)
    )


@router.post(
    "/customers/{customer_id}/conversations/{identifier}/clear",
    response_model=ConversationView,
    tags=["Customer conversations"],
)
def clear_chat(
    customer_id: UUID,
    identifier: UUID,
    payload: ClearChat,
    session: DatabaseSession,
    settings: Configuration,
):
    return service.clear_general_chat(
        session, settings, customer_id, identifier, payload.expected_version
    )


@router.post("/internal/general-chat-cleanup", tags=["Internal AI actions"])
def pending_cleanup(session: DatabaseSession, settings: Configuration) -> list[UUID]:
    service.serialize(session)
    service.expire_general_chats(session, settings)
    return list(
        session.scalars(
            select(ChatCleanup.conversation_id)
            .order_by(ChatCleanup.queued_at, ChatCleanup.conversation_id)
            .limit(settings.general_chat_cleanup_batch_size)
        )
    )


@router.post("/internal/general-chat-cleanup/complete", tags=["Internal AI actions"])
def acknowledge_cleanup(
    completed: Annotated[list[UUID], Body(embed=True)], session: DatabaseSession
) -> None:
    session.execute(delete(ChatCleanup).where(ChatCleanup.conversation_id.in_(completed)))


@router.post(
    "/customers/{customer_id}/conversations/{identifier}/messages", tags=["Customer conversations"]
)
def customer_message(
    customer_id: UUID,
    identifier: UUID,
    payload: CustomerTurn,
    session: DatabaseSession,
    settings: Configuration,
):
    return service.customer_message(
        session,
        settings,
        customer_id,
        identifier,
        payload.content,
        payload.client_message_id,
        expected_version=payload.expected_version,
    )


@router.post(
    "/customers/{customer_id}/conversations/{identifier}/selection", tags=["Customer conversations"]
)
def select_chat_item(
    customer_id: UUID,
    identifier: UUID,
    payload: ChatSelection,
    session: DatabaseSession,
    settings: Configuration,
    commerce: Commerce,
):
    return service.select_chat_item(session, settings, commerce, customer_id, identifier, payload)


@router.post(
    "/customers/{customer_id}/conversations/{identifier}/choice",
    response_model=ConversationView,
    tags=["Customer conversations"],
)
def choice(
    customer_id: UUID,
    identifier: UUID,
    payload: Choice,
    session: DatabaseSession,
    settings: Configuration,
    commerce: Commerce,
):
    return service.choose(
        session,
        settings,
        commerce,
        customer_id,
        identifier,
        payload.choice,
        payload.request_id,
        payload.confirmation_id,
        payload.handoff_id,
    )


@router.post(
    "/internal/conversations/{identifier}/context",
    response_model=ConversationView,
    tags=["Internal AI actions"],
)
def context(
    identifier: UUID,
    payload: InternalContext,
    session: DatabaseSession,
    settings: Configuration,
    commerce: Commerce,
):
    return service.update_context(session, settings, commerce, identifier, payload)


@router.post(
    "/internal/conversations/{identifier}/assistant",
    response_model=ConversationView,
    tags=["Internal AI actions"],
)
def assistant(
    identifier: UUID, payload: AssistantMessage, session: DatabaseSession, settings: Configuration
):
    return service.assistant_message(session, settings, identifier, payload)


@router.post("/internal/tickets", tags=["Internal AI actions"])
def create_ticket(
    payload: TicketCreate, session: DatabaseSession, settings: Configuration, commerce: Commerce
):
    return service.create_ticket(session, settings, commerce, payload)


@router.post("/internal/handoffs", response_model=ConversationView, tags=["Internal AI actions"])
def handoff(
    payload: HandoffCreate, session: DatabaseSession, settings: Configuration, commerce: Commerce
):
    return service.request_handoff(session, settings, commerce, payload)


def list_tickets(session, settings, customer_id, status, limit, offset):
    service.serialize(session)
    query = select(Ticket).order_by(Ticket.created_at.desc(), Ticket.id)
    if customer_id is not None:
        query = query.where(Ticket.customer_id == customer_id)
    if status:
        query = query.where(Ticket.status == status)
    total = session.scalar(select(func.count()).select_from(query.order_by(None).subquery())) or 0
    return Page[TicketView](
        items=[
            service.ticket_view(session, settings, value, operator=customer_id is None)
            for value in session.scalars(query.limit(limit).offset(offset))
        ],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get(
    "/customers/{customer_id}/tickets", response_model=Page[TicketView], tags=["Customer tickets"]
)
def customer_tickets(
    customer_id: UUID,
    session: DatabaseSession,
    settings: Configuration,
    limit: Limit = 20,
    offset: Offset = 0,
):
    return list_tickets(session, settings, customer_id, None, limit, offset)


@router.get(
    "/customers/{customer_id}/tickets/{identifier}",
    response_model=TicketView,
    tags=["Customer tickets"],
)
def customer_ticket(
    customer_id: UUID, identifier: UUID, session: DatabaseSession, settings: Configuration
):
    service.serialize(session)
    return service.ticket_view(session, settings, service.ticket(session, identifier, customer_id))


@router.post(
    "/customers/{customer_id}/tickets/{identifier}/reopen",
    response_model=ConversationView,
    tags=["Customer tickets"],
)
def reopen(
    customer_id: UUID,
    identifier: UUID,
    payload: Action,
    session: DatabaseSession,
    settings: Configuration,
):
    return service.reopen_ticket(session, settings, customer_id, identifier, payload.request_id)


@router.get("/customers/{customer_id}/notifications", tags=["Customer notifications"])
def notifications(
    customer_id: UUID,
    session: DatabaseSession,
    settings: Configuration,
    after: Annotated[int, Query(ge=0)] = 0,
):
    service.serialize(session)
    # Applying pending expiry here makes a closed chat widget's next notification poll truthful.
    for conv in session.scalars(
        select(Conversation).where(
            Conversation.customer_id == customer_id, Conversation.mode == "waiting_for_human"
        )
    ):
        service.expire_waiting(session, settings, conv)
    items = list(
        session.scalars(
            select(Notification)
            .where(Notification.customer_id == customer_id, Notification.sequence > after)
            .order_by(Notification.sequence)
            .limit(100)
        )
    )
    return {
        "items": [NotificationView.model_validate(item) for item in items],
        "next_cursor": items[-1].sequence if items else after,
    }


@router.post(
    "/customers/{customer_id}/notifications/{identifier}/read",
    response_model=NotificationView,
    tags=["Customer notifications"],
)
def read_notification(customer_id: UUID, identifier: UUID, session: DatabaseSession):
    service.serialize(session)
    item = session.get(Notification, identifier)
    if item is None or item.customer_id != customer_id:
        service.fail("not_found", "Notification was not found.", 404)
    item.read_at = item.read_at or service.now()
    session.flush()
    return item


@router.get("/handoffs", response_model=Page[HandoffView], tags=["Operator workspace"])
def list_handoffs(session: DatabaseSession, limit: Limit = 100, offset: Offset = 0):
    active = Handoff.status.in_(["queued", "assigned"])
    query = select(Handoff).where(active).order_by(Handoff.status, Handoff.queued_at)
    total = session.scalar(select(func.count()).select_from(Handoff).where(active))
    return Page[HandoffView](
        items=list(session.scalars(query.limit(limit).offset(offset))),
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/handoffs/{identifier}", response_model=HandoffView, tags=["Operator workspace"])
def get_handoff(identifier: UUID, session: DatabaseSession, settings: Configuration):
    service.serialize(session)
    handoff = session.get(Handoff, identifier)
    if not handoff:
        service.fail("not_found", "Live request was not found.", 404)
    return service.handoff_view(session, settings, handoff)


@router.post("/handoffs/{identifier}/updates", tags=["Operator workspace"])
def reply_live(
    identifier: UUID, payload: Update, session: DatabaseSession, settings: Configuration
):
    return service.operator_handoff(
        session, settings, identifier, "updates", payload.request_id, payload.content
    )


@router.post("/handoffs/{identifier}/{action}", tags=["Operator workspace"])
def manage_live(
    identifier: UUID,
    action: Literal["live", "end-live"],
    payload: Action,
    session: DatabaseSession,
    settings: Configuration,
):
    return service.operator_handoff(session, settings, identifier, action, payload.request_id)


@router.get("/tickets", response_model=Page[TicketView], tags=["Operator workspace"])
def operator_tickets(
    session: DatabaseSession,
    settings: Configuration,
    status: Literal["open", "in_review", "resolved"] | None = None,
    limit: Limit = 20,
    offset: Offset = 0,
):
    return list_tickets(session, settings, None, status, limit, offset)


@router.get("/tickets/{identifier}", response_model=TicketView, tags=["Operator workspace"])
def operator_ticket(identifier: UUID, session: DatabaseSession, settings: Configuration):
    service.serialize(session)
    return service.ticket_view(
        session, settings, service.ticket(session, identifier), operator=True
    )


@router.get(
    "/conversations/{identifier}", response_model=ConversationView, tags=["Operator workspace"]
)
def operator_conversation(identifier: UUID, session: DatabaseSession, settings: Configuration):
    service.serialize(session)
    return service.conversation_view(
        session, settings, service.conversation(session, settings, identifier)
    )


@router.post("/tickets/{identifier}/claim", response_model=TicketView, tags=["Operator workspace"])
def claim(identifier: UUID, payload: Action, session: DatabaseSession, settings: Configuration):
    return service.operator_action(session, settings, identifier, "claim", payload.request_id)


@router.post("/tickets/{identifier}/live", response_model=TicketView, tags=["Operator workspace"])
def start_live(
    identifier: UUID, payload: Action, session: DatabaseSession, settings: Configuration
):
    return service.operator_action(session, settings, identifier, "live", payload.request_id)


@router.post(
    "/tickets/{identifier}/updates", response_model=TicketView, tags=["Operator workspace"]
)
def post_update(
    identifier: UUID, payload: Update, session: DatabaseSession, settings: Configuration
):
    return service.operator_action(
        session,
        settings,
        identifier,
        "updates",
        payload.request_id,
        payload.content,
        meaningful=payload.meaningful,
        urgent=payload.urgent,
    )


@router.post(
    "/tickets/{identifier}/end-live", response_model=TicketView, tags=["Operator workspace"]
)
def end_live(identifier: UUID, payload: Action, session: DatabaseSession, settings: Configuration):
    return service.operator_action(session, settings, identifier, "end-live", payload.request_id)


@router.post(
    "/tickets/{identifier}/resolve", response_model=TicketView, tags=["Operator workspace"]
)
def resolve(
    identifier: UUID, payload: Resolution, session: DatabaseSession, settings: Configuration
):
    return service.operator_action(
        session, settings, identifier, "resolve", payload.request_id, payload.resolution
    )
