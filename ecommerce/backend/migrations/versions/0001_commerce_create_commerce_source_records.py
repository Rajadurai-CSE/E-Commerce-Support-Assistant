"""Create commerce source records

Revision ID: 0001_commerce
Revises:
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0001_commerce"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "customers",
        sa.Column("usid", sa.String(length=40), nullable=False),
        sa.Column("display_name", sa.String(length=120), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_customers")),
        sa.UniqueConstraint("usid", name=op.f("uq_customers_usid")),
        schema="commerce",
    )
    op.create_table(
        "sellers",
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("rating_average", sa.Numeric(precision=3, scale=2), nullable=True),
        sa.Column("rating_count", sa.Integer(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "(rating_count = 0 AND rating_average IS NULL) OR "
            "(rating_count > 0 AND rating_average IS NOT NULL AND rating_average BETWEEN 1 AND 5)",
            name=op.f("ck_sellers_rating_summary"),
        ),
        sa.CheckConstraint("rating_count >= 0", name=op.f("ck_sellers_rating_count")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_sellers")),
        schema="commerce",
    )
    op.create_table(
        "customer_addresses",
        sa.Column("customer_id", sa.Uuid(), nullable=False),
        sa.Column("label", sa.String(length=40), nullable=False),
        sa.Column("recipient_name", sa.String(length=120), nullable=False),
        sa.Column("address_line1", sa.String(length=200), nullable=False),
        sa.Column("address_line2", sa.String(length=200), nullable=True),
        sa.Column("city", sa.String(length=80), nullable=False),
        sa.Column("region", sa.String(length=80), nullable=False),
        sa.Column("postal_code", sa.String(length=20), nullable=False),
        sa.Column("country_code", sa.String(length=2), nullable=False),
        sa.Column("is_default", sa.Boolean(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "country_code ~ '^[A-Z]{2}$'", name=op.f("ck_customer_addresses_country_code")
        ),
        sa.ForeignKeyConstraint(
            ["customer_id"],
            ["commerce.customers.id"],
            name=op.f("fk_customer_addresses_customer_id_customers"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_customer_addresses")),
        sa.UniqueConstraint("id", "customer_id", name=op.f("uq_customer_addresses_id")),
        schema="commerce",
    )
    op.create_index(
        op.f("ix_customer_addresses_customer_id"),
        "customer_addresses",
        ["customer_id"],
        unique=False,
        schema="commerce",
    )
    op.create_index(
        "uq_customer_default_address",
        "customer_addresses",
        ["customer_id"],
        unique=True,
        schema="commerce",
        postgresql_where=sa.text("is_default"),
    )
    op.create_table(
        "customer_payment_methods",
        sa.Column("customer_id", sa.Uuid(), nullable=False),
        sa.Column("method_type", sa.String(length=24), nullable=False),
        sa.Column("display_label", sa.String(length=100), nullable=False),
        sa.Column("card_brand", sa.String(length=30), nullable=True),
        sa.Column("card_last4", sa.String(length=4), nullable=True),
        sa.Column("expiry_month", sa.Integer(), nullable=True),
        sa.Column("expiry_year", sa.Integer(), nullable=True),
        sa.Column("is_default", sa.Boolean(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "(method_type = 'demo_card' AND card_brand IS NOT NULL "
            "AND card_last4 ~ '^[0-9]{4}$' AND card_last4 IS NOT NULL "
            "AND expiry_month BETWEEN 1 AND 12 AND expiry_month IS NOT NULL "
            "AND expiry_year BETWEEN 2000 AND 2200 AND expiry_year IS NOT NULL) OR "
            "(method_type = 'cash_on_delivery' AND card_brand IS NULL AND card_last4 IS NULL "
            "AND expiry_month IS NULL AND expiry_year IS NULL)",
            name=op.f("ck_customer_payment_methods_display_profile"),
        ),
        sa.CheckConstraint(
            "method_type IN ('demo_card', 'cash_on_delivery')",
            name=op.f("ck_customer_payment_methods_method_type"),
        ),
        sa.ForeignKeyConstraint(
            ["customer_id"],
            ["commerce.customers.id"],
            name=op.f("fk_customer_payment_methods_customer_id_customers"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_customer_payment_methods")),
        sa.UniqueConstraint("id", "customer_id", name=op.f("uq_customer_payment_methods_id")),
        schema="commerce",
    )
    op.create_index(
        op.f("ix_customer_payment_methods_customer_id"),
        "customer_payment_methods",
        ["customer_id"],
        unique=False,
        schema="commerce",
    )
    op.create_index(
        "uq_customer_default_payment",
        "customer_payment_methods",
        ["customer_id"],
        unique=True,
        schema="commerce",
        postgresql_where=sa.text("is_default"),
    )
    op.create_table(
        "products",
        sa.Column("seller_id", sa.Uuid(), nullable=False),
        sa.Column("sku", sa.String(length=60), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("category", sa.String(length=60), nullable=False),
        sa.Column("brand", sa.String(length=80), nullable=True),
        sa.Column("attributes", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("unit_price_minor", sa.BigInteger(), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("currency ~ '^[A-Z]{3}$'", name=op.f("ck_products_currency")),
        sa.CheckConstraint(
            "jsonb_typeof(attributes) = 'object'", name=op.f("ck_products_attributes_object")
        ),
        sa.CheckConstraint("unit_price_minor >= 0", name=op.f("ck_products_price")),
        sa.ForeignKeyConstraint(
            ["seller_id"], ["commerce.sellers.id"], name=op.f("fk_products_seller_id_sellers")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_products")),
        sa.UniqueConstraint("id", "seller_id", name=op.f("uq_products_id")),
        sa.UniqueConstraint("sku", name=op.f("uq_products_sku")),
        schema="commerce",
    )
    op.create_index(
        op.f("ix_products_category"), "products", ["category"], unique=False, schema="commerce"
    )
    op.create_index(
        op.f("ix_products_seller_id"), "products", ["seller_id"], unique=False, schema="commerce"
    )
    op.create_table(
        "orders",
        sa.Column("order_number", sa.String(length=40), nullable=False),
        sa.Column("customer_id", sa.Uuid(), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("shipping_address_id", sa.Uuid(), nullable=False),
        sa.Column("payment_method_id", sa.Uuid(), nullable=False),
        sa.Column(
            "shipping_address_snapshot", postgresql.JSONB(astext_type=sa.Text()), nullable=False
        ),
        sa.Column("payment_snapshot", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("payment_status", sa.String(length=24), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("total_minor", sa.BigInteger(), nullable=False),
        sa.Column("promised_delivery_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("placed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("currency ~ '^[A-Z]{3}$'", name=op.f("ck_orders_currency")),
        sa.CheckConstraint(
            "jsonb_typeof(payment_snapshot) = 'object'", name=op.f("ck_orders_payment_snapshot")
        ),
        sa.CheckConstraint(
            "jsonb_typeof(shipping_address_snapshot) = 'object'",
            name=op.f("ck_orders_address_snapshot"),
        ),
        sa.CheckConstraint(
            "payment_status IN ('simulated_paid', 'simulated_pending')",
            name=op.f("ck_orders_payment_status"),
        ),
        sa.CheckConstraint(
            "status IN ('placed', 'processing', 'shipped', 'delivered', 'cancelled')",
            name=op.f("ck_orders_status"),
        ),
        sa.CheckConstraint("total_minor >= 0", name=op.f("ck_orders_total")),
        sa.ForeignKeyConstraint(
            ["customer_id"], ["commerce.customers.id"], name=op.f("fk_orders_customer_id_customers")
        ),
        sa.ForeignKeyConstraint(
            ["payment_method_id", "customer_id"],
            [
                "commerce.customer_payment_methods.id",
                "commerce.customer_payment_methods.customer_id",
            ],
            name=op.f("fk_orders_payment_method_id_customer_payment_methods"),
        ),
        sa.ForeignKeyConstraint(
            ["shipping_address_id", "customer_id"],
            ["commerce.customer_addresses.id", "commerce.customer_addresses.customer_id"],
            name=op.f("fk_orders_shipping_address_id_customer_addresses"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_orders")),
        sa.UniqueConstraint("order_number", name=op.f("uq_orders_order_number")),
        schema="commerce",
    )
    op.create_index(
        op.f("ix_orders_customer_id"), "orders", ["customer_id"], unique=False, schema="commerce"
    )
    op.create_index(
        op.f("ix_orders_placed_at"), "orders", ["placed_at"], unique=False, schema="commerce"
    )
    op.create_table(
        "order_items",
        sa.Column("order_id", sa.Uuid(), nullable=False),
        sa.Column("product_id", sa.Uuid(), nullable=False),
        sa.Column("seller_id", sa.Uuid(), nullable=False),
        sa.Column("sku_snapshot", sa.String(length=60), nullable=False),
        sa.Column("title_snapshot", sa.String(length=200), nullable=False),
        sa.Column("attributes_snapshot", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("quantity", sa.Integer(), nullable=False),
        sa.Column("unit_price_minor", sa.BigInteger(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "jsonb_typeof(attributes_snapshot) = 'object'",
            name=op.f("ck_order_items_attributes_snapshot"),
        ),
        sa.CheckConstraint("quantity > 0", name=op.f("ck_order_items_quantity")),
        sa.CheckConstraint("unit_price_minor >= 0", name=op.f("ck_order_items_price")),
        sa.ForeignKeyConstraint(
            ["order_id"], ["commerce.orders.id"], name=op.f("fk_order_items_order_id_orders")
        ),
        sa.ForeignKeyConstraint(
            ["product_id", "seller_id"],
            ["commerce.products.id", "commerce.products.seller_id"],
            name=op.f("fk_order_items_product_id_products"),
        ),
        sa.ForeignKeyConstraint(
            ["seller_id"], ["commerce.sellers.id"], name=op.f("fk_order_items_seller_id_sellers")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_order_items")),
        sa.UniqueConstraint("id", "order_id", name=op.f("uq_order_items_id")),
        schema="commerce",
    )
    op.create_index(
        op.f("ix_order_items_order_id"),
        "order_items",
        ["order_id"],
        unique=False,
        schema="commerce",
    )
    op.create_table(
        "shipments",
        sa.Column("order_id", sa.Uuid(), nullable=False),
        sa.Column("carrier", sa.String(length=80), nullable=True),
        sa.Column("tracking_number", sa.String(length=80), nullable=True),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("promised_delivery_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("shipped_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("delivered_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "(status = 'delivered') = (delivered_at IS NOT NULL)",
            name=op.f("ck_shipments_delivery_time"),
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'in_transit', 'out_for_delivery', 'delivered', 'exception')",
            name=op.f("ck_shipments_status"),
        ),
        sa.ForeignKeyConstraint(
            ["order_id"], ["commerce.orders.id"], name=op.f("fk_shipments_order_id_orders")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_shipments")),
        sa.UniqueConstraint("id", "order_id", name=op.f("uq_shipments_id")),
        schema="commerce",
    )
    op.create_index(
        op.f("ix_shipments_order_id"), "shipments", ["order_id"], unique=False, schema="commerce"
    )
    op.create_table(
        "product_reviews",
        sa.Column("product_id", sa.Uuid(), nullable=False),
        sa.Column("customer_id", sa.Uuid(), nullable=False),
        sa.Column("order_item_id", sa.Uuid(), nullable=True),
        sa.Column("rating", sa.Integer(), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=True),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("length(trim(body)) > 0", name=op.f("ck_product_reviews_body")),
        sa.CheckConstraint("rating BETWEEN 1 AND 5", name=op.f("ck_product_reviews_rating")),
        sa.ForeignKeyConstraint(
            ["customer_id"],
            ["commerce.customers.id"],
            name=op.f("fk_product_reviews_customer_id_customers"),
        ),
        sa.ForeignKeyConstraint(
            ["order_item_id"],
            ["commerce.order_items.id"],
            name=op.f("fk_product_reviews_order_item_id_order_items"),
        ),
        sa.ForeignKeyConstraint(
            ["product_id"],
            ["commerce.products.id"],
            name=op.f("fk_product_reviews_product_id_products"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_product_reviews")),
        sa.UniqueConstraint(
            "customer_id", "product_id", name=op.f("uq_product_reviews_customer_id")
        ),
        schema="commerce",
    )
    op.create_index(
        op.f("ix_product_reviews_product_id"),
        "product_reviews",
        ["product_id"],
        unique=False,
        schema="commerce",
    )
    op.create_table(
        "refunds",
        sa.Column("order_id", sa.Uuid(), nullable=False),
        sa.Column("order_item_id", sa.Uuid(), nullable=True),
        sa.Column("amount_minor", sa.BigInteger(), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("requested_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("promised_by", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("reference", sa.String(length=80), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "(status = 'completed') = (completed_at IS NOT NULL)",
            name=op.f("ck_refunds_completion_time"),
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'processing', 'completed', 'failed')",
            name=op.f("ck_refunds_status"),
        ),
        sa.CheckConstraint("amount_minor > 0", name=op.f("ck_refunds_amount")),
        sa.ForeignKeyConstraint(
            ["order_id"], ["commerce.orders.id"], name=op.f("fk_refunds_order_id_orders")
        ),
        sa.ForeignKeyConstraint(
            ["order_item_id", "order_id"],
            ["commerce.order_items.id", "commerce.order_items.order_id"],
            name=op.f("fk_refunds_order_item_id_order_items"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_refunds")),
        schema="commerce",
    )
    op.create_index(
        op.f("ix_refunds_order_id"), "refunds", ["order_id"], unique=False, schema="commerce"
    )
    op.create_table(
        "shipment_events",
        sa.Column("shipment_id", sa.Uuid(), nullable=False),
        sa.Column("event_type", sa.String(length=24), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("location", sa.String(length=120), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "event_type IN ('pending', 'in_transit', 'out_for_delivery', 'delivered', 'exception')",
            name=op.f("ck_shipment_events_event_type"),
        ),
        sa.ForeignKeyConstraint(
            ["shipment_id"],
            ["commerce.shipments.id"],
            name=op.f("fk_shipment_events_shipment_id_shipments"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_shipment_events")),
        schema="commerce",
    )
    op.create_index(
        op.f("ix_shipment_events_shipment_id"),
        "shipment_events",
        ["shipment_id"],
        unique=False,
        schema="commerce",
    )
    op.create_table(
        "shipment_items",
        sa.Column("shipment_id", sa.Uuid(), nullable=False),
        sa.Column("order_item_id", sa.Uuid(), nullable=False),
        sa.Column("order_id", sa.Uuid(), nullable=False),
        sa.Column("quantity", sa.Integer(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("quantity > 0", name=op.f("ck_shipment_items_quantity")),
        sa.ForeignKeyConstraint(
            ["order_item_id", "order_id"],
            ["commerce.order_items.id", "commerce.order_items.order_id"],
            name=op.f("fk_shipment_items_order_item_id_order_items"),
        ),
        sa.ForeignKeyConstraint(
            ["shipment_id", "order_id"],
            ["commerce.shipments.id", "commerce.shipments.order_id"],
            name=op.f("fk_shipment_items_shipment_id_shipments"),
        ),
        sa.PrimaryKeyConstraint("shipment_id", "order_item_id", name=op.f("pk_shipment_items")),
        schema="commerce",
    )
    # ### end Alembic commands ###


def downgrade() -> None:
    # ### commands auto generated by Alembic - please adjust! ###
    op.drop_table("shipment_items", schema="commerce")
    op.drop_index(
        op.f("ix_shipment_events_shipment_id"), table_name="shipment_events", schema="commerce"
    )
    op.drop_table("shipment_events", schema="commerce")
    op.drop_index(op.f("ix_refunds_order_id"), table_name="refunds", schema="commerce")
    op.drop_table("refunds", schema="commerce")
    op.drop_index(
        op.f("ix_product_reviews_product_id"), table_name="product_reviews", schema="commerce"
    )
    op.drop_table("product_reviews", schema="commerce")
    op.drop_index(op.f("ix_shipments_order_id"), table_name="shipments", schema="commerce")
    op.drop_table("shipments", schema="commerce")
    op.drop_index(op.f("ix_order_items_order_id"), table_name="order_items", schema="commerce")
    op.drop_table("order_items", schema="commerce")
    op.drop_index(op.f("ix_orders_placed_at"), table_name="orders", schema="commerce")
    op.drop_index(op.f("ix_orders_customer_id"), table_name="orders", schema="commerce")
    op.drop_table("orders", schema="commerce")
    op.drop_index(op.f("ix_products_seller_id"), table_name="products", schema="commerce")
    op.drop_index(op.f("ix_products_category"), table_name="products", schema="commerce")
    op.drop_table("products", schema="commerce")
    op.drop_index(
        "uq_customer_default_payment",
        table_name="customer_payment_methods",
        schema="commerce",
        postgresql_where=sa.text("is_default"),
    )
    op.drop_index(
        op.f("ix_customer_payment_methods_customer_id"),
        table_name="customer_payment_methods",
        schema="commerce",
    )
    op.drop_table("customer_payment_methods", schema="commerce")
    op.drop_index(
        "uq_customer_default_address",
        table_name="customer_addresses",
        schema="commerce",
        postgresql_where=sa.text("is_default"),
    )
    op.drop_index(
        op.f("ix_customer_addresses_customer_id"),
        table_name="customer_addresses",
        schema="commerce",
    )
    op.drop_table("customer_addresses", schema="commerce")
    op.drop_table("sellers", schema="commerce")
    op.drop_table("customers", schema="commerce")
    # ### end Alembic commands ###
