"""Decode the optional multipart transport for invoices and drafts."""

from typing import Any

from fastapi import Request
from starlette.datastructures import Headers, UploadFile
from starlette.formparsers import MultiPartException, MultiPartParser
from starlette.types import Scope

from invoices.contracts import (
    ATTACHMENT_TYPES,
    MAX_ATTACHMENT_BYTES,
    MAX_ATTACHMENT_MIB,
    MAX_ATTACHMENTS,
    MAX_BODY_BYTES,
    MAX_INVOICE_BYTES,
    AttachmentError,
    InvoiceRequest,
    Record,
)
from invoices.errors import Problem

MAX_UPLOAD_BYTES = MAX_BODY_BYTES + MAX_ATTACHMENT_BYTES + 32 * 1024
UPLOAD_PATHS = {"/v1/invoices", "/v1/invoices/preview", "/ui/preview", "/ui/issue"}


def multipart_content(model: type[Record], example: str) -> dict[str, Any]:
    """Describe the JSON text part and the files keyed by attachment ID."""
    return {
        "multipart/form-data": {
            "schema": {
                "type": "object",
                "required": ["invoice"],
                "properties": {
                    "invoice": {
                        "type": "string",
                        "description": "JSON als Text. Jedes weitere Dateifeld heißt wie die zugehörige Anlagen-ID.",
                        "contentMediaType": "application/json",
                        "contentSchema": {"$ref": f"#/components/schemas/{model.__name__}"},
                        "examples": [example],
                    }
                },
                "additionalProperties": {
                    "type": "string",
                    "format": "binary",
                    "description": "Originaldatei mit dem in attachments angegebenen Dateinamen und Medientyp.",
                },
            },
            "encoding": {"invoice": {"contentType": "application/json"}},
        }
    }


class _MemoryForm(MultiPartParser):
    spool_max_size = MAX_UPLOAD_BYTES
    complete = False

    def on_end(self) -> None:
        self.complete = True


def invalid_upload(error: AttachmentError | None = None) -> Problem:
    reasons = {
        "encrypted": "Die PDF ist verschlüsselt. Bitte verwenden Sie eine unverschlüsselte Kopie.",
        "pages": "Die Anlagen dürfen zusammen höchstens 20 Seiten haben. Jedes Bild zählt als eine Seite.",
        "forms": "Die PDF enthält Formularstrukturen. Bitte verwenden Sie eine statische PDF-Kopie ohne Formularfelder.",
        "annotations": "Die PDF enthält Anmerkungen oder Verknüpfungen. Bitte verwenden Sie eine statische PDF-Kopie ohne Kommentare und Links.",
        "active": "Die PDF enthält aktive oder eingebettete Inhalte. Bitte verwenden Sie eine statische PDF-Kopie.",
        "pdf": "Die PDF konnte nicht sicher gelesen oder dargestellt werden. Bitte exportieren Sie eine neue statische Kopie.",
        "output": f"Das Rechnungs-PDF mit Anlagen überschreitet {MAX_INVOICE_BYTES // 1048576} MiB. Bitte verkleinern Sie die Anlagen.",
        "converted": f"Die Anlagen überschreiten nach der Umwandlung zusammen {MAX_ATTACHMENT_MIB} MiB.",
    }
    message = reasons.get(
        error.reason if error else "",
        "Bitte prüfen Sie die PDF- oder Bildanlagen, Dateinamen und Größenbeschränkungen.",
    )
    field = "body.attachments"
    if error is not None and error.index is not None:
        field += f".{error.index}"
        message = f"Anlage {error.index + 1} · {message}"
    return Problem(422, "invalid_attachment", message, field)


async def unpack(scope: Scope, data: bytearray) -> bytes:
    async def stream():
        yield bytes(data)

    headers = Headers(scope=scope)
    if len(headers.getlist("content-type")) != 1:
        raise invalid_upload()
    parser = _MemoryForm(
        headers, stream(), max_files=MAX_ATTACHMENTS + 1, max_fields=1, max_part_size=MAX_BODY_BYTES
    )
    try:
        form = await parser.parse()
    except MultiPartException, ValueError, UnicodeError, LookupError:
        raise invalid_upload() from None
    try:
        if not parser.complete or len(form.multi_items()) != len(form):
            raise invalid_upload()
        raw = form.get("invoice")
        if raw is None:
            raise invalid_upload()
        body = await raw.read() if isinstance(raw, UploadFile) else raw.encode()
        files = {}
        total = 0
        for key, part in form.multi_items():
            if key == "invoice":
                continue
            if (
                not isinstance(part, UploadFile)
                or part.content_type not in ATTACHMENT_TYPES.values()
            ):
                raise invalid_upload()
            content = await part.read()
            total += len(content)
            files[key] = (part.filename, part.content_type, content)
        if not files:
            raise invalid_upload()
        if total > MAX_ATTACHMENT_BYTES or len(body) > MAX_BODY_BYTES:
            raise Problem(413, "too_large", "Die Anfrage ist zu groß.")
        scope.setdefault("state", {})["invoice_uploads"] = files
        scope["headers"] = [
            (key, value)
            for key, value in scope["headers"]
            if key not in (b"content-type", b"content-length")
        ] + [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())]
        return body
    finally:
        await form.close()


def bind[T: InvoiceRequest](request: Request, payload: T) -> T:
    files = getattr(request.state, "invoice_uploads", {})
    if {item.id for item in payload.attachments} != files.keys():
        raise invalid_upload()
    if not files:
        return payload
    bound = []
    for item in payload.attachments:
        name, mime, data = files[item.id]
        if name != item.filename or mime != item.mime_type or not data:
            raise AttachmentError
        bound.append(item.with_content(data))
    return payload.model_copy(update={"attachments": bound})
