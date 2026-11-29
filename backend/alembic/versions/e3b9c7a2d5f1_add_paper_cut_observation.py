"""The paper auto-exit's observations (additive): a new ``paper_cut_observation`` table keyed by the position's first
entry fill. Nothing existing changes.

Revision ID: e3b9c7a2d5f1
Revises: b7d2f4a9c1e3
"""
from alembic import op
import sqlalchemy as sa

revision = "e3b9c7a2d5f1"
down_revision = "b7d2f4a9c1e3"
branch_labels = None
depends_on = None

TABLE = "paper_cut_observation"


def upgrade():
    # Also tolerate the existing supported create_all-before-upgrade path.
    if TABLE in sa.inspect(op.get_bind()).get_table_names():
        return
    op.create_table(
        TABLE,
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("source_key", sa.String(), nullable=False),
        sa.Column("trade_id", sa.Uuid(), nullable=False),
        sa.Column("contract", sa.String(), nullable=False),
        sa.Column("expiration", sa.Date(), nullable=False),
        sa.Column("opened_at", sa.DateTime(), nullable=False),
        sa.Column("contracts", sa.Float(), nullable=False),
        sa.Column("avg_cost", sa.Float(), nullable=False),
        sa.Column("mark", sa.Float(), nullable=False),
        sa.Column("bid", sa.Float(), nullable=False),
        sa.Column("gain_pct", sa.Float(), nullable=False),
        sa.Column("sold_before", sa.Float(), nullable=False),
        sa.Column("quoted_at", sa.DateTime(), nullable=True),
        sa.Column("detected_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("account_id", "source_key", name="uq_paper_cut_position"),
    )
    op.create_index("ix_paper_cut_observation_detected_at", TABLE, ["detected_at"])


def downgrade():
    op.drop_table(TABLE)
