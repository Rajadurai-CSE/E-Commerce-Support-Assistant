"""Bounded native tool loop with backend-owned support operations."""

import hashlib
import json
import logging
import re
from time import perf_counter
from typing import TypedDict

from ecommerce_guardrails import sanitize_value
from ecommerce_guardrails.signals import confirms_checks, fraud_report, human_request
from langgraph.graph import END, START, StateGraph
from pydantic import ValidationError

from ecommerce_api.ai.guardrails import GuardUnavailable
from ecommerce_api.ai.memory import remember_case
from ecommerce_api.ai.model import ChatModel, FinalAnswer
from ecommerce_api.ai.support_actions import SupportActions
from ecommerce_api.ai.tool_contracts import TOOLS
from ecommerce_api.ai.tool_registry import ToolRegistry
from ecommerce_api.ai.tools import AssistantTools
from ecommerce_api.knowledge.retrieval import terms

logger = logging.getLogger(__name__)


class WorkflowState(TypedDict, total=False):
    text: str
    history: list[dict]
    current_message_id: str
    conversation_summary: str
    summarized_through_sequence: int
    memory_scope: dict
    case_state: dict
    case_update: dict
    rounds: int
    seen: list[str]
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
    """Preserve the full customer question, adding only new follow-up context."""
    if set(terms(query)) - set(terms(text)):
        return text + "\nContext from conversation: " + query
    return text


def reported_fraud(text: str) -> bool:
    return (
        fraud_report(text)
        and bool(re.search(r"\b(i|my|our|me|there['’]s|reported)\b", text, re.I))
        and not re.search(
            r"\b(prevent|avoid|protect|policy|what if|how (?:do|can) i)\b", text, re.I
        )
    )


def required_focus(text: str) -> str | None:
    """Catch explicit status checks even if the agent skips an order read."""
    if re.search(r"\b(?:policy|eligibility|can i return|how (?:do|can) i)\b", text, re.I):
        return None
    status = re.search(
        r"\b(?:where(?:'s| is| are)|late|overdue|delayed|track|status)\b", text, re.I
    )
    if status and re.search(r"\b(?:my|the|our)\s+refund\b", text, re.I):
        return "refund"
    if status and re.search(
        r"\b(?:my|the|our)\s+(?:order|delivery|parcel|package|shipment)\b", text, re.I
    ):
        return "tracking"
    return None


class AssistantWorkflow:
    def __init__(
        self,
        tools: AssistantTools,
        model: ChatModel,
        *,
        max_rounds=3,
        max_tool_calls=6,
    ):
        self.tools = tools
        self.model = model
        self.registry = ToolRegistry(tools)
        self.actions = SupportActions(self.registry)
        self.max_rounds = max_rounds
        self.max_tool_calls = max_tool_calls

    def agent(self, state: WorkflowState) -> dict:
        conv = self.tools.conversation
        definitions = self.registry.definitions()
        context = {
            "issue_type": conv.get("issue_type"),
            "available_tools": [entry["name"] for entry in definitions],
            "order_selected": bool(conv.get("order_id")),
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
        update = {"rounds": rounds, "calls": [], "results": []}
        calls = [] if isinstance(reply, FinalAnswer) else reply

        # A model cannot suppress an explicit support request with a direct reply.
        text = state["text"]
        focus = required_focus(text)
        if rounds == 1 and not any(c["name"] == "view_order_details" for c in calls):
            fraud = reported_fraud(text)
            pending = state.get("pending_check")
            confirmed = pending in {"delivery_checks", "missing_item_checks"} and confirms_checks(
                text
            )
            if focus or (fraud and conv.get("order_id")) or confirmed:
                calls = [
                    *calls,
                    {
                        "id": None,
                        "name": "view_order_details",
                        "args": {"focus": focus or "details"},
                    },
                ]
            elif not calls and (human_request(text) or fraud):
                # The controller handles these even after a direct model reply.
                return update
        if not calls:
            return {**update, **self._answer(state, reply)}

        seen = list(state.get("seen", []))
        if len(calls) + len(seen) > self.max_tool_calls:
            return {**update, "answer": UNKNOWN}
        # Preflight the entire batch before any side effect. Each batch can
        # select only one order and can never mix two case subjects.
        valid = []
        ids = set()
        for call in calls:
            name = call["name"]
            if name not in context["available_tools"] or call["id"] in ids:
                return {**update, "answer": UNKNOWN}
            ids.add(call["id"])
            try:
                args = TOOLS[name].arguments.model_validate(call["args"]).model_dump()
            except ValidationError:
                return {**update, "answer": UNKNOWN}
            if name == "view_order_details":
                number = args["order_number"]
                if number and not re.search(rf"(?<![\w-]){re.escape(number)}(?![\w-])", text, re.I):
                    return {**update, "answer": "Please confirm the order number."}
                if any(c["name"] == name for c in valid):
                    return {**update, "answer": "Which order would you like help with first?"}
                if focus and args["focus"] == "details":
                    args["focus"] = focus
            if name == "search_policies":
                args["query"] = policy_query(text, args["query"])
            key = hashlib.sha256(json.dumps([name, args], sort_keys=True).encode()).hexdigest()
            if key in seen:
                return {**update, "answer": UNKNOWN}
            seen.append(key)
            valid.append({**call, "args": args})
        return {**update, "calls": valid, "seen": seen}

    def run_tools(self, state: WorkflowState) -> dict:
        results = []
        passages = {row["chunk_id"]: row for row in state.get("passages", [])}
        update = {"results": results, "calls": []}
        ticket = listing = error = None
        args = {}
        handoff = False
        # Independent reads share a SQLAlchemy session. Finish them in order
        # before any case mutation, regardless of the proposed call order.
        for call in state["calls"]:
            name = call["name"]
            if name == "escalate_to_human":
                handoff = True
                continue
            result = self.registry.execute(name, call["args"])
            if result.error:
                if result.error.code == "guard_unavailable":
                    raise GuardUnavailable("prompt_guard_not_ready")
                if name != "search_policies":
                    return self.actions.support_failure(result)
                error = result.error
            elif name == "view_order_details":
                if result.status == "not_found":
                    return {"answer": "I couldn't find that order. Please check the order number."}
                if result.status == "clarification_required":
                    labels = ", ".join(result.data["order_numbers"])
                    return {
                        "answer": "Which order would you like help with? "
                        + (
                            f"Your recent orders include {labels}."
                            if labels
                            else "You don't have any orders yet."
                        )
                    }
                update["order"] = result.data["order"]
                args = call["args"]
            elif name == "search_policies":
                passages.update({row["chunk_id"]: row for row in result.data["passages"]})
            elif name == "get_ticket_details":
                ticket = result
            elif name == "list_customer_orders":
                listing = result.data["items"]
            if call["id"] is not None:
                results.append(
                    {"id": call["id"], "name": name, "result": result.model_dump(mode="json")}
                )

        update["passages"] = list(passages.values())
        text = state["text"]
        request = human_request(text) if not state.get("case_update") else None
        fraud = reported_fraud(text)
        if handoff and not request:
            return {"answer": UNKNOWN}
        if args or request or fraud or ticket:
            update.update(
                self.actions.apply(
                    {**state, **update}, args, request=request, fraud=fraud, ticket=ticket
                )
            )
        if update.get("handed_off") or update.get("answer"):
            return update
        if listing is not None and len(results) == 1:
            labels = ", ".join(row["order_number"] for row in listing)
            return {
                "answer": f"Your recent orders include {labels}. Which one do you mean?"
                if labels
                else "You don't have any orders yet."
            }
        if error:
            return {"answer": error.message}
        if not passages and any(c["name"] == "search_policies" for c in state["calls"]):
            # Order evidence cannot replace a missing policy source.
            return {"answer": UNKNOWN}
        if (
            state["rounds"] >= self.max_rounds
            or all(call["id"] is None for call in state["calls"])
            or not (passages or update.get("order") or state.get("order"))
        ):
            update["answer"] = UNKNOWN
        return update

    def _answer(self, state, result: FinalAnswer):
        passages = state.get("passages", [])
        # Ticket and handoff confirmations always come from SupportActions.
        if re.search(
            r"\b(?:SUP-[\w-]+|(?:created|opened|reopened|filed|submitted) (?:a |your )?"
            r"(?:support )?(?:ticket|case)|(?:connected|transferred|connecting|transferring) "
            r"(?:you )?to (?:a |an )?(?:human|agent|representative))\b",
            result.answer,
            re.I,
        ):
            return {"answer": UNKNOWN}
        if result.kind in {"social", "clarification"}:
            if result.cited_chunk_ids or (result.kind == "social" and state.get("results")):
                return {"answer": UNKNOWN}
            return {"answer": result.answer, "citations": []}
        sources = {str(row["chunk_id"]): row for row in passages}
        cited = [sources[key] for key in dict.fromkeys(result.cited_chunk_ids) if key in sources]
        citations_valid = all(key in sources for key in result.cited_chunk_ids)
        supported = (
            result.kind == "grounded"
            and citations_valid
            and (bool(cited) if passages else bool(state.get("order")))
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
        return {
            "answer": result.answer if supported else UNKNOWN,
            "citations": citations,
            "tool_steps": self.tools.steps,
        }

    def finalize(self, state: WorkflowState) -> dict:
        return {
            **remember_case(state, self.tools.conversation),
            "calls": [],
            "seen": [],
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
