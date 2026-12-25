"""Memory budgets, provenance and real graph persistence without API quota or a database."""

import json
from contextlib import contextmanager
from copy import deepcopy
from types import SimpleNamespace
from uuid import uuid4

import pytest
from langgraph.checkpoint.memory import MemorySaver
from pydantic import SecretStr

from ecommerce_api.ai import model as model_module
from ecommerce_api.ai import service
from ecommerce_api.ai.memory import (
    ConversationSummary,
    estimate_tokens,
    prepare_memory,
    recent_suffix,
    refresh_case,
    remember_case,
    restore_case,
)
from ecommerce_api.ai.model import ChatModel, FinalAnswer, ModelUnavailable
from ecommerce_api.ai.workflow import AssistantWorkflow
from ecommerce_api.config import Settings
from ecommerce_api.logging_config import configure_logging


def test_restore_only_matching_slots_and_refresh_permissions():
    view = conversation()
    case = refresh_case(view, {}, awaiting="select_shipment", affected_item="shirt")
    prior = {"case_state": {**case, "customer_confirmed_checks": True, "escalation_eligible": True}}
    restored = restore_case(view, prior, True)
    assert restored["pending_check"] == "select_shipment"
    assert restored["pending_item_name"] == "shirt"
    assert not restored["customer_confirmed_checks"] and not restored["escalation_eligible"]
    assert not restore_case(view, prior, False)["pending_check"]
    assert not restore_case({**view, "ticket_id": "changed"}, prior, True)["affected_item"]
    prior["case_state"]["corrupt"] = True
    assert not restore_case(view, prior, True)["pending_check"]


class Model:
    def __init__(self, *, failure=False, summary="Customer is asking about clothing returns."):
        self.summary_calls = []
        self.initial_calls = []
        self.answer_calls = []
        self.failure = failure
        self.summary = summary
        self.usage = {"input_tokens": 0, "output_tokens": 0}

    def summarize(self, previous, messages, budget):
        self.summary_calls.append((previous, deepcopy(messages), budget))
        if self.failure:
            raise ModelUnavailable("model_unavailable")
        return ConversationSummary(summary=self.summary)

    def agent(self, text, history, context, definitions, results):
        self.initial_calls.append((text, deepcopy(history), deepcopy(context)))
        return FinalAnswer(kind="social", response="greeting")


def conversation():
    return {
        "id": str(uuid4()),
        "customer_id": str(uuid4()),
        "order_id": None,
        "issue_type": None,
        "ticket_id": None,
        "messages": [],
        "mode": "ai",
        "escalation_choice": "not_offered",
        "version": 1,
    }


def messages(count=12, *, text=None, start=1):
    return [
        {
            "id": str(uuid4()),
            "sequence": index,
            "role": "customer" if index % 2 else "assistant",
            "content": text or f"Message {index}: " + "clothing returns " * 10,
        }
        for index in range(start, start + count)
    ]


def as_transcript(rows):
    return [{**row, "sender_type": row["role"]} for row in rows]


@pytest.fixture
def settings():
    return Settings(environment="test", memory_history_tokens=180, memory_summary_tokens=64)


@pytest.mark.parametrize("text", ["short message", "नमस्ते " * 20, "你好 👋 " * 20])
def test_recent_window_keeps_complete_ordered_messages_within_estimated_budget(text):
    rows = messages(text=text)
    selected = recent_suffix(rows, 180)
    assert estimate_tokens(selected) <= 180
    assert selected == rows[-len(selected) :] if selected else True
    assert all(row["content"] == text for row in selected)


def test_summary_runs_only_on_overflow_and_old_messages_are_processed_once(settings):
    view, model = conversation(), Model()
    short = messages(1, text="Hello")
    first = prepare_memory(settings, model, view, short, {})
    assert not model.summary_calls and first["history"] == short
    rows = messages()
    second = prepare_memory(settings, model, view, rows, first)
    assert model.summary_calls and second["summarized_through_sequence"] > 0
    assert second["conversation_summary"] == model.summary
    assert estimate_tokens(second["history"]) <= settings.memory_history_tokens
    assert all(row["sequence"] > second["summarized_through_sequence"] for row in second["history"])
    processed = [row["sequence"] for _old, batch, _budget in model.summary_calls for row in batch]
    assert processed == sorted(set(processed))
    calls = len(model.summary_calls)
    third = prepare_memory(settings, model, view, rows, second)
    assert len(model.summary_calls) == calls
    assert third == second


def test_failure_keeps_old_summary_cursor_and_retries_unprocessed_messages(settings, caplog):
    view, rows = conversation(), messages()
    old = {"conversation_summary": "Earlier customer claim.", "summarized_through_sequence": 2}
    failing = Model(failure=True)
    with caplog.at_level("INFO", logger="ecommerce_api.ai.memory"):
        failed = prepare_memory(settings, failing, view, rows, old)
    assert failed["conversation_summary"] == old["conversation_summary"]
    assert failed["summarized_through_sequence"] == 2
    assert estimate_tokens(failed["history"]) <= settings.memory_history_tokens
    event = next(row for row in caplog.records if row.message == "memory.context_built")
    assert event.fields["unsummarized_omitted_messages"] > 0
    recovered = Model()
    result = prepare_memory(settings, recovered, view, rows, failed)
    assert recovered.summary_calls[0][1][0]["sequence"] == 3
    assert result["summarized_through_sequence"] > 2


@pytest.mark.parametrize("summary", ["   ", "x" * 500])
def test_empty_or_oversized_summary_never_advances_cursor(settings, summary):
    result = prepare_memory(settings, Model(summary=summary), conversation(), messages(), {})
    assert result["conversation_summary"] == ""
    assert result["summarized_through_sequence"] == 0


def test_redacts_payment_data_in_history_and_new_and_reused_summaries(settings):
    rows = messages()
    card = "4111111111111111"
    rows[0]["content"] = f"My card number: {card}"
    model = Model(summary=f"Card {card} was mentioned.")
    previous = {"conversation_summary": f"Customer mentioned card {card}."}
    result = prepare_memory(settings, model, conversation(), rows, previous)
    assert model.summary_calls and card not in str(model.summary_calls)
    assert card not in str(result)
    assert result["summarized_through_sequence"] > 0


def test_summary_batches_are_bounded_and_merge_previous_result(settings):
    rows = messages(60, text="Long customer report. " * 30)
    model = Model()
    result = prepare_memory(
        settings.model_copy(update={"memory_summary_input_tokens": 2048}),
        model,
        conversation(),
        rows,
        {},
    )
    assert 1 < len(model.summary_calls) <= 4
    for previous, batch, _budget in model.summary_calls:
        assert estimate_tokens({"previous_summary": previous, "messages": batch}) <= 2048
    assert model.summary_calls[1][0] == model.summary
    assert result["summarized_through_sequence"] < rows[-1]["sequence"]


def test_new_customer_or_order_cannot_inherit_another_case_summary(settings):
    view = conversation()
    previous = {
        "memory_scope": {"customer_id": "someone-else", "order_id": None},
        "conversation_summary": "Private old customer claim.",
        "summarized_through_sequence": 100,
    }
    result = prepare_memory(settings, Model(), view, messages(1, text="Hi"), previous)
    assert result["conversation_summary"] == "" and result["summarized_through_sequence"] == 0


def test_larger_message_than_summary_input_budget_does_not_advance_cursor(settings):
    result = prepare_memory(settings, Model(), conversation(), messages(1, text="x" * 20000), {})
    assert not result["history"] and not result["conversation_summary"]
    assert result["summarized_through_sequence"] == 0


def test_lowering_summary_budget_rebuilds_from_saved_transcript(settings):
    result = prepare_memory(
        settings,
        Model(),
        conversation(),
        messages(),
        {"conversation_summary": "x" * 600, "summarized_through_sequence": 8},
    )
    assert estimate_tokens(result["conversation_summary"]) <= settings.memory_summary_tokens
    assert result["summarized_through_sequence"] > 8


def test_case_correction_updates_provenance_and_clears_old_confirmation():
    view = conversation()
    view.update(order_id="owned-order", issue_type="missing_item")
    previous = refresh_case(view, {})
    previous.update(
        affected_item="blue shirt",
        affected_item_source_message_id="old-message",
        customer_confirmed_checks=True,
        checks_source_message_id="old-confirmation",
    )
    state = {
        "text": "Actually it is the red shirt",
        "current_message_id": "correction",
        "case_state": previous,
        "order": {"id": "owned-order"},
        "case_update": {"issue_type": "missing_item", "item_name": "red shirt"},
    }
    result = remember_case(state, view)["case_state"]
    assert result["affected_item"] == "red shirt"
    assert result["affected_item_source_message_id"] == "correction"
    assert result["customer_confirmed_checks"] is False
    assert result["checks_source_message_id"] is None
    # Backend links cannot be supplied by an LLM plan.
    assert result["order_id"] == view["order_id"]


def test_social_turn_and_inferred_old_item_do_not_rewrite_claim_provenance():
    view = conversation()
    view.update(order_id="order", issue_type="missing_item")
    case = refresh_case(view, {})
    case.update(affected_item="shirt", affected_item_source_message_id="original")
    for plan in [
        {},
        {"issue_type": "missing_item", "item_name": "shirt"},
    ]:
        result = remember_case(
            {
                "text": "Hello",
                "case_state": case,
                "current_message_id": "new",
                "order": {"id": "order"},
                "case_update": plan,
            },
            view,
        )
        assert result["case_state"]["affected_item_source_message_id"] == "original"


def test_service_checkpoint_survives_graph_recreation_without_duplicate_current_message(
    settings,
    monkeypatch,
    tmp_path,
):
    saver, view, model = MemorySaver(), conversation(), Model()
    rows = messages()
    current = {"id": str(uuid4()), "sequence": 13, "content": "Hello", "sender_type": "customer"}
    view["messages"] = [*as_transcript(rows), current]
    tools = SimpleNamespace(conversation=view, steps=[])

    @contextmanager
    def store(_settings):
        yield saver

    monkeypatch.setattr(service, "checkpoint_store", store)
    path = tmp_path / "memory.log"
    settings = settings.model_copy(update={"log_file": str(path), "memory_log_contents": True})
    with configure_logging(settings):
        first = service._run_workflow(settings, tools, model, view, "Hello", rows, current)
        second_message = {**current, "id": str(uuid4()), "sequence": 15}
        # Simulate application restart: a new graph and model use the same persisted thread.
        restarted = Model()
        second = service._run_workflow(
            settings, tools, restarted, view, "Hello again", rows, second_message
        )
    assert first["conversation_summary"] == second["conversation_summary"]
    assert not restarted.summary_calls
    context = restarted.initial_calls[0][2]
    assert context["conversation_summary"] == model.summary
    assert context["case_state"]["customer_id"] == view["customer_id"]
    assert all(row["id"] != current["id"] for row in model.initial_calls[0][1])
    events = [json.loads(line) for line in path.read_text().splitlines()]
    assert {
        "memory.summary_updated",
        "memory.context_built",
        "memory.context_debug",
        "memory.case_updated",
    }.issubset({row["message"] for row in events})
    assert any(row.get("summary") == model.summary for row in events)


@pytest.mark.parametrize("summary_failure", [False, True])
def test_process_turn_excludes_current_message_and_recovers_from_summary_failure(
    settings,
    monkeypatch,
    allow_security,
    summary_failure,
):
    saver, view, model = MemorySaver(), conversation(), Model(failure=summary_failure)
    rows = messages()
    current = {
        "id": str(uuid4()),
        "sequence": 13,
        "content": "Hello now",
        "sender_type": "customer",
    }
    view["messages"] = [*as_transcript(rows), current]

    class Session:
        run = None

        def scalars(self, _query):
            return [row["id"] for row in rows]

        def scalar(self, _query):
            return None

        def add(self, run):
            self.run = run
            run.id = uuid4()

        def flush(self):
            pass

    class Support:
        def assistant(self, _conversation_id, payload):
            view["messages"].append(
                {
                    "id": payload["client_message_id"],
                    "sequence": 14,
                    "sender_type": "assistant",
                    "content": payload["content"],
                }
            )
            return deepcopy(view)

    @contextmanager
    def store(_settings):
        yield saver

    monkeypatch.setattr(service, "checkpoint_store", store)
    settings = settings.model_copy(update={"tool_output_guard_enabled": True})
    monkeypatch.setattr(
        "ecommerce_api.ai.tool_registry.get_guard",
        lambda *_: pytest.fail("Input, memory and direct replies must not load the tool guard"),
    )
    session = Session()
    result = service.process_turn(
        session, Support(), settings, deepcopy(view), current, model=model
    )
    assert session.run.status == "completed"
    assert result["messages"][-1]["content"] == "Hi! How can I help?"
    assert model.initial_calls[0][0] == "Hello now"
    assert all(row["id"] != current["id"] for row in model.initial_calls[0][1])
    assert model.summary_calls
    assert all(row["id"] != current["id"] for _, batch, _ in model.summary_calls for row in batch)
    assert estimate_tokens(model.initial_calls[0][1]) <= settings.memory_history_tokens
    config = {"configurable": {"thread_id": view["id"]}}
    checkpoint = AssistantWorkflow(SimpleNamespace(conversation=view), model).graph(saver)
    state = checkpoint.get_state(config).values
    assert (state["summarized_through_sequence"] == 0) is summary_failure


def test_lifecycle_reset_clears_pending_case_but_retains_historical_summary(settings, monkeypatch):
    saver, view, model = MemorySaver(), conversation(), Model()
    view["messages"] = [{"id": "reopen", "sender_type": "system", "content": "Reopened"}]
    tools = SimpleNamespace(conversation=view, steps=[])
    config = {"configurable": {"thread_id": view["id"]}}
    graph = AssistantWorkflow(tools, model).graph(saver)
    graph.update_state(
        config,
        {
            "conversation_summary": "An earlier customer claim.",
            "summarized_through_sequence": 5,
            "pending_check": "missing_item_checks",
            "last_system_message_id": None,
            "case_state": refresh_case(view, {}, pending_check="missing_item_checks"),
        },
        as_node="finalize",
    )

    @contextmanager
    def store(_settings):
        yield saver

    monkeypatch.setattr(service, "checkpoint_store", store)
    result = service._run_workflow(settings, tools, model, view, "Hi", [], {"id": "new"})
    assert result["pending_check"] is None
    assert result["case_state"]["pending_check"] is None
    assert result["conversation_summary"] == "An earlier customer claim."


def test_agent_payload_uses_entire_prebudgeted_history_and_separate_memory(monkeypatch):
    calls = []

    class Provider:
        def __init__(self, **_kwargs):
            pass

        def invoke(self, messages):
            calls.append(json.loads(messages[1][1]))
            output = FinalAnswer(kind="social", answer="Hi").model_dump()

            return SimpleNamespace(content=json.dumps(output))

    monkeypatch.setattr(model_module, "ChatGoogleGenerativeAI", Provider)
    model = ChatModel(Settings(environment="test", google_api_key=SecretStr("fake-key")))
    history = messages(12, text="short")
    context = {"summary": "historical claim", "case_state": {"affected_item": "shirt"}}
    model.agent("Hi", history, context)
    assert calls[0]["history"] == history
    assert calls[0]["context"] == context
    assert "verified_evidence" not in calls[0]


def test_full_prompt_budget_rejects_before_network_and_counts_schema(monkeypatch):
    monkeypatch.setattr(model_module, "ChatGoogleGenerativeAI", lambda **_: pytest.fail("network"))
    settings = Settings(
        environment="test", google_api_key=SecretStr("fake-key"), llm_input_token_budget=2048
    )
    with pytest.raises(ModelUnavailable, match="context_budget_exceeded"):
        ChatModel(settings).agent("x" * 10000, [], {})


@pytest.mark.parametrize("enabled", [False, True])
def test_summary_contents_require_explicit_debug_opt_in(monkeypatch, tmp_path, enabled):
    class Provider:
        def __init__(self, **_kwargs):
            pass

        def invoke(self, _messages):
            return SimpleNamespace(content='{"summary":"Private claim; card 4111111111111111"}')

    monkeypatch.setattr(model_module, "ChatGoogleGenerativeAI", Provider)
    path = tmp_path / "memory.log"
    settings = Settings(
        google_api_key=SecretStr("fake-key"), log_file=str(path), memory_log_contents=enabled
    )
    with configure_logging(settings):
        result = ChatModel(settings).summarize("", messages(1, text="Hi"), 64)
    assert "4111111111111111" not in result.summary
    assert "4111111111111111" not in path.read_text()
    assert ("Private claim" in path.read_text()) is enabled
