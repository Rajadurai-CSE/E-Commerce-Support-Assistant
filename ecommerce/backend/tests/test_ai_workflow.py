"""Exercise the graph's business decisions without an LLM or a network service."""

from copy import deepcopy
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import HTTPException
from pydantic import SecretStr, ValidationError
from sqlalchemy import select

from ecommerce_api.ai import model as model_module
from ecommerce_api.ai.model import ChatModel, FinalAnswer, ModelUnavailable
from ecommerce_api.ai.tool_results import ticket_result
from ecommerce_api.ai.tools import AssistantTools
from ecommerce_api.ai.workflow import UNKNOWN, AssistantWorkflow
from ecommerce_api.commerce.models import Order
from ecommerce_api.commerce.order_support import OrderResolution
from ecommerce_api.knowledge.retrieval import RetrievalUnavailable


def call(name, **args):
    return {"id": str(uuid4()), "name": name, "args": args}


def order_call(focus="details", item_name=None):
    return [call("view_order_details", focus=focus, item_name=item_name)]


def policy():
    return [call("search_policies", query="policy")]


def clarify():
    return FinalAnswer(kind="clarification", response="ask_issue")


def test_elapsed_turn_stops_before_next_tool_or_mutation():
    tools = FakeTools(make_order(overdue=True))
    model = FakeModel(order_call("tracking"), answer=ticket_call("delivery_delay"))
    workflow = AssistantWorkflow(tools, model, deadline=0)
    with pytest.raises(ModelUnavailable, match="turn_timeout"):
        run_turn(workflow, "Track this")
    assert not tools.steps and not model.initial_calls


def test_reused_tool_id_with_different_action_cannot_write():
    tools = FakeTools(make_order(overdue=True))
    lookup = order_call("tracking")
    write = ticket_call("delivery_delay")
    write[0]["id"] = lookup[0]["id"]
    result = run_turn(AssistantWorkflow(tools, FakeModel(lookup, answer=write)), "Track this")
    assert result["error_code"] == "invalid_batch" and not tools.ticket_calls


@pytest.mark.parametrize("draft", ["", "   ", "Chat support can't approve your refund."])
def test_policy_reply_uses_cited_draft_or_declines_without_dumping_sources(draft):
    metadata = {
        "document_id": "d",
        "title": "Refund policy",
        "reference": "p",
    }
    sources = [
        {
            **metadata,
            "chunk_id": "s",
            "content": "# Refunds\n\nSupport cannot approve your refund.",
        },
        {**metadata, "chunk_id": "t", "content": "This restriction applies to chat support."},
    ]
    reply = FinalAnswer(
        kind="grounded", response="policy", answer=draft, cited_chunk_ids=["s", "t", "s"]
    )
    model = FakeModel(policy(), answer=reply)
    workflow = AssistantWorkflow(FakeTools(None, passages=sources), model)
    result = run_turn(workflow, "Can chat support approve my refund?")
    assert model.initial_calls == model.answer_calls == 1
    if draft.strip():
        assert result["answer"] == draft
        assert [c["chunk_id"] for c in result["citations"]] == ["s", "t"]
        assert result["error_code"] is None
    else:
        assert result["answer"] == UNKNOWN and result["citations"] == []
        assert result["error_code"] == "invalid_grounding"


class FakeModel:
    def __init__(self, *plans, answer=None):
        self.plans = iter(plans)
        self.result = answer or FinalAnswer(kind="unknown", answer="Not supported")
        self.initial_calls = 0
        self.answer_calls = 0
        self.initial_inputs = []
        self.answer_inputs = []

    def agent(self, *args):
        if not args[-1]:
            self.initial_calls += 1
            self.initial_inputs.append(deepcopy(args))
            return deepcopy(next(self.plans))
        self.answer_calls += 1
        self.answer_inputs.append(args)
        return self.result


class FakeTools:
    """Persist just the support fields needed to check graph transitions."""

    def __init__(self, order, *, passages=None, ticket=None):
        self.settings = SimpleNamespace(tool_output_guard_enabled=False)
        self.order = deepcopy(order)
        self.passages = passages or []
        self.ticket = ticket
        self.steps = []
        self.message_id = str(uuid4())
        self.ticket_calls = []
        self.handoffs = []
        self.context_calls = []
        self.customer_id = str(uuid4())
        self.conversation = {
            "id": str(uuid4()),
            "customer_id": self.customer_id,
            "order_id": order["id"] if order else None,
            "issue_type": ticket["issue_type"] if ticket else None,
            "ticket_id": ticket["id"] if ticket else None,
            "escalation_choice": "not_offered",
            "escalation_eligible": bool(ticket and ticket["response_status"] == "overdue"),
            "mode": "ai",
            "version": 1,
        }

    def resolve_order(self, number):
        assert number is None
        return OrderResolution("selected", self.conversation["order_id"])

    def list_customer_orders(self, *, limit, offset):
        return {"items": [{"order_number": self.order["order_number"], "id": self.order["id"]}]}

    def context(self, order_id, issue_type):
        if self.conversation["ticket_id"]:
            assert issue_type == self.conversation["issue_type"], "Case issue changed"
            assert order_id == self.conversation["order_id"], "Case order changed"
        self.context_calls.append((order_id, issue_type))
        self.conversation.update(order_id=order_id, issue_type=issue_type)
        self.conversation["version"] += 1
        return self.conversation

    def view_order_details(self, order_id):
        assert order_id == self.order["id"]
        return deepcopy(self.order)

    def search_policies(self, query, topic, diagnostics):
        return deepcopy(self.passages)

    def create_support_ticket(self, order, issue_type, **subject):
        self.ticket_calls.append(
            {"order_id": order["id"] if order else None, "issue_type": issue_type, **subject}
        )
        action = "reused" if self.ticket else "created"
        if self.ticket is None:
            self.ticket = make_ticket(issue_type)
        self.conversation["ticket_id"] = self.ticket["id"]
        return ticket_result(self.ticket, self.conversation, action=action, order=order)

    def refresh(self):
        pass

    def get_ticket_details(self):
        return {**self.ticket, "customer_id": self.customer_id}

    def escalate_to_human(self, **kwargs):
        self.handoffs.append(kwargs)
        self.conversation.update(
            confirmation_id=str(uuid4()), confirmation_question="Confirm live assistance?"
        )
        return self.conversation

    def verification_result(self):
        return AssistantTools.verification_result(self)


def ticket_call(issue, **args):
    return [call("create_support_ticket", issue_type=issue, description="Customer report", **args)]


def make_order(*, overdue=False, refund=False, split=False):
    item_id, parcel_id = str(uuid4()), str(uuid4())
    return {
        "id": str(uuid4()),
        "order_number": "DEMO-TEST",
        "status": "shipped",
        "delivery_overdue": overdue,
        "promised_delivery_at": "2030-01-01T00:00:00Z",
        "items": [{"id": item_id, "title_snapshot": "Blue T-shirt"}],
        "shipments": [
            {
                "id": parcel_id,
                "status": "in_transit" if split or overdue else "delivered",
                "delivery_overdue": overdue,
                "promised_delivery_at": "2030-01-01T00:00:00Z",
                "items": [{"order_item_id": item_id}],
            }
        ],
        "refunds": [{"id": str(uuid4()), "status": "pending", "overdue": True}] if refund else [],
    }


def make_ticket(issue_type="delivery_delay", *, due="2999-01-01T00:00:00Z", status="open"):
    return {
        "id": str(uuid4()),
        "ticket_number": "SUP-TEST",
        "issue_type": issue_type,
        "status": status,
        "response_due_at": due,
        "response_status": "overdue" if due.startswith("2000") else "pending",
    }


def run_turn(workflow, text, previous=None):
    state = {
        "text": text,
        "history": [],
        "answer": None,
        "order": None,
        "passages": [],
        "citations": [],
        "tool_steps": [],
        "handed_off": False,
        "pending_check": (previous or {}).get("pending_check"),
        "pending_item_name": (previous or {}).get("pending_item_name"),
    }
    workflow.tools.steps.clear()
    return workflow.graph().invoke(state)


@pytest.mark.parametrize(
    "message,response,reply",
    [
        ("Hello!", "greeting", "Hi! How can I help?"),
        ("Thank you", "thanks", "You're welcome!"),
        ("ok", "acknowledge", "Sure! Let me know if you need more help."),
    ],
)
def test_model_social_reply_ends_graph_before_evidence_actions_or_answer(
    message, response, reply, monkeypatch
):
    tools = FakeTools(None)
    model = FakeModel(FinalAnswer(kind="social", response=response))
    workflow = AssistantWorkflow(tools, model)

    def forbidden_step(_state):
        pytest.fail("A social reply entered the support workflow")

    monkeypatch.setattr(workflow, "run_tools", forbidden_step)
    result = run_turn(workflow, message)
    assert result["answer"] == reply
    assert result["citations"] == []
    assert model.initial_calls == 1 and model.answer_calls == 0
    assert tools.context_calls == tools.steps == []


@pytest.mark.parametrize("pending", [None, "delivery_checks", "missing_item_name"])
def test_social_acknowledgement_preserves_open_case_and_pending_work(pending):
    tools = FakeTools(make_order(overdue=True), ticket=make_ticket())
    tools.conversation["escalation_choice"] = "offered"
    before = deepcopy(tools.conversation)
    model = FakeModel(FinalAnswer(kind="social", response="thanks"))
    previous = {"pending_check": pending, "pending_item_name": "T-shirt"}
    result = run_turn(AssistantWorkflow(tools, model), "ok thanks", previous)
    assert result["answer"] == "You're welcome!"
    assert tools.conversation == before
    assert result["pending_check"] == pending
    assert result["pending_item_name"] == "T-shirt"
    assert tools.context_calls == tools.ticket_calls == tools.handoffs == tools.steps == []
    context = model.initial_inputs[0][2]
    assert context["ticket_linked"] and context["order_selected"]
    assert context["pending_check"] == pending
    assert context["pending_item_name"] == "T-shirt"
    assert context["escalation_choice"] == "offered"


@pytest.mark.parametrize(
    "fields",
    [
        {"answer": "Hi", "response": "handoff_queued"},
        {"answer": "Hi", "tools": ["search_policies"]},
        {"answer": "Hi", "tools": ["escalate_to_human"]},
        {"answer": "Hi", "issue_type": "policy_question"},
        {"answer": "Hi", "wants_human": True},
        {"answer": "Hi", "refuses_wait": True},
        {"answer": "Hi", "checks_confirmed": True},
        {"answer": "Hi", "order_number": "DEMO-TEST"},
        {"answer": "Hi", "document_query": "returns"},
        {"answer": "Hi", "document_topic": "returns"},
        {"answer": "Hi", "item_name": "T-shirt"},
    ],
)
def test_social_reply_cannot_carry_support_operations(fields):
    with pytest.raises(ValidationError):
        FinalAnswer(kind="social", **fields)


def test_ungrounded_reply_cannot_bypass_evidence():
    model = FakeModel(FinalAnswer(kind="grounded", answer="All returns are free"))
    assert run_turn(AssistantWorkflow(FakeTools(None), model), "Returns?")["answer"] == UNKNOWN


@pytest.mark.parametrize("issue", ["delivery_delay", "refund_delay"])
def test_verified_missed_promise_creates_ticket_without_offering_handoff(issue):
    tools = FakeTools(make_order(overdue=issue == "delivery_delay", refund=issue == "refund_delay"))
    model = FakeModel(
        order_call("refund" if issue == "refund_delay" else "tracking"), answer=ticket_call(issue)
    )
    result = run_turn(AssistantWorkflow(tools, model), "My order is late")
    assert len(tools.ticket_calls) == 1
    assert tools.ticket_calls[0]["subject_kind"] == (
        "shipment" if issue == "delivery_delay" else "refund"
    )
    assert tools.handoffs == []
    assert not tools.conversation["escalation_eligible"]
    assert "SUP-TEST" in result["answer"]
    assert "It is open" in result["answer"]
    assert "being reviewed" not in result["answer"]
    assert "wait" in result["answer"] and "human" not in result["answer"]
    assert model.answer_calls == 1


def test_model_delay_label_cannot_create_ticket_before_verified_deadline():
    tools = FakeTools(make_order())
    model = FakeModel(order_call("tracking"), answer=ticket_call("delivery_delay"))
    run_turn(AssistantWorkflow(tools, model), "Where is my late parcel?")
    assert tools.ticket_calls == []


def test_list_orders_is_a_read_even_when_delivery_is_late():
    tools = FakeTools(make_order(overdue=True))
    tools.conversation["order_id"] = None
    model = FakeModel([call("list_customer_orders")])
    result = run_turn(AssistantWorkflow(tools, model), "Which orders do I have?")
    assert result["selection"] == "order" and "DEMO-TEST" not in result["answer"]
    assert not tools.ticket_calls and not tools.context_calls and not model.answer_calls
    assert [step["tool"] for step in tools.steps] == ["list_customer_orders"]
    assert set(model.initial_inputs[0][2]["available_tools"]) == {
        "list_customer_orders",
        "search_policies",
        "escalate_to_human",
    }


def test_linked_order_is_authoritative_even_when_model_repeats_a_number():
    tools = FakeTools(make_order())
    model = FakeModel(
        [call("view_order_details", order_number=tools.order["order_number"])],
        answer=FinalAnswer(kind="grounded", response="details"),
    )
    result = run_turn(AssistantWorkflow(tools, model), "white cotton t shiret")
    assert tools.order["order_number"] in result["answer"]
    assert len(tools.steps) == 1 and not tools.context_calls
    specs = {s["name"]: s["parameters"]["properties"] for s in model.initial_inputs[0][3]}
    assert "order_number" not in specs["view_order_details"]
    assert "list_customer_orders" not in specs


def test_different_order_redirect_never_changes_scope():
    tools = FakeTools(make_order())
    model = FakeModel(FinalAnswer(kind="clarification", response="different_order"))
    result = run_turn(AssistantWorkflow(tools, model), "Can you check my other order?")
    assert "other order" in result["answer"]
    assert not tools.steps and not tools.context_calls


def test_selected_item_filters_split_shipments_and_refunds_by_id():
    order = make_order(refund=True)
    left, right = order["items"][0]["id"], str(uuid4())
    order["items"].append({**order["items"][0], "id": right})
    parcel = order["shipments"][0]
    parcel["tracking_number"] = "FIRST"
    order["shipments"].append(
        {
            **parcel,
            "id": str(uuid4()),
            "tracking_number": "SECOND",
            "items": [{"order_item_id": right}],
            "status": "in_transit",
        }
    )
    order["refunds"][0].update(order_item_id=left, reference="FIRST-REFUND")
    tools = FakeTools(order)
    for item_id, response, expected, excluded in [
        (left, "tracking", "FIRST", "SECOND"),
        (right, "tracking", "SECOND", "FIRST"),
        (right, "refund", "No refund", "FIRST-REFUND"),
        (left, "refund", "FIRST-REFUND", "No refund"),
    ]:
        tools.conversation["selected_order_item_id"] = item_id
        model = FakeModel(order_call(), answer=FinalAnswer(kind="grounded", response=response))
        result = run_turn(AssistantWorkflow(tools, model), "What about this one?")
        assert expected in result["answer"] and excluded not in result["answer"]
        assert [row["id"] for row in result["order"]["items"]] == [item_id]
    tools.conversation["selected_order_item_id"] = str(uuid4())
    result = run_turn(AssistantWorkflow(tools, FakeModel(order_call())), "Where is it?")
    assert result["error_code"] == "invalid_item" and not result.get("order")


def test_item_ticket_uses_selected_id_with_no_name_and_duplicate_titles():
    order = make_order()
    selected = str(uuid4())
    order["items"].append({**order["items"][0], "id": selected})
    order["shipments"][0]["items"].append({"order_item_id": selected})
    tools = FakeTools(order)
    tools.conversation["selected_order_item_id"] = selected
    model = FakeModel(order_call(), answer=ticket_call("damaged_product"))
    run_turn(AssistantWorkflow(tools, model), "It is damaged")
    assert tools.ticket_calls[0]["subject_id"] == selected


def test_order_lookup_supplies_guidance_without_triggering_an_unrelated_delay():
    tools = FakeTools(make_order(overdue=True))
    model = FakeModel(order_call())
    run_turn(AssistantWorkflow(tools, model), "Show my order details")
    evidence = model.answer_inputs[0][-1][0]["result"]
    assert evidence["data"]["order"]["order_number"] == "DEMO-TEST"
    assert any("promise" in rule for rule in evidence["guidance"])
    assert not tools.ticket_calls


def test_ticket_followup_does_not_repeat_order_read_or_write():
    tools = FakeTools(make_order(overdue=True), ticket=make_ticket())
    model = FakeModel([call("get_ticket_details")])
    answer = run_turn(AssistantWorkflow(tools, model), "When will my case be updated?")
    assert "SUP-TEST" in answer["answer"]
    assert [step["tool"] for step in tools.steps] == ["get_ticket_details"]
    assert not tools.ticket_calls and not model.answer_calls


def test_search_outage_does_not_trigger_unrequested_ticket(monkeypatch):
    tools = FakeTools(make_order(overdue=True))

    def unavailable(**_kwargs):
        raise RetrievalUnavailable("retrieval_index_not_ready")

    monkeypatch.setattr(tools, "search_policies", unavailable)
    plan = order_call("tracking") + policy()
    result = run_turn(AssistantWorkflow(tools, FakeModel(plan)), "My order is late. What now?")
    assert "unavailable" in result["answer"] and not tools.ticket_calls
    assert tools.steps[1]["error_code"] == "retrieval_unavailable"


def test_return_eligibility_can_read_a_late_order_without_opening_a_delay_case():
    tools = FakeTools(
        make_order(overdue=True, refund=True),
        passages=[
            {
                "chunk_id": "returns",
                "document_id": "d1",
                "title": "Returns",
                "reference": "returns.md",
                "content": "Returns depend on category.",
            }
        ],
    )
    model = FakeModel(order_call() + policy())
    run_turn(AssistantWorkflow(tools, model), "Can I return my T-shirt?")
    assert [step["tool"] for step in tools.steps] == ["view_order_details", "search_policies"]
    assert not tools.ticket_calls


@pytest.mark.parametrize(
    "issue, collection, field",
    [
        ("delivery_delay", "shipments", "tracking_number"),
        ("refund_delay", "refunds", "reference"),
    ],
)
def test_multiple_delays_wait_for_reference_before_writing(issue, collection, field):
    order = make_order(overdue=True, refund=True)
    records = order[collection]
    records[0][field] = "REFERENCE-A"
    records.append({**records[0], "id": str(uuid4()), field: "REFERENCE-B"})
    tools = FakeTools(order)
    workflow = AssistantWorkflow(tools, FakeModel(order_call(), answer=ticket_call(issue)))
    first = run_turn(workflow, "Where is it?")
    assert "REFERENCE-B" in first["answer"] and not tools.ticket_calls
    for ref in ["unrelated", "REFERENCE-B"]:
        model = FakeModel(order_call(), answer=ticket_call(issue, reference=ref))
        run_turn(AssistantWorkflow(tools, model), ref)
    assert len(tools.ticket_calls) == 1
    assert tools.ticket_calls[0]["subject_id"] == records[1]["id"]


def test_existing_case_followup_preserves_issue_and_reports_missed_support_deadline():
    tools = FakeTools(make_order(), ticket=make_ticket(due="2000-01-01T00:00:00Z"))
    result = run_turn(
        AssistantWorkflow(tools, FakeModel([call("get_ticket_details")])),
        "Any update on my order?",
    )
    assert "support response deadline has passed" in result["answer"]
    assert "new confirmed response time" in result["answer"]
    assert "connect to a human" in result["answer"] and not tools.handoffs
    assert tools.ticket_calls == []
    assert tools.conversation["issue_type"] == "delivery_delay"


def test_followup_reads_current_progress_without_another_write_or_offer():
    ticket = make_ticket(due="2000-01-01T00:00:00Z", status="in_review")
    ticket.update(response_status="updated", progress_summary="Carrier trace started.")
    tools = FakeTools(make_order(overdue=True), ticket=ticket)
    result = run_turn(
        AssistantWorkflow(tools, FakeModel([call("get_ticket_details")])), "Any news?"
    )
    assert "posted an update" in result["answer"] and "being reviewed" in result["answer"]
    assert "deadline" not in result["answer"] and "connect" not in result["answer"]
    assert not tools.ticket_calls and not tools.handoffs


@pytest.mark.parametrize("reason", ["payment_fraud", "account_compromise", "customer_requested"])
def test_agent_requests_verification_without_ticket_or_order(reason):
    tools = FakeTools(None)
    model = FakeModel([call("escalate_to_human", reason=reason, summary="help")])
    result = run_turn(AssistantWorkflow(tools, model), "I need help")
    assert result["answer"] == "Confirm live assistance?"
    assert not result["handed_off"] and not tools.ticket_calls
    assert tools.handoffs == [{"reason": reason, "summary": "help"}]


@pytest.mark.parametrize("issue", ["missing_item", "wrong_product", "damaged_product"])
def test_item_requests_need_an_order_and_unique_item(issue):
    tools = FakeTools(make_order())
    model = FakeModel(ticket_call(issue, item_name="T-shirt"))
    run_turn(AssistantWorkflow(tools, model), "help")
    assert not tools.ticket_calls
    for name in [None, "unknown", "T-shirt"]:
        model = FakeModel(order_call(), answer=ticket_call(issue, item_name=name))
        run_turn(AssistantWorkflow(tools, model), "T-shirt")
    assert len(tools.ticket_calls) == 1
    assert tools.ticket_calls[0]["subject_id"] == tools.order["items"][0]["id"]


def test_item_in_separate_undelivered_parcel_is_explained_before_escalation():
    tools = FakeTools(make_order(split=True))
    result = run_turn(
        AssistantWorkflow(
            tools,
            FakeModel(
                order_call("missing_item", item_name="T-shirt"),
                answer=ticket_call("missing_item", item_name="T-shirt"),
            ),
        ),
        "The T-shirt is missing",
    )
    assert "separate parcel" in result["answer"]
    assert "in transit" in result["answer"]
    assert tools.handoffs == tools.ticket_calls == []


@pytest.mark.parametrize(
    "cited,supported",
    [(["source-1"], True), ([], False), (["invented"], False), (["source-1", "invented"], False)],
)
@pytest.mark.parametrize(
    "message", ["What is the return window?", "Hi, what is the return window?"]
)
def test_policy_answers_require_retrieved_valid_citations(cited, supported, message):
    source = {
        "chunk_id": "source-1",
        "document_id": "doc-1",
        "title": "Returns",
        "reference": "policies/returns.md",
        "text": "Eligible returns: seven days.",
    }
    tools = FakeTools(None, passages=[source])
    model = FakeModel(
        policy(),
        answer=FinalAnswer(
            kind="grounded",
            answer="Eligible returns are within seven days.",
            cited_chunk_ids=cited,
        ),
    )
    result = run_turn(AssistantWorkflow(tools, model), message)
    assert tools.steps[0]["tool"] == "search_policies"
    assert (result["answer"] != UNKNOWN) is supported
    assert bool(result["citations"]) is supported
    if supported:
        assert result["answer"] == "Eligible returns are within seven days."
        assert result["citations"][0]["reference"] == "policies/returns.md"


def test_ok_after_policy_does_not_fetch_again_or_offer_handoff():
    tools = FakeTools(
        None,
        passages=[
            {
                "chunk_id": "source-1",
                "document_id": "doc-1",
                "title": "Returns",
                "reference": "policies/returns.md",
                "content": "The return window is seven days.",
            }
        ],
    )
    model = FakeModel(
        policy(),
        FinalAnswer(kind="social", response="acknowledge"),
        answer=FinalAnswer(kind="grounded", answer="Seven days.", cited_chunk_ids=["source-1"]),
    )
    workflow = AssistantWorkflow(tools, model)
    first = run_turn(workflow, "What is the return policy?")
    before = deepcopy(tools.conversation)
    tools.context_calls.clear()
    result = run_turn(workflow, "ok", first)
    assert result["answer"] != UNKNOWN
    assert result["citations"] == []
    assert tools.steps == tools.context_calls == []
    assert tools.conversation == before
    assert model.initial_calls == 2 and model.answer_calls == 1


def test_no_retrieved_evidence_returns_unknown_without_answer_call():
    tools, model = FakeTools(None), FakeModel(policy())
    result = run_turn(AssistantWorkflow(tools, model), "What warranty covers a meteor strike?")
    assert result["answer"] == UNKNOWN
    assert model.answer_calls == 0
    assert not tools.conversation["escalation_eligible"]


def test_tool_rejects_foreign_subject_before_support_side_effect():
    order = make_order(overdue=True)
    tools = AssistantTools(None, None, {"customer_id": str(uuid4())}, str(uuid4()))
    with pytest.raises(ValueError, match="not verified"):
        tools.create_support_ticket(
            order,
            "delivery_delay",
            subject_kind="shipment",
            subject_id=str(uuid4()),
            description="Late",
        )


@pytest.mark.parametrize("issue,subject", [("delivery_delay", "order"), ("refund_delay", "refund")])
def test_tool_rechecks_missed_promise_before_support_side_effect(issue, subject):
    order = make_order(refund=True)
    order["refunds"][0]["overdue"] = False
    subject_id = order["id"] if subject == "order" else order["refunds"][0]["id"]
    tools = AssistantTools(None, None, {"customer_id": str(uuid4())}, str(uuid4()))
    with pytest.raises(ValueError, match="No missed"):
        tools.create_support_ticket(
            order, issue, subject_kind=subject, subject_id=subject_id, description="Late"
        )


def test_operation_keys_are_stable_per_message_and_action():
    tools = AssistantTools(None, None, {}, str(uuid4()))
    assert tools.operation_key("handoff") == tools.operation_key("handoff")
    assert tools.operation_key("handoff") != tools.operation_key("ticket:delivery_delay")


@pytest.fixture
def model_settings():
    return SimpleNamespace(
        google_api_key=SecretStr("fake-test-key"), llm_model="test-model", llm_timeout_seconds=5
    )


def test_provider_json_is_validated_and_usage_is_recorded(monkeypatch, model_settings):
    calls = []

    class Provider:
        def __init__(self, **_options):
            pass

        def invoke(self, messages):
            calls.append(messages)
            return SimpleNamespace(
                content='```json\n{"kind":"social","answer":"Hello!"}\n```',
                usage_metadata={"input_tokens": 12, "output_tokens": 6},
            )

    monkeypatch.setattr(model_module, "ChatGoogleGenerativeAI", Provider)
    model = ChatModel(model_settings)
    result = model.agent("Hi", [], {})
    assert result.answer == "Hello!"
    assert model.usage == {"input_tokens": 12, "output_tokens": 6}
    assert len(calls) == 1


@pytest.mark.parametrize(
    "output",
    [
        "not json",
        '{"tools":["issue_refund"]}',
        '{"tools":["create_support_ticket"]}',
        '{"issue_type":"other","execute":"something"}',
        '{"route":"conversation"}',
        '{"route":"conversation","direct_response":"Hi","tools":["connect_to_human"]}',
        '{"route":"support","direct_response":"Refund issued"}',
        '{"route":"anything","direct_response":"Hi"}',
    ],
)
def test_provider_cannot_add_unrecognized_tools_or_fields(monkeypatch, model_settings, output):
    class Provider:
        def __init__(self, **_options):
            pass

        def invoke(self, _messages):
            return SimpleNamespace(content=output)

    monkeypatch.setattr(model_module, "ChatGoogleGenerativeAI", Provider)
    with pytest.raises(ModelUnavailable, match="^invalid_model_output$"):
        ChatModel(model_settings).agent("Issue a refund", [], {})


def test_provider_errors_return_safe_category_without_request_details(monkeypatch, model_settings):
    class Provider:
        def __init__(self, **_options):
            pass

        def invoke(self, _messages):
            raise RuntimeError("429 RESOURCE_EXHAUSTED request with fake-test-key")

    monkeypatch.setattr(model_module, "ChatGoogleGenerativeAI", Provider)
    with pytest.raises(ModelUnavailable, match="^model_rate_limited$") as caught:
        ChatModel(model_settings).agent("Hello", [], {})
    assert "fake-test-key" not in str(caught.value)


def test_unconfigured_provider_fails_before_network(model_settings):
    model_settings.google_api_key = None
    with pytest.raises(ModelUnavailable, match="^model_not_configured$"):
        ChatModel(model_settings).agent("Hello", [], {})


def test_order_tool_reads_owned_postgres_source_without_payment_or_address(pg_session):
    order = pg_session.scalar(select(Order).order_by(Order.placed_at).limit(1))
    assert order is not None, "Seed demo orders before running PostgreSQL tests"
    tools = AssistantTools(pg_session, None, {"customer_id": str(order.customer_id)}, str(uuid4()))
    facts = tools.view_order_details(str(order.id))
    assert facts["order_number"] == order.order_number
    assert "shipping_address_snapshot" not in facts
    assert "payment_snapshot" not in facts
    tools.conversation["customer_id"] = str(uuid4())
    with pytest.raises(HTTPException) as caught:
        tools.view_order_details(str(order.id))
    assert caught.value.status_code == 404


def test_agent_uses_order_evidence_to_choose_policy_and_refreshes_tools():
    tools = FakeTools(
        make_order(),
        passages=[
            {
                "chunk_id": "window",
                "document_id": "doc",
                "title": "Returns",
                "reference": "returns.md",
                "content": "Return unused shirts within seven days.",
            }
        ],
    )
    rounds = []

    def agent(text, history, context, definitions, results):
        rounds.append([spec["name"] for spec in definitions])
        if len(rounds) == 1:
            assert not results and "get_ticket_details" not in rounds[-1]
            return order_call()
        if len(rounds) == 2:
            result = results[0]["result"]
            assert result["guidance"] and result["evidence"]
            item = result["data"]["order"]["items"][0]["title_snapshot"]
            tools.conversation.update(ticket_id="new")
            return [call("search_policies", query="returns for " + item)]
        assert "get_ticket_details" in rounds[-1]
        assert results[0]["result"]["data"]["passages"][0]["chunk_id"] == "window"
        return FinalAnswer(
            kind="grounded",
            answer="Return unused shirts within seven days.",
            cited_chunk_ids=["window"],
        )

    result = run_turn(AssistantWorkflow(tools, SimpleNamespace(agent=agent)), "Can I return it?")
    assert len(rounds) == 3
    assert result["citations"][0]["chunk_id"] == "window"
    assert not result["calls"] and not result["results"] and not tools.ticket_calls


@pytest.mark.parametrize(
    "bad",
    [
        [call("create_support_ticket")],
        [call("escalate_to_human")],
        [call("search_policies", query="refund", customer_id="foreign")],
        order_call("tracking"),
        [call("get_ticket_details")],
    ],
)
def test_reject_entire_invalid_batch_before_mutation(bad):
    tools = FakeTools(make_order(overdue=True))
    result = run_turn(
        AssistantWorkflow(tools, FakeModel(order_call("tracking") + bad)), "My order is late"
    )
    assert not tools.steps and not tools.ticket_calls and not tools.context_calls
    assert "SUP-" not in result["answer"]


@pytest.mark.parametrize("rounds,limit,expected_reads", [(1, 6, 1), (3, 1, 1), (3, 6, 1)])
def test_limits_and_duplicate_calls_stop_agent(rounds, limit, expected_reads):
    tools = FakeTools(make_order())
    model = SimpleNamespace(agent=lambda *_: order_call())
    result = run_turn(
        AssistantWorkflow(tools, model, max_rounds=rounds, max_tool_calls=limit), "Read order"
    )
    assert result["answer"] == UNKNOWN
    assert len(tools.steps) == expected_reads
    assert result["rounds"] == min(rounds, 2)


@pytest.mark.parametrize(
    "message", ["Where is my order?", "Yes, I checked", "Speak to a person", "My card was stolen"]
)
def test_workflow_never_injects_calls(message):
    tools = FakeTools(make_order(overdue=True))
    result = run_turn(AssistantWorkflow(tools, FakeModel(clarify())), message)
    assert result["answer"] == "What do you need help with?"
    assert not tools.steps and not tools.ticket_calls and not tools.handoffs


def test_reject_competing_valid_actions_before_execution():
    tools = FakeTools(make_order(overdue=True))
    batch = ticket_call("delivery_delay") + [
        call("escalate_to_human", reason="customer_requested", summary="help")
    ]
    result = run_turn(AssistantWorkflow(tools, FakeModel(batch)), "Help")
    assert result["answer"] == UNKNOWN
    assert not tools.steps and not tools.handoffs and not tools.ticket_calls


def test_gemini_sdk_pairs_signed_calls_and_uses_fresh_schemas_without_network(
    monkeypatch, model_settings
):
    from google.genai import types
    from google.genai.models import Models

    def reply(*parts):
        return types.GenerateContentResponse(
            candidates=[
                types.Candidate(
                    content=types.Content(role="model", parts=parts), finish_reason="STOP"
                )
            ]
        )

    requests = []

    def generate(self, **kwargs):
        requests.append(kwargs)
        if len(requests) == 1:
            return reply(
                types.Part(
                    function_call=types.FunctionCall(name="view_order_details", args={}),
                    thought_signature=b"test-signature",
                ),
                types.Part(
                    function_call=types.FunctionCall(
                        name="search_policies", args={"query": "returns"}
                    )
                ),
            )
        return reply(
            types.Part(
                text='{"kind":"grounded","answer":"Seven days.","cited_chunk_ids":["source"]}'
            )
        )

    monkeypatch.setattr(Models, "generate_content", generate)
    model_settings.llm_model = "gemini-3.5-flash-lite"
    tools = FakeTools(
        make_order(),
        passages=[
            {
                "chunk_id": "source",
                "document_id": "doc",
                "title": "Returns",
                "reference": "returns.md",
                "content": "Seven days.",
            }
        ],
    )
    result = run_turn(AssistantWorkflow(tools, ChatModel(model_settings)), "Can I return this?")
    assert len(requests) == 2 and result["answer"] == "Seven days."
    names = [f.name for t in requests[0]["config"].tools for f in t.function_declarations]
    assert set(names) == {
        "view_order_details",
        "search_policies",
        "create_support_ticket",
        "escalate_to_human",
    }
    assistant, responses = requests[1]["contents"][-2:]
    assert assistant.parts[0].thought_signature == b"test-signature"
    assert [part.function_response.name for part in responses.parts] == [
        "view_order_details",
        "search_policies",
    ]
    assert all(p.function_response.response["guidance"] for p in responses.parts)
    assert "test-signature" not in str(result)


@pytest.mark.parametrize(
    "message",
    [
        "It was delivered to someone else.",
        "I don't want to talk to a human.",
        "How do I prevent unauthorized card charges?",
    ],
)
def test_general_questions_and_negations_never_grant_consent(message):
    tools = FakeTools(make_order(), ticket=make_ticket(due="2000-01-01T00:00:00Z"))
    result = run_turn(AssistantWorkflow(tools, FakeModel(clarify())), message)
    assert not result["handed_off"] and not tools.context_calls and not tools.ticket_calls


def test_order_alone_cannot_substitute_for_empty_policy_results():
    tools = FakeTools(make_order())
    model = FakeModel(
        order_call() + policy(), answer=FinalAnswer(kind="grounded", answer="Returns are free.")
    )
    result = run_turn(AssistantWorkflow(tools, model), "Can I return it?")
    assert result["answer"] == UNKNOWN and not model.answer_calls
    assert not tools.ticket_calls


@pytest.mark.parametrize("kind", ["social", "grounded", "clarification"])
def test_model_prose_cannot_confirm_a_fabricated_ticket(kind):
    tools = FakeTools(make_order())
    draft = FinalAnswer(kind=kind, answer="I created ticket SUP-123.")
    model = FakeModel(order_call(), answer=draft) if kind == "grounded" else FakeModel(draft)
    result = run_turn(AssistantWorkflow(tools, model), "Please check")
    assert result["answer"] == UNKNOWN and not tools.ticket_calls


@pytest.mark.parametrize(
    "kind,response",
    [("social", "greeting"), ("clarification", "ask_order"), ("grounded", "tracking")],
)
def test_arbitrary_model_prose_is_never_used_as_confirmation(kind, response):
    tools = FakeTools(make_order())
    draft = FinalAnswer(kind=kind, response=response, answer="Your complaint has been registered.")
    model = FakeModel(order_call(), answer=draft) if kind == "grounded" else FakeModel(draft)
    result = run_turn(AssistantWorkflow(tools, model), "Please check")
    assert result["answer"] != UNKNOWN
    assert "registered" not in result["answer"]
    assert not tools.ticket_calls


@pytest.mark.parametrize("tracking", [None, "IN-TRANSIT", "OTHER", "DELIVERED"])
def test_dispute_scoped_to_customer_parcel(tracking):
    order = make_order(split=True)
    order["shipments"][0]["tracking_number"] = "IN-TRANSIT"
    delivered_id = str(uuid4())
    order["shipments"].append(
        {
            "id": delivered_id,
            "status": "delivered",
            "tracking_number": "DELIVERED",
            "delivery_overdue": False,
            "items": [],
        }
    )
    tools = FakeTools(order)
    model = FakeModel(
        order_call("delivery_dispute"),
        answer=[
            call(
                "escalate_to_human",
                reason="delivered_not_received",
                summary="Reported missing parcel",
                tracking_number=tracking,
            )
        ],
    )
    result = run_turn(AssistantWorkflow(tools, model), "It says delivered but I don't have it.")
    assert not tools.ticket_calls
    assert not result["handed_off"]
    if tracking == "DELIVERED":
        assert tools.handoffs[0]["shipment_id"] == delivered_id
    else:
        assert not tools.handoffs
        assert "Which parcel" in result["answer"] or "not marked as delivered" in result["answer"]


def test_live_chat_selection(request):
    """Exercise the real agent with fictional records and no connection to Support."""
    if not request.config.getoption("--live-agent"):
        pytest.skip("Use --live-agent for synthetic order and item selection")
    from ecommerce_api.config import Settings

    settings = Settings(environment="test", llm_log_responses=False)
    order = make_order()
    tools = FakeTools(order)
    tools.conversation["order_id"] = None
    question = "Where is my blue T-shirt?"
    general = run_turn(AssistantWorkflow(tools, ChatModel(settings)), question)
    assert general.get("selection") == "order", general.get("answer")
    tools.conversation.update(order_id=order["id"], selected_order_item_id=order["items"][0]["id"])
    for text in (question, "Where is it?", "Can you check a different order instead?"):
        result = (
            AssistantWorkflow(tools, ChatModel(settings))
            .graph()
            .invoke({"text": text, "order_number": order["order_number"], "history": []})
        )
        print(text, result["answer"])
        if text == question or text == "Where is it?":
            assert "delivered" in result["answer"] and "Blue T-shirt" in result["answer"]
        else:
            assert "other order" in result["answer"]
    assert not tools.ticket_calls and not tools.handoffs and not tools.context_calls


@pytest.mark.parametrize("scenario", ["fraud", "delay", "tracking", "policy", "ticket", "dispute"])
def test_live_agent_route(request, scenario):
    """Opt-in live Gemini, with synthetic records and no database or support service."""
    if not request.config.getoption("--live-agent"):
        pytest.skip("Use --live-agent with a configured Gemini key for synthetic tool selection")
    from ecommerce_api.config import Settings

    settings = Settings(environment="test", llm_log_responses=False)
    if not settings.google_api_key:
        pytest.fail("Load the e-commerce environment for --live-agent")
    model = ChatModel(settings)
    order = make_order(overdue=scenario == "delay", split=scenario == "tracking")
    if scenario == "delay":
        order["promised_delivery_at"] = order["shipments"][0]["promised_delivery_at"] = (
            "2020-01-01T00:00:00Z"
        )
    if scenario == "dispute":
        order["status"] = "delivered"
    tools = FakeTools(
        order if scenario not in {"fraud", "policy"} else None,
        ticket=make_ticket() if scenario == "ticket" else None,
        passages=[
            {
                "document_id": "demo-doc",
                "chunk_id": "demo-chunk",
                "title": "Returns",
                "reference": "Demo policy",
                "content": "Unused shoes can be returned within seven days.",
            }
        ],
    )
    text, expected = {
        "fraud": (
            "I did not authorize this payment. Please get urgent help.",
            ["escalate_to_human"],
        ),
        "delay": (
            "The selected delivery is overdue. Please investigate.",
            ["view_order_details", "create_support_ticket"],
        ),
        "tracking": ("Where is my package?", ["view_order_details"]),
        "policy": ("How long do I have to return unused shoes?", ["search_policies"]),
        "ticket": ("What is the status of my existing ticket?", ["get_ticket_details"]),
        "dispute": (
            "My order is marked delivered but I haven't received it.",
            ["view_order_details", "escalate_to_human"],
        ),
    }[scenario]
    result = run_turn(AssistantWorkflow(tools, model, max_rounds=3), text)
    actual = [step["tool"] for step in tools.steps]
    print(scenario, actual, "rounds", result["rounds"], model.usage)
    assert actual == expected
    assert result["answer"] and result["answer"] != UNKNOWN
    assert not result["handed_off"]
    assert bool(tools.ticket_calls) == (scenario == "delay")
    if scenario in {"fraud", "dispute"}:
        assert tools.handoffs[0]["reason"] == (
            "payment_fraud" if scenario == "fraud" else "delivered_not_received"
        )
    if scenario == "policy":
        assert [c["chunk_id"] for c in result["citations"]] == ["demo-chunk"]
