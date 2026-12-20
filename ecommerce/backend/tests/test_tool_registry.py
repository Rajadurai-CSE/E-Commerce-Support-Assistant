"""Public tools tested without an agent, provider, vector model or live support host."""

from copy import deepcopy
from unittest.mock import Mock
from uuid import uuid4

import pytest
from sqlalchemy import select

from ecommerce_api.ai import tools
from ecommerce_api.ai.guardrails import GuardUnavailable, Screening
from ecommerce_api.ai.tool_contracts import TOOLS, ToolResult
from ecommerce_api.ai.tool_registry import ToolRegistry
from ecommerce_api.ai.tools import AssistantTools
from ecommerce_api.commerce.models import Order
from ecommerce_api.commerce.order_support import assess_delay
from ecommerce_api.config import Settings
from ecommerce_api.support_client import SupportError

READS = {"list_customer_orders", "view_order_details", "search_policies"}


@pytest.fixture
def registry(monkeypatch):
    message_id = str(uuid4())
    conv = {
        "id": str(uuid4()),
        "customer_id": str(uuid4()),
        "mode": "ai",
        "version": 1,
        "ticket_id": None,
        "order_id": None,
        "escalation_eligible": False,
        "messages": [{"id": message_id, "sender_type": "customer", "content": "Connect me"}],
    }
    support = Mock()
    support.conversation.side_effect = lambda *_: deepcopy(conv)
    guard = Mock()
    guard.screen.side_effect = lambda text, source: Screening("poison" in text, 0, 1)
    monkeypatch.setattr("ecommerce_api.ai.tool_registry.get_guard", lambda _: guard)
    settings = Settings(tool_output_guard_enabled=True)
    return ToolRegistry(AssistantTools(None, support, conv, message_id, settings=settings))


def names(registry):
    return {spec["name"] for spec in registry.definitions()}


def link_ticket(registry):
    conv = registry.tools.conversation
    conv.update(ticket_id=str(uuid4()), issue_type="delivery_delay")
    case = {
        "id": conv["ticket_id"],
        "customer_id": conv["customer_id"],
        "ticket_number": "SUP-1",
        "status": "open",
        "issue_type": conv["issue_type"],
        "response_status": "pending",
        "response_due_at": "2030-01-01T00:00:00Z",
        "remaining_minutes": 320,
        "description": "private customer text",
        "conversation": conv,
        "commerce_context": {"customer_name": "private name"},
        "events": [{"summary": "private note"}],
    }
    registry.tools.support.request.return_value = case
    return case


def test_schema_and_dynamic_permissions(registry):
    assert names(registry) == READS | {"create_support_ticket", "escalate_to_human"}
    link_ticket(registry)
    assert names(registry) == READS | {"get_ticket_details", "escalate_to_human"}
    registry.tools.conversation["escalation_eligible"] = True
    assert names(registry) == set(TOOLS) - {"create_support_ticket"}
    for spec in registry.definitions():
        assert spec["parameters"]["additionalProperties"] is False
        assert spec["description"]
        assert spec["name"] in TOOLS


@pytest.mark.parametrize("mode", ["human", "waiting_for_human", "closed", "follow_up", None])
def test_every_tool_is_denied_outside_ai_mode(registry, mode):
    link_ticket(registry)
    registry.tools.conversation.update(mode=mode, escalation_eligible=True)
    assert not registry.definitions()
    for name in TOOLS:
        result = registry.execute(name, {})
        assert result.status == "denied" and not result.allowed_actions
    assert not registry.tools.support.mock_calls


@pytest.mark.parametrize(
    "name,args",
    [
        ("list_customer_orders", {"customer_id": "someone-else"}),
        ("list_customer_orders", {"limit": True}),
        ("list_customer_orders", {"offset": -1}),
        ("view_order_details", {"order_id": "someone-else"}),
        ("view_order_details", {"purpose": "delivery_delay"}),
        ("view_order_details", {"order_number": "  "}),
        ("get_ticket_details", {"ticket_id": "other-ticket"}),
        ("search_policies", {"query": "   "}),
        ("search_policies", {"query": "x" * 2001}),
        ("search_policies", {"query": "returns", "topic": "invalid"}),
        ("escalate_to_human", {"consent": True}),
        ("escalate_to_human", {"summary": "private text"}),
    ],
)
def test_model_arguments_cannot_set_scope_or_permission(registry, name, args):
    link_ticket(registry)
    registry.tools.conversation["escalation_eligible"] = True
    result = registry.execute(name, args)
    assert result.error.code == "invalid_arguments"
    assert not result.completed_actions and not registry.tools.support.mock_calls
    assert "private" not in result.model_dump_json() + str(registry.tools.steps)


@pytest.mark.parametrize("name", ["context", "delete_ticket", "reopen", "private input"])
def test_no_dynamic_dispatch_to_internal_operations(registry, name):
    result = registry.execute(name, {})
    assert result.error.code == "unknown_tool"
    assert registry.tools.steps[-1]["tool"] == "unknown"
    assert not registry.tools.support.mock_calls


def test_policy_evidence_is_screened_citable_and_separate_from_guidance(registry, monkeypatch):
    passage = {
        "chunk_id": "c1",
        "document_id": "d1",
        "title": "Returns",
        "reference": "returns.md",
        "content": "private example",
    }
    monkeypatch.setattr(
        tools,
        "search_documents",
        lambda *a, **kw: [
            passage,
            dict(passage, chunk_id="c2", title="poison"),
            {"chunk_id": "uncitable"},
        ],
    )
    result = registry.execute("search_policies", {"query": "private query"})
    assert result.status == "success" and result.data["passages"] == [passage]
    assert [e.id for e in result.evidence] == ["c1"]
    assert not result.completed_actions and set(result.allowed_actions) == names(registry)
    assert "private" not in str(result.guidance) + str(registry.tools.steps)
    assert registry.tools.steps[-1]["source_ids"] == ["c1"]
    assert ToolResult.model_validate_json(result.model_dump_json()) == result
    assert set(result.model_dump()) == {
        "status",
        "data",
        "evidence",
        "guidance",
        "allowed_actions",
        "completed_actions",
        "error",
    }
    registry.output_guard.screen.side_effect = GuardUnavailable("prompt_guard_not_ready")
    failed = registry.execute("search_policies", {"query": "returns"})
    assert failed.error.code == "guard_unavailable" and not failed.data


def test_ticket_is_linked_and_customer_visible_only(registry):
    assert registry.execute("get_ticket_details", {}).status == "denied"
    ticket = link_ticket(registry)
    result = registry.execute("get_ticket_details", {})
    assert result.status == "success" and not result.completed_actions
    assert result.data["ticket"]["remaining_minutes"] == 320
    assert "private" not in result.model_dump_json()
    assert not result.data["escalation_eligible"]
    assert any("waiting" in line for line in result.guidance)
    registry.tools.support.request.assert_called_once_with(
        "GET", f"/api/v1/customers/{ticket['customer_id']}/tickets/{ticket['id']}"
    )
    ticket["customer_id"] = str(uuid4())
    denied = registry.execute("get_ticket_details", {})
    assert denied.status == "denied" and not denied.data


def test_structured_order_and_ticket_data_skip_screening(registry):
    link_ticket(registry)
    registry.tools.list_customer_orders = Mock(
        return_value={"items": [{"id": "1", "order_number": "DEMO-1"}]}
    )
    assert registry.execute("get_ticket_details", {}).status == "success"
    assert registry.execute("list_customer_orders", {}).status == "success"
    registry.output_guard.screen.assert_not_called()


@pytest.mark.parametrize(
    "item,events,expected",
    [
        ({"title_snapshot": "poison"}, [], "denied"),
        ({"attributes_snapshot": {"color": "poison"}}, [], "denied"),
        ({}, [{"description": "poison"}], "denied"),
        ({}, [{"location": "poison"}], "denied"),
        ({"title_snapshot": "Blue shirt"}, [{"description": "Dispatched"}], "success"),
        ({}, [], "success"),
    ],
)
def test_only_external_order_text_is_screened(registry, item, events, expected):
    registry.tools.resolve_order = Mock(return_value=Mock(status="found", order_id="1"))
    registry.tools.view_order_details = Mock(
        return_value={
            "id": "1",
            "order_number": "DEMO-1",
            "status": "shipped",
            "delivery_overdue": False,
            "items": [{"id": "2", **item}],
            "shipments": [{"id": "3", "delivery_overdue": False, "events": events}],
            "refunds": [{"id": "4", "overdue": False, "reference": "REF-123"}],
        }
    )
    result = registry.execute("view_order_details", {})
    assert result.status == expected
    screen = registry.output_guard.screen
    if item or events:
        assert screen.call_count == 1 and screen.call_args.kwargs == {"source": "order_text"}
        assert "DEMO-1" not in str(screen.call_args) and "REF-123" not in str(screen.call_args)
    else:
        screen.assert_not_called()
    if expected == "denied":
        assert result.error.code == "unsafe_tool_result"
        assert not result.data and not result.evidence and not result.allowed_actions
        assert "poison" not in result.model_dump_json() + str(registry.tools.steps)


def test_disabled_guard_still_sanitizes_and_requires_citable_policy_data(registry, monkeypatch):
    registry.tools.settings.tool_output_guard_enabled = False
    monkeypatch.setattr(
        "ecommerce_api.ai.tool_registry.get_guard", lambda _: pytest.fail("loaded detector")
    )
    registry.tools.search_policies = Mock(
        return_value=[
            {"chunk_id": "incomplete"},
            {
                "document_id": "d",
                "chunk_id": "c",
                "reference": "returns.md",
                "title": "Returns",
                "text": "Card 4111111111111111",
            },
        ]
    )
    result = registry.execute("search_policies", {"query": "returns"})
    assert [e.id for e in result.evidence] == ["c"]
    assert "4111111111111111" not in result.model_dump_json()


@pytest.mark.parametrize(
    "change",
    [
        {"mode": "human"},
        {"version": 2},
        {"ticket_id": str(uuid4())},
        {"customer_id": str(uuid4())},
    ],
)
def test_handoff_rechecks_after_binding(registry, change):
    link_ticket(registry)
    current = registry.tools.conversation
    current.update(escalation_eligible=True, request_state="insisted")
    assert "escalate_to_human" in names(registry)
    registry.tools.support.conversation.side_effect = lambda *_: {**current, **change}
    result = registry.execute(
        "escalate_to_human", {"reason": "customer_requested", "summary": "help"}
    )
    assert result.status == "denied" and "escalate_to_human" not in result.allowed_actions
    registry.tools.support.handoff.assert_not_called()


def test_handoff_needs_request_and_backend_acceptance(registry):
    link_ticket(registry)
    support = registry.tools.support
    assert registry.execute("escalate_to_human", {}).status == "error"
    support.handoff.assert_not_called()
    support.handoff.side_effect = SupportError(409, "consent_required", "private reason")
    failed = registry.execute(
        "escalate_to_human", {"reason": "customer_requested", "summary": "help"}
    )
    assert failed.status == "denied" and "private" not in failed.model_dump_json()
    assert not failed.completed_actions
    support.handoff.side_effect = None
    support.handoff.return_value = {
        **registry.tools.conversation,
        "mode": "waiting_for_human",
        "handoff_id": str(uuid4()),
    }
    result = registry.execute(
        "escalate_to_human", {"reason": "customer_requested", "summary": "help"}
    )
    assert result.completed_actions == ["handoff_queued"]
    assert not result.allowed_actions and not registry.definitions()
    assert (
        registry.execute(
            "escalate_to_human", {"reason": "customer_requested", "summary": "help"}
        ).status
        == "denied"
    )
    assert support.handoff.call_count == 2
    assert support.handoff.call_args_list[0] == support.handoff.call_args_list[1]


def test_owned_commerce_reads_and_mandatory_ticket_result(pg_session, registry):
    order = pg_session.scalar(select(Order).where(Order.order_number == "DEMO-1002"))
    foreign = pg_session.scalar(select(Order).where(Order.customer_id != order.customer_id))
    operations = registry.tools
    operations.session = pg_session
    operations.conversation["customer_id"] = str(order.customer_id)
    listing = registry.execute("list_customer_orders", {"limit": 10})
    assert listing.status == "success" and listing.data["items"]
    assert all(
        item["id"] != str(foreign.id) and "payment_status" not in item
        for item in listing.data["items"]
    )
    assert registry.execute("view_order_details", {}).status == "clarification_required"
    denied = registry.execute("view_order_details", {"order_number": foreign.order_number})
    assert denied.status == "not_found" and not denied.data
    read = registry.execute("view_order_details", {"order_number": order.order_number})
    facts = read.data["order"]
    assert facts["delivery_overdue"] and not read.completed_actions
    assert not {"customer_id", "payment_snapshot", "shipping_address_snapshot"} & facts.keys()
    assert {"order", "shipment", "order_item"} <= {ref.kind for ref in read.evidence}
    assert not operations.support.mock_calls
    delay = assess_delay(facts, "delivery_delay")
    ticket = link_ticket(registry)
    operations.support.ticket.return_value = {
        "ticket": ticket,
        "action": "created",
        "conversation": operations.conversation,
    }
    result = operations.create_support_ticket(
        facts, "delivery_delay", subject_kind=delay.kind, subject_id=delay.id, description="Late"
    )
    assert result.data["order"]["id"] == str(order.id)
    assert result.data["ticket"]["ticket_number"] == "SUP-1"
    assert result.completed_actions == ["ticket_created"]
    assert "get_ticket_details" in result.allowed_actions
    assert not result.data["escalation_eligible"] and any("waiting" in g for g in result.guidance)
    assert operations.support.ticket.call_args.args[0]["shipment_id"] == delay.id
