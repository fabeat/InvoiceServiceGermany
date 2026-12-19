import sqlalchemy as sa
from alembic import op

revision = "0007"
down_revision = "0006"


def upgrade() -> None:
    op.create_index("ix_invoice_period", "invoices", ["issuer_id", "issue_date", "sequence"])
    op.create_table(
        "accounting_exports",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("issuer_id", sa.Uuid(), sa.ForeignKey("issuers.id"), nullable=False),
        sa.Column("created_at", sa.String(40), nullable=False),
        sa.Column("actor", sa.String(80), nullable=False),
        sa.Column("period", sa.String(7), nullable=False),
        sa.Column("include_xml", sa.Boolean(), nullable=False),
        sa.Column("count", sa.Integer(), nullable=False),
        sa.Column("result", sa.String(12), nullable=False),
        sa.Column("sha256", sa.String(64)),
    )
    op.create_index("ix_accounting_exports_issuer", "accounting_exports", ["issuer_id", "id"])


def downgrade() -> None:
    if op.get_bind().scalar(sa.text("SELECT COUNT(*) FROM accounting_exports")):
        raise RuntimeError("Cannot discard accounting export history")
    op.drop_table("accounting_exports")
    op.drop_index("ix_invoice_period", table_name="invoices")
