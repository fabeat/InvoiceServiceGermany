import os
from pathlib import Path

import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"


def upgrade() -> None:
    root = Path(os.environ.get("ARCHIVE_ROOT", "data/archive")).absolute()
    invoices = sa.table("invoices", sa.column("issuer_id", sa.Uuid()), sa.column("pdf"))
    has_original = invoices.c.pdf.is_not(None)
    if ".." in root.parts and op.get_bind().scalar(sa.select(sa.exists().where(has_original))):
        raise RuntimeError("ARCHIVE_ROOT must not contain parent components")
    settings = op.create_table(
        "archive_settings",
        sa.Column("issuer_id", sa.Uuid(), sa.ForeignKey("issuers.id"), primary_key=True),
        sa.Column("mode", sa.String(8), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("target", sa.Text()),
    )
    op.execute(
        settings.insert().from_select(
            ["issuer_id", "mode", "version", "target"],
            sa.select(
                invoices.c.issuer_id, sa.literal("local"), sa.literal(1), sa.literal(str(root))
            )
            .where(has_original)
            .distinct(),
        )
    )


def downgrade() -> None:
    if op.get_bind().scalar(sa.text("SELECT COUNT(*) FROM archive_settings")):
        raise RuntimeError("Cannot discard account archive settings")
    op.drop_table("archive_settings")
