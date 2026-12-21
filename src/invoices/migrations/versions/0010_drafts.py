"""Store explicit editable inputs separately from issued originals."""

import json

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.mysql import MEDIUMBLOB

revision = "0010"
down_revision = "0009"


def upgrade() -> None:
    with op.batch_alter_table("api_keys") as batch:
        batch.alter_column(
            "scopes", existing_type=sa.String(128), type_=sa.String(192), existing_nullable=False
        )
    op.create_table(
        "invoice_drafts",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("issuer_id", sa.Uuid(), sa.ForeignKey("issuers.id"), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("customer", sa.String(160), nullable=False),
        sa.Column("updated_at", sa.String(40), nullable=False),
        sa.Column(
            "payload",
            sa.LargeBinary().with_variant(MEDIUMBLOB(), "mysql", "mariadb"),
            nullable=False,
        ),
        mysql_engine="InnoDB",
        mariadb_engine="InnoDB",
    )
    op.create_index(
        "ix_invoice_drafts_issuer_updated", "invoice_drafts", ["issuer_id", "updated_at", "id"]
    )


def check_downgrade() -> None:
    if op.get_bind().scalar(
        sa.text(
            "SELECT (SELECT COUNT(*) FROM invoice_drafts) + "
            "(SELECT COUNT(*) FROM platform_keys WHERE scopes LIKE '%draft:manage%') + "
            "(SELECT COUNT(*) FROM api_keys WHERE scopes LIKE '%draft:manage%')"
        )
    ):
        raise RuntimeError("Cannot discard drafts or draft access")
    # Even superseded issuer versions and original snapshots must remain readable.
    connection = op.get_bind()
    for statement, is_snapshot in (
        (sa.text("SELECT profile FROM issuer_versions"), False),
        (sa.text("SELECT snapshot FROM invoices"), True),
    ):
        with connection.execute(statement.execution_options(yield_per=100)) as result:
            for raw in result.scalars():
                data = json.loads(raw)
                profile = data["issuer"]["profile"] if is_snapshot else data
                if not profile.get("tax_number") or "vat_id" in profile:
                    raise RuntimeError("The previous release cannot read the stored tax profile")


def downgrade() -> None:
    check_downgrade()
    op.drop_table("invoice_drafts")
    with op.batch_alter_table("api_keys") as batch:
        batch.alter_column(
            "scopes", existing_type=sa.String(192), type_=sa.String(128), existing_nullable=False
        )
