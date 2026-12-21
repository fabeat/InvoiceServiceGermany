import hashlib
from datetime import date, timedelta
from decimal import Decimal
from io import BytesIO

from PIL import Image

from invoices.contracts import (
    MAX_ATTACHMENT_BYTES,
    AttachmentError,
    InvoiceRequest,
    IssuerSnapshot,
    Preview,
)
from invoices.documents import photos
from invoices.documents.annex import render_pages
from invoices.domain import calculate, calculation


def _prepare_attachments(request: InvoiceRequest) -> InvoiceRequest:
    if not any(item.mime_type != "application/pdf" for item in request.attachments):
        return request
    prepared = []
    remaining = MAX_ATTACHMENT_BYTES
    for item in request.attachments:
        if item.mime_type != "application/pdf":
            content, page = photos.prepare_image(item.content, item.mime_type, item.strip_metadata)
            item = item.prepared_image(content, page)
        remaining -= len(item.content)
        if remaining < 0:
            raise AttachmentError(reason="converted")
        prepared.append(item)
    return request.model_copy(update={"attachments": prepared})


def draft_invoice(
    request: InvoiceRequest, *, rendered: InvoiceRequest | None = None
) -> InvoiceRequest:
    """Keep editable inputs and validated files, without preview defaults or raster pages."""
    if not request.attachments:
        return request
    if rendered is None:
        rendered = _prepare_attachments(request)
        render_pages(rendered.attachments)
    # Store only sanitized output when requested. A second lossy conversion on
    # every reload would progressively degrade JPEGs.
    files = [
        item.model_copy(update={"strip_metadata": False}) if item.strip_metadata else item
        for item in rendered.attachments
    ]
    return request.model_copy(update={"attachments": files})


class UnsupportedTaxGroup(calculation.InvalidLines):
    """A correctly calculated group that the bundled CII rules cannot represent."""


def prepare_preview(request: InvoiceRequest, issuer: IssuerSnapshot, today: date) -> Preview:
    if "template" not in request.model_fields_set:
        request = request.model_copy(update={"template": issuer.profile.invoice_template})
    days = request.payment_terms_days
    if days is None:
        days = issuer.profile.payment_terms_days
    totals = calculate(request, issuer.profile)
    # The pinned Factur-X BR-CO-17 rounds the rate to an integer for its zero-rate
    # branch. Reject only incompatible groups, before the user approves a preview.
    for group in totals.groups:
        if Decimal(group.rate_percent) < Decimal("0.5") and group.tax_cents >= 50:
            raise UnsupportedTaxGroup(
                "Tax group incompatible with BR-CO-17",
                line_index=totals.rates.index(group.rate_percent),
                field="tax_rate",
            )
    return Preview(
        request=_prepare_attachments(request),
        issuer=issuer,
        issue_date=today,
        due_date=today + timedelta(days=days),
        totals=totals,
    )


def attachment_hashes(request: InvoiceRequest) -> bytes:
    return b"".join(hashlib.sha256(item.content).digest() for item in request.attachments)


def fingerprint(preview: Preview) -> str:
    # The PDF may include volatile creation metadata. Bind approval to the data instead.
    digest = hashlib.sha256(preview.model_dump_json().encode())
    digest.update(hashlib.sha256(preview.issuer.logo or b"").digest())
    digest.update(calculation.TAX_RULE_REVISION.encode())
    digest.update(attachment_hashes(preview.request))
    for item in preview.request.attachments:
        digest.update(item.upload_digest)
    return digest.hexdigest()


def normalize_logo(content: bytes) -> bytes:
    try:
        with Image.open(BytesIO(content), formats=["PNG"]) as image:
            if max(image.size) > 1024 or getattr(image, "is_animated", False):
                raise ValueError("Invalid logo dimensions")
            clean = image.convert("RGBA")
            clean.info.clear()
            buffer = BytesIO()
            clean.save(buffer, format="PNG")
            return buffer.getvalue()
    except (Image.DecompressionBombError, OSError, SyntaxError) as exc:
        raise ValueError("Invalid logo") from exc
