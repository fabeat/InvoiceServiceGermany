"""Exercise archive administration through the authenticated UI."""

import json
import re
from collections.abc import Iterator
from html.parser import HTMLParser
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from invoices.api import create_app
from invoices.contracts import Issuer
from invoices.persistence import create_issuer
from invoices.persistence.archiving import change_setting, freeze_setting, lock_issuer, read_setting
from invoices.ui.access import ui_access

ORIGIN = "https://office.example.org"
SECRET = "a" * 64
PROVIDER = "https://identity.example.org"


@pytest.fixture
def s3_configuration(monkeypatch: pytest.MonkeyPatch):
    config = {
        "endpoint": "https://storage.example.org",
        "region": "eu-central-1",
        "bucket": "invoice-test",
        "retention_years": 8,
        "access_key_env": "ACCESS_KEY",
        "secret_key_env": "SECRET_KEY",
    }
    encrypted = config | {"encryption": {"active_key": "a", "keys": {"a": "TEST_MASTER_KEY"}}}
    monkeypatch.setenv("TEST_MASTER_KEY", "AQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQE=")
    return config, encrypted


@pytest.fixture
def archive_ui(
    engine: Engine, examples: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[tuple[TestClient, UUID, UUID]]:
    profile = Issuer.model_validate_json((examples / "issuer.json").read_bytes())
    with Session(engine) as session, session.begin():
        first = create_issuer(session, profile)
        second = create_issuer(session, profile.model_copy(update={"name": "Anderes Konto"}))
    grants = [
        {"provider": PROVIDER, "sub": subject, "issuer_id": str(issuer_id), **permissions}
        for subject, issuer_id, permissions in (
            ("owner", first.issuer_id, {"role": "editor", "manage_archive": True}),
            ("other", second.issuer_id, {"role": "editor", "manage_archive": True}),
            ("editor", first.issuer_id, {"role": "editor"}),
            ("viewer", first.issuer_id, {"role": "viewer"}),
        )
    ]
    for name, value in {
        "UI_ENABLED": "true",
        "UI_ORIGIN": ORIGIN,
        "UI_PROXY_SECRET": SECRET,
        "UI_PROVIDER": PROVIDER,
        "UI_ACCESS": json.dumps(grants),
    }.items():
        monkeypatch.setenv(name, value)
    with TestClient(
        create_app(engine, archive_root=tmp_path / "archive"), base_url=ORIGIN
    ) as client:
        yield client, first.issuer_id, second.issuer_id


def proxy(subject: str) -> dict[str, str]:
    return {"Remote-Sub": subject, "X-UI-Proxy-Secret": SECRET}


def post_headers(client: TestClient, subject: str) -> dict[str, str]:
    response = client.get("/ui/", headers=proxy(subject))
    assert response.status_code == 200
    token = re.search(r'<meta name="csrf-token" content="([^"]+)"', response.text)
    assert token is not None
    return {**proxy(subject), "Origin": ORIGIN, "X-CSRF-Token": token[1]}


class ArchiveOptions(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.options: dict[str, dict[str, str | None]] = {}

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = dict(attrs)
        if tag == "option" and values.get("value") in {"local", "disabled", "s3", "s3-plaintext"}:
            value = values["value"]
            assert value is not None
            self.options[value] = values


def options(page: str) -> dict[str, dict[str, str | None]]:
    parser = ArchiveOptions()
    parser.feed(page)
    return parser.options


def test_archivrecht_und_csrf_sind_an_grant_gebunden(archive_ui):
    client, _, _ = archive_ui
    owner = post_headers(client, "owner")
    for subject in ("editor", "viewer"):
        page = client.get("/ui/", headers=proxy(subject))
        assert 'href="/ui/archive"' not in page.text
        headers = post_headers(client, subject)
        assert client.get("/ui/archive", headers=proxy(subject)).status_code == 403
        assert client.get("/ui/archive.js", headers=proxy(subject)).status_code == 403
        assert (
            client.post(
                "/ui/archive", json={"mode": "disabled", "version": 1}, headers=headers
            ).status_code
            == 403
        )
        stolen = {**owner, **proxy(subject)}
        assert (
            client.post(
                "/ui/archive", json={"mode": "disabled", "version": 1}, headers=stolen
            ).status_code
            == 403
        )
    for headers in (
        {},
        proxy("unknown"),
        {key: value for key, value in owner.items() if key != "Origin"},
        {**owner, "Origin": "https://attacker.example.org"},
        {key: value for key, value in owner.items() if key != "X-CSRF-Token"},
        {**owner, "X-CSRF-Token": "forged"},
    ):
        assert (
            client.post(
                "/ui/archive", json={"mode": "disabled", "version": 1}, headers=headers
            ).status_code
            == 403
        )
    assert (
        client.post(
            "/ui/archive",
            content="mode=disabled",
            headers={**owner, "Content-Type": "application/x-www-form-urlencoded"},
        ).status_code
        == 415
    )
    access = ui_access()
    assert access is not None
    grant = access.grants["owner"]
    nonce = owner["X-CSRF-Token"].rsplit(".", 1)[0]
    assert (
        access.token(grant.model_copy(update={"manage_archive": False}), nonce)
        != owner["X-CSRF-Token"]
    )


@pytest.mark.parametrize(
    ("role", "permission"),
    [("viewer", True), ("editor", "true"), ("editor", 1), ("editor", None)],
)
def test_archivrecht_ist_explizit_und_nur_fuer_editoren(archive_ui, monkeypatch, role, permission):
    import os

    grants = json.loads(os.environ["UI_ACCESS"])
    grants[0].update(role=role, manage_archive=permission)
    monkeypatch.setenv("UI_ACCESS", json.dumps(grants))
    with pytest.raises(ValueError):
        ui_access()


def test_archivwahl_anzeigen_speichern_und_konten_trennen(archive_ui, tmp_path):
    client, _, _ = archive_ui
    page = client.get("/ui/archive", headers=proxy("owner"))
    assert page.status_code == 200
    assert page.headers["cache-control"] == "no-store"
    assert "content-security-policy" in page.headers
    assert str(tmp_path) not in page.text
    assert SECRET not in page.text
    assert 'href="/ui/archive"' in client.get("/ui/", headers=proxy("owner")).text
    choices = options(page.text)
    assert set(choices) == {"local", "disabled"}
    assert "selected" in choices["local"]
    for text in ("Client", "PDF", "XML", "unveränderlich", "Vorschauen"):
        assert text in page.text
    assert client.get("/ui/archive.js", headers=proxy("owner")).status_code == 200
    assert client.get("/ui/archive.js").status_code == 403

    headers = post_headers(client, "owner")
    saved = client.post("/ui/archive", json={"mode": "disabled", "version": 1}, headers=headers)
    assert saved.status_code == 200, saved.text
    assert saved.headers["cache-control"] == "no-store"
    assert saved.json() == {
        "mode": "disabled",
        "version": 2,
        "locked": False,
        "s3_available": False,
    }
    reloaded = client.get("/ui/archive", headers=proxy("owner"))
    assert "selected" in options(reloaded.text)["disabled"]
    other = client.get("/ui/archive", headers=proxy("other"))
    assert "selected" in options(other.text)["local"]
    assert (
        client.post(
            "/ui/archive", json={"mode": "local", "version": 1}, headers=headers
        ).status_code
        == 409
    )
    assert (
        client.post("/ui/archive", json={"mode": "s3", "version": 2}, headers=headers).status_code
        == 409
    )
    assert (
        client.post(
            "/ui/archive",
            json={"mode": "local", "version": 2, "issuer_id": str(uuid4())},
            headers=headers,
        ).status_code
        == 422
    )
    assert "selected" in options(client.get("/ui/archive", headers=proxy("owner")).text)["disabled"]


def test_gesperrte_archivwahl_bleibt_nach_neuladen_sichtbar(archive_ui, engine):
    client, issuer_id, _ = archive_ui
    with Session(engine) as session, session.begin():
        lock_issuer(session, issuer_id)
        freeze_setting(session, issuer_id, "synthetic-private-destination")
    page = client.get("/ui/archive", headers=proxy("owner"))
    assert page.status_code == 200
    assert "Die Archivwahl ist gesperrt." in page.text
    assert 'name="mode" aria-describedby="archive-help archive-options" disabled' in page.text
    assert "Archivwahl speichern" not in page.text
    assert "synthetic-private-destination" not in page.text
    response = client.post(
        "/ui/archive",
        json={"mode": "disabled", "version": 2},
        headers=post_headers(client, "owner"),
    )
    assert response.status_code == 409
    assert response.json()["code"] == "archive_locked"


def test_gespeichertes_s3_ohne_konfiguration_bleibt_ausgewaehlt(archive_ui, engine):
    client, issuer_id, _ = archive_ui
    with Session(engine) as session, session.begin():
        change_setting(session, issuer_id, "s3", 1)
    page = client.get("/ui/archive", headers=proxy("owner"))
    choices = options(page.text)
    assert "selected" in choices["s3"] and "disabled" in choices["s3"]
    assert "selected" not in choices["local"]
    assert "nicht konfiguriert" in page.text
    response = client.post(
        "/ui/archive", json={"mode": "local", "version": 2}, headers=post_headers(client, "owner")
    )
    assert response.status_code == 200
    assert "selected" in options(client.get("/ui/archive", headers=proxy("owner")).text)["local"]


def test_konfiguriertes_s3_wird_angeboten(archive_ui, monkeypatch):
    from invoices import ui

    client, _, _ = archive_ui
    get_settings = ui.get_settings

    def configured(*args):
        return get_settings(*args).model_copy(update={"s3_available": True})

    monkeypatch.setattr(ui, "get_settings", configured)
    choices = options(client.get("/ui/archive", headers=proxy("owner")).text)
    assert "s3" in choices and "disabled" not in choices["s3"]


def test_s3_schutzanzeige_und_veraltete_bestaetigung(archive_ui, monkeypatch, s3_configuration):
    client, _, _ = archive_ui
    config, encrypted = s3_configuration
    monkeypatch.setenv("ARCHIVE_S3_CONFIG", json.dumps({"default": encrypted}))
    page = client.get("/ui/archive", headers=proxy("owner")).text
    assert 'data-encrypted="true"' in page and "einschließlich XML und Anlagen" in page
    assert "TEST_MASTER_KEY" not in page and "AQEBAQ" not in page
    monkeypatch.setenv("ARCHIVE_S3_CONFIG", json.dumps({"default": config}))
    headers = post_headers(client, "owner")
    changed = client.post(
        "/ui/archive", headers=headers, json={"mode": "s3", "version": 1, "s3_encrypted": True}
    )
    assert changed.status_code == 409 and changed.json()["code"] == "archive_changed"
    invalid = client.post(
        "/ui/archive", headers=headers, json={"mode": "local", "version": 1, "s3_encrypted": True}
    )
    assert invalid.status_code == 422
    page = client.get("/ui/archive", headers=proxy("owner")).text
    assert 'data-encrypted="false"' in page and "ohne clientseitige Verschlüsselung" in page


@pytest.mark.parametrize("selection", ["s3", "local", "disabled"])
def test_s3_klartext_neu_waehlen_oder_anderes_archiv_speichern(
    archive_ui, monkeypatch, s3_configuration, selection
):
    from invoices.s3_config import s3_target

    client, _, _ = archive_ui
    config, encrypted = s3_configuration
    monkeypatch.setenv("ARCHIVE_S3_CONFIG", json.dumps({"default": encrypted}))

    def checked_target(issuer_id, expected):
        target = s3_target(issuer_id)
        assert target is not None
        assert (target.encryption is not None) == expected
        return target

    monkeypatch.setattr("invoices.archive_settings._check_s3", checked_target)
    headers = post_headers(client, "owner")
    saved = client.post(
        "/ui/archive", headers=headers, json={"mode": "s3", "version": 1, "s3_encrypted": True}
    )
    assert saved.status_code == 200
    assert saved.json()["s3_available"] is True
    assert not saved.json().get("s3_plaintext_available", False)

    monkeypatch.setenv("ARCHIVE_S3_CONFIG", json.dumps({"default": config}))
    page = client.get("/ui/archive", headers=proxy("owner")).text
    choices = options(page)
    assert "selected" in choices["s3"] and "disabled" in choices["s3"]
    assert "selected" not in choices["s3-plaintext"] and "disabled" not in choices["s3-plaintext"]
    assert 'data-s3-plaintext-available="true"' in page
    assert "Der Wechsel muss beim Speichern bestätigt werden." in page
    other = client.get("/ui/archive", headers=proxy("other")).text
    assert "s3-plaintext" not in options(other)

    payload = {"mode": selection, "version": 2}
    if selection == "s3":
        payload["s3_encrypted"] = False
    changed = client.post("/ui/archive", headers=headers, json=payload)
    assert changed.status_code == 200, changed.text
    assert changed.json()["mode"] == selection
    assert not changed.json().get("s3_plaintext_available", False)
    current = client.get("/ui/archive", headers=proxy("owner")).text
    assert "selected" in options(current)[selection]
    assert "s3-plaintext" not in options(current)
    assert 'data-s3-plaintext-available="false"' in current


def test_gesperrtes_s3_bietet_keinen_klartextwechsel_an(
    archive_ui, engine, monkeypatch, s3_configuration
):
    client, issuer_id, _ = archive_ui
    config, encrypted = s3_configuration
    monkeypatch.setenv("ARCHIVE_S3_CONFIG", json.dumps({"default": encrypted}))
    with Session(engine) as session, session.begin():
        lock_issuer(session, issuer_id)
        change_setting(session, issuer_id, "s3", 1)
        freeze_setting(session, issuer_id, "synthetic-private-destination")
        # A prior encrypted selection retains its key binding when the archive is locked.
        setting = read_setting(session, issuer_id)
        assert setting.mode == "s3"
        setting.s3_key_checks = '{"a":"synthetic"}'
    monkeypatch.setenv("ARCHIVE_S3_CONFIG", json.dumps({"default": config}))
    page = client.get("/ui/archive", headers=proxy("owner")).text
    assert "s3-plaintext" not in options(page)
    assert 'data-s3-plaintext-available="false"' in page
