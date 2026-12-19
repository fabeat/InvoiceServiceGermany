"""Upgrade an existing export history across the repeated hour in autumn."""

from datetime import UTC, datetime
from pathlib import Path

import pytest
from alembic import command
from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session

from invoices.contracts import Issuer
from invoices.database import engine_for, migrate, migration_config
from invoices.persistence import ExportRecord, create_issuer
from invoices.persistence.exports import history


def _legacy_history(db: Engine, examples: Path, timestamps: list[str]):
    config = migration_config()
    with db.begin() as conn:
        config.attributes["connection"] = conn
        command.downgrade(config, "0007")
    with Session(db) as session, session.begin():
        issuer = create_issuer(
            session, Issuer.model_validate_json((examples / "issuer.json").read_bytes())
        )
        for i, timestamp in enumerate(timestamps):
            session.add(
                ExportRecord(
                    issuer_id=issuer.issuer_id,
                    created_at=timestamp,
                    actor=f"ui:test-{i}",
                    period="2024",
                    include_xml=False,
                    count=0,
                    result="created",
                    sha256="a" * 64,
                )
            )
    return issuer.issuer_id


def test_history_upgrade_preserves_order_and_instants_across_batches(
    engine: Engine, examples: Path
):
    timestamps = ["2025-10-25T18:00:00+02:00"] * 499 + [
        "2025-10-26T02:05:00+01:00",
        "2025-10-26T02:55:00+02:00",
        "2025-10-26T01:05:00.000001+00:00",
    ]
    try:
        issuer = _legacy_history(engine, examples, timestamps)
        migrate(engine)
        migrate(engine, check=True)
        with Session(engine) as session:
            assert session.scalar(select(func.count()).select_from(ExportRecord)) == len(timestamps)
            stored = session.scalars(
                select(ExportRecord.created_at).order_by(ExportRecord.id)
            ).all()
            assert stored == [
                datetime.fromisoformat(t).astimezone(UTC).isoformat(timespec="microseconds")
                for t in timestamps
            ]
        first = history(engine, issuer, limit=2)
        assert [row.actor for row in first.items] == ["ui:test-501", "ui:test-499"]
        assert first.items[1].created_at.isoformat() == timestamps[499]
        page = history(engine, issuer, first.next_cursor, limit=1)
        assert page.items[0].actor == "ui:test-500"
        assert page.items[0].created_at.isoformat() == timestamps[500]
    finally:
        migrate(engine)


def test_history_upgrade_rejects_missing_timezone(tmp_path: Path, examples: Path):
    db = engine_for(f"sqlite:///{tmp_path / 'history.db'}")
    try:
        migrate(db)
        _legacy_history(db, examples, ["2025-10-26T02:05:00"])
        with pytest.raises(RuntimeError, match="timezone"):
            migrate(db)
    finally:
        db.dispose()
