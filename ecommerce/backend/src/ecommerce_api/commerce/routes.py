"""Read-only commerce API, scoped to the selected fictional customer where applicable."""

from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Header, Query, Response
from sqlalchemy import select

from ecommerce_api.commerce import repository, service
from ecommerce_api.commerce.checkout import place_order
from ecommerce_api.commerce.models import (
    Customer,
    CustomerAddress,
    CustomerPaymentMethod,
    Product,
    Seller,
)
from ecommerce_api.commerce.schemas import (
    AddressRead,
    CheckoutRequest,
    CustomerRead,
    OrderDetail,
    OrderSummary,
    Page,
    PaymentMethodRead,
    ProductRead,
    ReviewRead,
    SellerRead,
)
from ecommerce_api.database import DatabaseSession

router = APIRouter(prefix="/api/v1", tags=["Commerce"])
Limit = Annotated[int, Query(ge=1, le=100)]
Offset = Annotated[int, Query(ge=0)]
Filter = Annotated[str | None, Query(min_length=1, max_length=60)]


@router.get("/customers", response_model=Page[CustomerRead], tags=["Demo customers"])
def customers(session: DatabaseSession, limit: Limit = 20, offset: Offset = 0):
    """List fictional identities for demo customer selection; not production authentication."""
    query = select(Customer).order_by(Customer.usid)
    return Page[CustomerRead](
        items=list(session.scalars(query.limit(limit).offset(offset))),
        total=service.count_query(session, query),
        limit=limit,
        offset=offset,
    )


@router.get("/customers/{customer_id}", response_model=CustomerRead, tags=["Demo customers"])
def customer(customer_id: UUID, session: DatabaseSession):
    return service.require_customer(session, customer_id)


@router.get(
    "/customers/{customer_id}/addresses", response_model=list[AddressRead], tags=["Demo customers"]
)
def addresses(customer_id: UUID, session: DatabaseSession):
    service.require_customer(session, customer_id)
    return session.scalars(
        select(CustomerAddress)
        .where(CustomerAddress.customer_id == customer_id)
        .order_by(CustomerAddress.is_default.desc(), CustomerAddress.id)
    ).all()


@router.get(
    "/customers/{customer_id}/payment-methods",
    response_model=list[PaymentMethodRead],
    tags=["Demo customers"],
)
def payment_methods(customer_id: UUID, session: DatabaseSession):
    service.require_customer(session, customer_id)
    return session.scalars(
        select(CustomerPaymentMethod)
        .where(CustomerPaymentMethod.customer_id == customer_id)
        .order_by(CustomerPaymentMethod.is_default.desc(), CustomerPaymentMethod.id)
    ).all()


@router.get("/sellers", response_model=Page[SellerRead], tags=["Catalog"])
def sellers(session: DatabaseSession, limit: Limit = 20, offset: Offset = 0):
    query = select(Seller).order_by(Seller.name, Seller.id)
    return Page[SellerRead](
        items=list(session.scalars(query.limit(limit).offset(offset))),
        total=service.count_query(session, query),
        limit=limit,
        offset=offset,
    )


@router.get("/products", response_model=Page[ProductRead], tags=["Catalog"])
def products(
    session: DatabaseSession,
    category: Filter = None,
    color: Filter = None,
    fit: Filter = None,
    q: Annotated[str | None, Query(min_length=1, max_length=120)] = None,
    sort: Literal["name", "price_asc", "price_desc", "rating"] = "name",
    limit: Limit = 20,
    offset: Offset = 0,
):
    query = repository.product_query(category=category, color=color, fit=fit, q=q)
    rows = session.execute(repository.sorted_products(query, sort).limit(limit).offset(offset))
    return Page[ProductRead](
        items=[service.product_read(row) for row in rows],
        total=service.count_query(session, query),
        limit=limit,
        offset=offset,
    )


@router.get("/products/{product_id}", response_model=ProductRead, tags=["Catalog"])
def product(product_id: UUID, session: DatabaseSession):
    service.require_product(session, product_id)
    query = repository.product_query(category=None, color=None, fit=None).where(
        Product.id == product_id
    )
    return service.product_read(session.execute(query).one())


@router.get("/products/{product_id}/reviews", response_model=Page[ReviewRead], tags=["Catalog"])
def reviews(product_id: UUID, session: DatabaseSession, limit: Limit = 20, offset: Offset = 0):
    service.require_product(session, product_id)
    query = repository.review_query(product_id)
    rows = session.execute(query.limit(limit).offset(offset))
    items = [
        ReviewRead(
            **{
                key: getattr(review, key)
                for key in ("id", "product_id", "rating", "title", "body", "published_at")
            },
            author_name=author,
            verified_purchase=review.order_item_id is not None,
        )
        for review, author in rows
    ]
    return Page[ReviewRead](
        items=items, total=service.count_query(session, query), limit=limit, offset=offset
    )


@router.get("/customers/{customer_id}/orders", response_model=Page[OrderSummary], tags=["Orders"])
def orders(customer_id: UUID, session: DatabaseSession, limit: Limit = 20, offset: Offset = 0):
    return service.list_customer_orders(session, customer_id, limit=limit, offset=offset)


@router.get(
    "/customers/{customer_id}/orders/{order_id}", response_model=OrderDetail, tags=["Orders"]
)
def order_detail(customer_id: UUID, order_id: UUID, session: DatabaseSession):
    return service.get_order_detail(session, customer_id, order_id)


@router.post(
    "/customers/{customer_id}/orders",
    response_model=OrderDetail,
    status_code=201,
    tags=["Checkout"],
    responses={200: {"model": OrderDetail}},
)
def checkout(
    customer_id: UUID,
    payload: CheckoutRequest,
    session: DatabaseSession,
    response: Response,
    request_key: Annotated[UUID, Header(alias="Idempotency-Key")],
) -> OrderDetail:
    """Place a simulated purchase; replay the same key/payload without charging or duplicating."""
    detail, created = place_order(session, customer_id, payload, request_key)
    response.status_code = 201 if created else 200
    return detail
