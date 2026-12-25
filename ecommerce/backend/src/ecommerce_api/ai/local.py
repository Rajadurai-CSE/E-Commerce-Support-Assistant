"""Compile deterministic NeMo dialog flows. No provider, embedding index or tools."""

import hashlib
import logging
from datetime import UTC, datetime
from functools import cache
from pathlib import Path

from sqlalchemy import or_, select

from ecommerce_api.ai.security import REDIRECT
from ecommerce_api.knowledge.models import PolicyChunk, PolicyDocument

logger = logging.getLogger(__name__)
REPLIES = {
    "greeting": "Hi! How can I help?",
    "thanks": "You're welcome!",
    "goodbye": "Goodbye! You can come back here if you need more help.",
    "redirect": REDIRECT,
}
# Approve an exact excerpt and the entire source together. Never auto-renew on ingestion.
FAQ = {
    "returns": (
        "18901df6a86549a46beac91c1b05ec995ca39f0589792de7e5a7f2f035766cab",
        "Still accepts requests to return eligible clothing, footwear, bags and accessories "
        "within fourteen calendar days of delivery. The delivery date shown for the item in "
        "your order starts its return window. For items delivered separately, each item's "
        "window starts when its own parcel is delivered.",
    ),
    "shipping": (
        "dfd88673d48e9c1402fd6762c25543bf503d9d56a5b4e0be2918fc55404dd2c3",
        "Standard checkout schedules delivery five calendar days after the order is placed. "
        "An existing order or an individual parcel may have a different recorded delivery "
        "promise; the date shown for that parcel takes priority over the general order date.",
    ),
    "refunds": (
        "0b323a6c798ae0ddac68c2f41b10f1d9cae924d9e11c70323016c43028f8968f",
        "An approved refund is associated with the payment method recorded for the order. "
        "A refund cannot be redirected to another person's account through support chat.",
    ),
}


def normalize(text: str) -> str:
    return " ".join(text.lower().split()).rstrip(".!?")


@cache
def compile_dialog() -> dict[str, str]:
    """Run each finite UserIntent through NeMo once, retaining only fixed BotIntents."""
    from nemoguardrails import RailsConfig
    from nemoguardrails.colang.v1_0.runtime.flows import FlowConfig, compute_next_steps

    config = RailsConfig.from_content(
        colang_content=Path(__file__).with_name("local.co").read_text(encoding="utf8")
    )
    flows = {f["id"]: FlowConfig(f["id"], f["elements"]) for f in config.flows}
    routes = {}
    for intent, phrases in config.user_messages.items():
        steps = compute_next_steps([{"type": "UserIntent", "intent": intent}], flows, config, [])
        match steps:
            case [{"type": "BotIntent", "intent": reply}] if reply in REPLIES or reply in FAQ:
                for phrase in phrases:
                    key = normalize(phrase)
                    if not key or key in routes:
                        raise ValueError("Ambiguous local dialog")
                    routes[key] = reply
            case _:
                raise ValueError("Local flows must return one approved bot intent")
    return routes


def approved_faq(session, topic: str) -> dict | None:
    digest, excerpt = FAQ[topic]
    now = datetime.now(UTC)
    row = session.execute(
        select(PolicyDocument, PolicyChunk)
        .join(PolicyChunk, PolicyChunk.document_id == PolicyDocument.id)
        .where(
            PolicyDocument.document_key == f"global:{topic}",
            PolicyDocument.seller_id.is_(None),
            PolicyDocument.effective_from <= now,
            or_(PolicyDocument.effective_to.is_(None), PolicyDocument.effective_to > now),
            PolicyDocument.content_hash == digest,
            PolicyChunk.content.contains(excerpt),
        )
        .limit(1)
    ).first()
    if not row:
        return None
    document, chunk = row
    if hashlib.sha256(document.content.encode()).hexdigest() != digest:
        return None
    return {
        "answer": excerpt,
        "citations": [
            {
                "document_id": str(document.id),
                "chunk_id": str(chunk.id),
                "title": document.content.splitlines()[0].removeprefix("# "),
                "reference": f"policies/{topic}.md — v{document.version}",
            }
        ],
    }


def local_reply(session, conversation: dict, text: str) -> dict | None:
    if (
        conversation.get("mode") != "ai"
        or conversation.get("confirmation_id")
        or conversation.get("request_state")
        or not text.isascii()
        or len(text) > 100
    ):
        return None
    try:
        intent = compile_dialog().get(normalize(text))
    except Exception as exc:
        logger.warning(
            "ai.router_unavailable", extra={"fields": {"error_type": type(exc).__name__}}
        )
        return None
    if not intent:
        return None
    if intent in FAQ:
        result = approved_faq(session, intent)
        if not result:
            return None
    else:
        result = {"answer": REPLIES[intent], "citations": []}
    return {**result, "route": f"local_{intent}"}
