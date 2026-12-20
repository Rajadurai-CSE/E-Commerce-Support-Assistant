"""Customer support stays on the storefront's origin; only backends cross the boundary."""

from typing import Annotated, Literal
from urllib.parse import urlencode
from uuid import UUID

from ecommerce_guardrails import redact_payment, sanitize_input
from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import AfterValidator, BaseModel, BeforeValidator, StringConstraints
from sqlalchemy import text

from ecommerce_api.ai.service import process_turn
from ecommerce_api.commerce.service import require_customer
from ecommerce_api.database import DatabaseSession
from ecommerce_api.knowledge.models import PolicyDocument
from ecommerce_api.knowledge.service import search_documents
from ecommerce_api.support_client import SupportClient

router = APIRouter(prefix="/api/v1", tags=["Customer support"])
Content = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=4000),
    BeforeValidator(sanitize_input),
    AfterValidator(redact_payment),
]


class ConversationCreate(BaseModel):
    order_id: UUID | None = None
    issue_type: str | None = None


class MessageCreate(BaseModel):
    content: Content
    client_message_id: UUID


class ChoiceCreate(BaseModel):
    choice: Literal["wait", "connect", "confirm", "decline", "keep_waiting", "ticket", "cancel"]
    confirmation_id: UUID | None = None
    handoff_id: UUID | None = None
    request_id: UUID


class Action(BaseModel):
    request_id: UUID


def client(request: Request) -> SupportClient:
    return request.app.state.support_client


def base(customer_id: UUID) -> str:
    return f"/api/v1/customers/{customer_id}"


@router.post("/customers/{customer_id}/conversations")
def create_conversation(
    customer_id: UUID, payload: ConversationCreate, request: Request, session: DatabaseSession
):
    require_customer(session, customer_id)
    return client(request).request(
        "POST", base(customer_id) + "/conversations", payload.model_dump(mode="json")
    )


@router.get("/customers/{customer_id}/conversations")
def conversations(
    customer_id: UUID,
    request: Request,
    session: DatabaseSession,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
):
    require_customer(session, customer_id)
    return client(request).request(
        "GET", base(customer_id) + "/conversations?" + urlencode({"limit": limit, "offset": offset})
    )


@router.get("/customers/{customer_id}/conversations/{conversation_id}")
def conversation(
    customer_id: UUID, conversation_id: UUID, request: Request, session: DatabaseSession
):
    require_customer(session, customer_id)
    return client(request).conversation(str(customer_id), str(conversation_id))


@router.post("/customers/{customer_id}/conversations/{conversation_id}/messages")
def send_message(
    customer_id: UUID,
    conversation_id: UUID,
    payload: MessageCreate,
    request: Request,
    session: DatabaseSession,
):
    require_customer(session, customer_id)
    # This transaction-scoped lock serializes only this conversation, not the whole application.
    acquired = session.scalar(
        text("SELECT pg_try_advisory_xact_lock(hashtextextended(:key, 0))"),
        {"key": f"ai-turn:{conversation_id}"},
    )
    if not acquired:
        raise HTTPException(
            409,
            detail={
                "code": "turn_in_progress",
                "message": "The assistant is already answering this conversation. Please wait.",
            },
        )
    support = client(request)
    saved = support.request(
        "POST",
        base(customer_id) + f"/conversations/{conversation_id}/messages",
        {**payload.model_dump(mode="json"), "content": redact_payment(payload.content)},
    )
    view = saved["conversation"]
    message = saved["message"]
    already_answered = saved.get("reused") and any(
        row["sequence"] > message["sequence"] and row["sender_type"] != "customer"
        for row in view["messages"]
    )
    if view["mode"] == "ai" and not already_answered:
        view = process_turn(session, support, request.app.state.settings, view, message)
    session.commit()
    return view


@router.post("/customers/{customer_id}/conversations/{conversation_id}/choice")
def choose(
    customer_id: UUID,
    conversation_id: UUID,
    payload: ChoiceCreate,
    request: Request,
    session: DatabaseSession,
):
    require_customer(session, customer_id)
    return client(request).request(
        "POST",
        base(customer_id) + f"/conversations/{conversation_id}/choice",
        payload.model_dump(mode="json"),
    )


@router.get("/customers/{customer_id}/tickets")
def tickets(
    customer_id: UUID,
    request: Request,
    session: DatabaseSession,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
):
    require_customer(session, customer_id)
    return client(request).request(
        "GET", base(customer_id) + "/tickets?" + urlencode({"limit": limit, "offset": offset})
    )


@router.get("/customers/{customer_id}/tickets/{ticket_id}")
def ticket(customer_id: UUID, ticket_id: UUID, request: Request, session: DatabaseSession):
    require_customer(session, customer_id)
    return client(request).request("GET", base(customer_id) + f"/tickets/{ticket_id}")


@router.post("/customers/{customer_id}/tickets/{ticket_id}/reopen")
def reopen(
    customer_id: UUID, ticket_id: UUID, payload: Action, request: Request, session: DatabaseSession
):
    require_customer(session, customer_id)
    return client(request).request(
        "POST", base(customer_id) + f"/tickets/{ticket_id}/reopen", payload.model_dump(mode="json")
    )


@router.get("/customers/{customer_id}/notifications")
def notifications(
    customer_id: UUID,
    request: Request,
    session: DatabaseSession,
    after: Annotated[int, Query(ge=0)] = 0,
):
    require_customer(session, customer_id)
    return client(request).request("GET", base(customer_id) + f"/notifications?after={after}")


@router.post("/customers/{customer_id}/notifications/{notification_id}/read")
def mark_read(customer_id: UUID, notification_id: UUID, request: Request, session: DatabaseSession):
    require_customer(session, customer_id)
    return client(request).request(
        "POST", base(customer_id) + f"/notifications/{notification_id}/read", {}
    )


@router.get("/knowledge/search", tags=["Knowledge evidence"])
def knowledge_search(
    session: DatabaseSession,
    q: Annotated[str, Query(min_length=1, max_length=500)],
    topic: str | None = None,
):
    return {"items": search_documents(session, q, topic=topic)}


@router.get("/knowledge/sources/{document_id}", tags=["Knowledge evidence"])
def source(document_id: UUID, session: DatabaseSession):
    document = session.get(PolicyDocument, document_id)
    if document is None:
        raise HTTPException(
            404, detail={"code": "not_found", "message": "Policy source not found."}
        )
    return {
        "id": str(document.id),
        "title": document.title,
        "version": document.version,
        "content": document.content,
    }
