from pathlib import Path

from alembic import command
from sqlalchemy import inspect
from sqlalchemy.orm import Session

from invoices.contracts import Issuer
from invoices.database import engine_for, migrate, migration_config
from invoices.persistence import create_issuer, get_issuer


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
