"""Protect snapshots and saved drafts that older readers cannot decode."""

import json
import re

import sqlalchemy as sa
from alembic import op

revision = "0012"
down_revision = "0011"


def upgrade() -> None:
    # The new fields live inside the existing JSON documents.
    pass


def downgrade() -> None:
    connection = op.get_bind()
    for query, key in (
        ("SELECT snapshot FROM invoices", "request"),
        ("SELECT payload FROM invoice_drafts", "invoice"),
    ):
        with connection.execute(sa.text(query).execution_options(yield_per=1)) as result:
            for raw in result.scalars():
                data = json.loads(raw)
                # Drafts are wrapped only when they contain attachments.
                for line in data.get(key, data).get("lines", []):
                    unit = line["unit"]
                    if (
                        "discount_percent" in line
                        or unit not in {"C62", "HUR", "DAY", "LS"}
                        or (
                            unit == "LS"
                            and not re.fullmatch(r"1(?:[.]0{1,4})?", line.get("quantity", ""))
                        )
                    ):
                        raise RuntimeError(
                            "The previous release cannot read the stored invoice or draft"
                        )
