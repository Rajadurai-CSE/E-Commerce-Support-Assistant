"""Add chunk lineage and durable FAISS inputs without replacing existing citation IDs."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0004_hybrid"
down_revision = "0003_knowledge"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "policy_chunks",
        sa.Column("section_index", sa.Integer(), nullable=False, server_default="0"),
        schema="commerce",
    )
    op.add_column(
        "policy_chunks",
        sa.Column("subchunk_index", sa.Integer(), nullable=False, server_default="0"),
        schema="commerce",
    )
    op.add_column(
        "policy_chunks",
        sa.Column(
            "heading_path",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        schema="commerce",
    )
    op.execute("UPDATE commerce.policy_chunks SET section_index = chunk_index")
    op.create_table(
        "policy_chunk_embeddings",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("chunk_id", sa.Uuid(), nullable=False),
        sa.Column("model", sa.String(160), nullable=False),
        sa.Column("revision", sa.String(64), nullable=False),
        sa.Column("preprocessing_version", sa.String(64), nullable=False),
        sa.Column("input_hash", sa.String(64), nullable=False),
        sa.Column("embedding", postgresql.ARRAY(sa.REAL()), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.PrimaryKeyConstraint("id", name="pk_policy_chunk_embeddings"),
        sa.ForeignKeyConstraint(
            ["chunk_id"],
            ["commerce.policy_chunks.id"],
            name="fk_policy_chunk_embeddings_chunk_id_policy_chunks",
        ),
        sa.UniqueConstraint(
            "chunk_id",
            "model",
            "revision",
            "preprocessing_version",
            name="uq_policy_chunk_embeddings_chunk_id",
        ),
        sa.CheckConstraint(
            "input_hash ~ '^[a-f0-9]{64}$'", name="ck_policy_chunk_embeddings_input_hash"
        ),
        sa.CheckConstraint(
            "array_ndims(embedding) = 1 AND cardinality(embedding) = 384",
            name="ck_policy_chunk_embeddings_dimensions",
        ),
        schema="commerce",
    )
    op.create_index(
        "ix_policy_chunk_embeddings_chunk_id",
        "policy_chunk_embeddings",
        ["chunk_id"],
        schema="commerce",
    )


def downgrade():
    op.drop_index(
        "ix_policy_chunk_embeddings_chunk_id",
        table_name="policy_chunk_embeddings",
        schema="commerce",
    )
    op.drop_table("policy_chunk_embeddings", schema="commerce")
    for column in ("heading_path", "subchunk_index", "section_index"):
        op.drop_column("policy_chunks", column, schema="commerce")
