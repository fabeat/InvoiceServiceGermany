import sqlalchemy as sa
from alembic import op

revision = "0006"
down_revision = "0005"


def upgrade() -> None:
    op.add_column(
        "archive_settings",
        sa.Column("s3_key_checks", sa.Text()),
    )
    op.add_column("archive_receipts", sa.Column("ciphertext_digest", sa.String(64)))


def downgrade() -> None:
    db = op.get_bind()
    if db.scalar(
        sa.text("SELECT COUNT(*) FROM archive_settings WHERE s3_key_checks IS NOT NULL")
    ) or db.scalar(
        sa.text("SELECT COUNT(*) FROM archive_receipts WHERE ciphertext_digest IS NOT NULL")
    ):
        raise RuntimeError("Cannot discard encrypted archive settings or receipts")
    op.drop_column("archive_receipts", "ciphertext_digest")
    op.drop_column("archive_settings", "s3_key_checks")
