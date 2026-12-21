"""Add evidence and observed quote gaps for cut pings."""
from alembic import op
import sqlalchemy as sa

revision = "d8c4e1a7b392"
down_revision = "a9c4e6f2b8d1"
branch_labels = None
depends_on = None

COLUMNS = {
    "position_watch": {"cut_bars_checked_at": sa.DateTime, "cut_bars_issue": sa.String},
    "position_alert": {"cross_source": sa.String, "crossed_at": sa.DateTime, "cross_price": sa.Float},
    "fill_interrupt": {"late_reason": sa.String},
    "phone_ping": {"cut_details": sa.JSON},
}
TABLE = "cut_unpriced_interval"


def upgrade():
    inspector = sa.inspect(op.get_bind())
    for table, fields in COLUMNS.items():
        existing = {c["name"] for c in inspector.get_columns(table)}
        for name, kind in fields.items():
            if name not in existing:
                op.add_column(table, sa.Column(name, kind(), nullable=True))
    if not inspector.has_table(TABLE):
        op.create_table(TABLE, sa.Column("id", sa.Uuid(), primary_key=True),
                        sa.Column("account_id", sa.Uuid(), nullable=False), sa.Column("source_key", sa.String(), nullable=False),
                        sa.Column("started_at", sa.DateTime(), nullable=False), sa.Column("ended_at", sa.DateTime(), nullable=False),
                        sa.Column("reason", sa.String(), nullable=False), sa.Column("resolved", sa.Boolean(), nullable=False))
        op.create_index("ix_cut_interval_position", TABLE, ["account_id", "source_key", "started_at"], unique=True)


def downgrade():
    op.drop_table(TABLE)
    for table, fields in COLUMNS.items():
        for name in fields:
            op.drop_column(table, name)
