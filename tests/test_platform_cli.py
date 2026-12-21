"""CLI provisioning and upgrades preserve standalone installations."""

import json
import sys
from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from invoices.api import create_app
from invoices.cli import main
from invoices.contracts import Issuer
from invoices.database import (
    PlatformEvent,
    engine_for,
    issue_key,
    issue_platform_key,
    migration_config,
)
from invoices.persistence import create_issuer


def test_plattform_nimmt_bestand_nur_nach_bestaetigung_auf(
    tmp_path: Path, examples: Path, monkeypatch: pytest.MonkeyPatch, capsys
):
    url = f"sqlite:///{tmp_path}/upgrade.db"
    monkeypatch.setenv("DATABASE_URL", url)
    monkeypatch.setenv("UI_ENABLED", "false")
    db = engine_for(url)
    config = migration_config()
    with db.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, "0008")
    with Session(db) as session, session.begin():
        old = create_issuer(
            session, Issuer.model_validate_json((examples / "issuer.json").read_bytes())
        )
        old_key = issue_key(session, old.issuer_id, ("issuer:read",))

    def run(*args: str) -> dict[str, str]:
        monkeypatch.setattr(sys, "argv", ["invoices", *args])
        main()
        output = capsys.readouterr().out
        return {} if args[0] in {"migrate", "check-db"} else json.loads(output)

    run("migrate")
    run("check-db")
    with TestClient(create_app(db, archive_root=tmp_path)) as client:
        assert client.get("/v1/issuer", headers={"X-API-Key": old_key}).status_code == 200
        pid = run("create-platform", "Beispiel")["platform_id"]
        key_args = ("create-platform-key", pid, "--scope", "issuer:read")
        first = run(*key_args)
        second = run(*key_args)
        auth = {"X-API-Key": first["key"]}
        assert client.get("/v1/issuers", headers=auth).json() == []
        link = ("link-issuer", pid, str(old.issuer_id), "firm_1")
        for args in (
            link,
            ("create-platform", " "),
            ("create-platform-key", str(uuid4()), "--scope", "issuer:read"),
        ):
            with pytest.raises(SystemExit):
                run(*args)
        company = run(*link, "--confirm")
        assert client.get("/v1/issuers", headers=auth).json() == [company]
        with pytest.raises(SystemExit):
            run(*link, "--confirm")
        assert (
            client.get("/v1/issuers/firm_1", headers=auth).json()["profile"]["name"]
            == old.profile.name
        )
        run("revoke-key", first["digest"])
        assert client.get("/v1/issuers", headers=auth).status_code == 401
        assert client.get("/v1/issuers", headers={"X-API-Key": second["key"]}).json() == [company]
        assert client.get("/v1/issuer", headers={"X-API-Key": old_key}).status_code == 200
        local = run("create-key", str(old.issuer_id), "--scope", "issuer:read")
        run("revoke-key", local["digest"])
    with Session(db) as session:
        with pytest.raises(ValueError):
            issue_platform_key(session, uuid4(), ())
        assert set(session.scalars(select(PlatformEvent.operation))) >= {
            "platform:create",
            "platform-key:create",
            "platform-key:revoke",
            "company:link",
            "access:list_companies",
            "access:issuer",
            "company-key:create",
            "company-key:revoke",
        }
    with db.begin() as connection:
        config.attributes["connection"] = connection
        with pytest.raises(RuntimeError, match="Cannot discard"):
            command.downgrade(config, "0008")
    db.dispose()
