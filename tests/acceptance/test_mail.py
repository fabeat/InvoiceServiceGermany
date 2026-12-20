"""Abnahme des kontogebundenen E-Mail-Versands über die HTTP-Schnittstelle."""

import json
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from email import policy
from email.parser import BytesParser
from hashlib import sha256
from pathlib import Path
from time import time
from typing import Any
from unittest.mock import Mock
from uuid import UUID

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session

from invoices import jobs, mail_worker
from invoices.api import create_app
from invoices.archive import ArchiveError, LocalArchive
from invoices.contracts import Issuer
from invoices.database import SCOPES, issue_key
from invoices.persistence import create_issuer
from invoices.smtp import send as smtp_send


@dataclass
class MailAPI:
    client: TestClient
    tokens: dict[str, str]
    engine: Engine
    root: Path
    sender: Mock


@pytest.fixture
def mail_api(
    engine: Engine, examples: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[MailAPI]:
    monkeypatch.setenv("SMTP_ENCRYPTION_KEY", Fernet.generate_key().decode())
    # Only the external PDF/A check is replaced; local hybrid validation still runs.
    monkeypatch.setattr("invoices.documents.validation.check_pdfa", lambda _: None)
    sender = Mock(return_value="sent")
    monkeypatch.setattr("invoices.smtp.send", sender)
    profile = Issuer.model_validate_json((examples / "issuer.json").read_bytes())
    with Session(engine) as session, session.begin():
        first = create_issuer(session, profile)
        second = create_issuer(session, profile.model_copy(update={"name": "Andere Kanzlei"}))
        tokens = {
            "first": issue_key(session, first.issuer_id, SCOPES),
            "second": issue_key(session, second.issuer_id, SCOPES),
            "issue": issue_key(session, first.issuer_id, ("invoice:issue", "invoice:cancel")),
            "send": issue_key(session, first.issuer_id, ("invoice:send",)),
            "manage": issue_key(session, first.issuer_id, ("smtp:manage",)),
            "read": issue_key(session, first.issuer_id, ("invoice:read",)),
        }
    root = tmp_path / "archive"
    # Drive recovery explicitly so the background loop cannot race the assertions.
    client = TestClient(create_app(engine, archive_root=root))
    try:
        yield MailAPI(client, tokens, engine, root, sender)
    finally:
        client.close()


def _headers(token: str, key: str | None = None) -> dict[str, str]:
    headers = {"X-API-Key": token}
    if key is not None:
        headers["Idempotency-Key"] = key
    return headers


def _problem(response: Any, status: int, code: str) -> None:
    assert response.status_code == status, response.text
    data = response.json()
    assert data["code"] == code
    assert data["message"] and len(data["request_id"]) == 32
    assert response.headers["cache-control"] == "no-store"


def _server(company: str) -> dict[str, Any]:
    return {
        "host": f"smtp.{company}.example.org",
        "port": 587,
        "security": "starttls",
        "username": f"mail-{company}",
        "sender": f"rechnung@{company}.example.org",
        "sender_name": f"Kanzlei {company}",
    }


def _settings(api: MailAPI, who: str) -> dict[str, Any]:
    response = api.client.get("/v1/issuer/smtp", headers=_headers(api.tokens[who]))
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    return response.json()


def _configure(api: MailAPI, who: str, changes: dict[str, Any]) -> Any:
    return api.client.put("/v1/issuer/smtp", headers=_headers(api.tokens[who]), json=changes)


def _issue(api: MailAPI, who: str, key: str, invoice: dict[str, Any]) -> Any:
    return api.client.post("/v1/invoices", headers=_headers(api.tokens[who], key), json=invoice)


def _deliver(api: MailAPI, who: str, invoice_id: str, key: str, recipient: str) -> Any:
    return api.client.post(
        f"/v1/invoices/{invoice_id}/deliveries",
        headers=_headers(api.tokens[who], key),
        json={"recipient": recipient},
    )


def _history(api: MailAPI, who: str, invoice_id: str) -> list[dict[str, Any]]:
    response = api.client.get(
        f"/v1/invoices/{invoice_id}/deliveries", headers=_headers(api.tokens[who])
    )
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    return response.json()


def _pdf(api: MailAPI, who: str, invoice_id: str) -> bytes:
    response = api.client.get(f"/v1/invoices/{invoice_id}/pdf", headers=_headers(api.tokens[who]))
    assert response.status_code == 200, response.text
    return response.content


@pytest.fixture
def mail_invoice(examples: Path) -> dict[str, Any]:
    return json.loads((examples / "invoice.json").read_text())


def test_versandrechte_und_fehlende_konfiguration(
    mail_api: MailAPI, mail_invoice: dict[str, Any]
) -> None:
    api = mail_api
    initial = _settings(api, "first")
    assert initial == {
        "mode": "disabled",
        "version": 1,
        "server": None,
        "global_available": False,
        "password_set": False,
    }
    _problem(api.client.get("/v1/issuer/smtp"), 401, "unauthorized")
    for who in ("issue", "send", "read"):
        _problem(
            api.client.get("/v1/issuer/smtp", headers=_headers(api.tokens[who])), 403, "forbidden"
        )
        _problem(_configure(api, who, {"mode": "disabled", "version": 1}), 403, "forbidden")
    _problem(_configure(api, "first", {"mode": "global", "version": 1}), 409, "smtp_unavailable")
    assert _settings(api, "first") == initial

    issued = _issue(api, "issue", "ohne-versand", mail_invoice)
    assert issued.status_code == 200, issued.text
    invoice_id = issued.json()["id"]
    original = _pdf(api, "first", invoice_id)
    assert sha256(original).hexdigest() == issued.json()["sha256"]
    path = f"/v1/invoices/{invoice_id}/deliveries"
    for who in ("issue", "read", "manage"):
        _problem(api.client.get(path, headers=_headers(api.tokens[who])), 403, "forbidden")
        _problem(
            _deliver(api, who, invoice_id, "nicht-erlaubt", "ziel@example.org"), 403, "forbidden"
        )
    _problem(
        _deliver(api, "send", invoice_id, "ohne-smtp", "ziel@example.org"), 409, "smtp_disabled"
    )
    assert _history(api, "first", invoice_id) == []

    # Optional delivery requires both the business permission and a configured route.
    _problem(
        _issue(api, "issue", "ohne-recht", mail_invoice | {"email_to": "ziel@example.org"}),
        403,
        "forbidden",
    )
    _problem(
        _issue(api, "first", "ohne-smtp", mail_invoice | {"email_to": "ziel@example.org"}),
        409,
        "smtp_disabled",
    )
    cancel_path = f"/v1/invoices/{invoice_id}/cancellations"
    cancellation = {"reason": "Synthetische Korrektur", "email_to": "ziel@example.org"}
    _problem(
        api.client.post(
            cancel_path, headers=_headers(api.tokens["issue"], "storno"), json=cancellation
        ),
        403,
        "forbidden",
    )
    _problem(
        api.client.post(
            cancel_path, headers=_headers(api.tokens["first"], "storno"), json=cancellation
        ),
        409,
        "smtp_disabled",
    )
    assert _pdf(api, "first", invoice_id) == original
    detail = api.client.get(f"/v1/invoices/{invoice_id}", headers=_headers(api.tokens["first"]))
    assert detail.json()["cancellation_id"] is None
    mail_worker.recover(api.engine, LocalArchive(api.root))
    api.sender.assert_not_called()


def test_versand_ist_kontogebunden_und_global_erfordert_zustimmung(
    mail_api: MailAPI, mail_invoice: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    api = mail_api
    global_server = _server("global")
    monkeypatch.setenv("SMTP_GLOBAL_CONFIG", json.dumps(global_server))
    monkeypatch.setenv("SMTP_GLOBAL_PASSWORD", "global-test-passwort")
    assert _settings(api, "first")["global_available"] is True
    assert _settings(api, "second")["mode"] == "disabled"
    company_server = _server("alpha")
    change = {
        "mode": "company",
        "version": 1,
        "server": company_server,
        "password": "alpha-test-passwort",
    }
    configured = _configure(api, "manage", change)
    assert configured.status_code == 200, configured.text
    assert "alpha-test-passwort" not in configured.text
    assert configured.json() == {
        "mode": "company",
        "version": 2,
        "server": company_server,
        "global_available": True,
        "password_set": True,
    }
    _problem(_configure(api, "first", change), 409, "smtp_changed")
    assert _settings(api, "second")["version"] == 1

    first = _issue(api, "first", "alpha", mail_invoice | {"email_to": "kunde@alpha.example.org"})
    assert first.status_code == 200, first.text
    first_id = first.json()["id"]
    first_pdf = _pdf(api, "first", first_id)
    _problem(
        _issue(api, "second", "beta", mail_invoice | {"email_to": "kunde@beta.example.org"}),
        409,
        "smtp_disabled",
    )
    global_enabled = _configure(api, "second", {"mode": "global", "version": 1})
    assert global_enabled.status_code == 200, global_enabled.text
    assert global_enabled.json()["mode"] == "global"
    assert global_enabled.json()["server"] is None
    assert "global-test-passwort" not in global_enabled.text
    second = _issue(api, "second", "beta", mail_invoice | {"email_to": "kunde@beta.example.org"})
    assert second.status_code == 200, second.text
    second_id = second.json()["id"]
    second_pdf = _pdf(api, "second", second_id)
    assert _history(api, "first", first_id)[0]["status"] == "queued"
    assert _history(api, "second", second_id)[0]["status"] == "queued"
    _problem(
        api.client.get(
            f"/v1/invoices/{first_id}/deliveries", headers=_headers(api.tokens["second"])
        ),
        404,
        "invoice_missing",
    )
    _problem(_deliver(api, "second", first_id, "fremd", "ziel@example.org"), 404, "invoice_missing")
    _problem(_deliver(api, "first", second_id, "fremd", "ziel@example.org"), 404, "invoice_missing")
    api.sender.assert_not_called()
    mail_worker.recover(api.engine, LocalArchive(api.root))
    assert api.sender.call_count == 2
    calls = {call.args[2]: call.args for call in api.sender.call_args_list}
    for recipient, server, password, record, pdf in (
        ("kunde@alpha.example.org", company_server, "alpha-test-passwort", first.json(), first_pdf),
        (
            "kunde@beta.example.org",
            global_server,
            "global-test-passwort",
            second.json(),
            second_pdf,
        ),
    ):
        args = calls[recipient]
        assert args[0].model_dump() == server
        assert args[1] == password
        assert args[3:6] == (record["number"], False, pdf)
    assert _history(api, "first", first_id)[0]["status"] == "sent"
    assert _history(api, "second", second_id)[0]["status"] == "sent"
    mail_worker.recover(api.engine, LocalArchive(api.root))
    assert api.sender.call_count == 2
    assert _pdf(api, "first", first_id) == first_pdf
    assert _pdf(api, "second", second_id) == second_pdf


def test_wiederholung_und_storno_versenden_jeweils_das_original(
    mail_api: MailAPI, mail_invoice: dict[str, Any]
) -> None:
    api = mail_api
    configured = _configure(
        api,
        "first",
        {"mode": "company", "version": 1, "server": _server("alpha"), "password": "test-passwort"},
    )
    assert configured.status_code == 200
    issued = _issue(api, "first", "original", mail_invoice | {"email_to": "rechnung@example.org"})
    assert issued.status_code == 200, issued.text
    invoice_id = issued.json()["id"]
    original = _pdf(api, "first", invoice_id)
    repeat = _issue(api, "first", "original", mail_invoice | {"email_to": "rechnung@example.org"})
    assert repeat.status_code == 200 and repeat.json()["id"] == invoice_id
    _problem(
        _issue(api, "first", "original", mail_invoice | {"email_to": "anderer@example.org"}),
        409,
        "invoice_conflict",
    )
    manual = _deliver(api, "send", invoice_id, "manuell", "kopie@example.org")
    assert manual.status_code == 202, manual.text
    assert manual.headers["location"] == f"/v1/invoices/{invoice_id}/deliveries"
    assert manual.headers["cache-control"] == "no-store"
    repeated = _deliver(api, "send", invoice_id, "manuell", "kopie@example.org")
    assert repeated.status_code == 202 and repeated.json()["id"] == manual.json()["id"]
    _problem(
        _deliver(api, "send", invoice_id, "manuell", "anderer@example.org"), 409, "invoice_conflict"
    )

    path = f"/v1/invoices/{invoice_id}/cancellations"
    cancellation = {"reason": "Synthetische Korrektur", "email_to": "storno@example.org"}
    cancelled = api.client.post(
        path, headers=_headers(api.tokens["first"], "storno"), json=cancellation
    )
    assert cancelled.status_code == 200, cancelled.text
    cancellation_id = cancelled.json()["id"]
    cancel_pdf = _pdf(api, "first", cancellation_id)
    assert cancel_pdf != original and cancelled.json()["original_id"] == invoice_id
    repeated_cancel = api.client.post(
        path, headers=_headers(api.tokens["first"], "storno"), json=cancellation
    )
    assert repeated_cancel.status_code == 200 and repeated_cancel.json()["id"] == cancellation_id
    assert len(_history(api, "first", invoice_id)) == 2
    assert len(_history(api, "first", cancellation_id)) == 1
    api.sender.assert_not_called()
    mail_worker.recover(api.engine, LocalArchive(api.root))
    assert api.sender.call_count == 3
    calls = {call.args[2]: call.args for call in api.sender.call_args_list}
    assert calls["rechnung@example.org"][4:6] == (False, original)
    assert calls["kopie@example.org"][4:6] == (False, original)
    assert calls["storno@example.org"][4:6] == (True, cancel_pdf)
    assert _pdf(api, "first", invoice_id) == original
    assert _pdf(api, "first", cancellation_id) == cancel_pdf
    assert all(row["status"] == "sent" for row in _history(api, "first", invoice_id))
    assert _history(api, "first", cancellation_id)[0]["status"] == "sent"


@pytest.mark.parametrize(
    ("outcomes", "final_status", "final_error", "statuses"),
    [
        (["temporary", "sent"], "sent", None, ["queued", "sending", "retry", "sending", "sent"]),
        (["permanent"], "failed", "smtp_permanent", ["queued", "sending", "failed"]),
        (["unknown"], "unknown", "acceptance_unclear", ["queued", "sending", "unknown"]),
    ],
    ids=["temporaer", "dauerhaft", "unklare-annahme"],
)
def test_versandfehler_und_wiederanlauf(
    mail_api: MailAPI,
    mail_invoice: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
    outcomes: list[str],
    final_status: str,
    final_error: str | None,
    statuses: list[str],
) -> None:
    api = mail_api
    assert (
        _configure(
            api,
            "first",
            {
                "mode": "company",
                "version": 1,
                "server": _server("alpha"),
                "password": "test-passwort",
            },
        ).status_code
        == 200
    )
    issued = _issue(api, "first", "original", mail_invoice)
    assert issued.status_code == 200, issued.text
    invoice_id = issued.json()["id"]
    original = _pdf(api, "first", invoice_id)
    queued = _deliver(api, "send", invoice_id, "versand", "ziel@example.org")
    assert queued.status_code == 202, queued.text
    api.sender.side_effect = outcomes
    now = [int(time()) + 2]
    monkeypatch.setattr("invoices.mail_worker.time", lambda: now[0])
    archive = LocalArchive(api.root)
    mail_worker.recover(api.engine, archive)
    first = _history(api, "first", invoice_id)[0]
    assert first["attempts"] == 1
    if outcomes[0] == "temporary":
        assert first["status"] == "retry"
        assert first["error"] == "smtp_temporary"
        assert first["next_attempt_at"] > now[0]
        mail_worker.recover(api.engine, archive)
        assert api.sender.call_count == 1
        now[0] = first["next_attempt_at"]
        mail_worker.recover(api.engine, archive)
    else:
        now[0] += 100000
        mail_worker.recover(api.engine, archive)
    final = _history(api, "first", invoice_id)[0]
    assert final["status"] == final_status and final["error"] == final_error
    assert [event["status"] for event in final["history"]] == statuses
    assert final["attempts"] == len(outcomes)
    assert final["next_attempt_at"] is None
    assert api.sender.call_count == len(outcomes)
    assert all(call.args[5] == original for call in api.sender.call_args_list)
    assert _pdf(api, "first", invoice_id) == original
    now[0] += 100000
    mail_worker.recover(api.engine, archive)
    assert api.sender.call_count == len(outcomes)


def test_versand_wartet_auf_archivbestaetigung(
    mail_api: MailAPI, mail_invoice: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    api = mail_api
    assert (
        _configure(
            api,
            "first",
            {
                "mode": "company",
                "version": 1,
                "server": _server("alpha"),
                "password": "test-passwort",
            },
        ).status_code
        == 200
    )

    def unavailable(*_: object) -> str:
        raise ArchiveError("Synthetic archive outage")

    with monkeypatch.context() as patch:
        patch.setattr(LocalArchive, "store", unavailable)
        pending = _issue(api, "first", "wartend", mail_invoice | {"email_to": "ziel@example.org"})
    assert pending.status_code == 202, pending.text
    assert pending.json()["status"] == "archive_pending"
    invoice_id = pending.json()["id"]
    assert _history(api, "first", invoice_id)[0]["status"] == "queued"
    _problem(
        api.client.get(f"/v1/invoices/{invoice_id}/pdf", headers=_headers(api.tokens["first"])),
        409,
        "invoice_conflict",
    )
    _problem(
        _deliver(api, "send", invoice_id, "vorzeitig", "ziel@example.org"), 409, "invoice_conflict"
    )
    mail_worker.recover(api.engine, LocalArchive(api.root))
    api.sender.assert_not_called()

    # Retry the archive separately before letting the mail worker claim the delivery.
    monkeypatch.setattr("invoices.jobs.time", lambda: int(time()) + 60)
    jobs.recover(api.engine, LocalArchive(api.root))
    detail = api.client.get(f"/v1/invoices/{invoice_id}", headers=_headers(api.tokens["first"]))
    assert detail.status_code == 200 and detail.json()["status"] == "issued"
    original = _pdf(api, "first", invoice_id)
    assert sha256(original).hexdigest() == pending.json()["sha256"]
    mail_worker.recover(api.engine, LocalArchive(api.root))
    api.sender.assert_called_once()
    assert api.sender.call_args.args[5] == original
    assert _history(api, "first", invoice_id)[0]["status"] == "sent"


def test_fehlgeschlagene_ausstellung_versendet_nichts(
    mail_api: MailAPI, mail_invoice: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    api = mail_api
    assert (
        _configure(
            api,
            "first",
            {
                "mode": "company",
                "version": 1,
                "server": _server("alpha"),
                "password": "test-passwort",
            },
        ).status_code
        == 200
    )

    def reject(_: bytes) -> None:
        raise ValueError("Synthetic validation failure")

    with monkeypatch.context() as patch:
        patch.setattr("invoices.documents.validation.check_pdfa", reject)
        failed = _issue(
            api, "first", "fehlversuch", mail_invoice | {"email_to": "ziel@example.org"}
        )
    _problem(failed, 422, "issuance_failed")
    listing = api.client.get("/v1/invoices", headers=_headers(api.tokens["first"]))
    assert listing.status_code == 200 and listing.json()["items"] == []
    mail_worker.recover(api.engine, LocalArchive(api.root))
    api.sender.assert_not_called()
    issued = _issue(api, "first", "fehlversuch", mail_invoice | {"email_to": "ziel@example.org"})
    assert issued.status_code == 200, issued.text
    assert issued.json()["number"].endswith("-000001")
    assert len(_history(api, "first", issued.json()["id"])) == 1


@pytest.mark.parametrize(
    ("change", "status", "error"),
    [
        ("password", "sent", None),
        ("disabled", "failed", "settings_changed"),
        ("sender", "failed", "settings_changed"),
        ("key_missing", "retry", "smtp_unavailable"),
        ("original", "retry", "original_unavailable"),
        ("transport", "unknown", "acceptance_unclear"),
        ("expired", "unknown", "acceptance_unclear"),
    ],
)
def test_versand_prueft_auftrag_vor_uebergabe(
    mail_api: MailAPI,
    mail_invoice: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
    change: str,
    status: str,
    error: str | None,
) -> None:
    api = mail_api
    monkeypatch.setenv("SMTP_GLOBAL_CONFIG", json.dumps(_server("global")))
    monkeypatch.setenv("SMTP_GLOBAL_PASSWORD", "test-global")
    config: dict[str, Any] = {
        "mode": "company",
        "version": 1,
        "server": _server("alpha"),
        "password": "test-initial",
    }
    assert _configure(api, "manage", config).status_code == 200
    issued = _issue(api, "first", "original", mail_invoice | {"email_to": "ziel@example.org"})
    assert issued.status_code == 200
    invoice_id = issued.json()["id"]
    config["version"] = 2
    if change == "key_missing":
        monkeypatch.delenv("SMTP_ENCRYPTION_KEY")
    elif change == "original":
        monkeypatch.setattr(
            mail_worker, "original_document", Mock(side_effect=ArchiveError("unavailable"))
        )
    elif change == "transport":
        api.sender.side_effect = RuntimeError("uncertain")
    elif change == "expired":
        now = int(time()) + 1
        monkeypatch.setattr(mail_worker, "time", Mock(side_effect=[now, now, now + 301, now + 302]))
    else:
        if change == "password":
            config["password"] = "test-rotated"
        elif change == "disabled":
            config = {"version": 2, "mode": "disabled"}
        else:
            config["server"]["sender"] = "andere@example.org"
        assert _configure(api, "manage", config).status_code == 200
    mail_worker.recover(api.engine, LocalArchive(api.root))
    [entry] = _history(api, "send", invoice_id)
    assert (entry["status"], entry["error"]) == (status, error)
    if change == "password":
        api.sender.assert_called_once()
        assert api.sender.call_args.args[1] == "test-rotated"
    elif change != "transport":
        api.sender.assert_not_called()


@pytest.mark.parametrize(
    ("change", "status", "error", "bodies"),
    [
        ("disabled", "failed", "settings_changed", 0),
        ("server", "failed", "settings_changed", 0),
        ("sender", "failed", "settings_changed", 0),
        ("password", "sent", None, 1),
        ("key_missing", "retry", "delivery_unavailable", 0),
        ("database", "retry", "delivery_unavailable", 0),
        ("expired", "unknown", "acceptance_unclear", 0),
    ],
)
def test_einstellungen_aendern_sich_waehrend_des_handshakes(
    mail_api: MailAPI,
    mail_invoice: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
    change: str,
    status: str,
    error: str | None,
    bodies: int,
) -> None:
    api = mail_api
    config = {"mode": "company", "version": 1, "server": _server("alpha"), "password": "test"}
    assert _configure(api, "manage", config).status_code == 200
    issued = _issue(api, "first", "handshake", mail_invoice | {"email_to": "ziel@example.org"})
    assert issued.status_code == 200, issued.text
    invoice_id = issued.json()["id"]
    client = Mock()
    client.esmtp_features = {"auth": "PLAIN"}
    client.connect.return_value = (220, b"")
    client.mail.return_value = (250, b"")
    client.rcpt.return_value = (250, b"")
    client.getreply.return_value = (250, b"")
    now = [int(time()) + 2]
    monkeypatch.setattr(mail_worker, "time", lambda: now[0])
    resolve = mail_worker.resolve

    def failed_resolve(*_: object) -> Any:
        raise OperationalError("SELECT", {}, Exception("Synthetic outage"))

    def slow_resolve(*args: Any) -> Any:
        now[0] += 300
        return resolve(*args)

    def finish_handshake(command: str) -> tuple[int, bytes]:
        assert command == "DATA"
        if change == "key_missing":
            monkeypatch.delenv("SMTP_ENCRYPTION_KEY")
        elif change == "database":
            monkeypatch.setattr(mail_worker, "resolve", failed_resolve)
        elif change == "expired":
            monkeypatch.setattr(mail_worker, "resolve", slow_resolve)
        elif change == "disabled":
            assert _configure(api, "manage", {"mode": "disabled", "version": 2}).status_code == 200
        else:
            updated = config | {"version": 2}
            if change == "password":
                updated["password"] = "rotated"
            elif change == "server":
                updated["server"] = _server("beta")
            else:
                updated["server"] = _server("alpha") | {"sender": "andere@example.org"}
            assert _configure(api, "manage", updated).status_code == 200
        return 354, b""

    client.docmd.side_effect = finish_handshake
    monkeypatch.setattr(mail_worker.smtp, "send", smtp_send)
    monkeypatch.setattr(mail_worker.smtp, "_resolve", lambda *_: [])
    monkeypatch.setattr(mail_worker.smtp, "_PinnedSMTP", lambda *_: client)
    mail_worker.recover(api.engine, LocalArchive(api.root))
    [entry] = _history(api, "send", invoice_id)
    assert (entry["status"], entry["error"]) == (status, error)
    assert client.send.call_count == bodies
    client.close.assert_called_once()


@pytest.mark.parametrize(
    ("delay", "run_competitor", "renewal_delay", "expected"),
    [
        (299, True, 0, "sent"),
        (300, False, 0, "unknown"),
        (301, True, 0, "unknown"),
        (299, False, 1, "unknown"),
        (299, False, 2, "unknown"),
        (299, False, 302, "unknown"),
    ],
)
def test_versandfreigabe_nach_langsamem_verbindungsaufbau(
    mail_api: MailAPI,
    mail_invoice: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
    delay: int,
    run_competitor: bool,
    renewal_delay: int,
    expected: str,
) -> None:
    api = mail_api
    change = {"mode": "company", "version": 1, "server": _server("alpha"), "password": "test"}
    assert _configure(api, "manage", change).status_code == 200
    issued = _issue(api, "first", "langsam", mail_invoice | {"email_to": "ziel@example.org"})
    assert issued.status_code == 200
    invoice_id = issued.json()["id"]
    archive = LocalArchive(api.root)
    start = int(time()) + 1
    now = start
    monkeypatch.setattr(mail_worker, "time", lambda: now)
    bodies: list[bytes] = []

    if renewal_delay:
        renew = mail_worker.delivery.renew

        def delayed_renew(
            db: Engine, issuer_id: UUID, delivery_id: UUID, token: UUID, at: int
        ) -> bool:
            nonlocal now
            renewed = renew(db, issuer_id, delivery_id, token, at)
            assert renewed
            now += renewal_delay
            return renewed

        monkeypatch.setattr(mail_worker.delivery, "renew", delayed_renew)

    def slow_smtp(*args: Any, before_body: Callable[[], bool]) -> str:
        nonlocal now
        now = start + delay
        if run_competitor:
            mail_worker.recover(api.engine, archive)
        if not before_body():
            return "unknown"
        now = start + 302
        mail_worker.recover(api.engine, archive)
        bodies.append(args[5])
        return "sent"

    api.sender.side_effect = slow_smtp
    mail_worker.recover(api.engine, archive)
    now = start + 1000
    mail_worker.recover(api.engine, archive)
    api.sender.assert_called_once()
    [entry] = _history(api, "send", invoice_id)
    assert [event["status"] for event in entry["history"]] == ["queued", "sending", expected]
    assert entry["status"] == expected
    assert bodies == ([_pdf(api, "first", invoice_id)] if expected == "sent" else [])


@pytest.mark.parametrize(
    ("failure", "status", "error", "first_bodies"),
    [
        ("database", "retry", "delivery_unavailable", 0),
        ("expired", "unknown", "acceptance_unclear", 0),
        ("lost", "unknown", "acceptance_unclear", 0),
        ("integrity", "unknown", "acceptance_unclear", 0),
        ("unexpected", "unknown", "acceptance_unclear", 0),
        ("after_body", "unknown", "acceptance_unclear", 1),
        ("after_body_database", "unknown", "acceptance_unclear", 1),
    ],
)
def test_datenbankfehler_bei_letzter_versandfreigabe(
    mail_api: MailAPI,
    mail_invoice: dict[str, Any],
    monkeypatch: pytest.MonkeyPatch,
    failure: str,
    status: str,
    error: str,
    first_bodies: int,
) -> None:
    api = mail_api
    change = {"mode": "company", "version": 1, "server": _server("alpha"), "password": "test"}
    assert _configure(api, "manage", change).status_code == 200
    issued = _issue(api, "first", "freigabe", mail_invoice | {"email_to": "ziel@example.org"})
    assert issued.status_code == 200, issued.text
    invoice_id = issued.json()["id"]
    original = _pdf(api, "first", invoice_id)
    archive = LocalArchive(api.root)
    now = [int(time()) + 2]
    monkeypatch.setattr(mail_worker, "time", lambda: now[0])
    renew = mail_worker.delivery.renew
    checks = 0

    def failing_renew(db: Engine, issuer_id: UUID, delivery_id: UUID, token: UUID, at: int) -> bool:
        nonlocal checks
        checks += 1
        if checks == 1:
            if failure in ("database", "expired"):
                if failure == "expired":
                    now[0] += 300
                raise OperationalError("UPDATE", {}, Exception("Synthetic outage"))
            if failure == "lost":
                return False
            if failure == "integrity":
                raise IntegrityError("UPDATE", {}, Exception("Synthetic constraint"))
            if failure == "unexpected":
                raise RuntimeError("Synthetic failure")
        return renew(db, issuer_id, delivery_id, token, at)

    clients: list[Mock] = []

    def connect(*_: object) -> Mock:
        client = Mock()
        client.esmtp_features = {"auth": "PLAIN"}
        client.connect.return_value = (220, b"")
        client.mail.return_value = (250, b"")
        client.rcpt.return_value = (250, b"")
        client.docmd.return_value = (354, b"")
        client.getreply.return_value = (250, b"")
        if failure == "after_body":
            client.getreply.side_effect = TimeoutError
        if failure == "after_body_database":
            client.getreply.side_effect = OperationalError(
                "SELECT", {}, Exception("Synthetic outage")
            )
        clients.append(client)
        return client

    monkeypatch.setattr(mail_worker.delivery, "renew", failing_renew)
    monkeypatch.setattr(mail_worker.smtp, "send", smtp_send)
    monkeypatch.setattr(mail_worker.smtp, "_resolve", lambda *_: [])
    monkeypatch.setattr(mail_worker.smtp, "_PinnedSMTP", connect)
    mail_worker.recover(api.engine, archive)
    [first] = _history(api, "send", invoice_id)
    assert (first["status"], first["error"], first["attempts"]) == (status, error, 1)
    assert len(clients) == 1
    assert clients[0].send.call_count == first_bodies
    clients[0].close.assert_called_once()
    mail_worker.recover(api.engine, archive)
    assert len(clients) == 1

    if status == "retry":
        now[0] = first["next_attempt_at"]
        mail_worker.recover(api.engine, archive)
        [final] = _history(api, "send", invoice_id)
        assert (final["status"], final["error"], final["attempts"]) == ("sent", None, 2)
        assert [event["status"] for event in final["history"]] == [
            "queued",
            "sending",
            "retry",
            "sending",
            "sent",
        ]
    now[0] += 100000
    mail_worker.recover(api.engine, archive)
    bodies = [call.args[0] for client in clients for call in client.send.call_args_list]
    assert len(bodies) == (1 if status == "retry" else first_bodies)
    for body in bodies:
        message = BytesParser(policy=policy.default).parsebytes(body[:-3])
        [attachment] = message.iter_attachments()
        assert attachment.get_payload(decode=True) == original
    assert _pdf(api, "first", invoice_id) == original
