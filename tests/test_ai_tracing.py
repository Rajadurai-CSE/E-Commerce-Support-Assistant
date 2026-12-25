"""Trace real AI HTTP turns while successful request/polling logs remain silent."""

import json
from contextlib import contextmanager
from copy import deepcopy
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from langgraph.checkpoint.memory import MemorySaver
from pydantic import SecretStr

from ecommerce_api.ai import model, routes, security, service, tools
from ecommerce_api.ai.model import FinalAnswer
from ecommerce_api.ai.tool_registry import ToolRegistry
from ecommerce_api.ai.tools import AssistantTools
from ecommerce_api.config import Settings
from ecommerce_api.database import get_session
from ecommerce_api.logging_config import configure_logging
from ecommerce_api.main import create_app


@pytest.mark.parametrize("scenario", ["social", "policy", "invalid_output"])
def test_entire_ai_turn_is_logged_with_http_200_but_polling_is_silent(
    monkeypatch,
    tmp_path,
    scenario,
):
    customer_id, conversation_id = str(uuid4()), str(uuid4())
    view = {
        "id": conversation_id,
        "customer_id": customer_id,
        "order_id": None,
        "issue_type": None,
        "ticket_id": None,
        "version": 1,
        "mode": "ai",
        "escalation_choice": "not_offered",
        "messages": [],
    }

    class Session:
        def scalar(self, _query, parameters=None):
            return True if parameters else None

        def add(self, run):
            run.id = uuid4()

        def flush(self):
            pass

        def commit(self):
            pass

    class Support:
        def request(self, _method, _path, payload):
            row = {
                "id": payload["client_message_id"],
                "sequence": 1,
                "sender_type": "customer",
                "content": payload["content"],
            }
            view["messages"].append(row)
            return {"message": deepcopy(row), "conversation": deepcopy(view), "reused": False}

        def context(self, _identifier, payload):
            view.update(order_id=payload["order_id"], issue_type=payload["issue_type"])
            if "escalation_choice" in payload:
                view["escalation_choice"] = payload["escalation_choice"]
            view["version"] += 1
            return deepcopy(view)

        def assistant(self, _identifier, payload):
            view["messages"].append(
                {
                    "id": payload["client_message_id"],
                    "sequence": 2,
                    "sender_type": "assistant",
                    "content": payload["content"],
                    "citations": payload["citations"],
                }
            )
            return deepcopy(view)

        def conversation(self, *_args):
            return deepcopy(view)

    class Provider:
        def __init__(self, **_kwargs):
            pass

        def bind_tools(self, tools):
            assert "search_policies" in [spec["function"]["name"] for spec in tools]
            return self

        def invoke(self, messages):
            if scenario == "invalid_output":
                output = "invalid JSON private-provider-output"
            elif len(messages) > 2:
                output = FinalAnswer(
                    kind="grounded", answer="Seven days.", cited_chunk_ids=["chunk-1"]
                ).model_dump_json()
            elif scenario == "social":
                output = FinalAnswer(kind="social", answer="Hello!").model_dump_json()
            else:
                return SimpleNamespace(
                    content="",
                    tool_calls=[
                        {"name": "search_policies", "id": "p", "args": {"query": "returns"}}
                    ],
                    usage_metadata={"input_tokens": 10, "output_tokens": 5},
                )
            return SimpleNamespace(
                content=output, usage_metadata={"input_tokens": 10, "output_tokens": 5}
            )

    class Classifier:
        def __init__(self, **kwargs):
            assert kwargs["response_mime_type"] == "application/json"

        def invoke(self, messages):
            return SimpleNamespace(
                content='{"decision":"ALLOW","category":"support","reason_code":"legitimate"}',
                usage_metadata={"input_tokens": 6, "output_tokens": 4},
                response_metadata={"finish_reason": "STOP"},
                tool_calls=[],
                invalid_tool_calls=[],
            )

    saver = MemorySaver()

    @contextmanager
    def checkpoint_store(_settings):
        yield saver

    monkeypatch.setattr(service, "checkpoint_store", checkpoint_store)
    monkeypatch.setattr(
        "ecommerce_api.ai.tool_registry.get_guard",
        lambda *_: pytest.fail("Default requests must not load Prompt Guard"),
    )
    monkeypatch.setattr(routes, "require_customer", lambda *_: None)
    monkeypatch.setattr(model, "ChatGoogleGenerativeAI", Provider)
    monkeypatch.setattr(security, "ChatGoogleGenerativeAI", Classifier)
    monkeypatch.setattr(
        tools,
        "search_documents",
        lambda *_args, **_kwargs: [
            {
                "document_id": "doc-1",
                "chunk_id": "chunk-1",
                "title": "Returns",
                "reference": "policies/returns.md",
                "content": "Seven days.",
            }
        ],
    )
    path = tmp_path / "ai.log"
    app = create_app(
        Settings(
            environment="test",
            log_level="INFO",
            log_file=str(path),
            google_api_key=SecretStr("fake-provider-key"),
        )
    )
    app.dependency_overrides[get_session] = Session
    with TestClient(app) as client:
        app.state.support_client = Support()
        response = client.post(
            f"/api/v1/customers/{customer_id}/conversations/{conversation_id}/messages",
            json={"content": "private-customer-text", "client_message_id": str(uuid4())},
            headers={"X-Request-ID": "trace-entire-turn"},
        )
        assert response.status_code == 200
        before_polling = path.read_text(encoding="utf-8")
        for _ in range(3):
            assert client.get("/api/v1/health").status_code == 200
        assert path.read_text(encoding="utf-8") == before_polling

    events = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    names = [event["message"] for event in events]
    assert not any(name.startswith("http.request_") for name in names)
    for name in (
        "ai.turn_started",
        "ai.input_screened",
        "ai.checkpoint_loaded",
        "memory.context_built",
        "gemini.request_started",
        "gemini.response_received",
        "ai.reply_published",
        "ai.turn_completed",
    ):
        assert name in names
    trace = [
        event for event in events if event["message"].startswith(("ai.", "gemini.", "memory."))
    ]
    assert all(event["request_id"] == "trace-entire-turn" for event in trace)
    stages = [event["stage"] for event in events if event["message"] == "ai.stage_completed"]
    completed = next(event for event in events if event["message"] == "ai.turn_completed")
    started = next(event for event in events if event["message"] == "ai.turn_started")
    assert started["run_id"] == completed["run_id"]
    assert completed["route"] == "security"
    assert completed["model_requests"] == (3 if scenario == "policy" else 2)
    assert completed["tool_count"] == (1 if scenario == "policy" else 0)
    assert completed["decision"] == "ALLOW"
    assert completed["input_tokens"] == (26 if scenario == "policy" else 16)
    assert completed["output_tokens"] == (14 if scenario == "policy" else 9)
    assert completed["status"] == ("failed" if scenario == "invalid_output" else "completed")
    if scenario == "social":
        assert stages == ["agent", "finalize"]
        assert "ai.tool_started" not in names
    elif scenario == "policy":
        assert stages == ["agent", "tools", "agent", "finalize"]
        assert next(event for event in events if event["message"] == "ai.answer_validated")[
            "supported"
        ]
        tool_events = [event for event in events if event["message"] == "ai.tool_completed"]
        assert [event["tool"] for event in tool_events] == ["search_policies"]
        assert tool_events[0]["source_ids"] == ["chunk-1"]
        assert all(event["duration_ms"] >= 0 for event in tool_events)
        assert "gemini.response_validated" in names
    else:
        assert stages == []
        failed = next(event for event in events if event["message"] == "ai.stage_failed")
        assert failed["stage"] == "agent" and failed["error_type"] == "ModelUnavailable"
        assert completed["level"] == "WARNING"
        assert completed["error_code"] == "invalid_model_output"
    assert "private-customer-text" not in path.read_text(encoding="utf-8")
    assert "private-provider-output" not in path.read_text(encoding="utf-8")


def test_failed_tool_is_logged_without_raw_exception_or_query(monkeypatch, tmp_path):
    def fail(*_args, **_kwargs):
        raise RuntimeError("private-error-details")

    monkeypatch.setattr(tools, "search_documents", fail)
    path = tmp_path / "tool.log"
    settings = Settings(environment="test", log_file=str(path))
    assistant = AssistantTools(
        None, None, {"id": str(uuid4()), "mode": "ai"}, str(uuid4()), settings=settings
    )
    with configure_logging(settings):
        result = ToolRegistry(assistant).execute("search_policies", {"query": "private-query"})
    assert result.error.code == "execution_failed"
    assert "private" not in result.model_dump_json()
    events = [json.loads(line) for line in path.read_text().splitlines()]
    assert [event["message"] for event in events] == ["ai.tool_started", "ai.tool_failed"]
    assert events[-1]["tool"] == "search_policies"
    assert events[-1]["error_type"] == "RuntimeError" and events[-1]["duration_ms"] >= 0
    assert (
        "private-error-details" not in path.read_text() and "private-query" not in path.read_text()
    )
