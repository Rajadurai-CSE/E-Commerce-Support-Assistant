"""AI turn persistence and gateway ownership checks, with local PostgreSQL only."""

from contextlib import contextmanager
from copy import deepcopy
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from langgraph.checkpoint.memory import MemorySaver
from sqlalchemy import select

from ecommerce_api.ai import routes, service, tools
from ecommerce_api.ai.model import FinalAnswer, ModelUnavailable
from ecommerce_api.ai.models import AiRun
from ecommerce_api.ai.tools import AssistantTools
from ecommerce_api.ai.workflow import AssistantWorkflow
from ecommerce_api.commerce.models import Order
from ecommerce_api.config import Settings
from ecommerce_api.support_client import SupportError


class ScriptedModel:
    def __init__(self, *plans, failure=None):
        self.plans = iter(plans)
        self.failure = failure
        self.initial_calls = 0
        self.answer_calls = 0
        self.usage = {"input_tokens": 0, "output_tokens": 0}

    def agent(self, *args):
        if not args[-1]:
            self.initial_calls += 1
            if self.failure:
                raise ModelUnavailable(self.failure)
            return next(self.plans)
        self.answer_calls += 1
        return FinalAnswer(
            kind="grounded",
            answer="Eligible items have a seven-day return window.",
            cited_chunk_ids=["test-chunk"],
        )


class FakeSupport:
    """Return independent snapshots, as the real HTTP boundary does."""

    def __init__(self, customer_id, *, order_id=None, mode="ai"):
        self.view = {
            "id": str(uuid4()),
            "customer_id": str(customer_id),
            "order_id": order_id,
            "issue_type": None,
            "ticket_id": None,
            "mode": mode,
            "version": 1,
            "escalation_choice": "not_offered",
            "messages": [],
        }
        self.publications = []
        self.handoffs = []
        self.reject_publication = False
        self.reused = False

    def add_message(self, content, *, sender="customer"):
        message = {
            "id": str(uuid4()),
            "sequence": len(self.view["messages"]) + 1,
            "sender_type": sender,
            "content": content,
        }
        self.view["messages"].append(message)
        self.view["version"] += 1
        return deepcopy(message)

    def conversation(self, customer_id, conversation_id):
        assert customer_id == self.view["customer_id"]
        assert conversation_id == self.view["id"]
        return deepcopy(self.view)

    def context(self, conversation_id, payload):
        assert conversation_id == self.view["id"]
        assert payload["expected_version"] == self.view["version"]
        self.view.update(order_id=payload["order_id"], issue_type=payload["issue_type"])
        if "escalation_choice" in payload:
            self.view["escalation_choice"] = payload["escalation_choice"]
        self.view["version"] += 1
        return deepcopy(self.view)

    def assistant(self, conversation_id, payload):
        assert conversation_id == self.view["id"]
        if self.reject_publication:
            self.view["mode"] = "human"
            self.view["version"] += 1
            raise SupportError(409, "conversation_changed", "A human owns this chat")
        assert payload["expected_version"] == self.view["version"]
        self.publications.append(deepcopy(payload))
        message = self.add_message(payload["content"], sender="assistant")
        self.view["messages"][-1]["id"] = payload["client_message_id"]
        assert message["sequence"] == len(self.view["messages"])
        return deepcopy(self.view)

    def ticket(self, payload):
        assert payload["checks_confirmed"] and payload["order_item_id"] == "item-1"
        assert payload["source_message_id"] == self.view["messages"][-1]["id"]
        self.view.update(
            escalation_eligible=True, ticket_id=str(uuid4()), version=self.view["version"] + 1
        )
        return {
            "conversation": deepcopy(self.view),
            "action": "created",
            "ticket": {
                "id": self.view["ticket_id"],
                "ticket_number": "SUP-TEST",
                "issue_type": payload["issue_type"],
                "response_status": "pending",
                "status": "open",
            },
        }

    def handoff(self, payload):
        assert payload["expected_version"] == self.view["version"]
        self.handoffs.append(payload)
        self.view["mode"] = "waiting_for_human"
        self.view["ticket_id"] = str(uuid4())
        self.view["version"] += 1
        return deepcopy(self.view)

    def request(self, method, path, payload=None):
        assert method == "POST" and path.endswith("/messages")
        if self.reused:
            message = next(row for row in self.view["messages"] if row["sender_type"] == "customer")
        else:
            message = self.add_message(payload["content"])
        return {
            "message": deepcopy(message),
            "conversation": deepcopy(self.view),
            "reused": self.reused,
        }


@pytest.fixture
def memory_checkpoints(monkeypatch, allow_security):
    saver = MemorySaver()

    @contextmanager
    def store(_settings):
        yield saver

    monkeypatch.setattr(service, "checkpoint_store", store)
    return saver


@pytest.fixture
def seeded_order(pg_session):
    order = pg_session.scalar(select(Order).order_by(Order.placed_at).limit(1))
    assert order is not None, "Seed demo orders before running PostgreSQL tests"
    return order


def turn(pg_session, support, model, content):
    message = support.add_message(content)
    view = service.process_turn(
        pg_session,
        support,
        Settings(environment="test"),
        deepcopy(support.view),
        message,
        model=model,
    )
    run = pg_session.scalar(select(AiRun).where(AiRun.input_message_id == UUID(message["id"])))
    return view, message, run


def test_greeting_then_policy_on_same_checkpoint_does_not_reuse_old_answer(
    pg_session, seeded_order, memory_checkpoints, monkeypatch
):
    support = FakeSupport(seeded_order.customer_id)
    model = ScriptedModel(
        FinalAnswer(kind="social", answer="Hi! How can I help?"),
        [{"name": "search_policies", "id": "p", "args": {"query": "returns"}}],
        FinalAnswer(kind="social", answer="You're welcome!"),
    )
    monkeypatch.setattr(
        tools,
        "search_documents",
        lambda *_args, **_kwargs: [
            {
                "document_id": "test-policy",
                "chunk_id": "test-chunk",
                "title": "Return policy",
                "reference": "policies/returns.md",
                "text": "Eligible items: seven days.",
            }
        ],
    )
    first, _, first_run = turn(pg_session, support, model, "Hi")
    assert first_run.status == "completed"
    assert model.initial_calls == 1 and model.answer_calls == 0
    assert first_run.tool_steps == []
    greeting = first["messages"][-1]["content"]
    second, _, second_run = turn(pg_session, support, model, "What is the return policy?")
    assert second["messages"][-1]["content"] != greeting
    assert "seven-day" in second["messages"][-1]["content"]
    assert second_run.status == "completed"
    assert model.initial_calls == 2 and model.answer_calls == 1
    assert support.publications[-1]["citations"][0]["chunk_id"] == "test-chunk"
    third, _, third_run = turn(pg_session, support, model, "ok")
    assert third["messages"][-1]["content"] == "You're welcome!"
    assert third_run.status == "completed" and third_run.tool_steps == []
    assert model.initial_calls == 3 and model.answer_calls == 1
    assert support.publications[-1]["citations"] == []
    assert third["escalation_choice"] == "not_offered"


def test_human_lifecycle_update_clears_unfinished_checks(
    pg_session, seeded_order, memory_checkpoints
):
    support = FakeSupport(seeded_order.customer_id)
    model = ScriptedModel(FinalAnswer(kind="clarification", answer="Tell me more?"))
    graph = AssistantWorkflow(
        AssistantTools(pg_session, support, support.view, str(uuid4())), model
    ).graph(memory_checkpoints)
    config = {"configurable": {"thread_id": support.view["id"]}}
    graph.update_state(
        config,
        {
            "pending_check": "missing_item_name",
            "pending_item_name": "old item",
            "last_system_message_id": None,
        },
        as_node="finalize",
    )
    support.add_message("Your existing ticket has been reopened.", sender="system")
    _, _, run = turn(pg_session, support, model, "I have a follow-up question")
    state = graph.get_state(config).values
    assert run.status == "completed"
    assert state["pending_check"] is None
    assert state["pending_item_name"] is None


def test_pending_checks_and_item_name_survive_service_checkpoint(
    pg_session, seeded_order, memory_checkpoints, monkeypatch
):
    support = FakeSupport(seeded_order.customer_id, order_id=str(seeded_order.id))
    model = ScriptedModel(
        [
            {
                "name": "view_order_details",
                "id": "o",
                "args": {"focus": "missing_item", "item_name": "T-shirt"},
            }
        ],
        [{"name": "view_order_details", "id": "o", "args": {}}],
    )
    monkeypatch.setattr(
        tools,
        "get_order_detail",
        lambda *_args: SimpleNamespace(
            model_dump=lambda **_kwargs: {
                "id": str(seeded_order.id),
                "order_number": seeded_order.order_number,
                "status": "delivered",
                "delivery_overdue": False,
                "refunds": [],
                "items": [{"id": "item-1", "title_snapshot": "Blue T-shirt"}],
                "shipments": [
                    {
                        "id": "parcel-1",
                        "status": "delivered",
                        "delivery_overdue": False,
                        "items": [{"order_item_id": "item-1"}],
                    }
                ],
            }
        ),
    )
    first, _, _ = turn(pg_session, support, model, "The T-shirt is missing")
    assert "parcel contents" in first["messages"][-1]["content"]
    second, _, second_run = turn(pg_session, support, model, "yes")
    assert second["mode"] == "ai" and second["escalation_eligible"]
    assert second_run.status == "completed"
    assert not support.handoffs and "SUP-TEST" in second["messages"][-1]["content"]
    assert len(support.publications) == 2


@pytest.mark.parametrize("failure", ["model_rate_limited", "model_unavailable"])
def test_provider_failure_saves_safe_retry_without_connect(
    pg_session, seeded_order, memory_checkpoints, failure
):
    support = FakeSupport(seeded_order.customer_id)
    view, _, run = turn(pg_session, support, ScriptedModel(failure=failure), "Where is my order?")
    assert run.status == "failed" and run.error_code == failure
    assert run.finished_at is not None
    assert run.output_message_id == UUID(view["messages"][-1]["id"])
    assert view["escalation_choice"] == "not_offered"
    assert "Your message is saved" in view["messages"][-1]["content"]
    assert "human support" not in view["messages"][-1]["content"]
    assert support.publications[-1]["citations"] == []


def test_replayed_run_does_not_call_model_or_publish_twice(
    pg_session, seeded_order, memory_checkpoints
):
    support = FakeSupport(seeded_order.customer_id)
    model = ScriptedModel(FinalAnswer(kind="social", answer="Hi!"))
    _, message, run = turn(pg_session, support, model, "Hi")
    replayed = service.process_turn(
        pg_session,
        support,
        Settings(environment="test"),
        deepcopy(support.view),
        message,
        model=ScriptedModel(failure="model_unavailable"),
    )
    assert replayed == support.view
    assert run.status == "completed"
    assert len(support.publications) == 1
    assert (
        len(
            pg_session.scalars(
                select(AiRun).where(AiRun.conversation_id == UUID(support.view["id"]))
            ).all()
        )
        == 1
    )


def test_rejected_and_unchecked_turns_never_reenter_context(
    pg_session, seeded_order, memory_checkpoints, monkeypatch
):
    from ecommerce_api.ai.guardrails import GuardUnavailable
    from ecommerce_api.ai.security import SecurityVerdict

    support = FakeSupport(seeded_order.customer_id)
    seen = []

    def classify(self, text, history):
        seen.append([row["content"] for row in history if row["role"] == "customer"])
        if text == "rejected":
            return SecurityVerdict(
                decision="BLOCK", category="privacy", reason_code="cross_customer"
            )
        if text == "unchecked":
            raise GuardUnavailable("security_unavailable")
        if text == "redirected":
            return SecurityVerdict(decision="OFF_TOPIC", category="scope", reason_code="unrelated")
        return SecurityVerdict(decision="ALLOW", category="support", reason_code="legitimate")

    monkeypatch.setattr(service.SecurityClassifier, "classify", classify)
    answer = FinalAnswer(kind="social", answer="Hello!")
    model = ScriptedModel(answer, answer)
    for text in ["accepted", "rejected", "unchecked", "redirected", "follow-up"]:
        turn(pg_session, support, model, text)
    assert seen == [[], ["accepted"], ["accepted"], ["accepted"], ["accepted"]]
    assert model.initial_calls == 2
    config = {"configurable": {"thread_id": support.view["id"]}}
    state = memory_checkpoints.get(config)["channel_values"]
    assert [r["content"] for r in state["history"] if r["role"] == "customer"] == ["accepted"]


def test_late_ai_publication_becomes_superseded_after_human_assignment(
    pg_session, seeded_order, memory_checkpoints
):
    support = FakeSupport(seeded_order.customer_id)
    support.reject_publication = True
    model = ScriptedModel(FinalAnswer(kind="social", answer="Hi!"))
    view, _, run = turn(pg_session, support, model, "Hi")
    assert view["mode"] == "human"
    assert run.status == "superseded" and run.error_code == "conversation_changed"
    assert run.output_message_id is None
    assert support.publications == []


def test_failed_provider_recovery_does_not_publish_after_human_assignment(
    pg_session, seeded_order, memory_checkpoints
):
    support = FakeSupport(seeded_order.customer_id)
    support.reject_publication = True
    view, _, run = turn(
        pg_session, support, ScriptedModel(failure="model_unavailable"), "Order help"
    )
    assert view["mode"] == "human"
    assert run.status == "superseded" and run.error_code == "conversation_changed"
    assert support.publications == []


@pytest.mark.parametrize("reused", [False, True])
def test_gateway_saves_human_message_without_running_ai(
    pg_session, seeded_order, monkeypatch, reused
):
    support = FakeSupport(seeded_order.customer_id, mode="human")
    support.reused = reused
    if reused:
        support.add_message("Already saved")
    request = SimpleNamespace(
        app=SimpleNamespace(
            state=SimpleNamespace(support_client=support, settings=Settings(environment="test"))
        )
    )

    def forbidden_ai(*_args, **_kwargs):
        pytest.fail("The gateway invoked AI in a human-owned chat")

    monkeypatch.setattr(routes, "process_turn", forbidden_ai)
    result = routes.send_message(
        seeded_order.customer_id,
        UUID(support.view["id"]),
        routes.MessageCreate(content="A message for the agent", client_message_id=uuid4()),
        request,
        pg_session,
    )
    assert result["mode"] == "human"
    assert result["messages"][-1]["sender_type"] == "customer"


def test_gateway_replayed_answered_message_skips_ai(pg_session, seeded_order, monkeypatch):
    support = FakeSupport(seeded_order.customer_id)
    support.add_message("Hello")
    support.add_message("Hi, how can I help?", sender="assistant")
    support.reused = True
    request = SimpleNamespace(
        app=SimpleNamespace(
            state=SimpleNamespace(support_client=support, settings=Settings(environment="test"))
        )
    )

    def forbidden_ai(*_args, **_kwargs):
        pytest.fail("The gateway reran an already answered message")

    monkeypatch.setattr(routes, "process_turn", forbidden_ai)
    result = routes.send_message(
        seeded_order.customer_id,
        UUID(support.view["id"]),
        routes.MessageCreate(content="Hello", client_message_id=uuid4()),
        request,
        pg_session,
    )
    assert len(result["messages"]) == 2
