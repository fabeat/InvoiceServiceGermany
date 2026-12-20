"""Exercise SMTP administration and explicit delivery through the authenticated UI."""

import json
import re
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from unittest.mock import Mock
from uuid import UUID, uuid4

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select, update
from sqlalchemy.orm import Session

from invoices import smtp
from invoices.api import create_app
from invoices.contracts import InvoiceRequest, Issuer
from invoices.database import engine_for, migrate
from invoices.mail_worker import recover
from invoices.persistence import Delivery, Invoice, create_issuer
from invoices.persistence.mail import SMTPSetting
from invoices.routes import berlin_today
from invoices.service import fingerprint, prepare_preview
from invoices.ui.access import ui_access

ORIGIN = "https://office.example.org"
PROVIDER = "https://identity.example.org"
SECRET = "a" * 64
PASSWORD = "Synthetisches-Passwort-4711"
SERVER = {
    "host": "smtp.example.org",
    "port": 587,
    "security": "starttls",
    "username": "synthetic-user",
    "sender": "rechnung@example.org",
    "sender_name": "Büro Beispiel",
}


@dataclass
class MailUI:
    client: TestClient
    engine: Engine
    first: UUID
    second: UUID
    transport: Mock

    def proxy(self, subject: str) -> dict[str, str]:
        return {"Remote-Sub": subject, "X-UI-Proxy-Secret": SECRET}

    def headers(self, subject: str) -> dict[str, str]:
        page = self.client.get("/ui/", headers=self.proxy(subject))
        assert page.status_code == 200
        token = re.search(r'<meta name="csrf-token" content="([^"]+)"', page.text)
        assert token is not None
        return {**self.proxy(subject), "Origin": ORIGIN, "X-CSRF-Token": token[1]}

    def configure(self) -> None:
        response = self.client.post(
            "/ui/smtp",
            json={"mode": "company", "version": 1, "server": SERVER, "password": PASSWORD},
            headers=self.headers("smtp"),
        )
        assert response.status_code == 200, response.text

    def issue(self, invoice: dict) -> UUID:
        access = ui_access()
        assert access is not None
        with Session(self.engine) as session:
            from invoices.persistence import get_issuer

            issuer = get_issuer(session, self.first)
        digest = fingerprint(
            prepare_preview(InvoiceRequest.model_validate(invoice), issuer, berlin_today())
        )
        response = self.client.post(
            "/ui/issue",
            json=invoice,
            headers={
                **self.headers("editor"),
                "X-Confirm": "issue",
                "X-Preview-Fingerprint": digest,
                "Idempotency-Key": str(uuid4()),
            },
        )
        assert response.status_code == 200, response.text
        assert response.json()["status"] == "issued"
        return UUID(response.json()["id"])


@pytest.fixture
def mail_ui(tmp_path: Path, examples: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[MailUI]:
    monkeypatch.delenv("TEST_DATABASE_URL", raising=False)
    for name in ("SMTP_GLOBAL_CONFIG", "SMTP_GLOBAL_PASSWORD"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("SMTP_ENCRYPTION_KEY", Fernet.generate_key().decode())
    transport = Mock(return_value="sent")
    monkeypatch.setattr(smtp, "send", transport)
    # Only the test explicitly runs the worker, after arranging its transport outcome.
    monkeypatch.setattr("invoices.mail_worker.recover", lambda *_: None)
    monkeypatch.setattr("invoices.documents.validation.check_pdfa", lambda _: None)
    engine = engine_for(f"sqlite:///{tmp_path / 'mail-test.db'}")
    migrate(engine)
    profile = Issuer.model_validate_json((examples / "issuer.json").read_bytes())
    with Session(engine) as session, session.begin():
        first = create_issuer(session, profile)
        second = create_issuer(session, profile.model_copy(update={"name": "Anderes Konto"}))
    grants = [
        {"provider": PROVIDER, "sub": subject, "issuer_id": str(issuer_id), **permissions}
        for subject, issuer_id, permissions in (
            (
                "owner",
                first.issuer_id,
                {"role": "editor", "manage_smtp": True, "send_invoice": True},
            ),
            ("smtp", first.issuer_id, {"role": "editor", "manage_smtp": True}),
            ("sender", first.issuer_id, {"role": "editor", "send_invoice": True}),
            ("editor", first.issuer_id, {"role": "editor"}),
            ("viewer", first.issuer_id, {"role": "viewer"}),
            (
                "other",
                second.issuer_id,
                {"role": "editor", "manage_smtp": True, "send_invoice": True},
            ),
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
    try:
        with TestClient(
            create_app(engine, archive_root=tmp_path / "archive"), base_url=ORIGIN
        ) as client:
            yield MailUI(client, engine, first.issuer_id, second.issuer_id, transport)
    finally:
        engine.dispose()


@pytest.mark.parametrize("permission", ["manage_smtp", "send_invoice"])
@pytest.mark.parametrize(
    ("role", "value"), [("viewer", True), ("editor", "true"), ("editor", 1), ("editor", None)]
)
def test_rechte_sind_strikte_editor_freigaben(mail_ui, monkeypatch, permission, role, value):
    import os

    grants = json.loads(os.environ["UI_ACCESS"])
    grants[0].update(role=role, **{permission: value})
    monkeypatch.setenv("UI_ACCESS", json.dumps(grants))
    with pytest.raises(ValueError):
        ui_access()


def test_rechte_und_csrf_sind_getrennt_gebunden(mail_ui):
    client = mail_ui.client
    owner = mail_ui.headers("owner")
    for subject in ("smtp", "sender", "editor", "viewer"):
        page = client.get("/ui/", headers=mail_ui.proxy(subject))
        assert ('href="/ui/smtp"' in page.text) == (subject == "smtp")
        if subject != "smtp":
            assert client.get("/ui/smtp", headers=mail_ui.proxy(subject)).status_code == 403
            assert client.get("/ui/smtp.js", headers=mail_ui.proxy(subject)).status_code == 403
            assert (
                client.post(
                    "/ui/smtp",
                    json={"mode": "disabled", "version": 1},
                    headers=mail_ui.headers(subject),
                ).status_code
                == 403
            )
        assert (
            client.post(
                "/ui/smtp",
                json={"mode": "disabled", "version": 1},
                headers={**owner, **mail_ui.proxy(subject)},
            ).status_code
            == 403
        )
    access = ui_access()
    assert access is not None
    grant = access.grants["owner"]
    nonce = owner["X-CSRF-Token"].rsplit(".", 1)[0]
    for field in ("manage_smtp", "send_invoice"):
        changed = grant.model_copy(update={field: False})
        assert access.token(changed, nonce) != owner["X-CSRF-Token"]
    for headers in (
        {key: value for key, value in owner.items() if key != "Origin"},
        {**owner, "Origin": "https://attacker.example.org"},
        {key: value for key, value in owner.items() if key != "X-CSRF-Token"},
        {**owner, "X-CSRF-Token": "forged"},
    ):
        assert (
            client.post(
                "/ui/smtp", json={"mode": "disabled", "version": 1}, headers=headers
            ).status_code
            == 403
        )


def test_smtp_standard_speichern_und_geheimnis_schutzen(mail_ui, monkeypatch):
    client = mail_ui.client
    page = client.get("/ui/smtp", headers=mail_ui.proxy("smtp"))
    assert page.status_code == 200
    assert page.headers["cache-control"] == "no-store"
    assert 'value="disabled" selected' in page.text
    assert "Eigener SMTP-Zugang" in page.text
    assert 'value="global"' not in page.text
    assert 'id="smtp-password"' in page.text
    assert client.get("/ui/smtp.js", headers=mail_ui.proxy("smtp")).status_code == 200
    headers = mail_ui.headers("smtp")
    change = {"mode": "company", "version": 1, "server": SERVER, "password": PASSWORD}
    saved = client.post("/ui/smtp", json=change, headers=headers)
    assert saved.status_code == 200, saved.text
    assert saved.headers["cache-control"] == "no-store"
    assert saved.json()["password_set"] is True
    assert PASSWORD not in saved.text
    page = client.get("/ui/smtp", headers=mail_ui.proxy("smtp"))
    assert PASSWORD not in page.text
    assert "Ein Passwort ist gespeichert" in page.text
    assert "smtp.example.org" in page.text
    assert "synthetic-user" in page.text
    with Session(mail_ui.engine) as session:
        stored = session.get_one(SMTPSetting, mail_ui.first)
        assert stored.ciphertext and PASSWORD not in stored.ciphertext
        assert stored.server and PASSWORD not in stored.server
    other = client.get("/ui/smtp", headers=mail_ui.proxy("other"))
    assert "smtp.example.org" not in other.text
    assert 'value="disabled" selected' in other.text
    unchanged = client.post(
        "/ui/smtp",
        json={"mode": "company", "version": 2, "server": {**SERVER, "sender_name": "Büro Neu"}},
        headers=headers,
    )
    assert unchanged.status_code == 200, unchanged.text
    assert unchanged.json()["password_set"] is True
    changed_login = client.post(
        "/ui/smtp",
        json={"mode": "company", "version": 3, "server": {**SERVER, "username": "new-user"}},
        headers=headers,
    )
    assert changed_login.status_code == 422
    assert changed_login.json()["code"] == "smtp_password_required"
    stale = client.post("/ui/smtp", json=change, headers=headers)
    assert stale.status_code == 409 and stale.json()["code"] == "smtp_changed"
    assert (
        client.post("/ui/smtp", json={"mode": "global", "version": 3}, headers=headers).status_code
        == 409
    )
    monkeypatch.setenv("SMTP_GLOBAL_CONFIG", json.dumps(SERVER))
    monkeypatch.setenv("SMTP_GLOBAL_PASSWORD", "Globales-Testpasswort")
    page = client.get("/ui/smtp", headers=mail_ui.proxy("smtp"))
    assert 'value="global"' in page.text
    assert "Globales-Testpasswort" not in page.text
    global_setting = client.post("/ui/smtp", json={"mode": "global", "version": 3}, headers=headers)
    assert global_setting.status_code == 200
    assert global_setting.json()["server"] is None
    disabled = client.post("/ui/smtp", json={"mode": "disabled", "version": 4}, headers=headers)
    assert disabled.status_code == 200
    assert disabled.json()["mode"] == "disabled"
    mail_ui.transport.assert_not_called()


def test_versandfelder_erhalten_ueberlange_eingaben_zur_korrektur(mail_ui, examples):
    client = mail_ui.client
    page = client.get("/ui/smtp", headers=mail_ui.proxy("smtp"))
    assert 'data-mode="disabled"' in page.text
    for field, limit in (
        ("smtp-host", 253),
        ("smtp-username", 254),
        ("smtp-password", 1024),
        ("smtp-sender", 254),
        ("smtp-sender-name", 120),
    ):
        tag = re.search(rf'<input\b[^>]*\bid="{field}"[^>]*>', page.text)
        assert tag is not None
        assert f'data-max-codepoints="{limit}"' in tag[0]
        assert "maxlength=" not in tag[0]
    assert re.search(r'id="smtp-removal"[^>]*\bhidden', page.text)
    assert re.search(r'id="smtp-confirm-removal"[^>]*\bdisabled', page.text)
    sender = re.search(r'<input\b[^>]*\bid="smtp-sender"[^>]*>', page.text)
    assert sender is not None
    assert 'type="text"' in sender[0] and 'inputmode="email"' in sender[0]
    assert "data-mailbox" in sender[0]

    invoice_id = mail_ui.issue(json.loads((examples / "invoice.json").read_text()))
    detail = client.get(f"/ui/invoices/{invoice_id}", headers=mail_ui.proxy("sender"))
    recipient = re.search(r'<input\b[^>]*\bid="delivery-recipient"[^>]*>', detail.text)
    assert recipient is not None
    assert 'data-max-codepoints="254"' in recipient[0]
    assert 'type="text"' in recipient[0] and 'inputmode="email"' in recipient[0]
    assert "data-mailbox" in recipient[0]
    assert "maxlength=" not in recipient[0]


def test_api_weist_ueberlange_versanddaten_ohne_aenderung_ab(mail_ui, examples):
    client = mail_ui.client
    headers = mail_ui.headers("smtp")
    long_host = ("a" * 63 + ".") * 3 + "b" * 62
    long_address = "a" * 243 + "@example.org"
    for field, value in (
        ("host", long_host),
        ("username", "a" * 255),
        ("sender", long_address),
        ("sender", " rechnung@example.org "),
        ("sender", " " * 255 + "rechnung@example.org"),
        ("sender_name", "😀" * 121),
    ):
        response = client.post(
            "/ui/smtp",
            json={
                "mode": "company",
                "version": 1,
                "server": {**SERVER, field: value},
                "password": PASSWORD,
            },
            headers=headers,
        )
        assert response.status_code == 422, (field, response.text)
        assert response.json()["code"] == "invalid_input"
        assert response.json()["field"] == f"body.server.{field}"
    response = client.post(
        "/ui/smtp",
        json={"mode": "company", "version": 1, "server": SERVER, "password": "a" * 1025},
        headers=headers,
    )
    assert response.status_code == 422
    assert response.json()["code"] == "invalid_input"
    assert response.json()["field"] == "body.password"
    assert "a" * 1025 not in response.text
    saved = client.post(
        "/ui/smtp",
        json={
            "mode": "company",
            "version": 1,
            "server": {**SERVER, "sender_name": "😀" * 120},
            "password": PASSWORD,
        },
        headers=headers,
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["server"]["sender_name"] == "😀" * 120
    page = client.get("/ui/smtp", headers=mail_ui.proxy("smtp"))
    assert 'data-mode="company"' in page.text
    invoice_id = mail_ui.issue(json.loads((examples / "invoice.json").read_text()))
    for recipient in (long_address, " empfang@example.org ", " " * 255 + "empfang@example.org"):
        response = client.post(
            f"/ui/invoices/{invoice_id}/deliveries",
            json={"recipient": recipient},
            headers={
                **mail_ui.headers("sender"),
                "X-Confirm": "send",
                "Idempotency-Key": str(uuid4()),
            },
        )
        assert response.status_code == 422
        assert response.json()["code"] == "invalid_input"
        assert response.json()["field"] == "body.recipient"
    mail_ui.transport.assert_not_called()


def test_versand_benoetigt_recht_bestaetigung_und_ausgestellten_beleg(mail_ui, examples):
    invoice = json.loads((examples / "invoice.json").read_text())
    invoice_id = mail_ui.issue(invoice)
    client = mail_ui.client
    path = f"/ui/invoices/{invoice_id}/deliveries"
    sender = mail_ui.headers("sender")
    confirmed = {**sender, "X-Confirm": "send", "Idempotency-Key": str(uuid4())}
    body = {"recipient": "empfang@example.org"}
    for subject in ("smtp", "editor", "viewer"):
        headers = {**confirmed, **mail_ui.proxy(subject)}
        assert client.post(path, json=body, headers=headers).status_code == 403
        page = client.get(f"/ui/invoices/{invoice_id}", headers=mail_ui.proxy(subject))
        assert "delivery-form" not in page.text
    for headers in (
        {key: value for key, value in confirmed.items() if key != "Origin"},
        {**confirmed, "Origin": "https://attacker.example.org"},
        {key: value for key, value in confirmed.items() if key != "X-CSRF-Token"},
        {**confirmed, "X-CSRF-Token": "forged"},
    ):
        assert client.post(path, json=body, headers=headers).status_code == 403
    for missing in ("X-Confirm", "Idempotency-Key"):
        headers = {key: value for key, value in confirmed.items() if key != missing}
        assert client.post(path, json=body, headers=headers).status_code == 403
    assert (
        client.post(path, json=body, headers={**confirmed, "X-Confirm": "issue"}).status_code == 403
    )
    assert (
        client.post(
            path, json=body, headers={**confirmed, "Idempotency-Key": "invalid"}
        ).status_code
        == 403
    )
    assert (
        client.post(path, json=body, headers={**confirmed, **mail_ui.headers("other")}).status_code
        == 404
    )
    assert client.post(path, json=body, headers=confirmed).json()["code"] == "smtp_disabled"
    assert (
        client.post(
            path, json={"recipient": "a@example.org,b@example.org"}, headers=confirmed
        ).status_code
        == 422
    )
    mail_ui.configure()
    first = client.post(path, json=body, headers=confirmed)
    assert first.status_code == 200, first.text
    again = client.post(path, json=body, headers=confirmed)
    assert again.status_code == 200 and again.json()["id"] == first.json()["id"]
    changed = client.post(path, json={"recipient": "anders@example.org"}, headers=confirmed)
    assert changed.status_code == 409
    page = client.get(f"/ui/invoices/{invoice_id}", headers=mail_ui.proxy("sender"))
    assert "delivery-form" in page.text
    assert "empfang@example.org" in page.text
    assert "In Warteschlange" in page.text
    for subject in ("smtp", "editor", "viewer"):
        page = client.get(f"/ui/invoices/{invoice_id}", headers=mail_ui.proxy(subject))
        assert "empfang@example.org" not in page.text
        assert "Versandverlauf" not in page.text
    assert client.get("/ui/delivery.js", headers=mail_ui.proxy("viewer")).status_code == 403
    assert client.get("/ui/delivery.js", headers=mail_ui.proxy("sender")).status_code == 200
    cancel_headers = {
        **mail_ui.headers("editor"),
        "X-Confirm": "cancel",
        "Idempotency-Key": str(uuid4()),
    }
    cancel = client.post(
        f"/ui/invoices/{invoice_id}/cancel",
        json={"reason": "Synthetisches Storno", "email_to": "empfang@example.org"},
        headers=cancel_headers,
    )
    assert cancel.status_code == 422 and cancel.json()["code"] == "email_not_allowed"
    mail_ui.transport.assert_not_called()


def test_versandstatus_versuche_und_unklare_annahme(mail_ui, examples, tmp_path):
    invoice_id = mail_ui.issue(json.loads((examples / "invoice.json").read_text()))
    mail_ui.configure()
    client = mail_ui.client
    path = f"/ui/invoices/{invoice_id}/deliveries"
    headers = {**mail_ui.headers("sender"), "X-Confirm": "send", "Idempotency-Key": str(uuid4())}
    response = client.post(path, json={"recipient": "empfang@example.org"}, headers=headers)
    assert response.status_code == 200
    delivery_id = UUID(response.json()["id"])
    from invoices.archive import LocalArchive

    archive = LocalArchive(tmp_path / "archive")
    mail_ui.transport.return_value = "temporary"
    recover(mail_ui.engine, archive)
    page = client.get(f"/ui/invoices/{invoice_id}", headers=mail_ui.proxy("sender"))
    assert "Erneuter Versuch geplant" in page.text
    assert "Vorübergehender SMTP-Fehler" in page.text
    assert "Nächster Versuch" in page.text
    with Session(mail_ui.engine) as session, session.begin():
        session.execute(update(Delivery).where(Delivery.id == delivery_id).values(available_at=0))
    mail_ui.transport.return_value = "unknown"
    recover(mail_ui.engine, archive)
    page = client.get(f"/ui/invoices/{invoice_id}", headers=mail_ui.proxy("sender"))
    assert "Annahme unklar" in page.text
    assert "kein automatischer erneuter Versand" in page.text
    assert "Versandverlauf" in page.text
    with Session(mail_ui.engine) as session:
        row = session.scalar(select(Delivery).where(Delivery.id == delivery_id))
        assert row and row.attempts == 2 and row.status == "unknown"
    recover(mail_ui.engine, archive)
    assert mail_ui.transport.call_count == 2
    original = client.get(f"/ui/invoices/{invoice_id}/pdf", headers=mail_ui.proxy("sender"))
    assert original.status_code == 200
    assert mail_ui.transport.call_args.args[5] == original.content


def test_nicht_ausgestellte_belege_koennen_nicht_versendet_werden(mail_ui, examples):
    invoice_id = mail_ui.issue(json.loads((examples / "invoice.json").read_text()))
    mail_ui.configure()
    with Session(mail_ui.engine) as session, session.begin():
        session.execute(
            update(Invoice).where(Invoice.id == invoice_id).values(status="archive_pending")
        )
    client = mail_ui.client
    page = client.get(f"/ui/invoices/{invoice_id}", headers=mail_ui.proxy("sender"))
    assert page.status_code == 200 and "delivery-form" not in page.text
    response = client.post(
        f"/ui/invoices/{invoice_id}/deliveries",
        json={"recipient": "empfang@example.org"},
        headers={
            **mail_ui.headers("sender"),
            "X-Confirm": "send",
            "Idempotency-Key": str(uuid4()),
        },
    )
    assert response.status_code == 409 and response.json()["code"] == "invoice_not_issued"
    mail_ui.transport.assert_not_called()
