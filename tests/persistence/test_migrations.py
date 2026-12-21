import json
from datetime import date
from pathlib import Path

import pytest
from alembic import command
from sqlalchemy import inspect, select
from sqlalchemy.orm import Session

from invoices.contracts import Issuer
from invoices.database import engine_for, migrate, migration_config
from invoices.persistence import ArchiveSetting, Invoice, create_issuer, get_issuer


def test_upgrade_von_p1_behaelt_aussteller(tmp_path: Path, examples: Path) -> None:
    db = engine_for(f"sqlite:///{tmp_path / 'upgrade.db'}")
    config = migration_config()
    with db.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, "0001")
    with Session(db) as session, session.begin():
        issuer = create_issuer(
            session, Issuer.model_validate_json((examples / "issuer.json").read_bytes())
        )
    migrate(db)
    migrate(db, check=True)
    with Session(db) as session:
        assert get_issuer(session, issuer.issuer_id) == issuer
    with db.begin() as connection:
        config.attributes["connection"] = connection
        command.downgrade(config, "0001")
        assert "invoices" not in inspect(connection).get_table_names()
        command.downgrade(config, "base")
        assert inspect(connection).get_table_names() == ["alembic_version"]
    db.dispose()


def test_upgrade_binds_only_existing_invoices(tmp_path, examples, monkeypatch):
    root = tmp_path / "previous"
    monkeypatch.setenv("ARCHIVE_ROOT", str(root))
    db = engine_for(f"sqlite:///{tmp_path / 'old.db'}")
    config = migration_config()
    with db.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, "0002")
    profile = Issuer.model_validate_json((examples / "issuer.json").read_bytes())
    with Session(db) as session, session.begin():
        current = create_issuer(session, profile).issuer_id
        empty = create_issuer(session, profile).issuer_id
        pending = create_issuer(session, profile).issuer_id
        incomplete = create_issuer(session, profile).issuer_id
        for key, (issuer_id, status, pdf) in enumerate(
            (
                (current, "issued", b"pdf"),
                (current, "reserved", None),
                (pending, "archive_pending", b"pdf"),
                (incomplete, "reserved", None),
                (incomplete, "failed", None),
            )
        ):
            session.add(
                Invoice(
                    issuer_id=issuer_id,
                    pdf=pdf,
                    number=str(key),
                    operation_key=str(key),
                    issue_date=date(2026, 1, 1),
                    status=status,
                    rules="test",
                    request_hash="a" * 64,
                    snapshot=json.dumps({"issuer": {"profile": profile.model_dump()}}).encode(),
                    link_active=None if status == "failed" else 1,
                )
            )
    monkeypatch.setenv("ARCHIVE_ROOT", str(root / ".." / "invalid"))
    with pytest.raises(RuntimeError, match="ARCHIVE_ROOT"):
        migrate(db)
    assert "archive_settings" not in inspect(db).get_table_names()
    monkeypatch.setenv("ARCHIVE_ROOT", str(root))
    migrate(db)
    monkeypatch.setenv("ARCHIVE_ROOT", str(tmp_path / "changed"))
    migrate(db)
    migrate(db, check=True)
    with Session(db) as session:
        setting = session.get_one(ArchiveSetting, current)
        assert (setting.mode, setting.target) == ("local", str(root.absolute()))
        assert session.get_one(ArchiveSetting, pending).target == str(root.absolute())
        assert session.get(ArchiveSetting, empty) is None
        assert session.get(ArchiveSetting, incomplete) is None
    with pytest.raises(RuntimeError, match="Cannot discard"), db.begin() as connection:
        config.attributes["connection"] = connection
        command.downgrade(config, "0002")
    db.dispose()


@pytest.mark.parametrize("mit_reservierungen", [False, True])
def test_upgrade_ohne_originale_braucht_kein_gueltiges_archivziel(
    tmp_path: Path, examples: Path, monkeypatch: pytest.MonkeyPatch, mit_reservierungen: bool
) -> None:
    monkeypatch.setenv("ARCHIVE_ROOT", str(tmp_path / "archiv" / ".." / "ungueltig"))
    db = engine_for(f"sqlite:///{tmp_path / 'upgrade-ohne-originale.db'}")
    if mit_reservierungen:
        config = migration_config()
        with db.begin() as connection:
            config.attributes["connection"] = connection
            command.upgrade(config, "0002")
        profile = Issuer.model_validate_json((examples / "issuer.json").read_bytes())
        with Session(db) as session, session.begin():
            issuer_id = create_issuer(session, profile).issuer_id
            for number, status in enumerate(("reserved", "failed"), start=1):
                session.add(
                    Invoice(
                        issuer_id=issuer_id,
                        number=str(number),
                        operation_key=str(number),
                        issue_date=date(2026, 1, 1),
                        status=status,
                        rules="test",
                        request_hash="a" * 64,
                        snapshot=b"synthetic",
                        link_active=None if status == "failed" else 1,
                    )
                )

    migrate(db)
    migrate(db, check=True)
    with Session(db) as session:
        assert session.scalars(select(ArchiveSetting)).all() == []
        statuses = session.scalars(select(Invoice.status).order_by(Invoice.sequence)).all()
        assert statuses == (["reserved", "failed"] if mit_reservierungen else [])
    db.dispose()


def test_encryption_upgrade_retains_old_target_and_blocks_unsafe_downgrade(tmp_path, examples):
    from sqlalchemy import text

    db = engine_for(f"sqlite:///{tmp_path / 'legacy.db'}")
    config = migration_config()
    with db.begin() as conn:
        config.attributes["connection"] = conn
        command.upgrade(config, "0005")
    with Session(db) as session, session.begin():
        current = create_issuer(
            session, Issuer.model_validate_json((examples / "issuer.json").read_bytes())
        )
        session.execute(
            text(
                "INSERT INTO archive_settings (issuer_id,mode,version,target) VALUES (:id,'s3',3,'legacy')"
            ),
            {"id": current.issuer_id.hex},
        )
    migrate(db)
    migrate(db, check=True)
    with Session(db) as session, session.begin():
        old = session.get_one(ArchiveSetting, current.issuer_id)
        assert (old.s3_key_checks, old.target, old.version) == (None, "legacy", 3)
        old.s3_key_checks = '{"v1":"synthetic"}'
    with pytest.raises(RuntimeError, match="Cannot discard encrypted"), db.begin() as conn:
        config.attributes["connection"] = conn
        command.downgrade(config, "0005")
    db.dispose()
