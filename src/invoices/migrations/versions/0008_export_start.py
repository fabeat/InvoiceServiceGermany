"""Normalize accounting selection instants so lexical order is chronological."""

from datetime import UTC, datetime

import sqlalchemy as sa
from alembic import op

revision = "0008"
down_revision = "0007"


def upgrade() -> None:
    db = op.get_bind()
    exports = sa.table(
        "accounting_exports", sa.column("id", sa.Integer()), sa.column("created_at", sa.String(40))
    )
    last = 0
    while batch := db.execute(
        sa.select(exports).where(exports.c.id > last).order_by(exports.c.id).limit(500)
    ).all():
        updates = []
        for record_id, timestamp in batch:
            start = datetime.fromisoformat(timestamp)
            if start.utcoffset() is None:
                raise RuntimeError("Export start time lacks a timezone")
            updates.append(
                {
                    "key_id": record_id,
                    "instant": start.astimezone(UTC).isoformat(timespec="microseconds"),
                }
            )
        db.execute(
            exports.update()
            .where(exports.c.id == sa.bindparam("key_id"))
            .values(created_at=sa.bindparam("instant")),
            updates,
        )
        last = batch[-1].id
    op.create_index(
        "ix_accounting_exports_start", "accounting_exports", ["issuer_id", "created_at", "id"]
    )
    op.drop_index("ix_accounting_exports_issuer", table_name="accounting_exports")


def downgrade() -> None:
    op.create_index("ix_accounting_exports_issuer", "accounting_exports", ["issuer_id", "id"])
    op.drop_index("ix_accounting_exports_start", table_name="accounting_exports")
