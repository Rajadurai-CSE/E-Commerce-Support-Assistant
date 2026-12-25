"""Bounded model context; the support transcript remains the source of history.

Token counts are local estimates (UTF-8 bytes / 3), not Gemini tokenizer counts.
This deliberately budgets non-ASCII text more generously than characters / 4.
Provider-reported usage remains the authoritative billing measurement.
"""

import json
import logging
from math import ceil

from ecommerce_guardrails import sanitize_value
from pydantic import BaseModel, ConfigDict, Field, ValidationError

logger = logging.getLogger(__name__)


def estimate_tokens(value) -> int:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    return ceil(len(text.encode("utf-8")) / 3)


class ConversationSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")
    summary: str = Field(min_length=1, max_length=6000)


class CaseState(BaseModel):
    """Backend links and customer claims have separate, explicit provenance."""

    model_config = ConfigDict(extra="forbid")
    customer_id: str
    order_id: str | None = None
    ticket_id: str | None = None
    issue_type: str | None = None
    mode: str = "ai"
    escalation_choice: str = "not_offered"
    pending_check: str | None = None
    pending_item_name: str | None = None
    affected_item: str | None = Field(default=None, max_length=160)
    affected_item_source_message_id: str | None = None
    customer_confirmed_checks: bool = False
    checks_source_message_id: str | None = None
    awaiting: str | None = Field(default=None, max_length=64)
    response_status: str | None = None
    escalation_eligible: bool = False


def refresh_case(conversation: dict, previous: dict, **pending) -> dict:
    case = CaseState.model_validate(
        {
            **previous,
            **{
                key: conversation.get(key)
                for key in ("customer_id", "order_id", "ticket_id", "issue_type")
            },
            "mode": conversation.get("mode", "ai"),
            "escalation_choice": conversation.get("escalation_choice", "not_offered"),
            "response_status": conversation.get("response_status"),
            "escalation_eligible": bool(conversation.get("escalation_eligible")),
            **pending,
        }
    )
    return sanitize_value(case.model_dump())


def restore_case(conversation: dict, previous: dict, same_lifecycle: bool) -> dict:
    """Only restore unresolved slots for this exact case. Consent always comes from Support."""
    prior = previous.get("case_state") or {}
    keys = ("customer_id", "order_id", "ticket_id", "issue_type")
    if not (
        same_lifecycle
        and isinstance(prior, dict)
        and all(prior.get(k) == conversation.get(k) for k in keys)
    ):
        prior = {}
    try:
        case = refresh_case(conversation, prior)
    except ValidationError:
        logger.warning("memory.invalid_case")
        case = refresh_case(conversation, {})
    case.update(
        pending_check=conversation.get("confirmation_action") or case.get("awaiting"),
        pending_item_name=case.get("affected_item") if case.get("awaiting") else None,
        customer_confirmed_checks=False,
        checks_source_message_id=None,
    )
    return case


def recent_suffix(messages: list[dict], budget: int) -> list[dict]:
    """Keep complete messages in chronological order, never partial tool/text records."""
    selected = []
    used = 1
    for row in reversed(messages):
        cost = estimate_tokens(row) + 1
        if used + cost > budget:
            break
        selected.append(row)
        used += cost
    return list(reversed(selected))


def memory_scope(conversation: dict) -> dict:
    keys = ("customer_id", "order_id", "selected_order_item_id")
    return {key: conversation.get(key) for key in keys}


def prepare_memory(settings, model, conversation: dict, history: list[dict], previous: dict):
    """Summarize only unseen older messages, advancing the cursor only on success."""
    # Import here to keep the provider adapter able to import the schemas above.
    from ecommerce_api.ai.model import ModelUnavailable

    fields = {"conversation_id": str(conversation["id"])}
    scope = memory_scope(conversation)
    scope_matches = previous.get("memory_scope", scope) == scope
    summary = sanitize_value(previous.get("conversation_summary", "")) if scope_matches else ""
    cursor = previous.get("summarized_through_sequence", 0) if scope_matches else 0
    if not scope_matches:
        logger.info("memory.scope_reset", extra={"fields": fields})
    if (
        not isinstance(summary, str)
        or type(cursor) is not int
        or cursor < 0
        or estimate_tokens(summary) > settings.memory_summary_tokens
    ):
        summary, cursor = "", 0
        logger.info(
            "memory.summary_reset",
            extra={
                "fields": {
                    **fields,
                    "reason": "configured_budget_reduced",
                }
            },
        )
    # The turn service already excluded unapproved customer messages by run ID.
    safe = [sanitize_value(row) for row in history if row["sequence"] > cursor]

    before = estimate_tokens(safe)
    if before > settings.memory_history_tokens:
        # Leave headroom so normal short turns do not cause a summary call every time.
        recent = recent_suffix(safe, settings.memory_history_tokens * 2 // 3)
        older = safe[: len(safe) - len(recent)]
        # Bound catch-up work after unusually long human conversations or provider outages.
        for _ in range(4):
            if not older:
                break
            batch = []
            for row in older:
                candidate = [*batch, row]
                if estimate_tokens({"previous_summary": summary, "messages": candidate}) > (
                    settings.memory_summary_input_tokens
                ):
                    break
                batch = candidate
            if not batch:
                logger.warning(
                    "memory.summary_failed",
                    extra={
                        "fields": {
                            **fields,
                            "error_code": "message_exceeds_summary_budget",
                        }
                    },
                )
                break
            batch_fields = {
                **fields,
                "from_sequence": batch[0]["sequence"],
                "through_sequence": batch[-1]["sequence"],
                "messages": len(batch),
            }
            logger.info("memory.summary_started", extra={"fields": batch_fields})
            try:
                result = model.summarize(summary, batch, settings.memory_summary_tokens)
                candidate = sanitize_value(result.summary).strip()
                if not candidate or estimate_tokens(candidate) > settings.memory_summary_tokens:
                    raise ValueError("summary_exceeds_budget")
            except (ModelUnavailable, ValueError) as exc:
                # Keep the old cursor: the omitted transcript can be retried next turn.
                logger.warning(
                    "memory.summary_failed",
                    extra={
                        "fields": {
                            **batch_fields,
                            "error_code": str(exc)
                            if isinstance(exc, ModelUnavailable)
                            else "invalid_summary",
                        }
                    },
                )
                break
            summary = candidate
            cursor = batch[-1]["sequence"]
            older = older[len(batch) :]
            logger.info(
                "memory.summary_updated",
                extra={
                    "fields": {
                        **batch_fields,
                        "summary_estimated_tokens": estimate_tokens(summary),
                    }
                },
            )
        safe = [row for row in safe if row["sequence"] > cursor]

    recent = recent_suffix(safe, settings.memory_history_tokens)
    omitted = len(safe) - len(recent)
    logger.info(
        "memory.context_built",
        extra={
            "fields": {
                **fields,
                "token_counter": "utf8_bytes_div_3_estimate",
                "history_budget": settings.memory_history_tokens,
                "history_estimated_tokens_before": before,
                "history_estimated_tokens": estimate_tokens(recent),
                "recent_messages": len(recent),
                "unsummarized_omitted_messages": omitted,
                "summary_estimated_tokens": estimate_tokens(summary),
                "summarized_through_sequence": cursor,
                "recent_sequences": [row["sequence"] for row in recent],
            }
        },
    )
    return {
        "history": recent,
        "conversation_summary": summary,
        "summarized_through_sequence": cursor,
        "memory_scope": scope,
    }


def remember_case(state: dict, conversation: dict) -> dict:
    """Remember claims without treating historical confirmation as fresh action consent."""
    previous = state.get("case_state", {})
    case = refresh_case(
        conversation,
        previous,
        pending_check=state.get("pending_check"),
        pending_item_name=state.get("pending_item_name"),
    )
    update = state.get("case_update", {})
    if "awaiting" in update:
        case["awaiting"] = update["awaiting"]
    if conversation.get("confirmation_id") or case.get("ticket_id") != previous.get("ticket_id"):
        case["awaiting"] = None
    case["pending_check"] = conversation.get("confirmation_action") or case.get("awaiting")
    if update and update.get("issue_type") == case["issue_type"]:
        item = update.get("item_name")
        # A name inferred from history must retain its original provenance.
        if item and item.casefold() in state["text"].casefold() and state.get("order"):
            if item.casefold() != (case.get("affected_item") or "").casefold():
                case.update(customer_confirmed_checks=False, checks_source_message_id=None)
            case.update(
                affected_item=item, affected_item_source_message_id=state.get("current_message_id")
            )
    case = sanitize_value(CaseState.model_validate(case).model_dump())
    logger.info(
        "memory.case_updated",
        extra={
            "fields": {
                "conversation_id": str(conversation["id"]),
                "changed_fields": [key for key in case if case[key] != previous.get(key)],
                "pending_check": case["pending_check"],
                "has_affected_item": bool(case["affected_item"]),
                "customer_confirmed_checks": case["customer_confirmed_checks"],
            }
        },
    )
    return {
        "case_state": case,
        "memory_scope": memory_scope(conversation),
    }
