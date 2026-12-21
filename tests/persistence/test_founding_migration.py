"""Refuse downgrade before any DDL when older releases cannot read the data."""

import json
from datetime import date
from pathlib import Path

import pytest
from alembic import command
from sqlalchemy import Engine, inspect, text
from sqlalchemy.orm import Session

from invoices.contracts import Issuer
from invoices.database import issue_key, migration_config
from invoices.persistence import Invoice, create_issuer


@pytest.mark.parametrize("kind", ["founding", "vat", "key", "snapshot"])
def test_rueckbau_schuetzt_profile_und_entwurfsrechte(
    engine: Engine, examples: Path, kind: str
) -> None:
    data = json.loads((examples / "issuer.json").read_bytes())
    if kind == "founding":
        del data["tax_number"]
    if kind == "vat":
        data["vat_id"] = "DE123456788"
    with Session(engine) as session, session.begin():
        issuer = create_issuer(session, Issuer.model_validate(data))
        if kind == "snapshot":
            # Simulate a historical invoice whose identifiers differ from the current profile.
            historical = data | {"vat_id": "DE123456788"}
            session.add(
                Invoice(
                    issuer_id=issuer.issuer_id,
                    number="RE-2026-000001",
                    operation_key="test",
                    issue_date=date(2026, 1, 1),
                    status="reserved",
                    rules="test",
                    request_hash="a" * 64,
                    snapshot=json.dumps({"issuer": {"profile": historical}}).encode(),
                    link_active=1,
                )
            )
        if kind == "key":
            issue_key(session, issuer.issuer_id, ("draft:manage",))
    with pytest.raises(RuntimeError, match="cannot read|Cannot discard"):
        with engine.begin() as connection:
            config = migration_config()
            config.attributes["connection"] = connection
            command.downgrade(config, "0009")
    assert inspect(engine).has_table("invoice_drafts")
    with engine.connect() as connection:
        assert connection.scalar(text("SELECT version_num FROM alembic_version")) == "0010"
