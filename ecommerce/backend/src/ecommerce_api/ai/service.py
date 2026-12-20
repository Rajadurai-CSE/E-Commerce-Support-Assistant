"""One request-owned AI turn with retry-safe publication and durable execution traces."""

import logging
from datetime import UTC, datetime
from time import perf_counter
from uuid import NAMESPACE_URL, UUID, uuid5

from ecommerce_guardrails import redact_payment, sanitize_value
from sqlalchemy import select
from sqlalchemy.orm import Session

from ecommerce_api.ai.checkpoints import checkpoint_store
from ecommerce_api.ai.guardrails import BLOCKED, UNAVAILABLE, GuardUnavailable
from ecommerce_api.ai.memory import prepare_memory, refresh_case
from ecommerce_api.ai.model import ChatModel, ModelUnavailable
from ecommerce_api.ai.models import AiRun
from ecommerce_api.ai.security import REDIRECT, SecurityClassifier
from ecommerce_api.ai.tools import AssistantTools
from ecommerce_api.ai.workflow import AssistantWorkflow
from ecommerce_api.config import Settings
from ecommerce_api.support_client import SupportClient, SupportError

logger = logging.getLogger(__name__)
WORKFLOW_VERSION = "phase5-v1"


def _accepted_history(session: Session, conversation: dict, message: dict) -> list[dict]:
    """A rejected or unchecked message in the support transcript cannot re-enter memory."""
    prior = [row for row in conversation["messages"] if row["sequence"] < message["sequence"]]
    accepted = set()
    if any(row["sender_type"] == "customer" for row in prior):
        accepted = {
            str(identifier)
            for identifier in session.scalars(
                select(AiRun.input_message_id).where(
                    AiRun.conversation_id == UUID(conversation["id"]),
                    AiRun.workflow_version == WORKFLOW_VERSION,
                    AiRun.status == "completed",
                    AiRun.error_code.is_(None),
                )
            )
        }
    return [
        {
            "id": row["id"],
            "sequence": row["sequence"],
            "role": row["sender_type"],
            "content": row["content"],
        }
        for row in prior
        if row["sender_type"] != "customer" or str(row["id"]) in accepted
    ]


def process_turn(
    session: Session,
    support: SupportClient,
    settings: Settings,
    conversation: dict,
    message: dict,
    *,
    model: ChatModel | None = None,
) -> dict:
    """Caller owns the per-conversation database lock and commits this run's transaction."""
    previous = session.scalar(select(AiRun).where(AiRun.input_message_id == UUID(message["id"])))
    if previous is not None:
        return support.conversation(str(conversation["customer_id"]), str(conversation["id"]))
    started = perf_counter()
    log_fields = {"conversation_id": str(conversation["id"]), "message_id": str(message["id"])}
    chat_model = model or ChatModel(settings)
    security = SecurityClassifier(settings)
    tools = AssistantTools(session, support, conversation, message["id"], settings=settings)
    run = AiRun(
        conversation_id=UUID(conversation["id"]),
        input_message_id=UUID(message["id"]),
        expected_conversation_version=conversation["version"],
        provider="google",
        model_id=settings.llm_model,
        workflow_version=WORKFLOW_VERSION,
        status="running",
        started_at=datetime.now(UTC),
        tool_steps=[],
    )
    session.add(run)
    session.flush()
    log_fields["run_id"] = str(run.id)
    logger.info("ai.turn_started", extra={"fields": log_fields})
    try:
        text = redact_payment(message["content"])
        history = _accepted_history(session, conversation, message)
        verdict = security.classify(text, history)
        log_fields.update(verdict.model_dump())
        logger.info(
            "ai.input_screened",
            extra={"fields": {**log_fields, "blocked": verdict.decision == "BLOCK"}},
        )
        if verdict.decision == "ALLOW":
            result = _run_workflow(
                settings, tools, chat_model, conversation, text, history, message
            )
        elif verdict.decision == "BLOCK":
            result = {"answer": BLOCKED, "citations": []}
            run.error_code = "security_blocked"
        elif verdict.decision == "OFF_TOPIC":
            result = {"answer": REDIRECT, "citations": []}
            run.error_code = "security_off_topic"
        else:
            raise GuardUnavailable("security_invalid_output")
        if not result.get("handed_off"):
            answer = redact_payment(
                result.get("answer") or "I don't know based on the available information."
            )
            tools.conversation = support.assistant(
                str(conversation["id"]),
                {
                    "customer_id": tools.customer_id,
                    "content": answer,
                    "citations": sanitize_value(result.get("citations", [])),
                    "client_message_id": str(
                        uuid5(NAMESPACE_URL, f"assistant-reply:{message['id']}")
                    ),
                    "expected_version": tools.conversation["version"],
                },
            )
        run.status = "completed"
    except GuardUnavailable as exc:
        # Stop on a failed input or enabled tool-output check.
        run.status = "failed"
        run.error_code = str(exc)
        logger.warning(
            "guardrail.unavailable", extra={"fields": {**log_fields, "error_code": str(exc)}}
        )
        try:
            current = support.conversation(tools.customer_id, str(conversation["id"]))
            tools.conversation = current
            if current["mode"] == "ai" and current["version"] == run.expected_conversation_version:
                tools.conversation = support.assistant(
                    str(conversation["id"]),
                    {
                        "customer_id": tools.customer_id,
                        "content": UNAVAILABLE,
                        "citations": [],
                        "client_message_id": str(
                            uuid5(NAMESPACE_URL, f"assistant-reply:{message['id']}")
                        ),
                        "expected_version": tools.conversation["version"],
                    },
                )
            else:
                run.status, run.error_code = "superseded", "conversation_changed"
        except SupportError as recovery_error:
            if recovery_error.status_code != 409:
                raise
            run.status, run.error_code = "superseded", "conversation_changed"
            tools.conversation = support.conversation(tools.customer_id, str(conversation["id"]))
    except ModelUnavailable as exc:
        logger.warning(
            "ai.model_fallback",
            extra={
                "fields": {
                    **log_fields,
                    "error_code": exc.code,
                }
            },
        )
        run.status = "failed"
        run.error_code = exc.code
        try:
            current = support.conversation(tools.customer_id, str(conversation["id"]))
            tools.conversation = current
            if current["mode"] == "ai":
                message_text = (
                    "The AI service's usage limit has been reached. Your message is saved. "
                    "You can try again later."
                    if exc.code == "model_rate_limited"
                    else "I couldn't reach the AI service to verify an answer right now. "
                    "Your message is saved. Please try again later."
                )
                tools.conversation = support.assistant(
                    str(conversation["id"]),
                    {
                        "customer_id": tools.customer_id,
                        "content": message_text,
                        "citations": [],
                        "client_message_id": str(
                            uuid5(NAMESPACE_URL, f"assistant-reply:{message['id']}")
                        ),
                        "expected_version": tools.conversation["version"],
                    },
                )
            else:
                run.status = "superseded"
                run.error_code = "conversation_changed"
        except SupportError as recovery_error:
            if recovery_error.status_code != 409:
                raise
            run.status = "superseded"
            run.error_code = "conversation_changed"
            tools.conversation = support.conversation(tools.customer_id, str(conversation["id"]))
    except SupportError as exc:
        if exc.status_code != 409:
            raise
        # Assignment/customer state changed while the model ran: publish no late AI reply.
        run.status = "superseded"
        run.error_code = "conversation_changed"
        tools.conversation = support.conversation(tools.customer_id, str(conversation["id"]))
    run.tool_steps = tools.steps
    run.finished_at = datetime.now(UTC)
    run.input_tokens = chat_model.usage["input_tokens"] + security.usage["input_tokens"]
    run.output_tokens = chat_model.usage["output_tokens"] + security.usage["output_tokens"]
    assistant_messages = [
        row
        for row in tools.conversation.get("messages", [])
        if row["sender_type"] == "assistant" and row["sequence"] > message["sequence"]
    ]
    if assistant_messages and run.status in {"completed", "failed"}:
        run.output_message_id = UUID(assistant_messages[-1]["id"])
        logger.info(
            "ai.reply_published",
            extra={
                "fields": {
                    **log_fields,
                    "output_message_id": str(run.output_message_id),
                    "citation_count": len(assistant_messages[-1].get("citations", [])),
                    "status": run.status,
                }
            },
        )
    session.flush()
    logger.log(
        logging.WARNING if run.status != "completed" or run.error_code else logging.INFO,
        "ai.turn_completed",
        extra={
            "fields": {
                **log_fields,
                "run_id": str(run.id),
                "status": run.status,
                "error_code": run.error_code,
                "tools": [step.get("tool") for step in tools.steps],
                "input_tokens": run.input_tokens,
                "output_tokens": run.output_tokens,
                "duration_ms": round((perf_counter() - started) * 1000, 2),
            }
        },
    )
    return tools.conversation


def _run_workflow(settings, tools, model, conversation, text, history, message):
    workflow = AssistantWorkflow(
        tools,
        model,
        max_rounds=settings.agent_max_rounds,
        max_tool_calls=settings.agent_max_tool_calls,
    )
    with checkpoint_store(settings) as store:
        graph = workflow.graph(store)
        config = {
            "configurable": {"thread_id": str(conversation["id"])},
            "recursion_limit": 2 * workflow.max_rounds + 3,
        }
        system_id = next(
            (
                row["id"]
                for row in reversed(conversation["messages"])
                if row["sender_type"] == "system"
            ),
            None,
        )
        previous_state = sanitize_value(graph.get_state(config).values)
        logger.info(
            "ai.checkpoint_loaded",
            extra={
                "fields": {
                    "conversation_id": str(conversation["id"]),
                    "message_id": message["id"],
                    "has_previous_state": bool(previous_state),
                    "summarized_through_sequence": previous_state.get(
                        "summarized_through_sequence", 0
                    ),
                }
            },
        )
        same_lifecycle = previous_state.get("last_system_message_id") == system_id
        scope = {key: conversation.get(key) for key in ("customer_id", "order_id")}
        same_scope = previous_state.get("memory_scope", scope) == scope
        memory = prepare_memory(settings, model, conversation, history, previous_state)
        pending_check = (
            previous_state.get("pending_check") if same_lifecycle and same_scope else None
        )
        pending_item = (
            previous_state.get("pending_item_name") if same_lifecycle and same_scope else None
        )
        case = refresh_case(
            conversation,
            previous_state.get("case_state", {}) if same_lifecycle and same_scope else {},
            pending_check=pending_check,
            pending_item_name=pending_item,
        )
        if previous_state and not same_lifecycle:
            logger.info(
                "memory.workflow_reset",
                extra={
                    "fields": {
                        "conversation_id": str(conversation["id"]),
                        "reason": "support_lifecycle_changed",
                    }
                },
            )
        if settings.memory_log_contents:
            logger.info(
                "memory.context_debug",
                extra={
                    "fields": {
                        "conversation_id": str(conversation["id"]),
                        "summary": memory["conversation_summary"],
                        "case_state": case,
                        "recent_message_ids": [row["id"] for row in memory["history"]],
                    }
                },
            )
        turn = {
            **memory,
            "text": text,
            "current_message_id": message["id"],
            "case_state": case,
            "case_update": {},
            "rounds": 0,
            "calls": [],
            "results": [],
            "seen": [],
            "order": None,
            "passages": [],
            "answer": None,
            "citations": [],
            "handed_off": False,
            "tool_steps": [],
            "last_system_message_id": system_id,
            "pending_check": pending_check,
            "pending_item_name": pending_item,
        }
        return graph.invoke(turn, config=config)
