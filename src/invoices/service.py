import hashlib
from datetime import date, timedelta
from io import BytesIO

from PIL import Image

from invoices.contracts import InvoiceRequest, IssuerSnapshot, Preview
from invoices.domain import calculate, calculation


def prepare_preview(request: InvoiceRequest, issuer: IssuerSnapshot, today: date) -> Preview:
    days = request.payment_terms_days
    if days is None:
        days = issuer.profile.payment_terms_days
    return Preview(
        request=request,
        issuer=issuer,
        issue_date=today,
        due_date=today + timedelta(days=days),
        totals=calculate(request, issuer.profile),
    )


def attachment_hashes(request: InvoiceRequest) -> bytes:
    return b"".join(hashlib.sha256(item.content).digest() for item in request.attachments)


def fingerprint(preview: Preview) -> str:
    # The PDF may include volatile creation metadata. Bind approval to the data instead.
    digest = hashlib.sha256(preview.model_dump_json().encode())
    digest.update(hashlib.sha256(preview.issuer.logo or b"").digest())
    digest.update(calculation.TAX_RULE_REVISION.encode())
    digest.update(attachment_hashes(preview.request))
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
