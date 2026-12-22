"""Refuse downgrade before any DDL when older releases cannot read the data."""

import json
from datetime import date
from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from sqlalchemy import Engine, inspect, text
from sqlalchemy.orm import Session

from invoices.contracts import Issuer
from invoices.database import issue_key, migrate, migration_config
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
        assert connection.scalar(text("SELECT version_num FROM alembic_version")) == "0012"
    migrate(engine, check=True)


@pytest.mark.parametrize("kind", ["issuer", "invoice", "draft"])
def test_rueckbau_von_0011_schuetzt_neue_daten(engine, examples, kind):
    from invoices.persistence.drafts import Draft

    data = json.loads((examples / "issuer.json").read_bytes())
    if kind == "issuer":
        data["contact"] = {"name": "Mia"}
    with Session(engine) as session, session.begin():
        issuer = create_issuer(session, Issuer.model_validate(data))
        if kind == "invoice":
            session.add(
                Invoice(
                    issuer_id=issuer.issuer_id,
                    number="RE-2026-000001",
                    operation_key="test",
                    issue_date=date(2026, 1, 1),
                    status="issued",
                    rules="classic / tax de-3",
                    request_hash="a" * 64,
                    snapshot=b"{}",
                    link_active=1,
                )
            )
        if kind == "draft":
            session.add(
                Draft(
                    id=uuid4(),
                    issuer_id=issuer.issuer_id,
                    version=1,
                    customer="Beispiel",
                    updated_at="2026-12-21",
                    payload=b'{"lines":[{"unit":"LS","quantity":"1"}]}',
                )
            )
    with pytest.raises(RuntimeError, match="cannot read"):
        with engine.begin() as connection:
            config = migration_config()
            config.attributes["connection"] = connection
            command.downgrade(config, "0010")
    with engine.connect() as connection:
        assert connection.scalar(text("SELECT version_num FROM alembic_version")) == "0012"


@pytest.mark.parametrize("kind", ["invoice", "draft", "with_files"])
@pytest.mark.parametrize(
    "line",
    [
        {"unit": "LS", "quantity": "2.0"},
        {"unit": "MON", "quantity": "1"},
        {"unit": "HUR", "quantity": "1", "discount_percent": "10"},
        {"unit": "LS", "quantity": "1.0000"},
    ],
)
def test_rollback_checks_line_compatibility(engine, examples, kind, line):
    from invoices.persistence.drafts import Draft

    profile = Issuer.model_validate_json((examples / "issuer.json").read_bytes())
    with Session(engine) as session, session.begin():
        issuer = create_issuer(session, profile)
        request = {"lines": [line]}
        if kind == "invoice":
            session.add(
                Invoice(
                    issuer_id=issuer.issuer_id,
                    number="RE-2026-000001",
                    operation_key="test",
                    issue_date=date(2026, 1, 1),
                    status="issued",
                    rules="classic / tax de-3",
                    request_hash="a" * 64,
                    snapshot=json.dumps({"request": request}).encode(),
                    link_active=1,
                )
            )
        else:
            payload = (
                {"invoice": request, "files": {"a": "YQ=="}} if kind == "with_files" else request
            )
            session.add(
                Draft(
                    id=uuid4(),
                    issuer_id=issuer.issuer_id,
                    version=1,
                    customer="Beispiel",
                    updated_at="2026-12-21",
                    payload=json.dumps(payload).encode(),
                )
            )
    compatible = line["quantity"] == "1.0000"
    with engine.begin() as connection:
        config = migration_config()
        config.attributes["connection"] = connection
        if compatible:
            command.downgrade(config, "0011")
        else:
            with pytest.raises(RuntimeError, match="cannot read"):
                command.downgrade(config, "0011")
        assert connection.scalar(text("SELECT version_num FROM alembic_version")) == (
            "0011" if compatible else "0012"
        )
    migrate(engine)
