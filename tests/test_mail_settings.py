import json
import sys
from concurrent.futures import ThreadPoolExecutor
from io import StringIO
from threading import Barrier
from uuid import uuid4

import pytest
from alembic import command
from cryptography.fernet import Fernet
from pydantic import ValidationError
from sqlalchemy.orm import Session

from invoices import mailing
from invoices.cli import main
from invoices.contracts import Issuer, IssueRequest
from invoices.database import engine_for, migrate, migration_config
from invoices.errors import Problem
from invoices.mail_contracts import SendRequest, SMTPChange
from invoices.mail_settings import resolve
from invoices.persistence import SMTPSetting, create_issuer

SERVER = dict(
    host="smtp.example.org",
    port=587,
    security="starttls",
    username="test",
    sender="test@example.org",
    sender_name="Beispiel GmbH",
)
SECRET = "synthetic-only-44"


def own(version=1, **overrides):
    return SMTPChange.model_validate(
        dict(mode="company", version=version, server=SERVER, password=SECRET) | overrides
    )


@pytest.fixture
def accounts(engine, examples, monkeypatch):
    monkeypatch.setenv("SMTP_ENCRYPTION_KEY", Fernet.generate_key().decode())
    profile = Issuer.model_validate_json((examples / "issuer.json").read_bytes())
    with Session(engine) as session, session.begin():
        return [create_issuer(session, profile).issuer_id for _ in range(2)]


def test_company_password_bound_to_identity_and_never_returned(engine, accounts, monkeypatch):
    a, b = accounts
    view = mailing.update_settings(engine, a, own())
    assert view.password_set and view.version == 2 and SECRET not in view.model_dump_json()
    assert SECRET not in repr(own()) and SECRET not in own().model_dump_json()
    mailing.update_settings(engine, b, own(password="different"))
    with Session(engine) as session, session.begin():
        first = session.get_one(SMTPSetting, a)
        second = session.get_one(SMTPSetting, b)
        assert (
            first.ciphertext and SECRET not in first.ciphertext and SECRET not in str(first.server)
        )
        assert resolve(session, a).password == SECRET
        assert SECRET not in repr(resolve(session, a))
        first.ciphertext = second.ciphertext
        with pytest.raises(Problem):
            resolve(session, a)
    with pytest.raises(Problem):
        mailing.update_settings(engine, a, own(2, password=None))
    monkeypatch.setenv("SMTP_ENCRYPTION_KEY", Fernet.generate_key().decode())
    with Session(engine) as session, pytest.raises(Problem):
        resolve(session, b)
    monkeypatch.delenv("SMTP_ENCRYPTION_KEY")
    with pytest.raises(Problem):
        mailing.update_settings(engine, b, own(2))
    assert mailing.get_settings(engine, b).version == 2
    disabled = mailing.update_settings(engine, b, SMTPChange(mode="disabled", version=2))
    assert not disabled.password_set and disabled.server is None
    with Session(engine) as session:
        assert session.get_one(SMTPSetting, b).ciphertext is None


@pytest.mark.parametrize(
    "delta",
    [{"host": "other.example.org"}, {"username": "someone"}, {"port": 465, "security": "tls"}],
)
def test_server_change_requires_password(engine, accounts, delta):
    a, _ = accounts
    with pytest.raises(Problem):
        mailing.update_settings(engine, a, own(password=None))
    mailing.update_settings(engine, a, own())
    with pytest.raises(Problem) as exc:
        mailing.update_settings(engine, a, own(2, server=SERVER | delta, password=None))
    assert exc.value.code == "smtp_password_required"
    with pytest.raises(Problem) as exc:
        mailing.update_settings(engine, a, own(1))
    assert exc.value.code == "smtp_changed"
    result = mailing.update_settings(
        engine, a, own(2, server=SERVER | {"sender_name": "Neu"}, password=None)
    )
    assert result.version == 3
    with Session(engine) as session:
        assert resolve(session, a).password == SECRET


def test_no_implicit_global_fallback(engine, accounts, monkeypatch):
    a, b = accounts
    monkeypatch.setenv("SMTP_GLOBAL_CONFIG", "{")
    monkeypatch.setenv("SMTP_GLOBAL_PASSWORD", "global-only")
    mailing.update_settings(engine, a, own())
    with pytest.raises(Problem):
        mailing.update_settings(engine, b, SMTPChange(mode="global", version=1))
    monkeypatch.setenv("SMTP_GLOBAL_CONFIG", json.dumps(SERVER))
    assert mailing.get_settings(engine, b).mode == "disabled"
    with Session(engine) as session, pytest.raises(Problem):
        resolve(session, b)
    mailing.update_settings(engine, b, SMTPChange(mode="global", version=1))
    with Session(engine) as session:
        assert resolve(session, b).password == "global-only"
        assert resolve(session, a).password == SECRET
    monkeypatch.delenv("SMTP_GLOBAL_PASSWORD")
    with Session(engine) as session, pytest.raises(Problem):
        resolve(session, b)
    with pytest.raises(LookupError):
        mailing.get_settings(engine, uuid4())


@pytest.mark.parametrize(
    "change",
    [
        {"mode": "disabled"},
        {"password": ""},
        {"password": "\r\nAUTH"},
        {"password": " " * 4},
        {"server": None},
        {"server": SERVER | {"security": "tls"}},
        {"server": SERVER | {"sender_name": "X\r\nBcc: other"}},
        {"server": SERVER | {"host": "127.0.0.1"}},
        {"server": SERVER | {"port": 25}},
        {"server": SERVER | {"sender_name": " "}},
        {"server": SERVER | {"sender_name": "A" + " " * 120}},
        {"server": SERVER | {"host": " " * 253 + str(SERVER["host"])}},
        {"server": SERVER | {"username": " " * 254 + str(SERVER["username"])}},
        {"server": SERVER | {"sender": str(SERVER["sender"]) + " " * 254}},
        {"server": SERVER | {"sender": "first@example.org,second@example.org"}},
    ],
)
def test_invalid_config_rejected(change):
    with pytest.raises(ValidationError):
        own(**change)


@pytest.mark.parametrize(
    "address",
    [
        "a@example.org\r\nBcc:b@example.org",
        "a@b.de\n",
        "a@example.org,other@example.org",
        "<a@example.org>",
        "test..x@example.org",
        "a@b",
        "a@example.org" + " " * 254,
    ],
)
def test_single_recipient(address, examples):
    with pytest.raises(ValidationError):
        SendRequest(recipient=address)
    data = json.loads((examples / "invoice.json").read_text())
    with pytest.raises(ValidationError):
        IssueRequest.model_validate(data | {"email_to": address})


def test_stale_settings_concurrent_writes(engine, accounts):
    a, _ = accounts
    barrier = Barrier(2, timeout=10)

    def save(password):
        barrier.wait()
        try:
            mailing.update_settings(engine, a, own(password=password))
            return True
        except Problem as exc:
            assert exc.code == "smtp_changed"
            return False

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(save, ["test-one", "test-two"])) == [False, True]


def test_cli_smtp_stdin_and_protected_downgrade(tmp_path, examples, monkeypatch, capsys):
    url = f"sqlite:///{tmp_path / 'db.sqlite'}"
    db = engine_for(url)
    migrate(db)
    with Session(db) as session, session.begin():
        profile = Issuer.model_validate_json((examples / "issuer.json").read_bytes())
        account = create_issuer(session, profile).issuer_id
    monkeypatch.setenv("DATABASE_URL", url)
    monkeypatch.setenv("SMTP_ENCRYPTION_KEY", Fernet.generate_key().decode())
    monkeypatch.setattr(
        sys,
        "stdin",
        StringIO(json.dumps(dict(mode="company", version=1, server=SERVER, password=SECRET))),
    )
    for action in ("set-smtp", "get-smtp"):
        monkeypatch.setattr(sys, "argv", ["invoices", action, str(account)])
        main()
        output = capsys.readouterr()
        assert SECRET not in output.out + output.err
        assert json.loads(output.out)["password_set"]
    config = migration_config()
    with pytest.raises(RuntimeError, match="Cannot discard SMTP"), db.begin() as conn:
        config.attributes["connection"] = conn
        command.downgrade(config, "0004")
    db.dispose()
