"""Allow larger hybrid originals and encoded drafts without rewriting document data."""

import json
from base64 import b64decode
from importlib import import_module

import sqlalchemy as sa
from alembic import context, op
from sqlalchemy.dialects import mysql

revision = "0011"
down_revision = "0010"


def _resize(*, upgrade: bool) -> None:
    if op.get_bind().dialect.name not in {"mysql", "mariadb"}:
        return
    small, large = mysql.MEDIUMBLOB(), mysql.LONGBLOB()
    for table, column, nullable in (
        ("invoices", "pdf", True),
        ("invoice_drafts", "payload", False),
    ):
        op.alter_column(
            table,
            column,
            existing_nullable=nullable,
            existing_type=small if upgrade else large,
            type_=large if upgrade else small,
        )


def upgrade() -> None:
    _resize(upgrade=True)


def downgrade() -> None:
    connection = op.get_bind()
    # MySQL commits DDL independently of Alembic. Check the preceding
    # downgrade first so a rejected rollback cannot leave narrowed columns.
    if context.get_revision_argument() not in ("0010", "-1"):
        import_module("invoices.migrations.versions.0010_drafts").check_downgrade()
    if connection.scalar(
        sa.text(
            "SELECT COUNT(*) FROM invoices WHERE length(pdf) > 16777215 OR rules LIKE '% / tax de-3'"
        )
    ):
        raise RuntimeError("The previous release cannot read the stored invoices")
    for query in ("SELECT profile FROM issuer_versions", "SELECT payload FROM invoice_drafts"):
        with connection.execute(sa.text(query).execution_options(yield_per=1)) as result:
            for raw in result.scalars():
                if len(raw) > 16777215:
                    raise RuntimeError("The previous release cannot read the stored draft")
                data = json.loads(raw)
                invoice = data.get("invoice", data)
                if (
                    "contact" in data
                    or "seller_contact" in invoice
                    or "contact" in invoice.get("customer", {})
                    or any(line["unit"] in ("LS", "DAY") for line in invoice.get("lines", []))
                    or sum(
                        len(b64decode(value, validate=True))
                        for value in data.get("files", {}).values()
                    )
                    > 5 * 1024 * 1024
                ):
                    raise RuntimeError(
                        "The previous release cannot read the stored profile or draft"
                    )
    _resize(upgrade=False)
