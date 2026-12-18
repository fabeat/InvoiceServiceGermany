import sqlalchemy as sa
from alembic import op

revision = "0004"
down_revision = "0003"


def upgrade() -> None:
    op.create_table(
        "archive_receipts",
        sa.Column(
            "invoice_sequence",
            sa.Integer(),
            sa.ForeignKey("invoices.sequence"),
            primary_key=True,
            autoincrement=False,
        ),
        sa.Column("version_id", sa.Text(), nullable=False),
        sa.Column("digest", sa.String(64), nullable=False),
        sa.Column("retain_until", sa.BigInteger(), nullable=False),
        sa.Column("legal_hold", sa.Boolean(), nullable=False),
        sa.Column("target_hash", sa.String(64), nullable=False),
    )


def downgrade() -> None:
    if op.get_bind().scalar(sa.text("SELECT COUNT(*) FROM archive_receipts")):
        raise RuntimeError("Cannot discard archive receipts")
    op.drop_table("archive_receipts")
