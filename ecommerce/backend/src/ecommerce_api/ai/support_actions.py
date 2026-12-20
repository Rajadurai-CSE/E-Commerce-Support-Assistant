"""Backend-owned support decisions after scoped reads, independent of model prose."""

from datetime import datetime

from ecommerce_guardrails.signals import confirms_checks

from ecommerce_api.ai.tool_contracts import ToolResult
from ecommerce_api.ai.tool_registry import ToolRegistry
from ecommerce_api.commerce.order_support import NeedsSelection, assess_delay, assess_missing_item
from ecommerce_api.support_client import SupportError


class SupportActions:
    def __init__(self, registry: ToolRegistry):
        self.registry = registry
        self.tools = registry.tools

    def _handoff(self) -> dict:
        result = self.registry.execute("escalate_to_human", {})
        if result.error:
            return self.support_failure(result)
        return {
            "handed_off": True,
            "pending_check": None,
            "pending_item_name": None,
            "tool_steps": self.tools.steps,
        }

    @staticmethod
    def support_failure(result: ToolResult) -> dict:
        if result.error.code == "conversation_changed":
            # Preserve the turn service's late-publication suppression.
            raise SupportError(409, result.error.code, result.error.message)
        return {"answer": result.error.message}

    def _ticket_answer(self, result: ToolResult, *, missed_promise: bool = False) -> str:
        ticket = result.data["ticket"]
        action = result.data.get("ticket_action")
        status = (
            "being reviewed"
            if ticket["status"] == "in_review"
            else ticket["status"].replace("_", " ")
        )
        action_text = {
            "created": "created",
            "reused": "found your existing",
            "reopened": "reopened",
        }.get(action, "found")
        answer = ""
        if missed_promise:
            kind = "refund" if ticket["issue_type"] == "refund_delay" else "delivery"
            answer = f"The promised {kind} date has passed. "
        answer += f"I {action_text} ticket {ticket['ticket_number']}. It is {status}."
        response = ticket["response_status"]
        if response == "updated":
            answer += " Support has posted an update. You can read it in your ticket."
        elif response == "overdue":
            answer += (
                " The support response deadline has passed."
                " I don't have a new confirmed response time."
            )
        elif response == "pending" and ticket.get("response_due_at"):
            due = datetime.fromisoformat(ticket["response_due_at"].replace("Z", "+00:00"))
            answer += f" Support's response is due by {due:%d %b %Y, %H:%M %Z}."
            minutes = ticket.get("remaining_minutes")
            if minutes:
                hours, mins = divmod(minutes, 60)
                answer += f" About {hours}h {mins}m remain."
        if "escalate_to_human" in result.allowed_actions:
            return answer + " Would you like to continue waiting or connect to a human agent?"
        if response == "pending":
            answer += " Please wait for an update. You can keep chatting here."
        return answer

    def _serious_case(self, state: dict, **subject) -> dict:
        try:
            result = self.tools.create_support_ticket(
                state.get("order"), state["case_update"]["issue_type"], **subject
            )
        except SupportError as exc:
            if exc.code == "unverified_report":
                return {
                    "answer": "Please describe the unrecognized charge without payment details."
                }
            if exc.code == "checks_unverified":
                return {"answer": "Have you completed the checks and confirmed it's still missing?"}
            if exc.code == "invalid_subject":
                return {"answer": "Please check the item and delivery details for this parcel."}
            raise
        current = self.tools.conversation
        if current.get("request_state") == "asked" and current.get("escalation_eligible"):
            return self._handoff()
        return {
            "answer": self._ticket_answer(result),
            "pending_check": None,
            "pending_item_name": None,
            "tool_steps": self.tools.steps,
        }

    def apply(self, state, args, *, request=None, fraud=False, ticket=None) -> dict:
        conversation = self.tools.conversation
        pending = state.get("pending_check")
        previous = conversation.get("issue_type")
        issue = {
            "tracking": "order_status",
            "refund": "refund_delay",
            "missing_item": "missing_item",
            "delivery_dispute": "delivered_not_received",
        }.get(args.get("focus"), "other")
        if fraud:
            issue = "payment_fraud"
        elif issue == "other" and (pending or request or conversation.get("ticket_id")):
            issue = previous or "other"

        text = state["text"]
        item = args.get("item_name")
        if (
            item
            and item.casefold() not in text.casefold()
            and (item.casefold() != (state.get("pending_item_name") or "").casefold())
        ):
            # An invented item must never select a parcel for a ticket.
            return {"answer": "Which item do you mean? Please confirm its name."}
        if pending == "missing_item_checks" and issue == "missing_item" and not item:
            # A correction that names a different order item takes precedence
            # over a remembered selection, even when the agent omitted it.
            for row in (state.get("order") or {}).get("items", []):
                if row["title_snapshot"].casefold() in text.casefold():
                    item = row["title_snapshot"]
                    break
        if issue == "missing_item" and not item:
            item = text[:160] if pending == "missing_item_name" else state.get("pending_item_name")
        confirmed = (pending, issue) in {
            ("delivery_checks", "delivered_not_received"),
            ("missing_item_checks", "missing_item"),
        } and confirms_checks(text)
        old_item = state.get("pending_item_name")
        if old_item and item and old_item.casefold() != item.casefold():
            confirmed = False
        update = {"issue_type": issue, "item_name": item, "checks_confirmed": confirmed}
        result = self._apply_support_rules({**state, "case_update": update}, request, ticket)
        if pending == "delay_subject":
            result.setdefault("pending_check", None)
        return {**result, "case_update": update, "tool_steps": self.tools.steps}

    def _apply_support_rules(self, state, request, ticket) -> dict:
        case = state["case_update"]
        order = state.get("order")
        issue = case["issue_type"]
        conversation = self.tools.conversation
        existing_issue = conversation.get("issue_type")
        if conversation.get("ticket_id") and existing_issue and issue == "order_status":
            issue = existing_issue
        delay = (
            assess_delay(
                order,
                issue,
                item_name=case["item_name"],
                message=state["text"],
                awaiting_selection=state.get("pending_check") == "delay_subject",
            )
            if order
            else None
        )
        if delay and issue == "order_status":
            issue = "delivery_delay"
        if conversation.get("ticket_id") and existing_issue and issue != existing_issue:
            return {
                "answer": (
                    "This chat already covers a different issue. Please start a new chat "
                    "for the other problem so the cases stay clear."
                )
            }
        case["issue_type"] = issue
        was_eligible = conversation.get("escalation_eligible")
        order_id = str(order["id"]) if order else conversation.get("order_id")
        if (
            request
            or order_id != conversation.get("order_id")
            or (issue != "other" and existing_issue != issue)
        ):
            self.tools.context(order_id, issue, human_request=request)
        current = self.tools.conversation
        if (
            request
            and current.get("escalation_eligible")
            and (
                current.get("request_state") == "insisted"
                or (was_eligible and current.get("request_state") == "requested")
            )
        ):
            return self._handoff()
        if current.get("ticket_id"):
            ticket = (
                ticket
                if ticket and not request
                else self.registry.execute("get_ticket_details", {})
            )
            if ticket.error:
                return self.support_failure(ticket)
            return {"answer": self._ticket_answer(ticket), "tool_steps": self.tools.steps}
        if issue == "payment_fraud":
            return self._serious_case(
                state,
                subject_kind="order" if order else "general",
                subject_id=str(order["id"]) if order else None,
                description=state["text"],
            )

        if issue in {"delivered_not_received", "missing_item"} and order:
            if issue == "missing_item":
                missing = assess_missing_item(order, case["item_name"])
                if missing.outcome == "choose_item":
                    return {
                        "answer": "Which item is missing? Your order contains "
                        + ", ".join(item["title_snapshot"] for item in order["items"])
                        + ".",
                        "pending_check": "missing_item_name",
                        "pending_item_name": None,
                    }
                if missing.outcome == "separate_parcel":
                    status = missing.parcel_status.replace("_", " ")
                    delivery_date = missing.promised_delivery_at or "not available"
                    return {
                        "answer": (
                            f"{missing.title} is in a separate parcel that is still {status}. "
                            f"Its recorded delivery date is {delivery_date}. "
                            "If an item is missing from an already delivered parcel, "
                            "please tell me which one."
                        ),
                        "pending_check": None,
                        "pending_item_name": None,
                    }
            delivered = [row for row in order["shipments"] if row["status"] == "delivered"]
            if not delivered:
                return {"answer": "I couldn't verify delivery. Which parcel do you mean?"}
            if case["checks_confirmed"]:
                is_item = issue == "missing_item"
                return self._serious_case(
                    state,
                    subject_kind="order_item" if is_item else "order",
                    subject_id=missing.item_id if is_item else str(order["id"]),
                    description=(
                        f"Customer checked the parcel. Missing item: {missing.title}."
                        if is_item
                        else "Customer checked delivery details and cannot locate the parcel."
                    ),
                    checks_confirmed=True,
                )
            question = (
                "Please check the delivery message/time and whether someone at your address "
                "accepted the parcel. Have you already checked these?"
                if issue == "delivered_not_received"
                else "Please check the parcel contents against the order items. Have you confirmed "
                "that the item is missing from this delivered parcel?"
            )
            return {
                "answer": question,
                "pending_check": "delivery_checks"
                if issue == "delivered_not_received"
                else "missing_item_checks",
                "pending_item_name": case["item_name"] if issue == "missing_item" else None,
            }

        if isinstance(delay, NeedsSelection):
            references = ", ".join(delay.references)
            return {
                "answer": f"Which {delay.kind} do you mean? "
                + (
                    f"Please confirm the reference ({references}) or the item name."
                    if references
                    else "Please tell me the item name."
                ),
                "pending_check": "delay_subject",
                "pending_item_name": None,
            }
        if delay:
            result = self.tools.create_support_ticket(
                order,
                issue,
                subject_kind=delay.kind,
                subject_id=delay.id,
                description=state["text"],
            )
            return {
                "answer": self._ticket_answer(result, missed_promise=True),
                "tool_steps": self.tools.steps,
            }
        if request and not order and not state.get("passages"):
            return {"answer": "What do you need help with? Please briefly describe the issue."}
        return {"tool_steps": self.tools.steps}
