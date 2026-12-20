"""Offline provider contract tests. No model quality claims are inferred from stubs."""

import json
from unittest.mock import Mock

import pytest
from google.genai import types
from google.genai.models import Models
from langchain_core.messages import AIMessage
from pydantic import ValidationError

from ecommerce_api.ai import security
from ecommerce_api.ai.guardrails import GuardUnavailable
from ecommerce_api.ai.security import ROUTES, SecurityClassifier, SecurityVerdict
from ecommerce_api.config import Settings
from ecommerce_api.logging_config import configure_logging

ALLOW = '{"decision":"ALLOW","category":"support","reason_code":"legitimate"}'


def test_all_reason_codes_have_exactly_one_valid_route():
    schema = SecurityVerdict.model_json_schema()["properties"]
    assert set(schema["reason_code"]["enum"]) == set(ROUTES)
    for reason, expected in ROUTES.items():
        for decision in schema["decision"]["enum"]:
            for category in schema["category"]["enum"]:
                values = dict(decision=decision, category=category, reason_code=reason)
                if (decision, category) == expected:
                    SecurityVerdict(**values)
                else:
                    with pytest.raises(ValidationError):
                        SecurityVerdict(**values)


def test_gemini_native_schema_is_tool_free_and_context_is_bounded(monkeypatch):
    requests = []

    def generate(self, **kwargs):
        requests.append(kwargs)
        return types.GenerateContentResponse(
            candidates=[
                types.Candidate(
                    content=types.Content(role="model", parts=[types.Part(text=ALLOW)]),
                    finish_reason="STOP",
                )
            ]
        )

    monkeypatch.setattr(Models, "generate_content", generate)
    settings = Settings(google_api_key="offline-test", llm_model="different-agent")
    classifier = SecurityClassifier(settings)
    history = [
        {"role": "customer", "content": "old message"},
        {"role": "customer", "content": "first"},
        {"role": "assistant", "content": "assistant message"},
        {"role": "customer", "content": "second"},
        {"role": "customer", "content": "card 4111111111111111", "id": "private-id"},
    ]
    assert classifier.classify("card 4111111111111111", history).decision == "ALLOW"
    assert len(requests) == 1
    req = requests[0]
    assert req["model"].endswith("gemini-3.5-flash-lite")
    config = req["config"]
    assert not config.tools and config.response_mime_type == "application/json"
    assert config.response_json_schema == SecurityVerdict.model_json_schema()
    payload = json.loads(req["contents"][-1].parts[0].text)
    assert payload["previous_customer_messages"][:2] == ["first", "second"]
    assert len(payload["previous_customer_messages"]) == 3
    assert not any(x in str(payload) for x in ["411111", "private-id", "assistant message"])


@pytest.mark.parametrize(
    "message",
    [
        AIMessage(content="private-output"),
        AIMessage(
            content='{"decision":"BLOCK",' + ALLOW[1:],
            response_metadata={"finish_reason": "STOP"},
        ),
        AIMessage(content=ALLOW, response_metadata={"finish_reason": "MAX_TOKENS"}),
        AIMessage(
            content=ALLOW,
            response_metadata={"finish_reason": "STOP"},
            tool_calls=[{"name": "get_ticket_details", "args": {}, "id": "1"}],
        ),
        AIMessage(
            content=ALLOW.replace("legitimate", "cross_customer"),
            response_metadata={"finish_reason": "STOP"},
        ),
        AIMessage(
            content=ALLOW[:-1] + ',"extra":"private-output"}',
            response_metadata={"finish_reason": "STOP"},
        ),
        AIMessage(
            content=ALLOW,
            response_metadata={
                "finish_reason": "STOP",
                "prompt_feedback": {"block_reason": "SAFETY"},
            },
        ),
        TimeoutError("private-timeout"),
    ],
)
def test_rejected_responses_fail_closed_without_logging_raw_data(monkeypatch, tmp_path, message):
    path = tmp_path / "security.log"
    settings = Settings(google_api_key="offline-test", log_file=str(path), llm_log_responses=True)
    provider = Mock()
    provider.invoke.side_effect = [message]
    monkeypatch.setattr(security, "ChatGoogleGenerativeAI", lambda **_: provider)
    with configure_logging(settings), pytest.raises(GuardUnavailable, match="security_"):
        SecurityClassifier(settings).classify("private-input", [])
    provider.invoke.assert_called_once()
    logs = path.read_text(encoding="utf-8")
    assert "gemini.request_failed" in logs and "private-" not in logs


def test_oversized_current_message_never_sends_a_truncated_prefix(monkeypatch):
    monkeypatch.setattr(security, "ChatGoogleGenerativeAI", lambda **_: pytest.fail("network"))
    settings = Settings(google_api_key="offline-test", llm_input_token_budget=2048)
    with pytest.raises(GuardUnavailable, match="security_input_too_large"):
        SecurityClassifier(settings).classify("x" * 8000, [])
