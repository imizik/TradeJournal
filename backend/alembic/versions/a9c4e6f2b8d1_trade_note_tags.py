"""The voice journal's tags on a desk note (additive, nullable): ``trade_capture_note.tags_json``.

Revision ID: a9c4e6f2b8d1
Revises: e3b9c7a2d5f1
"""
from alembic import op
import sqlalchemy as sa

revision = "a9c4e6f2b8d1"
down_revision = "e3b9c7a2d5f1"
branch_labels = None
depends_on = None


def upgrade():
    # Also tolerate the existing supported create_all-before-upgrade path.
    if "tags_json" in {column["name"] for column in sa.inspect(op.get_bind()).get_columns("trade_capture_note")}:
        return
    op.add_column("trade_capture_note", sa.Column("tags_json", sa.Text(), nullable=True))


def downgrade():
    op.drop_column("trade_capture_note", "tags_json")
