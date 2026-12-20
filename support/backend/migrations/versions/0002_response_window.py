"""Track substantive progress and customer requests independently of ticket status."""

import sqlalchemy as sa
from alembic import op

revision = "0002_response_window"
down_revision = "0001_support"
branch_labels = None
depends_on = None


def upgrade():
    for name, kind in (
        ("progress_at", sa.DateTime(timezone=True)),
        ("progress_summary", sa.Text()),
        ("priority_reason", sa.String(40)),
    ):
        op.add_column("tickets", sa.Column(name, kind), schema="support")
    for name, kind in (("human_request_id", sa.Uuid()), ("request_state", sa.String(20))):
        op.add_column("conversations", sa.Column(name, kind), schema="support")


def downgrade():
    for name in ("request_state", "human_request_id"):
        op.drop_column("conversations", name, schema="support")
    for name in ("priority_reason", "progress_summary", "progress_at"):
        op.drop_column("tickets", name, schema="support")
