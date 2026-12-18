from subprocess import TimeoutExpired

from invoices.contracts import AttachmentError, IssuanceSnapshot
from invoices.documents import UnsupportedGlyph, render_invoice, validation
from invoices.documents.cii import build_xml


class ValidationFailed(RuntimeError):
    pass


class ValidatorUnavailable(RuntimeError):
    pass


def validated_pdf(data: IssuanceSnapshot) -> bytes:
    try:
        source = render_invoice(data)
        xml = build_xml(data)
        pdf = validation.assemble(source, xml)
        if data.request.attachments and len(pdf) > 12 * 1024 * 1024:
            raise AttachmentError
        validation.check_pdfa(pdf)
    except UnsupportedGlyph, AttachmentError:
        raise
    except OSError, TimeoutExpired:
        raise ValidatorUnavailable("Document validator unavailable") from None
    except Exception:
        # Compiler and validator diagnostics can contain invoice data.
        raise ValidationFailed("Document validation failed") from None
    return pdf
