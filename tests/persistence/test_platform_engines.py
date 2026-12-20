"""Regression tests for transactional platform tables."""

import re
from io import StringIO

import pytest
from alembic.operations import Operations
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session

from invoices.database import PlatformEvent, issue_platform_key, migration_config
from invoices.persistence.models import IssuerRecord, IssuerVersionRecord
from invoices.persistence.platforms import (
    Platform,
    PlatformIssuer,
    PlatformKey,
    create_platform,
    register_company,
)
from invoices.platform_contracts import Registration


@pytest.mark.parametrize("dialect", ["mysql", "mariadb"])
def test_plattformmigration_verlangt_innodb_auch_bei_myisam_standard(dialect: str) -> None:
    revision = ScriptDirectory.from_config(migration_config()).get_revision("0009")
    assert revision is not None
    output = StringIO()
    context = MigrationContext.configure(
        dialect_name=dialect, opts={"as_sql": True, "output_buffer": output}
    )
    with Operations.context(context):
        revision.module.upgrade()

    tables = {}
    for statement in output.getvalue().split(";"):
        match = re.match(r"\s*CREATE TABLE (\w+)\b", statement, re.IGNORECASE)
        if match:
            tables[match[1]] = statement
    assert set(tables) == {"platforms", "platform_issuers", "platform_keys", "platform_events"}
    for name, statement in tables.items():
        assert re.search(r"\bENGINE\s*=\s*InnoDB\b", statement, re.IGNORECASE), name


def test_plattformzuordnung_schluessel_und_protokoll_folgen_dem_rollback(engine: Engine) -> None:
    anmeldung = Registration(
        external_id="kanzlei_1",
        name="Musterkanzlei",
        street="Beispielweg 5",
        postal_code="10115",
        city="Berlin",
        country="DE",
        tax_number="123/456/78901",
        tax_category="standard",
    )
    models = (
        Platform,
        PlatformIssuer,
        PlatformKey,
        PlatformEvent,
        IssuerRecord,
        IssuerVersionRecord,
    )
    with Session(engine) as session:
        platform_id = create_platform(session, "Musterplattform")
        issue_platform_key(session, platform_id, ("issuer:create",))
        register_company(session, platform_id, anmeldung)
        session.flush()
        for model in models:
            assert session.scalar(select(func.count()).select_from(model)) == 1
        session.rollback()
    with Session(engine) as session:
        for model in models:
            assert session.scalar(select(func.count()).select_from(model)) == 0
