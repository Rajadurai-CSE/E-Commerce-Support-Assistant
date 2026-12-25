"""Cross both ASGI boundaries with real PostgreSQL and scripted agent decisions."""

from contextlib import contextmanager
from datetime import timedelta
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from langgraph.checkpoint.postgres import PostgresSaver
from sqlalchemy import select, text

from ecommerce.backend.tests.conftest import (
    allow_security as allow_security,
)
from ecommerce.backend.tests.conftest import (
    commerce_client as commerce_client,
)
from ecommerce.backend.tests.conftest import (
    pg_engine as pg_engine,
)
from ecommerce.backend.tests.conftest import (
    pg_session as pg_session,
)
from ecommerce.backend.tests.test_ai_service import memory_checkpoints as memory_checkpoints
from ecommerce_api.ai import retention, service
from ecommerce_api.ai.model import ChatModel, FinalAnswer
from ecommerce_api.ai.models import AiRun
from ecommerce_api.commerce.models import Order
from support.backend.tests.conftest import (
    support_client as support_client,
)
from support.backend.tests.conftest import (
    support_clock as support_clock,
)
from support.backend.tests.conftest import (
    support_engine as support_engine,
)
from support.backend.tests.conftest import (
    support_session as support_session,
)
from support.backend.tests.conftest import (
    support_settings as support_settings,
)
from support_api.commerce_client import get_commerce


def test_carry_and_switch_across_services(
    commerce_client, support_client, pg_session, memory_checkpoints, monkeypatch
):
    order = pg_session.scalar(select(Order).where(Order.order_number == "DEMO-1005"))
    base = f"/api/v1/customers/{order.customer_id}"
    detail = commerce_client.get(f"{base}/orders/{order.id}").json()
    items = detail["items"]
    assert len(items) == 2
    # Both production routers run. Replace only the external HTTP transports and model.
    support_client.app.dependency_overrides[get_commerce] = lambda: SimpleNamespace(
        get_customer=lambda customer: {}, get_order=lambda customer, identifier: detail
    )
    monkeypatch.setattr(commerce_client.app.state.support_client, "http", support_client)
    question = "Where is my item?"
    turns = []

    def agent(self, text, history, context, definitions, results):
        if results:
            return FinalAnswer(kind="grounded", response="tracking")
        turns.append((text, history))
        if not context["order_selected"]:
            return [{"name": "list_customer_orders", "id": "list", "args": {}}]
        if not context["item_selected"]:
            return FinalAnswer(kind="clarification", response="ask_item")
        return [{"name": "view_order_details", "id": "read", "args": {"focus": "tracking"}}]

    monkeypatch.setattr(ChatModel, "agent", agent)

    def post(path, body):
        result = commerce_client.post(f"{base}/conversations{path}", json=body)
        assert result.status_code == 200, result.text
        return result.json()

    general = post("", {"resume": True})
    general = post(
        f"/{general['id']}/messages", {"content": question, "client_message_id": str(uuid4())}
    )
    prompt = general["messages"][-1]
    assert prompt["selection"] == "order" and not general["order_id"]
    view = post("", {"order_id": str(order.id), "resume": True})
    path = f"/{view['id']}/selection"
    body = {"expected_version": view["version"], "item_id": None, "prompt_id": prompt["id"]}
    view = post(path, body)
    assert post(path, body) == view
    assert view["messages"][-1]["selection"] == "item"
    view = post(
        path,
        {
            "expected_version": view["version"],
            "item_id": items[0]["id"],
            "prompt_id": view["messages"][-1]["id"],
        },
    )
    assert items[0]["title_snapshot"] in view["messages"][-1]["content"]
    assert turns == [(question, [])] * 3
    view = post(path, {"expected_version": view["version"], "item_id": items[1]["id"]})
    assert len(turns) == 3
    view = post(
        f"/{view['id']}/messages",
        {"content": "What about this one?", "client_message_id": str(uuid4())},
    )
    assert turns[-1] == ("What about this one?", [])
    assert items[1]["title_snapshot"] in view["messages"][-1]["content"]
    assert items[0]["title_snapshot"] not in view["messages"][-1]["content"]
    assert view["order_id"] == str(order.id)
    assert post("", {"resume": True}) == general
    monkeypatch.setattr(retention, "checkpoint_store", service.checkpoint_store)
    fresh = post(f"/{general['id']}/clear", {"expected_version": general["version"]})
    assert fresh["id"] != general["id"] and not fresh["messages"]
    assert post("", {"resume": True, "order_id": str(order.id)}) == view
    assert memory_checkpoints.get({"configurable": {"thread_id": general["id"]}}) is None
    assert memory_checkpoints.get({"configurable": {"thread_id": view["id"]}})


@pytest.mark.parametrize("scenario", ["manual", "expired", "retry"])
def test_general_chat_erasure_with_postgres_checkpoints(
    commerce_client,
    support_client,
    pg_session,
    support_clock,
    allow_security,
    monkeypatch,
    scenario,
):
    """Use the test transaction for LangGraph too. All records roll back on exit."""
    customer = pg_session.scalar(select(Order.customer_id).limit(1))
    root = f"/api/v1/customers/{customer}/conversations"
    support_client.app.dependency_overrides[get_commerce] = lambda: SimpleNamespace(
        get_customer=lambda customer: {}
    )
    support = commerce_client.app.state.support_client
    settings = commerce_client.app.state.settings
    monkeypatch.setattr(support, "http", support_client)
    pg_session.execute(text("SET LOCAL search_path = commerce"))
    saver = PostgresSaver(pg_session.connection().connection.driver_connection)

    @contextmanager
    def store(_settings):
        yield saver

    monkeypatch.setattr(service, "checkpoint_store", store)
    monkeypatch.setattr(retention, "checkpoint_store", store)

    def agent(self, *args):
        assert not self.settings.log_model_responses
        assert not self.settings.memory_log_contents
        return FinalAnswer(kind="clarification", response="ask_issue")

    monkeypatch.setattr(settings, "llm_log_responses", True)
    monkeypatch.setattr(settings, "memory_log_contents", True)
    monkeypatch.setattr(ChatModel, "agent", agent)
    general = commerce_client.post(root, json={"resume": True}).json()
    identifier = general["id"]
    url = f"{root}/{identifier}"
    config = {"configurable": {"thread_id": identifier}}
    runs = select(AiRun.id).where(AiRun.conversation_id == UUID(identifier))
    for _ in range(2):
        general = commerce_client.post(
            url + "/messages",
            json={"content": "I need some information.", "client_message_id": str(uuid4())},
        ).json()
    assert pg_session.scalar(runs)
    assert len(list(saver.list(config))) > 1
    if scenario == "expired":
        support_clock[0] += timedelta(hours=general["general_chat_retention_hours"])
        retention.sweep(pg_session.connection(), settings, support)
    else:
        with monkeypatch.context() as patch:
            if scenario == "retry":

                def unavailable(_thread_id):
                    raise RuntimeError("Temporary failure")

                patch.setattr(saver, "delete_thread", unavailable)
            reply = commerce_client.post(
                url + "/clear", json={"expected_version": general["version"]}
            )
            assert reply.status_code == 200, reply.text
            assert reply.json()["id"] != identifier and not reply.json()["messages"]
        if scenario == "retry":
            assert commerce_client.get(url).status_code == 404
            assert support.request("POST", retention.CLEANUP_PATH) == [identifier]
            assert saver.get(config)
            retention.sweep(pg_session.connection(), settings, support)
    assert commerce_client.get(url).status_code == 404
    assert not pg_session.scalar(runs) and not list(saver.list(config))
    for table in ("checkpoints", "checkpoint_writes", "checkpoint_blobs"):
        assert (
            pg_session.scalar(
                text(f"SELECT count(*) FROM commerce.{table} WHERE thread_id = :thread"),
                {"thread": identifier},
            )
            == 0
        )
    assert support.request("POST", retention.CLEANUP_PATH) == []
