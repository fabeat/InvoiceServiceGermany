"""Authenticated invoice workflows against the configured v1 service."""

import argparse
import http.client
import json
import os
import re
import secrets
import sys
from base64 import b64encode
from hashlib import sha256
from pathlib import Path
from urllib.parse import urlencode, urlsplit

from pydantic import TypeAdapter, ValidationError

from invoices.contracts import (
    MAX_ATTACHMENT_BYTES,
    MAX_ATTACHMENTS,
    MAX_BODY_BYTES,
    Attachment,
    InvoicePage,
    InvoiceView,
)
from invoices.document_check import check_document
from invoices.errors import Error
from invoices.export_check import check_export
from invoices.export_contracts import ExportError, ExportHistory, ExportSummary
from invoices.issuers import IssuerView
from invoices.local_files import new_output, open_input
from invoices.mail_contracts import DeliveryView

_INVOICE = TypeAdapter(InvoiceView)
_RESPONSES = {
    "summary": TypeAdapter(ExportSummary),
    "history": TypeAdapter(ExportHistory),
    "issuer": TypeAdapter(IssuerView),
    "list-invoices": TypeAdapter(InvoicePage),
    "send": TypeAdapter(DeliveryView),
    "deliveries": TypeAdapter(list[DeliveryView]),
}


class ClientError(Exception):
    """Safe diagnostic for the operator."""


def _connection() -> http.client.HTTPConnection:
    origin = os.environ.get("INVOICE_URL", "http://127.0.0.1:8080")
    url = urlsplit(origin)
    host = url.hostname
    if (
        not host
        or url.username is not None
        or url.path not in ("", "/")
        or url.query
        or url.fragment
        or url.port == 0
        or not re.fullmatch(r"[!-~]+", origin)
        or any(char in origin for char in "\\?#")
    ):
        raise ClientError("Bitte geben Sie in INVOICE_URL nur die Serveradresse an.")
    if url.scheme == "https":
        return http.client.HTTPSConnection(host, url.port, timeout=120)
    if url.scheme == "http" and host in {"127.0.0.1", "::1"}:
        return http.client.HTTPConnection(host, url.port, timeout=120)
    raise ClientError("INVOICE_URL erfordert HTTPS oder eine lokale Loopback-Adresse.")


def standalone_digest(data: bytes) -> str:
    if len(data) > MAX_BODY_BYTES:
        raise ValueError("Invoice input exceeds the JSON size limit")
    payload = json.loads(data.decode("utf-8"))
    if not isinstance(payload, dict) or {"email_to", "replaces_invoice_id"} & payload.keys():
        raise ValueError("Expected a standalone invoice without delivery or replacement fields")
    return sha256(data).hexdigest()


def _body(args: argparse.Namespace) -> bytes:
    if args.input == "-":
        data = sys.stdin.read(MAX_BODY_BYTES + 1).encode()
    else:
        with open_input(Path(args.input)) as stream:
            data = stream.read(MAX_BODY_BYTES + 1)
    expected = getattr(args, "input_sha256", None)
    if expected is not None:
        # Validate the bytes used for this request, without reopening the approved path.
        if standalone_digest(data) != expected:
            raise ClientError("Die Auftragsdatei stimmt nicht mit der geprüften Eingabe überein.")
        return data
    if len(data) > MAX_BODY_BYTES:
        raise ClientError("Die JSON-Datei ist zu groß.")
    payload = json.loads(data.decode("utf-8"))
    if not isinstance(payload, dict):
        raise ClientError("Bitte ein JSON-Objekt angeben.")
    if args.action in {"issue", "cancel"} and payload.get("email_to") is not None:
        if not args.confirm_send:
            raise ClientError("Bitte bestätigen Sie den zusätzlichen Versand mit --confirm-send.")
    return data


def _attachment_signature(mime_type: str, content: bytes) -> bool:
    if mime_type == "application/pdf":
        return content.startswith(b"%PDF-")
    if mime_type == "image/jpeg":
        return content.startswith(b"\xff\xd8\xff")
    if mime_type == "image/png":
        return content.startswith(b"\x89PNG\r\n\x1a\n")
    if mime_type in {"image/heic", "image/heif"}:
        return len(content) >= 12 and content[4:8] == b"ftyp"
    return False


def _attachment_body(args: argparse.Namespace, body: bytes) -> tuple[bytes, str]:
    specifications = getattr(args, "attachment", [])
    payload = json.loads(body)
    declared = payload.get("attachments", [])
    if not isinstance(declared, list):
        raise ClientError("Die Angaben zu den Anlagen sind ungültig.")
    try:
        metadata = [Attachment.model_validate(item) for item in declared]
    except ValidationError:
        raise ClientError("Die Angaben zu den Anlagen sind ungültig.") from None
    if any(
        item.id != raw["id"] or item.filename != raw["filename"]
        for item, raw in zip(metadata, declared, strict=True)
    ):
        raise ClientError("Kennungen und Dateinamen der Anlagen müssen exakt übereinstimmen.")
    if not specifications:
        if metadata:
            raise ClientError("Bitte geben Sie die Dateien über --attachment an.")
        return body, "application/json"
    if len(specifications) > MAX_ATTACHMENTS or len(metadata) > MAX_ATTACHMENTS:
        raise ClientError("Es sind höchstens fünf Anlagen erlaubt.")

    files: dict[str, tuple[Attachment, bytes]] = {}
    ids: set[str] = set()
    names: set[str] = set()
    output_names: set[str] = set()
    remaining = MAX_ATTACHMENT_BYTES
    for specification in specifications:
        identifier, separator, source = specification.partition("=")
        if not separator or not source:
            raise ClientError("Bitte geben Sie Anlagen als ID=PFAD an.")
        path = Path(source)
        try:
            item = Attachment(id=identifier, filename=path.name)
        except ValidationError:
            raise ClientError("Die Kennung oder der Dateiname der Anlage ist ungültig.") from None
        if (
            item.id != identifier
            or item.filename != path.name
            or item.id == "invoice"
            or item.id in ids
            or item.filename.casefold() in names
            or item.output_filename.casefold() in output_names
        ):
            raise ClientError("Kennungen und Dateinamen der Anlagen müssen eindeutig sein.")
        ids.add(item.id)
        names.add(item.filename.casefold())
        output_names.add(item.output_filename.casefold())
        try:
            with open_input(path) as stream:
                content = stream.read(remaining + 1)
        except OSError:
            raise ClientError("Eine Anlage konnte nicht gelesen werden.") from None
        if len(content) > remaining:
            raise ClientError("Die Anlagen sind zusammen zu groß.")
        if not _attachment_signature(item.mime_type, content):
            raise ClientError("Eine Anlage ist leer oder hat ein unpassendes Dateiformat.")
        remaining -= len(content)
        files[item.id] = (item, content)

    if metadata:
        if (
            len(metadata) != len(files)
            or {item.id for item in metadata} != files.keys()
            or any(item.filename != files[item.id][0].filename for item in metadata)
        ):
            raise ClientError("Angaben und Dateien der Anlagen müssen exakt übereinstimmen.")
        ordered = [(item, files[item.id][1]) for item in metadata]
    else:
        ordered = list(files.values())
    payload["attachments"] = [
        item.model_dump(mode="json", exclude_none=True, exclude_defaults=True)
        for item, _ in ordered
    ]
    invoice = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode()
    if len(invoice) > MAX_BODY_BYTES:
        raise ClientError("Die JSON-Datei ist zu groß.")
    while True:
        boundary = ("invoice-" + secrets.token_hex(24)).encode("ascii")
        marker = b"--" + boundary
        if marker not in invoice and all(marker not in content for _, content in ordered):
            break
    parts = [
        marker + b'\r\nContent-Disposition: form-data; name="invoice"\r\n'
        b"Content-Type: text/plain; charset=utf-8\r\n\r\n" + invoice + b"\r\n"
    ]
    for item, content in ordered:
        disposition = (
            f'Content-Disposition: form-data; name="{item.id}"; filename="{item.filename}"'
        )
        parts.append(
            marker
            + b"\r\n"
            + disposition.encode("utf-8")
            + f"\r\nContent-Type: {item.mime_type}\r\n\r\n".encode("ascii")
            + content
            + b"\r\n"
        )
    parts.append(marker + b"--\r\n")
    return b"".join(parts), "multipart/form-data; boundary=" + boundary.decode(
        "ascii"
    ) + "; charset=utf-8"


def _path(args: argparse.Namespace) -> str:
    if args.action == "issuer":
        return "/v1/issuer"
    root = "/v1/invoices"
    if args.action == "export":
        root = "/v1/exports/accounting"
        if args.export_kind == "accounting":
            return (
                root
                + "?"
                + urlencode({"period": args.period, "include_xml": str(args.include_xml).lower()})
            )
        if args.export_kind == "summary":
            return root + "/summary?" + urlencode({"period": args.period})
        root += "/history"
    if args.action in {"list-invoices", "export"}:
        query = {k: v for k, v in (("limit", args.limit), ("cursor", args.cursor)) if v is not None}
        return root + ("?" + urlencode(query) if query else "")
    if args.action == "preview":
        return root + "/preview"
    if args.action == "issue":
        return root
    detail = f"{root}/{args.invoice_id}"
    if args.action == "status":
        return detail
    if args.action == "download":
        return f"{detail}/{args.format}"
    if args.action == "cancel":
        return detail + "/cancellations"
    return detail + "/deliveries"


def _write(path: Path, content: bytes) -> None:
    with new_output(path) as stream:
        stream.write(content)


def _save_export(
    args: argparse.Namespace, response: http.client.HTTPResponse, mime: str
) -> dict[str, str]:
    if response.status != 200 or mime != "application/zip":
        raise ClientError("Der Dienst hat kein Buchhaltungs-ZIP geliefert.")
    digest = sha256()
    with new_output(args.output) as stream:
        while chunk := response.read(256 * 1024):
            digest.update(chunk)
            stream.write(chunk)
        expected = f"sha-256=:{b64encode(digest.digest()).decode('ascii')}:"
        if response.getheader("Content-Digest") != expected:
            raise ClientError("Die ZIP-Prüfsumme ist ungültig.")
        stream.seek(0)
        try:
            check_export(stream, args.period, args.include_xml)
        except ValueError:
            raise ClientError("Die ZIP-Datei oder ihr Manifest ist ungültig.") from None
    return {"sha256": digest.hexdigest(), "output": str(args.output)}


def _result(args: argparse.Namespace, response: http.client.HTTPResponse, key: str) -> str:
    mime = response.getheader("Content-Type", "").split(";")[0].strip().lower()
    if response.status not in (200, 202):
        if response.status >= 400 and mime == "application/json":
            model = ExportError if args.action == "export" and response.status == 409 else Error
            error = model.model_validate_json(response.read())
            problem = error.model_dump() | {"status": response.status}
            retry = response.getheader("Retry-After")
            if retry and retry.isdecimal():
                problem["retry_after"] = int(retry)
            message = json.dumps(problem, ensure_ascii=False)
            if key not in message:
                raise ClientError(message)
        raise ClientError("Unerwartete API-Antwort. Bitte prüfen Sie den Auftragsstatus.")
    if args.action == "export" and args.export_kind == "accounting":
        return json.dumps(_save_export(args, response, mime), ensure_ascii=False)
    body = response.read()
    if args.action in {"download", "preview"}:
        extension = "pdf" if args.action == "preview" else args.format
        if response.status != 200 or mime != f"application/{extension}":
            raise ClientError("Der Dienst hat kein gültiges Dokument geliefert.")
        try:
            check_document(
                body,
                extension,
                response.getheader("Content-Digest", ""),
                preview=args.action == "preview",
            )
        except ValueError:
            raise ClientError("Die Dokumentstruktur oder die Prüfsumme ist ungültig.") from None
        result = {"sha256": sha256(body).hexdigest(), "output": str(args.output)}
        if args.action == "preview":
            fingerprint = response.getheader("X-Preview-Fingerprint", "")
            if not re.fullmatch(r"[a-f0-9]{64}", fingerprint):
                raise ClientError("Der Fingerabdruck der Vorschau fehlt oder ist ungültig.")
            result["fingerprint"] = fingerprint
        _write(args.output, body)
    else:
        if mime != "application/json":
            raise ClientError("Unerwartete API-Antwort. Bitte prüfen Sie den Auftragsstatus.")
        adapter = _RESPONSES.get(getattr(args, "export_kind", args.action), _INVOICE)
        result = adapter.dump_python(adapter.validate_json(body), mode="json")
    output = json.dumps(result, ensure_ascii=False)
    if key in output:
        raise ClientError("Die Antwort enthält vertrauliche Daten.")
    return output


def execute(args: argparse.Namespace) -> str:
    key = os.environ.get("INVOICE_KEY", "")
    if not re.fullmatch(r"[!-~]+", key):
        raise ClientError("Bitte stellen Sie den API-Schlüssel über INVOICE_KEY bereit.")
    if hasattr(args, "output") and key in str(args.output):
        raise ClientError("Der Ausgabepfad enthält vertrauliche Daten.")
    headers = {"X-API-Key": key}
    if hasattr(args, "idempotency_key"):
        if not re.fullmatch(r"[!-~]{1,128}", args.idempotency_key):
            raise ClientError("Die Idempotenzkennung ist ungültig.")
        headers["Idempotency-Key"] = args.idempotency_key
    if args.action == "issue":
        if not re.fullmatch(r"[a-f0-9]{64}", args.fingerprint):
            raise ClientError("Der Fingerabdruck der Vorschau ist ungültig.")
        headers["X-Preview-Fingerprint"] = args.fingerprint
    try:
        body = _body(args) if hasattr(args, "input") else None
        if body is not None:
            if args.action in {"preview", "issue"}:
                body, headers["Content-Type"] = _attachment_body(args, body)
            else:
                headers["Content-Type"] = "application/json"
        connection = _connection()
    except OSError, ValueError, RecursionError:
        raise ClientError("Bitte prüfen Sie die Eingabe und die Serveradresse.") from None
    try:
        connection.request(
            "POST" if body is not None else "GET", _path(args), body=body, headers=headers
        )
        return _result(args, connection.getresponse(), key)
    except FileExistsError:
        raise ClientError("Die Ausgabedatei ist bereits vorhanden.") from None
    except OSError, ValueError, RecursionError, http.client.HTTPException:
        if args.action == "export":
            raise ClientError(
                "Der Export konnte nicht vollständig abgerufen oder gespeichert werden."
            ) from None
        raise ClientError(
            "Antwort oder Datei unvollständig. Bei unklarem Status denselben Auftrag mit "
            "derselben Idempotenzkennung wiederholen."
        ) from None
    finally:
        connection.close()
