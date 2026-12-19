import asyncio
import json
import re
from datetime import UTC, date, datetime
from io import BytesIO
from pathlib import Path

import pytest
from alembic import command
from sqlalchemy.orm import Session
from starlette.requests import ClientDisconnect

from invoices.accounting import _Download
from invoices.contracts import Issuer
from invoices.database import engine_for, migrate, migration_config
from invoices.domain.periods import bounds
from invoices.export_contracts import PERIOD_PATTERN, ExportManifest
from invoices.persistence import create_issuer
from invoices.persistence.exports import history, record_export


def test_accounting_example(examples: Path) -> None:
    options = json.loads((examples / "accounting.json").read_bytes())
    assert re.fullmatch(PERIOD_PATTERN, options["period"])
    assert options["include_xml"] is False


@pytest.mark.parametrize(
    ("period", "start", "end", "interim"),
    [
        ("2024-02", "2024-02-01", "2024-02-29", False),
        ("2024-Q4", "2024-10-01", "2024-12-31", False),
        ("2024", "2024-01-01", "2024-12-31", False),
        ("2025", "2025-01-01", "2025-03-31", True),
        ("2025-03", "2025-03-01", "2025-03-31", True),
        ("2025-Q1", "2025-01-01", "2025-03-31", True),
    ],
)
def test_period_bounds(period, start, end, interim):
    assert bounds(period, date(2025, 3, 31)) == (
        date.fromisoformat(start),
        date.fromisoformat(end),
        interim,
    )


@pytest.mark.parametrize(
    "period",
    [
        "2025-04",
        "2025-Q2",
        "2026",
        "2024-00",
        "2024-13",
        "2024-Q5",
        "0000",
        "2025\n",
        "2024-１2",
        "../2024",
    ],
)
def test_period_invalid(period):
    with pytest.raises(ValueError):
        bounds(period, date(2025, 3, 31))


def test_history_blocks_downgrade(tmp_path, examples):
    db = engine_for(f"sqlite:///{tmp_path / 'history.db'}")
    migrate(db)
    with Session(db) as session, session.begin():
        issuer = create_issuer(
            session, Issuer.model_validate_json((examples / "issuer.json").read_bytes())
        )
    record_export(
        db,
        issuer.issuer_id,
        created_at=datetime.now(UTC),
        actor="ui:testing",
        period="2024",
        include_xml=False,
        count=0,
        sha256=None,
    )
    config = migration_config()
    with pytest.raises(RuntimeError, match="Cannot discard accounting"), db.begin() as conn:
        config.attributes["connection"] = conn
        command.downgrade(config, "0006")
    assert history(db, issuer.issuer_id).items[0].result == "failed"
    db.dispose()


def test_published_manifest(examples):
    schema = examples.parent / "schemas/accounting-manifest.v1.json"
    assert json.loads(schema.read_bytes()) == ExportManifest.model_json_schema()


def test_interrupted_download_closes_temporary_file():
    output = BytesIO(b"sample")
    download = _Download(output, "synthetic.zip", b"x" * 32, 6)

    async def receive():
        return {"type": "http.disconnect"}

    async def send(message):
        if message["type"] == "http.response.body":
            raise OSError("disconnected")

    with pytest.raises(ClientDisconnect):
        asyncio.run(download({"type": "http", "asgi": {"spec_version": "2.4"}}, receive, send))
    assert output.closed
