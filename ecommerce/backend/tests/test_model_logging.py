"""Provider diagnostics without a live model, database, or API quota."""

import json
from types import SimpleNamespace

import pytest
from pydantic import SecretStr

from ecommerce_api.ai import model as model_module
from ecommerce_api.ai.model import ChatModel, ModelUnavailable
from ecommerce_api.config import Settings
from ecommerce_api.logging_config import configure_logging


def mock_provider(monkeypatch, output, *, failure=None):
    class Provider:
        def __init__(self, **_options):
            pass

        def invoke(self, _messages):
            if failure:
                raise RuntimeError(failure)
            return SimpleNamespace(
                content=output,
                usage_metadata={"input_tokens": 12, "output_tokens": 6},
                response_metadata={"finish_reason": "STOP"},
            )

    monkeypatch.setattr(model_module, "ChatGoogleGenerativeAI", Provider)


def settings_for(path, **options):
    return Settings(google_api_key=SecretStr("fake-provider-key"), log_file=str(path), **options)


def rows(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


@pytest.mark.parametrize(
    "content,reason",
    [
        ('{"kind":"social","kind":"unknown"}', "STOP"),
        ('{"kind":"grounded","response":"policy","additionalProperties":false}', "STOP"),
        ('{"kind":"social","response":"thanks"}', "MAX_TOKENS"),
        ('{"kind":"social"}', "SAFETY"),
    ],
)
def test_agent_rejects_extra_duplicate_or_interrupted_replies(
    monkeypatch, tmp_path, content, reason
):
    response = SimpleNamespace(content=content, response_metadata={"finish_reason": reason})
    monkeypatch.setattr(
        model_module,
        "ChatGoogleGenerativeAI",
        lambda **kwargs: SimpleNamespace(invoke=lambda messages: response),
    )
    with pytest.raises(ModelUnavailable, match="invalid_model_output"):
        ChatModel(settings_for(tmp_path / "model.log")).agent("test", [], {})


@pytest.mark.parametrize("multipart", [False, True])
def test_successful_response_logs_usage_and_validation(monkeypatch, tmp_path, multipart):
    path = tmp_path / "model.log"
    text = '{"kind":"social","answer":"Hi"}'
    mock_provider(monkeypatch, [{"type": "text", "text": text}] if multipart else text)
    settings = settings_for(path)
    model = ChatModel(settings)
    with configure_logging(settings):
        result = model.agent("private prompt should not be logged", [], {})
    events = rows(path)
    assert [row["message"] for row in events] == [
        "gemini.request_started",
        "gemini.response_received",
        "gemini.response_validated",
    ]
    assert len({row["call_id"] for row in events}) == 1
    assert events[1]["response_text"] == text
    assert events[1]["input_tokens"] == 12 and events[1]["output_tokens"] == 6
    assert events[1]["finish_reason"] == "STOP"
    assert events[1]["duration_ms"] >= 0
    assert result.answer == "Hi"
    assert model.usage == {"input_tokens": 12, "output_tokens": 6}
    assert "private prompt" not in path.read_text()


@pytest.mark.parametrize("enabled", [None, False, True])
def test_production_response_logging_requires_opt_in(monkeypatch, tmp_path, enabled):
    path = tmp_path / "production.log"
    mock_provider(monkeypatch, '{"kind":"social","answer":"private-result"}')
    settings = settings_for(path, environment="production", llm_log_responses=enabled)
    with configure_logging(settings):
        ChatModel(settings).agent("private-prompt", [], {})
    assert ("private-result" in path.read_text()) == (enabled is True)
    assert any(row["message"] == "gemini.response_received" for row in rows(path))


def test_invalid_output_is_visible_bounded_and_redacted(monkeypatch, tmp_path):
    path = tmp_path / "invalid.log"
    mock_provider(monkeypatch, "fake-provider-key " + "x" * 1000)
    settings = settings_for(path, llm_log_response_max_chars=100)
    with configure_logging(settings), pytest.raises(ModelUnavailable, match="invalid_model_output"):
        ChatModel(settings).agent("prompt", [], {})
    events = rows(path)
    assert events[1]["response_text"].endswith("[truncated]")
    assert "[REDACTED]" in events[1]["response_text"]
    assert events[-1]["error_code"] == "invalid_model_output"
    assert events[-1]["validation_errors"]
    assert "fake-provider-key" not in path.read_text()


@pytest.mark.parametrize(
    "message,code",
    [
        ("429 RESOURCE_EXHAUSTED", "model_rate_limited"),
        ("500 INTERNAL", "model_unavailable"),
    ],
)
def test_provider_error_includes_redacted_diagnostics(monkeypatch, tmp_path, message, code):
    path = tmp_path / "failure.log"
    mock_provider(monkeypatch, "", failure=message + " https://api.test?key=fake-provider-key")
    settings = settings_for(path)
    with configure_logging(settings), pytest.raises(ModelUnavailable, match=code):
        ChatModel(settings).agent("prompt", [], {})
    event = rows(path)[-1]
    assert event["error_code"] == code and event["error_type"] == "RuntimeError"
    assert message in event["error_message"]
    assert "fake-provider-key" not in path.read_text()


def test_missing_key_is_logged_without_network(monkeypatch, tmp_path):
    path = tmp_path / "missing.log"
    settings = Settings(environment="test", google_api_key=None, log_file=str(path))
    monkeypatch.setattr(model_module, "ChatGoogleGenerativeAI", lambda **_: pytest.fail("network"))
    with configure_logging(settings), pytest.raises(ModelUnavailable, match="model_not_configured"):
        ChatModel(settings).agent("prompt", [], {})
    assert rows(path)[0]["error_code"] == "model_not_configured"


def test_provider_prompt_and_escaped_output_are_redacted_before_logs(monkeypatch, tmp_path):
    path = tmp_path / "payment.log"
    seen = []
    card = "4111111111111111"
    escaped = "".join(f"\\u{ord(char):04x}" for char in card)

    class Provider:
        def __init__(self, **_kwargs):
            pass

        def invoke(self, messages):
            seen.append(messages)
            return SimpleNamespace(
                content=('{"kind":"social","answer":"a@example.com card ' + escaped + '"}')
            )

    monkeypatch.setattr(model_module, "ChatGoogleGenerativeAI", Provider)
    with configure_logging(settings_for(path)):
        result = ChatModel(settings_for(path)).agent(f"a@example.com card {card}", [], {})
    assert card not in str(seen) and "a@example.com" in str(seen)
    assert card not in result.answer and "a@example.com" in result.answer
    assert escaped not in path.read_text() and card not in path.read_text()
