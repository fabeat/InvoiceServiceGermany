"""Black-box issuance, cancellation and archive retrieval through the public API."""

import json
import re
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from shutil import copyfile
from threading import Barrier
from typing import Any
from xml.etree import ElementTree as ET

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from pypdf import PdfReader
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from invoices import documents
from invoices.api import create_app
from invoices.archive import ArchiveError
from invoices.contracts import Issuer
from invoices.database import SCOPES, issue_key
from invoices.documents import template_hash
from invoices.documents.validation import check_xml, embedded_xml
from invoices.persistence import create_issuer


@pytest.fixture
def api(
    engine: Engine, examples: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[tuple[TestClient, dict[str, str]]]:
    monkeypatch.setattr("invoices.documents.validation.check_pdfa", lambda _: None)
    profile = Issuer.model_validate_json((examples / "issuer.json").read_bytes())
    with Session(engine) as session, session.begin():
        first = create_issuer(session, profile)
        second = create_issuer(session, profile.model_copy(update={"name": "Andere Kanzlei"}))
        tokens = {
            "a": issue_key(session, first.issuer_id, SCOPES),
            "b": issue_key(session, second.issuer_id, SCOPES),
            "read": issue_key(session, first.issuer_id, ("invoice:read",)),
            "issue": issue_key(session, first.issuer_id, ("invoice:issue",)),
        }
    with TestClient(create_app(engine, archive_root=tmp_path)) as client:
        yield client, tokens


@pytest.fixture
def invoice(examples: Path) -> dict[str, Any]:
    return json.loads((examples / "invoice.json").read_text())


def _headers(token: str, key: str | None = None, **extra: str) -> dict[str, str]:
    headers = {"X-API-Key": token, **extra}
    if key is not None:
        headers["Idempotency-Key"] = key
    return headers


def _issue(client: TestClient, token: str, key: str, invoice: dict[str, Any]) -> dict[str, Any]:
    response = client.post("/v1/invoices", json=invoice, headers=_headers(token, key))
    assert response.status_code == 200, response.text
    return response.json()


def _problem(response, status: int) -> None:
    assert response.status_code == status, response.text
    problem = response.json()
    assert problem["code"] and problem["message"] and len(problem["request_id"]) == 32
    assert response.headers["cache-control"] == "no-store"


def test_ausstellung_wiederholung_fingerabdruck_und_unveraenderliche_originale(
    api, invoice
) -> None:
    client, tokens = api
    auth = _headers(tokens["a"])
    preview = client.post("/v1/invoices/preview", json=invoice, headers=auth)
    assert preview.status_code == 200
    digest = preview.headers["x-preview-fingerprint"]
    headers = _headers(tokens["a"], "auftrag-1", **{"X-Preview-Fingerprint": digest})
    issued = client.post("/v1/invoices", json=invoice, headers=headers)
    assert issued.status_code == 200, issued.text
    document_id = issued.json()["id"]
    path = f"/v1/invoices/{document_id}"
    detail = client.get(path, headers=auth)
    assert detail.status_code == 200
    record = detail.json()
    assert record["status"] == "issued"
    assert record["number"] and record["original_id"] is None
    assert (record["net_cents"], record["tax_cents"], record["gross_cents"]) == (
        320000,
        60800,
        380800,
    )
    pdf = client.get(f"{path}/pdf", headers=auth)
    xml = client.get(f"{path}/xml", headers=auth)
    assert pdf.status_code == xml.status_code == 200
    assert pdf.headers["content-type"].startswith("application/pdf")
    assert xml.headers["content-type"].startswith(("application/xml", "text/xml"))
    assert sha256(pdf.content).hexdigest() == record["sha256"]
    assert embedded_xml(pdf.content) == xml.content
    assert check_xml(xml.content) == []
    assert ET.fromstring(xml.content).findtext(".//{*}ExchangedDocument/{*}ID") == record["number"]

    changed = client.patch(
        "/v1/issuer",
        json={"name": "Neue Kanzlei"},
        headers=_headers(tokens["a"], **{"X-Issuer-Version": "1"}),
    )
    assert changed.status_code == 200
    repeated = client.post("/v1/invoices", json=invoice, headers=headers)
    assert repeated.status_code == 200 and repeated.json()["id"] == document_id
    assert client.get(f"{path}/pdf", headers=auth).content == pdf.content
    assert client.get(f"{path}/xml", headers=auth).content == xml.content
    different = invoice | {"external_reference": "Anderer Auftrag"}
    _problem(client.post("/v1/invoices", json=different, headers=headers), 409)
    stale = _headers(tokens["a"], "auftrag-2", **{"X-Preview-Fingerprint": digest})
    _problem(client.post("/v1/invoices", json=invoice, headers=stale), 409)


def test_ausstellergrenzen_und_getrennte_rechte(api, invoice) -> None:
    client, tokens = api
    _problem(client.post("/v1/invoices", json=invoice), 401)
    _problem(client.post("/v1/invoices", json=invoice, headers=_headers(tokens["read"], "a")), 403)
    _problem(client.post("/v1/invoices", json=invoice, headers=_headers(tokens["a"])), 422)
    document = _issue(client, tokens["issue"], "a", invoice)
    path = f"/v1/invoices/{document['id']}"
    assert client.get(path, headers=_headers(tokens["read"])).status_code == 200
    _problem(client.get(path, headers=_headers(tokens["issue"])), 403)
    _problem(
        client.post(
            f"{path}/cancellations",
            json={"reason": "Fehler"},
            headers=_headers(tokens["issue"], "s"),
        ),
        403,
    )
    for suffix in ("", "/pdf", "/xml"):
        _problem(client.get(path + suffix, headers=_headers(tokens["b"])), 404)
    _problem(
        client.post(
            f"{path}/cancellations", json={"reason": "Fehler"}, headers=_headers(tokens["b"], "s")
        ),
        404,
    )
    other = _issue(client, tokens["b"], "a", invoice)
    assert other["id"] != document["id"]


def test_vorlagenupdate_nach_vorschau_und_wiederholung_ohne_neues_rendern(
    api, invoice, tmp_path, monkeypatch
) -> None:
    client, tokens = api
    auth = _headers(tokens["a"])
    sources = documents._TEMPLATES["classic"]
    copies = tuple(tmp_path / source.name for source in sources)
    for source_file, copied_file in zip(sources, copies, strict=True):
        copyfile(source_file, copied_file)
    template = copies[0]
    monkeypatch.setattr(documents, "_DIRECTORY", tmp_path)
    monkeypatch.setitem(documents._TEMPLATES, "classic", copies)

    preview = client.post("/v1/invoices/preview", json=invoice, headers=auth)
    assert preview.status_code == 200
    fingerprint = preview.headers["x-preview-fingerprint"]
    old_hash = template_hash("classic")
    template.write_text(template.read_text() + "\n#text[Neue Vorlagenfassung]\n")
    new_hash = template_hash("classic")
    assert new_hash != old_hash
    refreshed = client.post("/v1/invoices/preview", json=invoice, headers=auth)
    assert refreshed.status_code == 200
    assert refreshed.headers["x-preview-fingerprint"] == fingerprint

    headers = _headers(tokens["a"], "vorlagenupdate", **{"X-Preview-Fingerprint": fingerprint})
    changed = invoice | {"external_reference": "Geänderter Auftrag"}
    _problem(client.post("/v1/invoices", json=changed, headers=headers), 409)
    assert client.get("/v1/invoices", headers=auth).json()["items"] == []
    issued = client.post("/v1/invoices", json=invoice, headers=headers)
    assert issued.status_code == 200, issued.text
    record = issued.json()
    assert new_hash in record["rules"] and old_hash not in record["rules"]
    path = f"/v1/invoices/{record['id']}"
    pdf = client.get(path + "/pdf", headers=auth).content
    xml = client.get(path + "/xml", headers=auth).content
    assert "Neue Vorlagenfassung" in "\n".join(
        page.extract_text() for page in PdfReader(BytesIO(pdf)).pages
    )

    template.write_text(template.read_text().replace("Neue Vorlagenfassung", "Weitere Fassung"))
    assert template_hash("classic") != new_hash
    logo = BytesIO()
    Image.new("RGBA", (20, 10), (12, 72, 110, 255)).save(logo, format="PNG")
    uploaded = client.put(
        "/v1/issuer/logo",
        content=logo.getvalue(),
        headers=_headers(tokens["a"], **{"X-Issuer-Version": "1", "Content-Type": "image/png"}),
    )
    assert uploaded.status_code == 200, uploaded.text
    changed_profile = client.patch(
        "/v1/issuer",
        json={"name": "Neue Kanzlei"},
        headers=_headers(tokens["a"], **{"X-Issuer-Version": "2"}),
    )
    assert changed_profile.status_code == 200, changed_profile.text

    def unexpected_render(*args, **kwargs):
        raise AssertionError("An issued invoice must not be rendered again")

    monkeypatch.setattr("invoices.ledger.validated_pdf", unexpected_render)
    repeated = client.post("/v1/invoices", json=invoice, headers=headers)
    assert repeated.status_code == 200, repeated.text
    assert repeated.json() == record
    assert client.get(path + "/pdf", headers=auth).content == pdf
    assert client.get(path + "/xml", headers=auth).content == xml


def test_vollstorno_ersatz_und_idempotenz(api, invoice) -> None:
    client, tokens = api
    auth = _headers(tokens["a"])
    original = _issue(client, tokens["a"], "original", invoice)
    original_path = f"/v1/invoices/{original['id']}"
    original_pdf = client.get(f"{original_path}/pdf", headers=auth).content
    replacement = invoice | {"replaces_invoice_id": original["id"]}
    _problem(
        client.post(
            "/v1/invoices", json=replacement, headers=_headers(tokens["a"], "ersatz-frueh")
        ),
        409,
    )
    cancellation_path = f"{original_path}/cancellations"
    cancellation_headers = _headers(tokens["a"], "storno")
    reason = {"reason": "Falscher Auftrag"}
    response = client.post(cancellation_path, json=reason, headers=cancellation_headers)
    assert response.status_code == 200, response.text
    cancellation_id = response.json()["id"]
    repeated = client.post(cancellation_path, json=reason, headers=cancellation_headers)
    assert repeated.status_code == 200 and repeated.json()["id"] == cancellation_id
    _problem(
        client.post(
            cancellation_path, json={"reason": "Anderer Grund"}, headers=cancellation_headers
        ),
        409,
    )
    _problem(
        client.post(cancellation_path, json=reason, headers=_headers(tokens["a"], "storno-2")), 409
    )
    cancellation = client.get(f"/v1/invoices/{cancellation_id}", headers=auth).json()
    assert cancellation["original_id"] == original["id"]
    assert cancellation["number"] != original["number"]
    assert (cancellation["net_cents"], cancellation["tax_cents"], cancellation["gross_cents"]) == (
        -320000,
        -60800,
        -380800,
    )
    assert client.get(original_path, headers=auth).json()["cancellation_id"] == cancellation_id
    assert client.get(f"{original_path}/pdf", headers=auth).content == original_pdf
    xml = client.get(f"/v1/invoices/{cancellation_id}/xml", headers=auth).content
    root = ET.fromstring(xml)
    assert check_xml(xml) == []
    assert root.findtext(".//{*}ExchangedDocument/{*}TypeCode") == "381"
    assert (
        root.findtext(".//{*}InvoiceReferencedDocument/{*}IssuerAssignedID") == original["number"]
    )
    assert root.findtext(".//{*}GrandTotalAmount") == "3808.00"
    corrected = _issue(client, tokens["a"], "ersatz", replacement)
    assert (
        client.get(f"/v1/invoices/{corrected['id']}", headers=auth).json()["replaces_invoice_id"]
        == original["id"]
    )


def test_liste_filter_und_cursor_sind_ausstellergebunden(api, invoice) -> None:
    client, tokens = api
    auth = _headers(tokens["a"])
    first = _issue(client, tokens["a"], "eins", invoice)
    second = _issue(
        client, tokens["a"], "zwei", invoice | {"external_reference": "zweite-referenz"}
    )
    _issue(client, tokens["b"], "drei", invoice)
    page = client.get("/v1/invoices", params={"limit": 1}, headers=auth).json()
    assert len(page["items"]) == 1 and page["next_cursor"]
    following = client.get(
        "/v1/invoices", params={"limit": 1, "cursor": page["next_cursor"]}, headers=auth
    ).json()
    assert {page["items"][0]["id"], following["items"][0]["id"]} == {first["id"], second["id"]}
    assert following["next_cursor"] is None
    for params, expected in (
        ({"number": first["number"]}, first["id"]),
        ({"reference": "zweite-referenz"}, second["id"]),
    ):
        result = client.get("/v1/invoices", params=params, headers=auth)
        assert result.status_code == 200
        assert [item["id"] for item in result.json()["items"]] == [expected]
    issued = client.get("/v1/invoices", params={"status": "issued"}, headers=auth)
    assert issued.status_code == 200 and len(issued.json()["items"]) == 2
    _problem(client.get("/v1/invoices", params={"cursor": "ungueltig"}, headers=auth), 422)


def test_nicht_darstellbare_zeichen_verraten_keine_daten_und_erstellen_keinen_beleg(
    api, invoice
) -> None:
    client, tokens = api
    invoice["lines"][0]["description"] = "Vertraulich 🪼"
    response = client.post("/v1/invoices", json=invoice, headers=_headers(tokens["a"], "glyph"))
    _problem(response, 422)
    assert "Vertraulich" not in response.text
    listing = client.get("/v1/invoices", headers=_headers(tokens["a"]))
    assert listing.status_code == 200 and listing.json()["items"] == []


def test_parallele_auftraege_erhalten_eindeutige_nummern(api, invoice) -> None:
    client, tokens = api
    barrier = Barrier(4)

    def send(key: str) -> dict[str, Any]:
        barrier.wait(timeout=10)
        response = client.post("/v1/invoices", json=invoice, headers=_headers(tokens["a"], key))
        assert response.status_code in (200, 202), response.text
        return response.json()

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(send, ("gleich", "gleich", "anders", "noch-einer")))
    assert results[0]["id"] == results[1]["id"]
    assert len({result["id"] for result in results}) == 3
    assert len({result["number"] for result in results}) == 3
    for result in results:
        detail = client.get(f"/v1/invoices/{result['id']}", headers=_headers(tokens["a"]))
        assert detail.status_code == 200 and detail.json()["status"] == "issued"


def test_archivausfall_sperrt_originale_bis_zum_wiederanlauf(api, invoice, monkeypatch) -> None:
    client, tokens = api
    auth = _headers(tokens["a"])
    headers = _headers(tokens["a"], "archivversuch")
    attempted: list[bytes] = []

    def unavailable(self, issuer_id, invoice_id, pdf):
        attempted.append(pdf)
        raise ArchiveError("Archive unavailable")

    with monkeypatch.context() as patch:
        patch.setattr("invoices.archive.LocalArchive.store", unavailable)
        response = client.post("/v1/invoices", json=invoice, headers=headers)
    assert response.status_code == 202, response.text
    record = response.json()
    path = response.headers["Location"]
    assert path == f"/v1/invoices/{record['id']}"
    assert response.headers["Retry-After"] == "30"
    assert record["status"] == "archive_pending" and record["error"] == "archive_failed"
    assert len(attempted) == 1 and sha256(attempted[0]).hexdigest() == record["sha256"]
    for extension in ("pdf", "xml"):
        _problem(client.get(f"{path}/{extension}", headers=auth), 409)

    def unexpected_render(*args, **kwargs):
        raise AssertionError("A saved original must not be rendered again")

    monkeypatch.setattr("invoices.ledger.validated_pdf", unexpected_render)
    monkeypatch.setattr("invoices.jobs.time", lambda: 5_000_000_000)
    recovered = _issue(client, tokens["a"], "archivversuch", invoice)
    assert recovered["id"] == record["id"] and recovered["sha256"] == record["sha256"]
    assert recovered["status"] == "issued"
    assert client.get(path + "/pdf", headers=auth).content == attempted[0]
    assert client.get(path + "/xml", headers=auth).content == embedded_xml(attempted[0])


def test_parallele_stornos_mit_verschiedenen_schluesseln(api, invoice) -> None:
    client, tokens = api
    auth = _headers(tokens["a"])
    original = _issue(client, tokens["a"], "original", invoice)
    path = f"/v1/invoices/{original['id']}/cancellations"
    barrier = Barrier(2)

    def cancel(key: str):
        barrier.wait(timeout=10)
        return client.post(
            path, json={"reason": "Fehler im Auftrag"}, headers=_headers(tokens["a"], key)
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(cancel, ("storno-eins", "storno-zwei")))
    assert sorted(response.status_code for response in responses) == [200, 409]
    winner = next(response.json() for response in responses if response.status_code == 200)
    _problem(next(response for response in responses if response.status_code == 409), 409)
    listing = client.get("/v1/invoices", headers=auth).json()["items"]
    assert {item["id"] for item in listing} == {original["id"], winner["id"]}
    assert [item["id"] for item in listing if item["original_id"] == original["id"]] == [
        winner["id"]
    ]
    assert (
        client.get(f"/v1/invoices/{original['id']}", headers=auth).json()["cancellation_id"]
        == winner["id"]
    )
    following = _issue(client, tokens["a"], "danach", invoice)
    assert int(winner["number"].rsplit("-", 1)[1]) == int(original["number"].rsplit("-", 1)[1]) + 1
    assert int(following["number"].rsplit("-", 1)[1]) == int(winner["number"].rsplit("-", 1)[1]) + 1


def test_storno_nach_fehlgeschlagener_validierung(api, invoice, monkeypatch) -> None:
    client, tokens = api
    original = _issue(client, tokens["a"], "original", invoice)
    path = f"/v1/invoices/{original['id']}/cancellations"
    data = {"reason": "Fehler beim Auftrag"}

    def reject(_: bytes) -> None:
        raise ValueError("Private diagnostic")

    with monkeypatch.context() as patch:
        patch.setattr("invoices.documents.validation.check_pdfa", reject)
        response = client.post(path, headers=_headers(tokens["a"], "first"), json=data)
        _problem(response, 422)
        assert response.json()["code"] == "issuance_failed"
        assert "Private" not in response.text
    listing = client.get("/v1/invoices", headers=_headers(tokens["a"]))
    assert listing.status_code == 200
    assert [item["id"] for item in listing.json()["items"]] == [original["id"]]
    assert listing.json()["items"][0]["cancellation_id"] is None
    retry = client.post(path, headers=_headers(tokens["a"], "first"), json=data)
    assert retry.status_code == 200, retry.text
    assert int(retry.json()["number"].rsplit("-", 1)[1]) == (
        int(original["number"].rsplit("-", 1)[1]) + 1
    )
    repeated = client.post(path, headers=_headers(tokens["a"], "first"), json=data)
    assert repeated.status_code == 200 and repeated.json()["id"] == retry.json()["id"]
    _problem(client.post(path, headers=_headers(tokens["a"], "third"), json=data), 409)


@pytest.mark.parametrize("vorlage", ["classic", "modern", "minimal", "plain"])
def test_mehrseitiger_beleg_mit_umbruch(api, invoice, vorlage: str) -> None:
    client, tokens = api
    invoice["template"]["id"] = vorlage
    invoice["lines"] = [
        dict(
            invoice["lines"][0],
            description=f"Position {index:03d}",
            details=f"Leistungsnachweis {index:03d}\nZusatzangabe {index:03d}",
        )
        for index in range(1, 41)
    ]
    info = _issue(client, tokens["a"], "multipage", invoice)
    assert info["gross_cents"] == 40 * 380800
    path = f"/v1/invoices/{info['id']}"
    auth = _headers(tokens["a"])
    pdf = client.get(f"{path}/pdf", headers=auth)
    xml = client.get(f"{path}/xml", headers=auth)
    assert pdf.status_code == xml.status_code == 200
    assert pdf.headers["content-type"].startswith("application/pdf")
    assert xml.headers["content-type"].startswith(("application/xml", "text/xml"))
    assert sha256(pdf.content).hexdigest() == info["sha256"]
    reader = PdfReader(BytesIO(pdf.content))
    assert dict(reader.attachments) == {"factur-x.xml": [xml.content]}
    assert check_xml(xml.content) == []

    page_count = len(reader.pages)
    assert page_count >= 3
    visible_names = []
    for number, page in enumerate(reader.pages, start=1):
        positions = []

        def capture_footer(text, cm, tm, font, size, positions=positions):
            if "Seite" in text:
                y = tm[4] * cm[1] + tm[5] * cm[3] + cm[5]
                positions.append(y)

        text = page.extract_text(visitor_text=capture_footer)
        assert len(positions) == 1
        assert 0 < positions[0] < float(page.mediabox.height) * 0.1
        assert re.findall(r"\bSeite\s+(\d+)\s+von\s+(\d+)\b", text) == [
            (str(number), str(page_count))
        ]
        assert len(re.findall(r"\bSeite\b", text)) == 1
        names = re.findall(r"\bPosition\s+(\d{3})\b", text)
        assert names == re.findall(r"\bLeistungsnachweis\s+(\d{3})\b", text)
        assert names == re.findall(r"\bZusatzangabe\s+(\d{3})\b", text)
        visible_names.extend(names)
    assert visible_names == [f"{index:03d}" for index in range(1, 41)]

    items = ET.fromstring(xml.content).findall(".//{*}IncludedSupplyChainTradeLineItem")
    assert len(items) == len(invoice["lines"])
    for index, (item, line) in enumerate(zip(items, invoice["lines"], strict=True), start=1):
        assert item.findtext("./{*}AssociatedDocumentLineDocument/{*}LineID") == str(index)
        assert item.findtext("./{*}SpecifiedTradeProduct/{*}Name") == line["description"]
        assert item.findtext("./{*}SpecifiedTradeProduct/{*}Description") == line["details"]


def test_positionsdetails_bleiben_unveraendert_bei_abruf_und_wiederholung(api, invoice) -> None:
    client, tokens = api
    invoice["lines"][0]["details"] = "Erste Zeile & Prüfung\nZweite Zeile"
    auth = _headers(tokens["a"])
    headers = _headers(tokens["a"], "details")
    preview = client.post("/v1/invoices/preview", json=invoice, headers=auth)
    assert preview.status_code == 200
    issued = _issue(client, tokens["a"], "details", invoice)
    path = f"/v1/invoices/{issued['id']}"
    pdf = client.get(f"{path}/pdf", headers=auth)
    xml = client.get(f"{path}/xml", headers=auth)
    assert pdf.status_code == xml.status_code == 200
    assert PdfReader(BytesIO(pdf.content)).attachments["factur-x.xml"] == [xml.content]
    text = "\n".join(page.extract_text() for page in PdfReader(BytesIO(pdf.content)).pages)
    assert "Erste Zeile & Prüfung" in text and "Zweite Zeile" in text
    product = ET.fromstring(xml.content).find(".//{*}SpecifiedTradeProduct")
    assert product is not None
    assert product.findtext("./{*}Name") == invoice["lines"][0]["description"]
    assert product.findtext("./{*}Description") == invoice["lines"][0]["details"]

    repeated = client.post("/v1/invoices", json=invoice, headers=headers)
    assert repeated.status_code == 200, repeated.text
    assert repeated.json() == issued
    changed = invoice | {"lines": [invoice["lines"][0] | {"details": "Andere Angaben"}]}
    _problem(client.post("/v1/invoices", json=changed, headers=headers), 409)
    stale = auth | {"X-Preview-Fingerprint": preview.headers["x-preview-fingerprint"]}
    _problem(client.post("/v1/invoices/preview", json=changed, headers=stale), 409)
    assert client.get(f"{path}/pdf", headers=auth).content == pdf.content
    assert client.get(f"{path}/xml", headers=auth).content == xml.content
    listing = client.get("/v1/invoices", headers=auth)
    assert listing.status_code == 200
    assert [item["id"] for item in listing.json()["items"]] == [issued["id"]]


def test_positionsdetails_werden_begrenzt_und_duerfen_zeilenumbrueche_enthalten(
    api, invoice
) -> None:
    client, tokens = api
    auth = _headers(tokens["a"])
    for details in ("", "x" * 501):
        invalid = invoice | {"lines": [invoice["lines"][0] | {"details": details}]}
        _problem(client.post("/v1/invoices/preview", json=invalid, headers=auth), 422)
        _problem(
            client.post("/v1/invoices", json=invalid, headers=_headers(tokens["a"], "invalid")),
            422,
        )
    assert client.get("/v1/invoices", headers=auth).json()["items"] == []
    issued = _issue(client, tokens["a"], "ohne-details", invoice)
    xml = client.get(f"/v1/invoices/{issued['id']}/xml", headers=auth)
    assert xml.status_code == 200
    product = ET.fromstring(xml.content).find(".//{*}SpecifiedTradeProduct")
    assert product is not None
    assert product.findtext("./{*}Name") == invoice["lines"][0]["description"]
    assert product.find("./{*}Description") is None
    for index, details in enumerate((None, "x", "Wort " * 98 + "Zeile\nEnde")):
        valid = invoice | {"lines": [invoice["lines"][0] | {"details": details}]}
        issued = _issue(client, tokens["a"], f"boundary-{index}", valid)
        xml = client.get(f"/v1/invoices/{issued['id']}/xml", headers=auth)
        assert xml.status_code == 200
        product = ET.fromstring(xml.content).find(".//{*}SpecifiedTradeProduct")
        assert product is not None
        assert product.findtext("./{*}Description") == details


def test_wiederanlauf_bei_ausfall_des_pruefers(api, invoice, monkeypatch) -> None:
    client, tokens = api
    headers = _headers(tokens["a"], "temporary")

    def offline(_: bytes) -> None:
        raise OSError("Temporary")

    with monkeypatch.context() as patch:
        patch.setattr("invoices.documents.validation.check_pdfa", offline)
        response = client.post("/v1/invoices", json=invoice, headers=headers)
    _problem(response, 503)
    assert response.json()["code"] == "validator_unavailable"
    assert response.headers["Retry-After"] == "5"
    assert client.get("/v1/invoices", headers=headers).json()["items"] == []
    issued = _issue(client, tokens["a"], "temporary", invoice)
    assert issued["status"] == "issued"
    assert issued["number"].endswith("-000001")


def test_api_begrenzt_cursor_und_schuetzt_datenbankfehler(api, invoice, monkeypatch) -> None:
    from unittest.mock import Mock

    from sqlalchemy.exc import OperationalError

    client, tokens = api
    headers = _headers(tokens["a"], "db")
    _problem(client.get(f"/v1/invoices?cursor={2**80}", headers=headers), 422)
    failure = OperationalError("private query", {}, Exception("private data"))
    monkeypatch.setattr("invoices.ledger.issue", Mock(side_effect=failure))
    response = client.post("/v1/invoices", json=invoice, headers=headers)
    _problem(response, 503)
    assert "private" not in response.text and response.headers["Retry-After"] == "5"


def test_wiederholung_eines_altauftrags_ohne_vorlage_nach_profilaenderung(api, invoice) -> None:
    client, tokens = api
    # Previously, omitted templates were hashed exactly like explicit Classic.
    key = "legacy-template"
    token = tokens["a"]
    original = _issue(client, token, key, invoice)
    del invoice["template"]
    updated = client.patch(
        "/v1/issuer",
        headers=_headers(token, **{"X-Issuer-Version": "1"}),
        json={"default_template": {"id": "modern"}},
    )
    assert updated.status_code == 200
    assert _issue(client, token, key, invoice) == original
    assert _issue(client, token, "new", invoice)["rules"].startswith("modern-1:")
    explicit = invoice | {"template": {"id": "classic"}}
    _issue(client, token, "explicit", explicit)
    changed = client.post("/v1/invoices", headers=_headers(token, "explicit"), json=invoice)
    _problem(changed, 409)
