"""Expiry and deletion use the same Support ownership and lifecycle checks."""

from datetime import timedelta
from uuid import UUID, uuid4

from sqlalchemy import select

from support_api.models import ChatCleanup, Conversation, Message

from .conftest import CUSTOMER, OTHER_CUSTOMER
from .test_escalation import choose, customer_message, propose_live
from .test_support import create_conversation

ROOT = f"/api/v1/customers/{CUSTOMER}/conversations"
SWEEP = "/api/v1/internal/general-chat-cleanup"


def general(client):
    return client.post(ROOT, json={"resume": True}).json()


def test_expiry_follows_the_last_new_customer_message(support_client, support_clock):
    client = support_client
    view = general(client)
    assert view["general_chat_retention_hours"] == 24
    url = ROOT + "/" + view["id"]
    view = customer_message(client, view, "First")
    support_clock[0] += timedelta(hours=23)
    message = {"client_message_id": str(uuid4()), "content": "Second"}
    view = client.post(url + "/messages", json=message).json()["conversation"]
    support_clock[0] += timedelta(hours=23, minutes=59)
    assert client.post(url + "/messages", json=message).json()["reused"]
    assert client.get(url).status_code == 200
    assert general(client)["id"] == view["id"]
    assistant = {
        "customer_id": str(CUSTOMER),
        "client_message_id": str(uuid4()),
        "expected_version": view["version"],
        "content": "Reply",
    }
    internal = f"/api/v1/internal/conversations/{view['id']}/assistant"
    assert client.post(internal, json=assistant).status_code == 200
    support_clock[0] += timedelta(minutes=1)
    assert client.get(url).status_code == 410
    assert client.post(internal, json=assistant).status_code == 410
    assert client.post(url + "/messages", json=message).status_code == 410
    fresh = general(client)
    assert fresh["id"] != view["id"] and fresh["messages"] == []
    assert client.get(url).status_code == 404
    assert client.post(SWEEP).json() == [view["id"]]


def test_clear_is_permanent_owned_and_versioned(support_client, support_session):
    view = customer_message(support_client, general(support_client), "My general question")
    key = UUID(view["id"])
    path = f"{ROOT}/{key}/clear"
    payload = {"expected_version": view["version"]}
    foreign = path.replace(str(CUSTOMER), str(OTHER_CUSTOMER))
    assert support_client.post(foreign, json=payload).status_code == 404
    assert support_client.post(path, json={"expected_version": 1}).status_code == 409
    assert general(support_client) == view
    response = support_client.post(path, json=payload)
    assert response.status_code == 200, response.text
    fresh = response.json()
    assert fresh == general(support_client)
    assert fresh["id"] != view["id"] and not fresh["messages"]
    assert support_session.get(Conversation, key) is None
    assert not support_session.scalar(select(Message.id).where(Message.conversation_id == key))
    assert support_session.get(ChatCleanup, key)
    assert support_client.post(path, json=payload).status_code == 404


def test_sweep_respects_config_and_protected_scopes(
    support_client, support_clock, support_settings, monkeypatch
):
    client = support_client
    monkeypatch.setattr(support_settings, "general_chat_retention_hours", 2)
    order = create_conversation(client)
    old = customer_message(client, general(client), "Expire this")
    assert old["general_chat_retention_hours"] == 2
    pending = propose_live(client).json()
    waiting = choose(client, pending, "confirm").json()
    support_clock[0] += timedelta(hours=2)
    assert client.post(SWEEP).json() == [old["id"]]
    assert client.post(SWEEP).json() == [old["id"]]
    for view in [order, waiting]:
        url = ROOT + "/" + view["id"]
        response = client.get(url).json()
        assert response["general_chat_retention_hours"] is None
        assert (
            client.post(url + "/clear", json={"expected_version": response["version"]}).status_code
            == 409
        )
    assert {v["id"] for v in client.get(ROOT).json()["items"]} == {order["id"], waiting["id"]}
    assert client.post(SWEEP + "/complete", json={"completed": [old["id"]]}).status_code == 200
    assert client.post(SWEEP).json() == []


def test_expired_picker_cannot_forward_its_question(support_client, support_clock):
    view = customer_message(support_client, general(support_client), "Where is it?")
    picker = support_client.post(
        f"/api/v1/internal/conversations/{view['id']}/assistant",
        json={
            "client_message_id": str(uuid4()),
            "customer_id": str(CUSTOMER),
            "content": "Choose an order",
            "selection": "order",
            "expected_version": view["version"],
        },
    ).json()["messages"][-1]
    order = create_conversation(support_client)
    support_clock[0] += timedelta(hours=view["general_chat_retention_hours"])
    response = support_client.post(
        f"{ROOT}/{order['id']}/selection",
        json={
            "item_id": None,
            "prompt_id": picker["id"],
            "expected_version": order["version"],
        },
    )
    assert response.status_code == 410
    assert support_client.get(f"{ROOT}/{order['id']}").json()["messages"] == []
