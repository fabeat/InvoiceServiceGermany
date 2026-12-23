import json
import re
from datetime import date
from hashlib import sha256
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory
from typing import Any
from unicodedata import bidirectional, category, normalize

import typst

from invoices.contracts import Contact, IssuanceSnapshot, Preview
from invoices.documents.annex import render_pages
from invoices.documents.fonts import plain_fonts
from invoices.documents.units import display_quantity

__all__ = [
    "DocumentRenderError",
    "UnsupportedGlyph",
    "assert_supported",
    "render_invoice",
    "render_preview",
    "template_hash",
]

_DIRECTORY = Path(__file__).parent
_TEMPLATES = {
    "classic": (
        _DIRECTORY / "classic.typ",
        _DIRECTORY / "palette.typ",
        _DIRECTORY / "position.typ",
        _DIRECTORY / "tax.typ",
        _DIRECTORY / "payment.typ",
        _DIRECTORY / "contacts.typ",
        _DIRECTORY / "annex.typ",
    ),
    "modern": (
        _DIRECTORY / "modern.typ",
        _DIRECTORY / "standard.typ",
        _DIRECTORY / "palette.typ",
        _DIRECTORY / "position.typ",
        _DIRECTORY / "tax.typ",
        _DIRECTORY / "payment.typ",
        _DIRECTORY / "contacts.typ",
        _DIRECTORY / "annex.typ",
    ),
    "plain": (
        _DIRECTORY / "plain.typ",
        _DIRECTORY / "standard.typ",
        _DIRECTORY / "palette.typ",
        _DIRECTORY / "position.typ",
        _DIRECTORY / "tax.typ",
        _DIRECTORY / "payment.typ",
        _DIRECTORY / "contacts.typ",
        _DIRECTORY / "annex.typ",
    ),
    "minimal": (
        _DIRECTORY / "minimal.typ",
        _DIRECTORY / "standard.typ",
        _DIRECTORY / "palette.typ",
        _DIRECTORY / "position.typ",
        _DIRECTORY / "tax.typ",
        _DIRECTORY / "payment.typ",
        _DIRECTORY / "contacts.typ",
        _DIRECTORY / "annex.typ",
    ),
}
_BIDI_CONTROLS = re.compile("[\u061c\u200e\u200f\u202a-\u202e\u2066-\u206f]")


def template_hash(template_id: str) -> str:
    try:
        files = _TEMPLATES[template_id]
    except KeyError:
        raise ValueError("Unknown invoice template") from None
    digest = sha256()
    for path in files:
        digest.update(path.read_bytes())
    if template_id == "plain":
        digest.update(plain_fonts()[1])
    return digest.hexdigest()


class DocumentRenderError(RuntimeError):
    pass


class UnsupportedGlyph(ValueError):
    pass


def _money(cents: int) -> str:
    euros, remainder = divmod(abs(cents), 100)
    sign = "−" if cents < 0 else ""
    return f"{sign}{euros:,}".replace(",", ".") + f",{remainder:02d} €"


def _date(value: date) -> str:
    return value.strftime("%d.%m.%Y")


def _breakable(value: str) -> str:
    # Long unbroken labels need discretionary break points inside narrow columns.
    return re.sub(
        r"\S{31,}",
        lambda match: "\u200b".join(
            match.group()[offset : offset + 16] for offset in range(0, len(match.group()), 16)
        ),
        value,
    )


def _position_text(value: str) -> str:
    # Soft hyphens may become visible during line breaking and disrupt PDF extraction.
    value = normalize("NFC", value.replace("\xad", "").replace("\u200b", ""))
    # PDF extraction is unreliable for combining marks that cannot be composed.
    if any(category(character).startswith("M") for character in value):
        raise UnsupportedGlyph("The document contains unsupported characters")
    return value


def _contact_data(contact: Contact | None) -> dict[str, str | None] | None:
    if contact is None:
        return None
    return {
        key: _position_text(value) if value is not None else None
        for key, value in (
            ("name", contact.name),
            ("email", contact.email),
            ("phone", contact.phone),
        )
    }


def _payload(preview: Preview) -> dict[str, Any]:
    issuer = preview.issuer.profile
    customer = preview.request.customer
    period = preview.request.service_period
    logo = preview.issuer.logo
    issued = preview if isinstance(preview, IssuanceSnapshot) else None
    original = issued.original if issued else None
    return {
        "accent": preview.request.template.accent,
        "seller_contact": _contact_data(preview.seller_contact),
        "buyer_contact": _contact_data(customer.contact),
        "number": _breakable(issued.number) if issued else None,
        "original": {
            "number": _breakable(original.number),
            "issue_date": _date(original.issue_date),
            "reason": _breakable(original.reason),
        }
        if original
        else None,
        "issuer": {
            "name": _breakable(issuer.name),
            "street": _breakable(issuer.street),
            "city": f"{issuer.postal_code} {_breakable(issuer.city)}",
            "tax_number": issuer.tax_number,
            "vat_id": issuer.vat_id,
            "iban": issuer.iban,
            "bic": issuer.bic,
            "bank_name": _position_text(issuer.bank_name) if issuer.bank_name is not None else None,
        },
        "customer": {
            "name": _breakable(customer.name),
            "street": _breakable(customer.street),
            "city": f"{customer.postal_code} {_breakable(customer.city)}",
        },
        "logo": list(logo) if logo is not None else None,
        "reference": _breakable(preview.request.external_reference)
        if preview.request.external_reference is not None
        else None,
        "issue_date": _date(preview.issue_date),
        "due_date": _date(preview.due_date),
        "period_start": _date(period.start),
        "period_end": _date(period.end),
        "lines": [
            {
                "description": _position_text(line.description),
                "details": _position_text(line.details) if line.details is not None else None,
                "quantity": display_quantity(line.unit, line.quantity),
                "unit_price": _money(line.unit_net_cents),
                "net": _money(net),
                "rate": rate.replace(".", ","),
                "discount": (
                    f"Rabatt · {line.discount_percent.replace('.', ',')} % · {_money(-discount)}"
                    if line.discount_percent is not None
                    else None
                ),
            }
            for line, net, rate, discount in zip(
                preview.request.lines,
                preview.totals.line_net_cents,
                preview.totals.rates,
                preview.totals.discounts,
                strict=True,
            )
        ],
        "net": _money(preview.totals.net_cents),
        "tax": _money(preview.totals.tax_cents),
        "gross": _money(preview.totals.gross_cents),
        "mixed": len(preview.totals.groups) > 1,
        "groups": [
            {
                "rate": group.rate_percent.replace(".", ","),
                "net": _money(group.net_cents),
                "tax": _money(group.tax_cents),
            }
            for group in preview.totals.groups
        ],
        "small_business": issuer.tax_category == "small_business",
    }


def _contains_bidi(value: object) -> bool:
    if isinstance(value, str):
        return bool(_BIDI_CONTROLS.search(value)) or any(
            bidirectional(character) in {"R", "AL", "AN"} for character in value
        )
    if isinstance(value, dict):
        return any(_contains_bidi(item) for item in value.values())
    if isinstance(value, list):
        return any(_contains_bidi(item) for item in value)
    return False


def _render(preview: Preview) -> bytes:
    issuer = preview.issuer.profile
    if isinstance(preview, IssuanceSnapshot) and not issuer.tax_number and not issuer.vat_id:
        raise DocumentRenderError("The issuer has no tax identifier")
    data = _payload(preview)
    attachments = preview.request.attachments
    # Validate and rasterize outside the rendering error handler so attachment
    # errors retain their identity for the caller.
    pages = render_pages(attachments) if attachments else []
    data["attachments"] = [
        {
            "filename": _position_text(attachment.filename),
            "description": _position_text(attachment.description)
            if attachment.description is not None
            else None,
            "pages": [
                f"annex-{index}-{page_index}.{'jpg' if attachment.mime_type == 'image/jpeg' else 'png'}"
                for page_index in range(1, len(images) + 1)
            ],
        }
        for index, (attachment, images) in enumerate(zip(attachments, pages, strict=True), start=1)
    ]
    # PDF text extraction may reorder bidirectional text, breaking the hybrid check.
    if any(_contains_bidi(value) for key, value in data.items() if key != "logo"):
        raise UnsupportedGlyph("The document contains unsupported characters")
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    try:
        template = _TEMPLATES[preview.request.template.id][0]
        options = {
            "sys_inputs": {"payload": payload},
            "font_paths": plain_fonts()[0] if preview.request.template.id == "plain" else [],
            "ignore_system_fonts": True,
            "pdf_standards": ["a-3b"],
        }
        if not attachments:
            return typst.compile(template, root=_DIRECTORY, **options)
        # Typst can only read trusted templates and generated image names in this root.
        with TemporaryDirectory() as directory:
            root = Path(directory)
            for path in _TEMPLATES[preview.request.template.id]:
                copyfile(path, root / path.name)
            for attachment, images in zip(data["attachments"], pages, strict=True):
                for name, image in zip(attachment["pages"], images, strict=True):
                    (root / name).write_bytes(image)
            return typst.compile(root / template.name, root=root, **options)
    except typst.TypstError as error:
        # PDF/A compilation rejects text that cannot be represented by the fonts.
        if "could not be displayed with font" in str(error):
            raise UnsupportedGlyph("The document contains unsupported characters") from None
        # Typst diagnostics may include document data.
        raise DocumentRenderError("The invoice could not be rendered") from None
    except Exception:
        raise DocumentRenderError("The invoice could not be rendered") from None


def assert_supported(preview: Preview) -> None:
    _render(preview)


def render_preview(preview: Preview) -> bytes:
    return _render(preview)


def render_invoice(snapshot: IssuanceSnapshot) -> bytes:
    return _render(snapshot)
