"""Adapt LangChain's public PII hooks to API, model, storage, and log boundaries."""

import re
import unicodedata
from functools import lru_cache
from typing import Any

from langchain.agents.middleware import PIIMiddleware
from langchain.agents.middleware.pii import detect_credit_card
from langchain_core.messages import HumanMessage
from langgraph.runtime import Runtime

# Custom payment-only types supplement the built-in Luhn-validated card detector.
# A labelled, mistyped PAN still shouldn't be stored. Short numbers require context.
LABELLED_CARD = (
    r"(?i)\b(?:card(?:\s*(?:number|no\.?))?|pan)\s*(?:is\s+|[:=#-]\s*)?"
    r"(?P<value>\d(?:[ -]?\d){11,18})(?!\d)"
)
PAYMENT_AUTH = (
    r"(?i)\b(?:cvv2?|cvc2?|card\s*pin|payment\s*otp|3d\s*secure\s*(?:code|otp))"
    r"\s*(?:is\s+|[:=#-]\s*)?(?P<value>\d{3,8})(?!\d)"
)


def _card_detector(content: str) -> list[dict]:
    # The built-in detector requires word boundaries. Inspect isolated candidates
    # with it too, so a PAN pasted against a letter isn't missed before log truncation.
    matches = []
    for candidate in re.finditer(r"(?<!\d)\d(?:[ -]?\d){12,18}(?!\d)", content):
        for match in detect_credit_card(candidate[0]):
            matches.append(
                {
                    **match,
                    "start": candidate.start() + match["start"],
                    "end": candidate.start() + match["end"],
                }
            )
    return matches


def _labelled_detector(pattern: str, kind: str):
    compiled = re.compile(pattern)

    def detect(content: str) -> list[dict]:
        return [
            {
                "type": kind,
                "value": match["value"],
                "start": match.start("value"),
                "end": match.end("value"),
            }
            for match in compiled.finditer(content)
        ]

    return detect


@lru_cache(maxsize=1)
def _middleware() -> tuple[PIIMiddleware, ...]:
    return (
        PIIMiddleware("credit_card", strategy="redact", detector=_card_detector),
        PIIMiddleware(
            "payment_card",
            strategy="redact",
            detector=_labelled_detector(LABELLED_CARD, "payment_card"),
        ),
        PIIMiddleware(
            "payment_auth",
            strategy="redact",
            detector=_labelled_detector(PAYMENT_AUTH, "payment_auth"),
        ),
    )


def sanitize_input(text: str) -> str:
    """Normalize Unicode and remove invisible/control noise; preserve tabs and newlines."""
    normalized = unicodedata.normalize("NFKC", text)
    return "".join(
        char
        for char in normalized
        if (unicodedata.category(char) != "Cc" or char in "\n\r\t")
        and char not in {"\u200b", "\ufeff"}
    ).strip()


def redact_payment(text: str) -> str:
    """Run the real PIIMiddleware hooks on each string, including output/log strings.

    The app uses a custom StateGraph rather than create_agent. Invoking the public
    hook explicitly also protects data *before* the model/agent lifecycle begins.
    No email, phone, address, name, or IP detector is installed.
    """
    messages = [HumanMessage(content=sanitize_input(text))]
    for middleware in _middleware():
        update = middleware.before_model({"messages": messages}, Runtime())
        if update:
            messages = update["messages"]
    return str(messages[0].content)


def sanitize_value(value: Any) -> Any:
    """Copy JSON-like payloads and sanitize string leaves without altering identifiers."""
    if isinstance(value, str):
        return redact_payment(value)
    if isinstance(value, dict):
        return {key: sanitize_value(item) for key, item in value.items()}
    if isinstance(value, list):
        return [sanitize_value(item) for item in value]
    if isinstance(value, tuple):
        return tuple(sanitize_value(item) for item in value)
    return value
