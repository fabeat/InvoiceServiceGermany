"""Only disposable databases may be used for integration tests."""

import os
from collections.abc import Iterator
from pathlib import Path

import pytest
from sqlalchemy import Engine, inspect, update
from sqlalchemy.engine import make_url

from invoices.database import engine_for, migrate
from invoices.persistence import Base, Invoice


@pytest.fixture(autouse=True)
def isolate_archive(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in (
        "ARCHIVE_S3_CONFIG",
        "SMTP_GLOBAL_CONFIG",
        "SMTP_GLOBAL_PASSWORD",
        "SMTP_ENCRYPTION_KEY",
    ):
        monkeypatch.delenv(key, raising=False)


@pytest.fixture(scope="session")
def database(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Engine]:
    path = tmp_path_factory.mktemp("sqlite") / "test.db"
    url = os.getenv("TEST_DATABASE_URL", f"sqlite:///{path}")
    if "TEST_DATABASE_URL" in os.environ and make_url(url).database != "invoices_test":
        raise RuntimeError("Tests require an empty disposable invoices_test database")
    db = engine_for(url)
    if inspect(db).get_table_names():
        raise RuntimeError("Tests require a clean database")
    try:
        migrate(db)
        migrate(db, check=True)
        yield db
    finally:
        with db.begin() as connection:
            Base.metadata.drop_all(connection)
            connection.exec_driver_sql("DROP TABLE IF EXISTS alembic_version")
        db.dispose()


@pytest.fixture
def engine(database: Engine) -> Iterator[Engine]:
    yield database
    with database.begin() as connection:
        connection.execute(update(Invoice).values(original_id=None, replaces_id=None))
        for table in reversed(Base.metadata.sorted_tables):
            connection.execute(table.delete())


@pytest.fixture
def examples() -> Path:
    return Path(__file__).resolve().parents[1] / "examples"
