"""Check the operator migration and HTTP restart against the selected test database."""

import json
from pathlib import Path

from alembic import command
from sqlalchemy import Engine

from invoices.database import migration_config
from tools.check_native import run_cli, serve, service_environment, verify_issuer


def test_migration_erhaelt_aussteller_und_schluessel_beim_neustart(
    engine: Engine, examples: Path, tmp_path: Path
) -> None:
    url = engine.url.render_as_string(hide_password=False)
    environment = service_environment(url, tmp_path)
    profile_path = tmp_path / "issuer.json"
    profile_path.write_bytes((examples / "issuer.json").read_bytes())
    profile = json.loads(profile_path.read_text())
    issuer = json.loads(run_cli(tmp_path, environment, "create-issuer", profile_path.name))
    credentials = json.loads(
        run_cli(tmp_path, environment, "create-key", issuer["issuer_id"], "--scope", "issuer:read")
    )

    # Recreate the preceding release schema while retaining the operator's data.
    config = migration_config()
    try:
        with engine.begin() as connection:
            config.attributes["connection"] = connection
            command.downgrade(config, "0004")
        run_cli(tmp_path, environment, "migrate")
        run_cli(tmp_path, environment, "check-db")
        with serve(tmp_path, environment) as base_url:
            original = verify_issuer(base_url, credentials["key"], profile)
        run_cli(tmp_path, environment, "migrate")
        run_cli(tmp_path, environment, "check-db")
        with serve(tmp_path, environment) as base_url:
            restarted = verify_issuer(base_url, credentials["key"], profile)
            assert restarted == original
    finally:
        # Keep the shared test database at head even if a subprocess fails.
        with engine.begin() as connection:
            config.attributes["connection"] = connection
            command.upgrade(config, "head")
