import sqlalchemy as sa
from alembic import op

revision = "0005"
down_revision = "0004"


def upgrade() -> None:
    op.create_table(
        "smtp_settings",
        sa.Column("issuer_id", sa.Uuid(), sa.ForeignKey("issuers.id"), primary_key=True),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("mode", sa.String(12), nullable=False),
        sa.Column("server", sa.Text()),
        sa.Column("ciphertext", sa.Text()),
    )
    op.create_table(
        "deliveries",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("issuer_id", sa.Uuid(), nullable=False),
        sa.Column("invoice_id", sa.Uuid(), nullable=False),
        sa.Column("operation_key", sa.String(64), nullable=False),
        sa.Column("recipient", sa.String(254), nullable=False),
        sa.Column("actor", sa.String(64), nullable=False),
        sa.Column("config_hash", sa.String(64), nullable=False),
        sa.Column("status", sa.String(12), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("available_at", sa.BigInteger(), nullable=False),
        sa.Column("created_at", sa.BigInteger(), nullable=False),
        sa.Column("error", sa.String(32)),
        sa.Column("lease", sa.Uuid()),
        sa.ForeignKeyConstraint(["issuer_id", "invoice_id"], ["invoices.issuer_id", "invoices.id"]),
        sa.UniqueConstraint("issuer_id", "operation_key"),
    )
    op.create_index("ix_delivery_due", "deliveries", ["status", "available_at"])
    op.create_index("ix_delivery_invoice", "deliveries", ["issuer_id", "invoice_id", "created_at"])
    op.create_table(
        "delivery_events",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("delivery_id", sa.Uuid(), sa.ForeignKey("deliveries.id"), nullable=False),
        sa.Column("at", sa.BigInteger(), nullable=False),
        sa.Column("status", sa.String(12), nullable=False),
        sa.Column("error", sa.String(32)),
    )
    op.create_index("ix_delivery_events_delivery_id", "delivery_events", ["delivery_id"])


def downgrade() -> None:
    db = op.get_bind()
    if db.scalar(sa.text("SELECT COUNT(*) FROM smtp_settings")) or db.scalar(
        sa.text("SELECT COUNT(*) FROM deliveries")
    ):
        raise RuntimeError("Cannot discard SMTP settings or delivery history")
    op.drop_table("delivery_events")
    op.drop_table("deliveries")
    op.drop_table("smtp_settings")
