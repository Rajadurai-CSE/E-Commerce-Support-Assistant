"""Offline order decisions. No graph, model, network or external database."""

from copy import deepcopy
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from ecommerce_api.commerce import repository, service
from ecommerce_api.commerce.order_support import (
    DelaySubject,
    NeedsSelection,
    OrderResolution,
    assess_delay,
    assess_missing_item,
    resolve_order,
)


def test_order_resolution_scopes_search_before_limiting_recent_choices():
    customer, other = uuid4(), uuid4()
    first = uuid4()
    # Only the columns used by the actual repository query are needed here.
    with Session(create_engine("sqlite://")) as session:
        session.execute(text("ATTACH DATABASE ':memory:' AS commerce"))
        session.execute(
            text(
                "CREATE TABLE commerce.orders "
                "(id TEXT, customer_id TEXT, order_number TEXT, placed_at INTEGER)"
            )
        )
        insert = text("INSERT INTO commerce.orders VALUES (:id, :customer, :number, :time)")
        session.execute(insert, dict(id=first.hex, customer=customer.hex, number="OLD", time=0))
        assert resolve_order(session, other, linked_id=None, number=None) == OrderResolution(
            "choose"
        )
        assert resolve_order(session, customer, linked_id=None, number=None).order_id == str(first)
        session.execute(
            insert,
            [
                dict(id=uuid4().hex, customer=customer.hex, number=f"NEW-{i}", time=i)
                for i in range(1, 8)
            ],
        )
        assert resolve_order(session, other, linked_id=None, number="OLD").status == "not_found"
        options = resolve_order(session, customer, linked_id=None, number=None)
        assert options.numbers == tuple(f"NEW-{i}" for i in range(7, 1, -1))
        assert resolve_order(session, customer, linked_id=None, number="old").order_id == str(first)
        assert resolve_order(session, customer, linked_id=str(first), number="NEW-1").status == (
            "conflict"
        )
        assert resolve_order(session, customer, linked_id=str(first), number=None).order_id == str(
            first
        )


@pytest.fixture
def order():
    return {
        "id": "order",
        "status": "shipped",
        "delivery_overdue": True,
        "promised_delivery_at": "2026-10-01",
        "items": [
            {"id": "a", "title_snapshot": "Blue T-shirt"},
            {"id": "b", "title_snapshot": "Red T-shirt"},
        ],
        "shipments": [
            {
                "id": f"parcel-{key}",
                "status": "in_transit",
                "delivery_overdue": True,
                "items": [{"order_item_id": key}],
                "tracking_number": f"TRACK-{key}",
                "promised_delivery_at": None,
            }
            for key in ("a", "b")
        ],
        "refunds": [
            {
                "id": f"refund-{key}",
                "order_item_id": key,
                "reference": f"REF-{key}",
                "status": "processing",
                "overdue": True,
            }
            for key in ("a", "b")
        ],
    }


@pytest.mark.parametrize("purpose", ["policy_question", "missing_item", "other", "order_details"])
def test_unrelated_reads_do_not_authorize_delay_tickets(order, purpose):
    before = deepcopy(order)
    assert assess_delay(order, purpose) is None
    assert order == before


@pytest.mark.parametrize(
    "purpose, kind, ref, target",
    [
        ("order_status", "shipment", "TRACK-b", "parcel-b"),
        ("delivery_delay", "shipment", "TRACK-b", "parcel-b"),
        ("refund_delay", "refund", "REF-b", "refund-b"),
    ],
)
def test_multiple_late_records_require_an_unambiguous_subject(order, purpose, kind, ref, target):
    before = deepcopy(order)
    result = assess_delay(order, purpose)
    assert isinstance(result, NeedsSelection)
    assert result.kind == kind and ref in result.references
    expected = DelaySubject(kind, target)
    assert assess_delay(order, purpose, item_name="red t shirt") == expected
    assert assess_delay(order, purpose, reference=ref.lower()) == expected
    assert assess_delay(order, purpose, message=f"Please check {ref.upper()}.") == expected
    assert assess_delay(order, purpose, reference="unknown") == result
    assert assess_delay(order, purpose, message=f"{ref}-extra") == result
    assert assess_delay(order, purpose, reference=ref, item_name="blue") == result
    assert assess_delay(order, purpose, item_name="shirt") == result
    assert order == before


def test_scope_before_filtering_for_lateness(order):
    order["shipments"][1]["delivery_overdue"] = False
    order["refunds"][1]["status"] = "completed"
    assert assess_delay(order, "order_status", item_name="red") is None
    assert assess_delay(order, "delivery_delay", reference="TRACK-b") is None
    assert assess_delay(order, "refund_delay", reference="REF-b") is None
    assert assess_delay(order, "refund_delay", item_name="red") is None
    assert assess_delay(order, "order_status") == DelaySubject("shipment", "parcel-a")
    assert assess_delay(order, "refund_delay") == DelaySubject("refund", "refund-a")


def test_only_a_missed_delivery_promise_can_be_selected(order):
    order["shipments"] = []
    assert assess_delay(order, "delivery_delay") == DelaySubject("order", "order")
    assert assess_delay(order, "order_status", item_name="red") == DelaySubject("order", "order")
    order["delivery_overdue"] = False
    assert assess_delay(order, "delivery_delay") is None


@pytest.mark.parametrize("status", ["cancelled", "delivered"])
def test_closed_delivery_never_qualifies(order, status):
    order["status"] = status
    assert assess_delay(order, "order_status") is None


@pytest.mark.parametrize(
    "status,overdue", [("pending", False), ("failed", True), ("completed", True)]
)
def test_refund_requires_both_an_active_status_and_a_missed_promise(order, status, overdue):
    order["refunds"][0].update(status=status, overdue=overdue)
    assert assess_delay(order, "refund_delay", reference="REF-a") is None


def test_missing_item_uses_its_own_parcel_and_falls_back_to_order_date(order):
    order["shipments"][0]["status"] = "delivered"
    assert assess_missing_item(order, "T-shirt").outcome == "choose_item"
    assert assess_missing_item(order, "blue").outcome == "check_contents"
    separate = assess_missing_item(order, "red")
    assert separate.outcome == "separate_parcel"
    assert separate.title == "Red T-shirt"
    assert separate.promised_delivery_at == order["promised_delivery_at"]
    order["shipments"][1]["promised_delivery_at"] = "2026-10-04"
    assert assess_missing_item(order, "red").promised_delivery_at == "2026-10-04"


@pytest.mark.parametrize("offset", [None, -1, 0, 1])
def test_commerce_snapshot_is_authoritative_at_the_deadline(monkeypatch, offset):
    now = datetime(2030, 1, 1, tzinfo=UTC)
    deadline = now + timedelta(seconds=offset) if offset is not None else None
    customer_id, order_id, refund_id = uuid4(), uuid4(), uuid4()
    order = SimpleNamespace(
        id=order_id,
        order_number="TEST",
        customer_id=customer_id,
        status="shipped",
        payment_status="simulated_paid",
        currency="INR",
        total_minor=1000,
        promised_delivery_at=deadline,
        placed_at=now - timedelta(days=2),
        shipping_address_snapshot={},
        payment_snapshot={},
    )
    refund = SimpleNamespace(
        id=refund_id,
        order_item_id=None,
        amount_minor=500,
        status="pending",
        requested_at=order.placed_at,
        promised_by=deadline,
        completed_at=None,
        reference="R1",
    )
    records = dict(items=[], shipments=[], allocations=[], events=[], refunds=[refund])
    monkeypatch.setattr(service, "current_time", lambda: now)
    monkeypatch.setattr(service, "require_customer", lambda *_: None)
    monkeypatch.setattr(repository, "customer_order", lambda *_: order)
    monkeypatch.setattr(repository, "order_records", lambda *_: records)
    snapshot = service.get_order_detail(None, customer_id, order_id).model_dump(mode="json")
    missed = offset == -1
    assert assess_delay(snapshot, "order_status") == (
        DelaySubject("order", str(order_id)) if missed else None
    )
    assert assess_delay(snapshot, "refund_delay") == (
        DelaySubject("refund", str(refund_id)) if missed else None
    )
