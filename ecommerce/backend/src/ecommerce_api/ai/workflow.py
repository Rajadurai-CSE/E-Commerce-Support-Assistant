"""Bounded native tool loop with backend-owned support operations."""

import hashlib
import json
import logging
import re
from time import perf_counter
from typing import TypedDict

from ecommerce_guardrails import sanitize_value
from langgraph.graph import END, START, StateGraph
from pydantic import ValidationError

from ecommerce_api.ai.guardrails import GuardUnavailable
from ecommerce_api.ai.memory import remember_case
from ecommerce_api.ai.model import ChatModel, FinalAnswer, ModelUnavailable
from ecommerce_api.ai.support_actions import ticket_answer
from ecommerce_api.ai.tool_contracts import TOOLS
from ecommerce_api.ai.tool_registry import ToolRegistry
from ecommerce_api.ai.tools import AssistantTools
from ecommerce_api.knowledge.retrieval import terms
from ecommerce_api.support_client import SupportError

logger = logging.getLogger(__name__)


class WorkflowState(TypedDict, total=False):
    text: str
    order_number: str | None
    selection: str | None
    history: list[dict]
    current_message_id: str
    conversation_summary: str
    summarized_through_sequence: int
    memory_scope: dict
    case_state: dict
    case_update: dict
    rounds: int
    seen: list[str]
    call_ids: list[str]
    error_code: str | None
    calls: list[dict]
    results: list[dict]
    order: dict | None
    passages: list[dict]
    answer: str | None
    citations: list[dict]
    pending_check: str | None
    pending_item_name: str | None
    last_system_message_id: str | None
    handed_off: bool
    tool_steps: list[dict]


UNKNOWN = (
    "I don't know based on the available order records and policy documents. "
    "Could you clarify what happened or which store policy you need help with?"
)


def policy_query(text: str, query: str) -> str:
    """Preserve the question and give broad shipping searches concrete topics."""
    keywords = set(terms(text))
    # focus = keywords - {"about", "general", "overview", "s", "still", "summarize"}
    # if focus in ({"shipping"}, {"delivery"}) and re.search(r"\bpolic(?:y|ies)\b", text, re.I):
    #     return (
    #         text + "\nDelivery dates and coverage, standard checkout, delivery charges and tracking"
    #     )
    if set(terms(query)) - keywords:
        return text + "\nContext from conversation: " + query
    return text


def picker(kind: str) -> dict:
    return {
        "selection": kind,
        "answer": (
            "Choose an order to continue your question in its chat."
            if kind == "order"
            else "Choose the item above to continue with your question."
        ),
        "case_update": {"awaiting": f"ask_{kind}"},
        "citations": [],
    }


OTHER_ORDER = (
    "This chat is for the selected order. Please open the other order from the order menu."
)


def order_answer(order: dict, response: str | None) -> str:
    """Render fresh commerce fields. Model prose cannot confirm a transaction."""
    if response not in {"tracking", "refund", "details"}:
        return UNKNOWN
    selected = order.get("selected_order_item_id")
    lines = (
        [f"{order['items'][0]['title_snapshot']} · {order['order_number']}"]
        if selected
        else [f"Order {order['order_number']} is {order['status'].replace('_', ' ')}."]
    )
    if response == "details" and not selected:
        lines.extend(
            f"• {item['title_snapshot']} × {item.get('quantity', 1)}" for item in order["items"]
        )
    records = order["refunds"] if response == "refund" else order["shipments"]
    if selected and not records:
        return lines[0] + (
            "\nNo refund is recorded for this item."
            if response == "refund"
            else "\nNo shipment is recorded for this item yet."
        )
    if response == "refund" and not records:
        lines.append("There is no refund recorded on this order.")
    for row in records:
        refund = response == "refund"
        label = row.get("reference") if refund else row.get("tracking_number")
        status = row["status"].replace("_", " ")
        line = f"{'Refund' if refund else 'Parcel'} {label or ''}".strip() + f" is {status}."
        date = row.get("promised_by") if refund else row.get("promised_delivery_at")
        if date:
            line += f" Promised date: {date[:10]}."
        if row.get("overdue") or row.get("delivery_overdue"):
            line += " The promised date has passed."
        lines.append(line)
    return "\n".join(lines)


class AssistantWorkflow:
    def __init__(
        self,
        tools: AssistantTools,
        model: ChatModel,
        *,
        max_rounds=3,
        max_tool_calls=6,
        deadline: float | None = None,
    ):
        self.tools = tools
        self.model = model
        self.registry = ToolRegistry(tools, deadline=deadline)
        self.max_rounds = max_rounds
        self.max_tool_calls = max_tool_calls
        self.deadline = deadline

    def check_deadline(self):
        if self.deadline is not None and perf_counter() >= self.deadline:
            raise ModelUnavailable("turn_timeout")

    def agent(self, state: WorkflowState) -> dict:
        self.check_deadline()
        conv = self.tools.conversation
        definitions = self.registry.chat_definitions()
        context = {
            "issue_type": conv.get("issue_type"),
            "available_tools": [entry["name"] for entry in definitions],
            "order_selected": bool(conv.get("order_id")),
            "order_number": state.get("order_number"),
            "item_selected": bool(conv.get("selected_order_item_id")),
            "ticket_linked": bool(conv.get("ticket_id")),
            "escalation_choice": conv.get("escalation_choice"),
            "pending_check": state.get("pending_check"),
            "pending_item_name": state.get("pending_item_name"),
            "conversation_summary": state.get("conversation_summary", ""),
            "case_state": state.get("case_state", {}),
        }
        rounds = state.get("rounds", 0) + 1
        reply = self.model.agent(
            state["text"], state["history"], context, definitions, state.get("results", [])
        )
        self.check_deadline()
        update = {"rounds": rounds, "calls": [], "results": []}
        if isinstance(reply, FinalAnswer):
            return {**update, **self._answer(state, reply)}
        calls = reply
        text = state["text"]
        if not calls or any(not c.get("id") for c in calls):
            return {**update, "answer": UNKNOWN, "error_code": "invalid_batch"}
        writes = {"create_support_ticket", "escalate_to_human"}
        if len(calls) > 1 and any(c["name"] in writes for c in calls):
            return {**update, "answer": UNKNOWN, "error_code": "competing_actions"}
        seen = list(state.get("seen", []))
        if len(calls) + len(seen) > self.max_tool_calls:
            return {**update, "answer": UNKNOWN, "error_code": "tool_limit"}
        # Preflight the entire batch before any side effect. Each batch can
        # select only one order and can never mix two case subjects.
        valid = []
        ids = set(state.get("call_ids", []))
        for call in calls:
            name = call["name"]
            if name not in context["available_tools"] or call["id"] in ids:
                return {**update, "answer": UNKNOWN, "error_code": "invalid_batch"}
            ids.add(call["id"])
            try:
                args = TOOLS[name].arguments.model_validate(call["args"]).model_dump()
            except ValidationError:
                return {**update, "answer": UNKNOWN, "error_code": "invalid_arguments"}
            if name == "view_order_details":
                # Only the server-owned link can identify the order for this conversation.
                args["order_number"] = None
                if any(c["name"] == name for c in valid):
                    return {**update, "answer": UNKNOWN, "error_code": "duplicate_tool_call"}
            if name == "search_policies":
                args["query"] = policy_query(text, args["query"])
            key = hashlib.sha256(json.dumps([name, args], sort_keys=True).encode()).hexdigest()
            if key in seen:
                return {**update, "answer": UNKNOWN, "error_code": "duplicate_tool_call"}
            seen.append(key)
            valid.append({**call, "args": args})
        return {**update, "calls": valid, "seen": seen, "call_ids": sorted(ids)}

    def run_tools(self, state: WorkflowState) -> dict:
        results = []
        passages = {row["chunk_id"]: row for row in state.get("passages", [])}
        update = {"results": results, "calls": []}
        for call in state["calls"]:
            self.check_deadline()
            name = call["name"]
            result = self.registry.execute(name, call["args"], order=state.get("order"))
            if result.error:
                error = result.error
                if error.code == "guard_unavailable":
                    raise GuardUnavailable("prompt_guard_not_ready")
                if error.code == "conversation_changed":
                    raise SupportError(409, error.code, error.message)
                return {"answer": error.message, "error_code": error.code}
            if result.status == "clarification_required":
                if "question" in result.data:
                    if result.data.get("awaiting") == "ask_item":
                        return picker("item")
                    return {
                        "answer": result.data["question"],
                        "case_update": {
                            **state.get("case_update", {}),
                            "awaiting": result.data.get("awaiting"),
                        },
                    }
                return picker("order")
            if result.status == "not_found":
                return {
                    "answer": "I couldn't load this order. Please reopen it from the order menu."
                    if name == "view_order_details"
                    else UNKNOWN
                }
            if "handoff_queued" in result.completed_actions:
                return {"handed_off": True}
            if "ticket" in result.data:
                missed = name == "create_support_ticket" and result.data["ticket"][
                    "issue_type"
                ] in {"delivery_delay", "refund_delay"}
                return {"answer": ticket_answer(result, missed_promise=missed)}
            if name == "view_order_details":
                update["order"] = result.data["order"]
                update["case_update"] = {
                    "awaiting": None,
                    "issue_type": self.tools.conversation.get("issue_type"),
                    "item_name": call["args"]["item_name"],
                }
            elif name == "search_policies":
                passages.update({row["chunk_id"]: row for row in result.data["passages"]})
            elif name == "list_customer_orders":
                if not result.data["items"]:
                    return {"answer": "You don't have any orders yet."}
                return picker("order")
            results.append(
                {"id": call["id"], "name": name, "result": result.model_dump(mode="json")}
            )
        update["passages"] = list(passages.values())
        if state["rounds"] >= self.max_rounds:
            update["answer"] = UNKNOWN
            update["error_code"] = "round_limit"
        return update

    def _answer(self, state, result: FinalAnswer):
        passages = state.get("passages", [])
        if result.kind in {"social", "clarification"}:
            if result.cited_chunk_ids or (result.kind == "social" and state.get("results")):
                return {"answer": UNKNOWN}
            if result.kind == "clarification" and result.response in {
                "ask_order",
                "ask_item",
                "different_order",
            }:
                if not self.tools.conversation.get("order_id"):
                    return picker("order")
                if result.response == "ask_item":
                    return picker("item")
                return {"answer": OTHER_ORDER, "citations": []}
            options = {
                "social": {
                    "greeting": "Hi! How can I help?",
                    "thanks": "You're welcome!",
                    "acknowledge": "Sure! Let me know if you need more help.",
                },
                "clarification": {
                    "ask_issue": "What do you need help with?",
                },
            }
            answer = options[result.kind].get(result.response, UNKNOWN)
            update = {"answer": answer, "citations": []}
            if result.kind == "clarification" and answer != UNKNOWN:
                update["case_update"] = {
                    **state.get("case_update", {}),
                    "awaiting": result.response,
                }
            return update
        sources = {str(row["chunk_id"]): row for row in passages}
        cited = [sources[key] for key in dict.fromkeys(result.cited_chunk_ids) if key in sources]
        citations_valid = all(key in sources for key in result.cited_chunk_ids)
        supported = (
            result.kind == "grounded"
            and citations_valid
            and (
                bool(cited) and bool(result.answer) and result.response in {None, "policy"}
                if passages
                else bool(state.get("order"))
                and result.response in {"tracking", "details", "refund"}
            )
        )
        logger.info(
            "ai.answer_validated",
            extra={
                "fields": {
                    "conversation_id": self.tools.conversation.get("id"),
                    "message_id": state.get("current_message_id"),
                    "model_supported": result.kind == "grounded",
                    "citations_valid": citations_valid,
                    "supported": supported,
                    "cited_chunk_ids": [str(row["chunk_id"]) for row in cited],
                }
            },
        )
        citations = (
            [
                {key: str(row[key]) for key in ("document_id", "chunk_id", "title", "reference")}
                for row in cited
            ]
            if supported
            else []
        )
        answer = UNKNOWN
        if supported and cited:
            # Citation membership verifies provenance only. Never substitute raw passages.
            answer = result.answer
        elif supported:
            answer = order_answer(state["order"], result.response)
        return {
            "answer": answer,
            "citations": citations,
            "error_code": "invalid_grounding"
            if result.kind == "grounded" and not supported
            else None,
            "tool_steps": self.tools.steps,
        }

    def finalize(self, state: WorkflowState) -> dict:
        return {
            **remember_case(state, self.tools.conversation),
            "calls": [],
            "seen": [],
            "call_ids": [],
            "results": [],
            "tool_steps": self.tools.steps,
        }

    def graph(self, checkpointer=None):
        builder = StateGraph(WorkflowState)

        def safe_node(name, node):
            def invoke(state):
                started = perf_counter()
                fields = {
                    "conversation_id": self.tools.conversation.get("id"),
                    "message_id": state.get("current_message_id"),
                    "stage": name,
                }
                logger.info("ai.stage_started", extra={"fields": fields})
                before = len(self.tools.steps)

                try:
                    update = sanitize_value(node(state))
                except Exception as exc:
                    logger.warning(
                        "ai.stage_failed",
                        extra={
                            "fields": {
                                **fields,
                                "error_type": type(exc).__name__,
                                "duration_ms": round((perf_counter() - started) * 1000, 2),
                            }
                        },
                    )
                    raise
                current = {**state, **update}
                logger.info(
                    "ai.stage_completed",
                    extra={
                        "fields": {
                            **fields,
                            "duration_ms": round((perf_counter() - started) * 1000, 2),
                            "agent_round": current.get("rounds"),
                            "issue_type": self.tools.conversation.get("issue_type"),
                            "selected_tools": [call["name"] for call in current.get("calls", [])],
                            "executed_tools": [
                                step.get("tool") for step in self.tools.steps[before:]
                            ],
                            "order_loaded": bool(current.get("order")),
                            "passage_count": len(current.get("passages", [])),
                            "answer_ready": bool(current.get("answer")),
                            "citation_count": len(current.get("citations", [])),
                            "handed_off": bool(current.get("handed_off")),
                            "pending_check": current.get("pending_check"),
                        }
                    },
                )
                return update

            return invoke

        for name, node in (
            ("agent", self.agent),
            ("tools", self.run_tools),
            ("finalize", self.finalize),
        ):
            builder.add_node(name, safe_node(name, node))
        builder.add_edge(START, "agent")
        builder.add_conditional_edges(
            "agent", lambda s: "finalize" if s.get("answer") else "tools", ["tools", "finalize"]
        )
        builder.add_conditional_edges(
            "tools",
            lambda s: "finalize" if s.get("answer") or s.get("handed_off") else "agent",
            ["agent", "finalize"],
        )
        builder.add_edge("finalize", END)
        return builder.compile(checkpointer=checkpointer)
