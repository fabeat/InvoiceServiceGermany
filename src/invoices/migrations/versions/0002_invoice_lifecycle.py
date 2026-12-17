import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import mysql

revision = "0002"
down_revision = "0001"


def upgrade() -> None:
    op.create_table(
        "invoice_counters",
        sa.Column("issuer_id", sa.Uuid(), nullable=False),
        sa.Column("year", sa.Integer(), nullable=False),
        sa.Column("value", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ["issuer_id"],
            ["issuers.id"],
        ),
        sa.PrimaryKeyConstraint("issuer_id", "year"),
    )
    op.create_table(
        "invoices",
        sa.Column("sequence", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("issuer_id", sa.Uuid(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("issue_date", sa.Date(), nullable=False),
        sa.Column("number", sa.String(length=32), nullable=False),
        sa.Column("reference", sa.String(length=160), nullable=True),
        sa.Column("original_id", sa.Uuid(), nullable=True),
        sa.Column("replaces_id", sa.Uuid(), nullable=True),
        sa.Column("operation_key", sa.String(length=64), nullable=False),
        sa.Column("request_hash", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column(
            "snapshot",
            sa.LargeBinary()
            .with_variant(mysql.MEDIUMBLOB(), "mariadb")
            .with_variant(mysql.MEDIUMBLOB(), "mysql"),
            nullable=False,
        ),
        sa.Column("logo", sa.LargeBinary(length=61440), nullable=True),
        sa.Column(
            "pdf",
            sa.LargeBinary()
            .with_variant(mysql.MEDIUMBLOB(), "mariadb")
            .with_variant(mysql.MEDIUMBLOB(), "mysql"),
            nullable=True,
        ),
        sa.Column("digest", sa.String(length=64), nullable=True),
        sa.Column("error", sa.String(length=32), nullable=True),
        sa.Column("lease", sa.Uuid(), nullable=True),
        sa.Column("available_at", sa.BigInteger(), nullable=False),
        sa.Column("rules", sa.String(length=128), nullable=False),
        sa.Column("link_active", sa.Integer(), nullable=True),
        sa.CheckConstraint(
            "(status = 'failed' AND link_active IS NULL) OR (status <> 'failed' AND link_active IS NOT NULL AND link_active = 1)",
            name="ck_invoice_link_active",
        ),
        sa.CheckConstraint(
            "status in ('reserved','archive_pending','issued','failed')", name="ck_invoices_status"
        ),
        sa.ForeignKeyConstraint(
            ["issuer_id", "original_id"],
            ["invoices.issuer_id", "invoices.id"],
        ),
        sa.ForeignKeyConstraint(
            ["issuer_id", "replaces_id"],
            ["invoices.issuer_id", "invoices.id"],
        ),
        sa.ForeignKeyConstraint(
            ["issuer_id"],
            ["issuers.id"],
        ),
        sa.PrimaryKeyConstraint("sequence"),
        sa.UniqueConstraint("issuer_id", "id"),
        sa.UniqueConstraint("issuer_id", "number"),
        sa.UniqueConstraint("issuer_id", "operation_key"),
        sa.UniqueConstraint("issuer_id", "original_id", "link_active"),
        sa.UniqueConstraint("issuer_id", "replaces_id", "link_active"),
    )
    op.create_index("ix_invoice_jobs", "invoices", ["status", "available_at"], unique=False)
    op.create_index("ix_invoice_page", "invoices", ["issuer_id", "sequence"], unique=False)
    op.create_table(
        "invoice_events",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("invoice_sequence", sa.Integer(), nullable=False),
        sa.Column("at", sa.BigInteger(), nullable=False),
        sa.Column("action", sa.String(length=32), nullable=False),
        sa.Column("actor", sa.String(length=64), nullable=False),
        sa.Column("checksum", sa.String(length=64), nullable=False),
        sa.ForeignKeyConstraint(
            ["invoice_sequence"],
            ["invoices.sequence"],
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_invoice_events_invoice_sequence"),
        "invoice_events",
        ["invoice_sequence"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_invoice_events_invoice_sequence"), table_name="invoice_events")
    op.drop_table("invoice_events")
    op.drop_index("ix_invoice_page", table_name="invoices")
    op.drop_index("ix_invoice_jobs", table_name="invoices")
    op.drop_table("invoices")
    op.drop_table("invoice_counters")
