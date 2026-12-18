"""Authenticated invoice workflows against the configured v1 service."""

import argparse
import http.client
import json
import os
import re
import sys
from hashlib import sha256
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import urlencode, urlsplit

from pydantic import TypeAdapter

from invoices.contracts import MAX_BODY_BYTES, InvoicePage, InvoiceView
from invoices.document_check import check_document
from invoices.errors import Error
from invoices.issuers import IssuerView
from invoices.mail_contracts import DeliveryView

_INVOICE = TypeAdapter(InvoiceView)
_RESPONSES = {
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


def _body(args: argparse.Namespace) -> bytes:
    if args.input == "-":
        data = sys.stdin.read(MAX_BODY_BYTES + 1).encode()
    else:
        with Path(args.input).open("rb") as stream:
            data = stream.read(MAX_BODY_BYTES + 1)
    if len(data) > MAX_BODY_BYTES:
        raise ClientError("Die JSON-Datei ist zu groß.")
    payload = json.loads(data.decode("utf-8"))
    if not isinstance(payload, dict):
        raise ClientError("Bitte ein JSON-Objekt angeben.")
    if args.action in {"issue", "cancel"} and payload.get("email_to") is not None:
        if not args.confirm_send:
            raise ClientError("Bitte bestätigen Sie den zusätzlichen Versand mit --confirm-send.")
    return data


def _path(args: argparse.Namespace) -> str:
    if args.action == "issuer":
        return "/v1/issuer"
    root = "/v1/invoices"
    if args.action == "list-invoices":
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
    # Publish only complete private files and never replace an existing target.
    with NamedTemporaryFile(dir=path.parent) as temp:
        temp.write(content)
        temp.flush()
        os.link(temp.name, path)


def _result(args: argparse.Namespace, response: http.client.HTTPResponse, key: str) -> str:
    mime = response.getheader("Content-Type", "").split(";")[0].strip().lower()
    if response.status not in (200, 202):
        if response.status >= 400 and mime == "application/json":
            error = Error.model_validate_json(response.read())
            problem = error.model_dump() | {"status": response.status}
            retry = response.getheader("Retry-After")
            if retry and retry.isdecimal():
                problem["retry_after"] = int(retry)
            message = json.dumps(problem, ensure_ascii=False)
            if key not in message:
                raise ClientError(message)
        raise ClientError("Unerwartete API-Antwort. Bitte prüfen Sie den Auftragsstatus.")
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
        adapter = _RESPONSES.get(args.action, _INVOICE)
        result = adapter.dump_python(adapter.validate_json(body), mode="json")
    output = json.dumps(result, ensure_ascii=False)
    if key in output:
        raise ClientError("Die Antwort enthält vertrauliche Daten.")
    return output


def execute(args: argparse.Namespace) -> str:
    key = os.environ.get("INVOICE_KEY", "")
    if not re.fullmatch(r"[!-~]+", key):
        raise ClientError("Bitte stellen Sie den API-Schlüssel über INVOICE_KEY bereit.")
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
        raise ClientError(
            "Antwort oder Datei unvollständig. Bei unklarem Status denselben Auftrag mit "
            "derselben Idempotenzkennung wiederholen."
        ) from None
    finally:
        connection.close()
