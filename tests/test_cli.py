import json
import sys
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from invoices.api import create_app
from invoices.cli import main
from invoices.database import ApiKey, engine_for, key_digest


def test_operator_lifecycle(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    examples: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    url = f"sqlite:///{tmp_path}/nested/invoices.db"
    monkeypatch.setenv("DATABASE_URL", url)

    def run(*args: str) -> str:
        monkeypatch.setattr(sys, "argv", ["invoices", *args])
        main()
        return capsys.readouterr().out

    run("migrate")
    run("migrate")
    run("check-db")
    issuer = json.loads(run("create-issuer", str(examples / "issuer.json")))
    settings = json.loads(run("get-archive", issuer["issuer_id"]))
    assert settings == {"mode": "local", "version": 1, "locked": False, "s3_available": False}
    assert (
        json.loads(run("set-archive", issuer["issuer_id"], "disabled", "--version", "1"))["mode"]
        == "disabled"
    )
    with pytest.raises(SystemExit):
        run("set-archive", issuer["issuer_id"], "local", "--version", "1")
    assert "geändert" in capsys.readouterr().err
    credentials = json.loads(run("create-key", issuer["issuer_id"], "--scope", "issuer:read"))
    key = credentials["key"]
    digest = credentials["digest"]
    assert key_digest(key) == digest and digest != key
    db = engine_for(url)
    with Session(db) as session:
        assert session.scalars(select(ApiKey.digest)).all() == [digest]
    db.dispose()
    with TestClient(create_app()) as client:
        headers = {"X-API-Key": key}
        assert client.get("/v1/issuer", headers=headers).status_code == 200
        assert json.loads(run("revoke-key", digest)) == {"revoked": digest}
        assert client.get("/v1/issuer", headers=headers).status_code == 401
    for args in [
        ("create-issuer", str(tmp_path / "missing.json")),
        ("create-key", str(uuid4()), "--scope", "issuer:read"),
        ("revoke-key", digest),
    ]:
        with pytest.raises(SystemExit) as exc:
            run(*args)
        assert exc.value.code == 2
        assert key not in capsys.readouterr().err


def test_argument_errors_hide_secrets(monkeypatch, capsys):
    secret = "isg_SENSITIVE"
    monkeypatch.setattr(sys, "argv", ["invoices", "create-key", secret, "--scope", "issuer:read"])
    with pytest.raises(SystemExit):
        main()
    assert secret not in capsys.readouterr().err
