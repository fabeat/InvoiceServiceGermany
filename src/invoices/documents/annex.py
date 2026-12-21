"""Validate and rasterize invoice attachments in a short-lived process."""

import math
import os
import struct
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable
from contextlib import closing
from io import BytesIO
from pathlib import Path
from threading import BoundedSemaphore
from typing import TYPE_CHECKING, BinaryIO, cast

if TYPE_CHECKING:
    from invoices.contracts import Attachment

# Bound the aggregate raster data independently of the compressed input size.
_MAX_OUTPUT = 96 * 1024 * 1024
_MAX_EDGE = 1800
_DPI = 150
_WORKERS = BoundedSemaphore(2)
_WORKER_TIMEOUT = 12
_TOTAL_TIMEOUT = 30
_MAGIC = b"ANN1"
_PNG = b"\x89PNG\r\n\x1a\n"
_UINT = struct.Struct(">I")

_FORBIDDEN_KEYS = frozenset(
    {
        "/OpenAction",
        "/AA",
        "/A",
        "/JS",
        "/JavaScript",
        "/Launch",
        "/EmbeddedFiles",
        "/EmbeddedFile",
        "/Filespec",
        "/EF",
        "/AF",
        "/AcroForm",
        "/XFA",
        "/Fields",
        "/FT",
        "/Annots",
        "/RichMediaContent",
        "/RichMediaSettings",
        "/Collection",
        "/Ref",
        "/OPI",
    }
)
_ACTIONS = frozenset(
    {
        "/JavaScript",
        "/Launch",
        "/GoTo",
        "/GoToR",
        "/GoToE",
        "/URI",
        "/SubmitForm",
        "/ImportData",
        "/ResetForm",
        "/Rendition",
        "/Movie",
        "/Sound",
        "/Named",
        "/SetOCGState",
        "/Hide",
        "/Thread",
        "/Trans",
        "/GoTo3DView",
    }
)


# Only these closed, non-sensitive reasons cross the worker boundary.
_PDF_FAILURES = {10: "encrypted", 11: "pages", 12: "forms", 13: "annotations", 14: "active"}


class _RejectedPDF(ValueError):
    def __init__(self, status: int):
        super().__init__(_PDF_FAILURES[status])
        self.status = status


def _table_attributes(node: object) -> bool:
    # In tagged tables /A holds structure attributes, not an action.
    from pypdf.generic import (
        ArrayObject,
        ByteStringObject,
        DictionaryObject,
        NameObject,
        NumberObject,
        StreamObject,
        TextStringObject,
    )

    if not isinstance(node, DictionaryObject) or isinstance(node, StreamObject):
        return False
    if (
        "/Type" not in node
        or not isinstance(node["/Type"], NameObject)
        or node["/Type"] != "/StructElem"
    ):
        return False
    if (
        "/S" not in node
        or not isinstance(node["/S"], NameObject)
        or node["/S"] not in ("/TH", "/TD")
    ):
        return False
    raw = node["/A"]
    attributes = raw if isinstance(raw, ArrayObject) else [raw]
    if not 1 <= len(attributes) <= 16:
        return False
    revision_allowed = False
    for value in attributes:
        attr = value.get_object()
        # A structure attribute dictionary may be followed by its revision number.
        if isinstance(attr, NumberObject):
            if not revision_allowed or attr < 0:
                return False
            revision_allowed = False
            continue
        revision_allowed = True
        if not isinstance(attr, DictionaryObject) or isinstance(attr, StreamObject):
            return False
        if "/O" not in attr or not isinstance(attr["/O"], NameObject) or attr["/O"] != "/Table":
            return False
        for key in attr:
            item = attr[key]
            if key == "/O":
                continue
            if key in ("/RowSpan", "/ColSpan"):
                if not isinstance(item, NumberObject) or not 1 <= item <= 65535:
                    return False
            elif key == "/Scope":
                if not isinstance(item, NameObject) or item not in ("/Row", "/Column", "/Both"):
                    return False
            elif key == "/Headers":
                if not isinstance(item, ArrayObject) or not all(
                    isinstance(identifier.get_object(), (TextStringObject, ByteStringObject))
                    for identifier in item
                ):
                    return False
            else:
                return False
    return True


def _validate_pdf(data: bytes, page_limit: int) -> int:
    from pypdf import PdfReader
    from pypdf.generic import ArrayObject, DictionaryObject, IndirectObject, StreamObject

    if not data.startswith(b"%PDF-") or not data.rstrip().endswith(b"%%EOF"):
        raise ValueError("Invalid PDF envelope")
    reader = PdfReader(BytesIO(data), strict=True, root_object_recovery_limit=0)
    if reader.is_encrypted:
        raise _RejectedPDF(10)

    # Walk the complete reachable object graph, including page-level associated files.
    pending: list[object] = [reader.trailer]
    references: set[tuple[int, int]] = set()
    containers: set[int] = set()
    visited = 0
    while pending:
        obj = pending.pop()
        visited += 1
        if visited > 100_000:
            raise ValueError("PDF object limit exceeded")
        if isinstance(obj, IndirectObject):
            reference = (obj.idnum, obj.generation)
            if reference not in references:
                references.add(reference)
                resolved = obj.get_object()
                if resolved is None:
                    raise ValueError("Missing PDF object")
                pending.append(resolved)
        elif isinstance(obj, (DictionaryObject, ArrayObject)):
            if id(obj) in containers:
                continue
            containers.add(id(obj))
            if isinstance(obj, DictionaryObject):
                forbidden = _FORBIDDEN_KEYS.intersection(obj)
                if forbidden and not (forbidden == {"/A"} and _table_attributes(obj)):
                    if {"/AcroForm", "/Fields", "/FT", "/XFA"}.intersection(obj):
                        raise _RejectedPDF(12)
                    if "/Annots" in obj:
                        raise _RejectedPDF(13)
                    raise _RejectedPDF(14)
                # Dictionary indexing resolves indirect names as well as direct ones.
                if "/Type" in obj and obj["/Type"] in {"/Action", "/Filespec", "/EmbeddedFile"}:
                    raise ValueError("Active or embedded PDF object")
                if "/Subtype" in obj and obj["/Subtype"] in {
                    "/FileAttachment",
                    "/Widget",
                    "/RichMedia",
                    "/3D",
                }:
                    raise ValueError("Active PDF annotation")
                if "/S" in obj and obj["/S"] in _ACTIONS:
                    raise ValueError("PDF action")
                if isinstance(obj, StreamObject) and "/F" in obj:
                    raise ValueError("External PDF stream")
                pending.extend(obj.values())
            else:
                pending.extend(obj)
    count = len(reader.pages)
    if not 1 <= count <= page_limit:
        raise _RejectedPDF(11)
    return count


def _page_scale(width: float, height: float) -> float:
    if not all(math.isfinite(value) and 0 < value <= 14400 for value in (width, height)):
        raise ValueError("Invalid PDF page dimensions")
    return min(_DPI / 72, math.nextafter(_MAX_EDGE / max(width, height), 0))


def _write_pages(data: bytes, count: int, output: BinaryIO) -> None:
    import pypdfium2 as pdfium

    with pdfium.PdfDocument(data) as document:
        if len(document) != count:
            raise ValueError("Inconsistent PDF page count")
        output.write(_MAGIC + _UINT.pack(count))
        for index in range(count):
            with closing(document[index]) as page:
                scale = _page_scale(*page.get_size())
                # PDFium accepts fractional scales despite its inferred integer default.
                render = cast(Callable[..., pdfium.PdfBitmap], page.render)
                with closing(render(scale=scale, may_draw_forms=False)) as bitmap:
                    with bitmap.to_pil() as image:
                        buffer = BytesIO()
                        image.save(buffer, format="PNG")
            encoded = buffer.getvalue()
            output.write(_UINT.pack(len(encoded)))
            output.write(encoded)
            output.flush()
            if output.tell() > _MAX_OUTPUT:
                raise ValueError("Raster output limit exceeded")


def _limit_worker() -> None:
    # Resource limits are available on Unix. The parent also enforces a wall timeout.
    try:
        import resource
    except ImportError:
        return
    limits = [
        (resource.RLIMIT_CORE, 0),
        (resource.RLIMIT_CPU, _WORKER_TIMEOUT),
        (resource.RLIMIT_FSIZE, _MAX_OUTPUT),
    ]
    if hasattr(resource, "RLIMIT_AS"):
        limits.append((resource.RLIMIT_AS, 1024 * 1024 * 1024))
    for kind, requested in limits:
        try:
            _, hard = resource.getrlimit(kind)
            ceiling = requested if hard == resource.RLIM_INFINITY else min(requested, hard)
            resource.setrlimit(kind, (ceiling, ceiling))
        except OSError, ValueError:
            # Some platforms do not permit changing every limit.
            continue


def _worker() -> int:
    try:
        _limit_worker()
        page_limit, byte_limit = map(int, sys.argv[1:])
        data = sys.stdin.buffer.read(byte_limit + 1)
        if not data or len(data) > byte_limit:
            return 1
        count = _validate_pdf(data, page_limit)
        _write_pages(data, count, sys.stdout.buffer)
        return 0
    except _RejectedPDF as exc:
        return exc.status
    except Exception:
        # Parser and renderer diagnostics can contain document content.
        return 1


def _read_pages(output: BinaryIO, page_limit: int, byte_limit: int) -> list[bytes]:
    output.seek(0, os.SEEK_END)
    size = output.tell()
    if size > byte_limit:
        raise ValueError("Raster output limit exceeded")
    output.seek(0)
    if output.read(len(_MAGIC)) != _MAGIC:
        raise ValueError("Invalid raster output")
    count = _UINT.unpack(output.read(_UINT.size))[0]
    if not 1 <= count <= page_limit:
        raise ValueError("Invalid raster count")
    pages = []
    for _ in range(count):
        length = _UINT.unpack(output.read(_UINT.size))[0]
        if length < 24 or length > size - output.tell():
            raise ValueError("Invalid raster size")
        page = output.read(length)
        if not page.startswith(_PNG) or page[12:16] != b"IHDR":
            raise ValueError("Invalid PNG")
        width, height = struct.unpack(">II", page[16:24])
        if not (1 <= width <= _MAX_EDGE and 1 <= height <= _MAX_EDGE):
            raise ValueError("Invalid PNG dimensions")
        pages.append(page)
    if output.read(1):
        raise ValueError("Unexpected raster output")
    return pages


def _worker_command(page_limit: int, byte_limit: int) -> list[str]:
    return [sys.executable, "-I", str(Path(__file__).resolve()), str(page_limit), str(byte_limit)]


def render_pages(attachments: list[Attachment]) -> list[list[bytes]]:
    """Return one list of raster pages per attachment, preserving the input order."""
    from invoices.contracts import MAX_ATTACHMENT_BYTES, AttachmentError

    if not attachments:
        return []
    if any(not item.content for item in attachments) or (
        sum(len(item.content) for item in attachments) > MAX_ATTACHMENT_BYTES
    ):
        raise AttachmentError()

    with _WORKERS:
        return _render_pages(attachments)


def _render_pages(attachments: list[Attachment]) -> list[list[bytes]]:
    from invoices.contracts import MAX_ATTACHMENT_BYTES, MAX_ATTACHMENT_PAGES, AttachmentError

    deadline = time.monotonic() + _TOTAL_TIMEOUT
    remaining_pages = MAX_ATTACHMENT_PAGES
    remaining_output = _MAX_OUTPUT
    result = []
    try:
        for index, attachment in enumerate(attachments):
            timeout = min(_WORKER_TIMEOUT, deadline - time.monotonic())
            if remaining_pages <= 0:
                raise AttachmentError(reason="pages", index=index)
            if timeout <= 0 or remaining_output <= 0:
                raise ValueError("Attachment processing limit exceeded")
            if attachment.page is not None:
                if len(attachment.page) > remaining_output:
                    raise ValueError("Raster output limit exceeded")
                result.append([attachment.page])
                remaining_pages -= 1
                remaining_output -= len(attachment.page)
                continue
            if attachment.mime_type != "application/pdf":
                raise ValueError("Unprepared image attachment")
            # An anonymous file bounds output and avoids pipe buffering without exposing paths.
            with tempfile.TemporaryFile() as output:
                process = subprocess.run(
                    _worker_command(remaining_pages, MAX_ATTACHMENT_BYTES),
                    input=attachment.content,
                    stdout=output,
                    stderr=subprocess.DEVNULL,
                    env={"PATH": os.defpath},
                    timeout=timeout,
                    check=False,
                )
                if process.returncode:
                    raise AttachmentError(
                        reason=_PDF_FAILURES.get(process.returncode, "pdf"), index=index
                    )
                pages = _read_pages(output, remaining_pages, remaining_output)
            remaining_pages -= len(pages)
            remaining_output -= sum(len(page) + _UINT.size for page in pages) + 2 * _UINT.size
            result.append(pages)
    except AttachmentError:
        raise
    except OSError, ValueError, struct.error, subprocess.SubprocessError:
        raise AttachmentError() from None
    return result


if __name__ == "__main__":
    sys.exit(_worker())
