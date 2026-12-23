import subprocess
from decimal import Context, Decimal, localcontext
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import BoundedSemaphore, Lock
from unicodedata import normalize
from xml.etree import ElementTree as ET

import facturx
from pypdf import PdfReader
from pypdf.generic import StreamObject
from saxonche import PySaxonProcessor

from invoices.documents.facturx_adapter import check_xsd, generate
from invoices.documents.units import display_quantity

RULES = Path(facturx.__file__).parent / "xsd_and_schematron/facturx-en16931/FACTUR-X_EN16931.xslt"


_lock = Lock()
_pdf_slots = BoundedSemaphore(2)


def check_xml(xml: bytes) -> list[str]:
    with _lock:
        return _validate(xml)


def _validate(xml: bytes) -> list[str]:
    check_xsd(xml)
    # facturx's network client is optional. Execute the packaged stylesheet locally.
    with PySaxonProcessor(license=False) as processor:
        stylesheet = processor.new_xslt30_processor().compile_stylesheet(stylesheet_file=str(RULES))
        result = stylesheet.transform_to_string(xdm_node=processor.parse_xml(xml_text=xml.decode()))
    report = ET.fromstring(result)
    if not report.findall(".//{*}fired-rule"):
        raise ValueError("Schematron did not run")
    return [
        " ".join(node.itertext()).strip()
        for node in report.findall(".//{*}failed-assert")
        if not _valid_document_multiplicity(node, xml)
    ]


def _valid_document_multiplicity(assertion: ET.Element, xml: bytes) -> bool:
    # factur-x 7.10 counts these fields across all BG-24s. EN 16931 v1.3.17
    # (ConnectingEurope #508) applies the cardinality to each document.
    field = {"CII-SR-475": "Name", "CII-SR-476": "AttachmentBinaryObject"}.get(
        assertion.get("id", "")
    )
    if not field or assertion.get("flag") != "warning":
        return False
    legacy = f"count(ram:AdditionalReferencedDocument[normalize-space(ram:TypeCode) = '916']/ram:{field}) <= 1"
    if assertion.get("test") != legacy:
        return False
    documents = [
        document
        for document in ET.fromstring(xml).findall(
            "./{*}SupplyChainTradeTransaction/{*}ApplicableHeaderTradeAgreement/{*}AdditionalReferencedDocument"
        )
        if (document.findtext("{*}TypeCode") or "").strip() == "916"
    ]
    return len(documents) > 1 and all(len(node.findall("{*}" + field)) <= 1 for node in documents)


def compact(value: str) -> str:
    value = value.replace("\u200b", "").replace("\xad", "")
    return "".join(normalize("NFKC", value).split())


def embedded_xml(pdf: bytes) -> bytes:
    return PdfReader(BytesIO(pdf)).attachments["factur-x.xml"][0]


def _amount(value: str) -> str:
    return f"{Decimal(value):,.2f}".translate(str.maketrans(",.", ".,"))


def _rate(value: str) -> str:
    return format(Decimal(value), "f").replace(".", ",")


def _visible_lines(document: ET.Element) -> str:
    rows = []
    taxes = document.findall(".//{*}IncludedSupplyChainTradeLineItem")
    rates = [line.findtext(".//{*}ApplicableTradeTax/{*}RateApplicablePercent") for line in taxes]
    mixed = len(set(rates)) > 1
    for line, rate in zip(taxes, rates, strict=True):
        name = line.findtext(".//{*}SpecifiedTradeProduct/{*}Name")
        details = line.findtext(".//{*}SpecifiedTradeProduct/{*}Description") or ""
        quantity = line.find(".//{*}BilledQuantity")
        price = line.findtext(".//{*}NetPriceProductTradePrice/{*}ChargeAmount")
        net = line.findtext(".//{*}LineTotalAmount")
        if not name or quantity is None or not quantity.text or not price or not net or not rate:
            raise ValueError("Missing line item")
        amount = display_quantity(quantity.attrib["unitCode"], quantity.text)
        allowances = line.findall(
            "./{*}SpecifiedLineTradeSettlement/{*}SpecifiedTradeAllowanceCharge"
        )
        if len(allowances) > 1:
            raise ValueError("Invalid line allowance")
        discount = ""
        if allowances:
            allowance = allowances[0]
            indicator = allowance.findtext("{*}ChargeIndicator/{*}Indicator")
            percent = allowance.findtext("{*}CalculationPercent")
            basis = allowance.findtext("{*}BasisAmount")
            value = allowance.findtext("{*}ActualAmount")
            reason = allowance.findtext("{*}Reason")
            if (
                indicator not in {"false", "0"}
                or not percent
                or not basis
                or not value
                or reason != "Rabatt"
            ):
                raise ValueError("Invalid line allowance")
            with localcontext(Context(prec=40)):
                if Decimal(basis) != Decimal(net) + Decimal(value):
                    raise ValueError("Invalid line allowance basis")
            discount = f"Rabatt · {_rate(percent)} % · −{_amount(value)} €"
        rows.append(f"{name}{details}{discount}{amount}{_amount(price)}€{_amount(net)}€")
        if mixed:
            rows.append(f"USt. {_rate(rate)} %")
    return "".join(rows)


def _visible_tax_identifiers(document: ET.Element) -> list[str]:
    registrations = document.findall(
        "./{*}SupplyChainTradeTransaction/{*}ApplicableHeaderTradeAgreement/"
        "{*}SellerTradeParty/{*}SpecifiedTaxRegistration/{*}ID"
    )
    labels = {"FC": "Steuernummer", "VA": "USt-IdNr."}
    seen = set()
    result = []
    for registration in registrations:
        scheme = registration.get("schemeID")
        if scheme is None or scheme not in labels or scheme in seen or not registration.text:
            raise ValueError("Invalid seller tax registration")
        seen.add(scheme)
        result.append(f"{labels[scheme]} · {registration.text}")
    if not result:
        raise ValueError("Missing seller tax registration")
    return result


def _visible_contacts(document: ET.Element) -> list[str]:
    blocks = []
    for party, label in (("SellerTradeParty", "Aussteller"), ("BuyerTradeParty", "Empfänger")):
        contacts = document.findall(
            "./{*}SupplyChainTradeTransaction/{*}ApplicableHeaderTradeAgreement/"
            "{*}" + party + "/{*}DefinedTradeContact"
        )
        if not contacts:
            continue
        if len(contacts) != 1:
            raise ValueError("Invalid trade contact")
        fields = []
        for path, title in (
            ("{*}PersonName", "Name"),
            ("{*}EmailURIUniversalCommunication/{*}URIID", "E-Mail"),
            ("{*}TelephoneUniversalCommunication/{*}CompleteNumber", "Telefon"),
        ):
            values = contacts[0].findall(path)
            if len(values) > 1 or (values and not values[0].text):
                raise ValueError("Invalid trade contact")
            if values:
                fields.append(f"{title} · {values[0].text}")
        if not fields:
            raise ValueError("Invalid trade contact")
        blocks.append(f"Kontakt · {label}" + "".join(fields))
    return blocks


def _header_blocks(header: str, document: ET.Element) -> list[tuple[int, int]]:
    blocks = []
    contacts = _visible_contacts(document)
    suffix = compact("".join(contacts))
    if suffix and header.endswith(suffix):
        offset = len(header) - len(suffix)
        for contact in contacts:
            end = offset + len(compact(contact))
            blocks.append((offset, end))
            offset = end
        header = header[: len(header) - len(suffix)]
    for party in ("SellerTradeParty", "BuyerTradeParty"):
        node = document.find(
            "./{*}SupplyChainTradeTransaction/{*}ApplicableHeaderTradeAgreement/{*}" + party
        )
        if node is None:
            continue
        name = node.findtext("{*}Name")
        street = node.findtext("{*}PostalTradeAddress/{*}LineOne")
        postal = node.findtext("{*}PostalTradeAddress/{*}PostcodeCode")
        city = node.findtext("{*}PostalTradeAddress/{*}CityName")
        if not all((name, street, postal, city)):
            continue
        locality = f"{postal} {city}"
        # The letterhead may repeat the sender as a single line above the recipient.
        variants = [
            f"{name}{street}{locality}, Deutschland",
            f"{name}{street}{locality}",
        ]
        if party == "SellerTradeParty":
            variants.extend(
                [
                    f"{name} · {street} · {locality}",
                    # The offline reference places a caption next to the seller name.
                    f"{name} Synthetischer Testbeleg {street} · {locality} · Deutschland",
                ]
            )
        for variant in variants:
            value = compact(variant)
            start = header.find(value) if party == "SellerTradeParty" else header.rfind(value)
            if start >= 0:
                blocks.append((start, start + len(value)))
    reference = document.findtext(
        "./{*}SupplyChainTradeTransaction/{*}ApplicableHeaderTradeAgreement/{*}BuyerReference"
    )
    note = document.findtext("./{*}ExchangedDocument/{*}IncludedNote/{*}Content") or ""
    reason = note.removeprefix("Stornogrund: ") if note.startswith("Stornogrund: ") else None
    # Match the metadata from the end. A name can repeat a complete field, and
    # the reference can itself contain the cancellation reason.
    boundary = len(header)
    for label, content in (("Referenz", reference), ("Stornogrund", reason)):
        if content:
            field = compact(f"{label} · {content}")
            start = header.rfind(field, 0, boundary)
            if start >= 0:
                blocks.append((start, start + len(field)))
                boundary = start
    return blocks


def _check_contacts(header: str, document: ET.Element, lines: list[tuple[str, int, int]]) -> None:
    contacts = _visible_contacts(document)
    if contacts:
        suffix = compact("".join(contacts))
        if not header.endswith(suffix):
            raise ValueError("Inconsistent visible invoice data")
        offset = len(header) - len(suffix)
        for contact in contacts:
            label = (
                "Kontakt · Aussteller"
                if contact.startswith("Kontakt · Aussteller")
                else "Kontakt · Empfänger"
            )
            # A reference or address can contain the same text as a contact block.
            if not any(
                first == offset and compact(line) == compact(label) for line, first, _ in lines
            ):
                raise ValueError("Inconsistent visible invoice data")
            offset += len(compact(contact))
    blocks = _header_blocks(header, document)
    for label in ("Kontakt · Aussteller", "Kontakt · Empfänger"):
        marker = compact(label)
        start = header.find(marker)
        while start >= 0:
            if not any(start >= left and start + len(marker) <= right for left, right in blocks):
                raise ValueError("Inconsistent visible invoice data")
            start = header.find(marker, start + len(marker))


def _check_tax_lines(
    lines: list[tuple[str, int, int]],
    visible: str,
    table: str,
    document: ET.Element,
    start: int,
    bank_block: tuple[int, int] | None,
) -> None:
    table = compact(table)
    if not visible.startswith(table, start):
        raise ValueError("Inconsistent visible invoice data")
    end = start + len(table)
    header_blocks = _header_blocks(visible[:start], document)
    annex = visible.find("Anlagenverzeichnis", bank_block[1] if bank_block else end)
    if annex < 0 or document.find(".//{*}AdditionalReferencedDocument") is None:
        annex = len(visible)
    identifiers = []
    for line, first, last in lines:
        # Position descriptions can themselves contain text shaped like a tax line.
        if not (last <= start or first >= end) or first >= annex:
            continue
        # A wrapped line may look like a tax ID inside a complete, XML-backed header field.
        if last <= start and any(first >= left and last <= right for left, right in header_blocks):
            continue
        # A bank name can wrap onto a line that resembles a tax identifier.
        if bank_block and first >= bank_block[0] and last <= bank_block[1]:
            continue
        line = normalize("NFKC", line.replace("\u200b", "").replace("\xad", "")).strip()
        label, separator, value = line.partition("·")
        if separator and label.strip() in {"Steuernummer", "USt-IdNr."}:
            identifiers.append(f"{label.strip()} · {value.strip()}")
    expected = [normalize("NFKC", value) for value in _visible_tax_identifiers(document)]
    if sorted(identifiers) != sorted(expected):
        raise ValueError("Inconsistent visible invoice data")


def _payment_start(visible: str, start: int) -> int:
    # Only the totals block follows the XML-backed table. Searching for the
    # expected payment text anywhere could match a bank name or an attachment.
    total = visible.find("Gesamtbetrag", start)
    end = visible.find("€", total)
    if total < 0 or end < 0:
        raise ValueError("Inconsistent visible invoice data")
    offset = end + 1
    exemption = compact("Gemäß § 19 UStG wird keine Umsatzsteuer berechnet.")
    return offset + len(exemption) if visible.startswith(exemption, offset) else offset


def _check_payment(
    visible: str, document: ET.Element, start: int, bank_name: str | None
) -> tuple[int, int] | None:
    offset = _payment_start(visible, start)
    tax_labels = ("Steuernummer·", "USt-IdNr.·")
    if document.findtext("./{*}ExchangedDocument/{*}TypeCode") == "381":
        notice = compact(
            "Die angegebenen Beträge vermindern die Forderung aus der Originalrechnung. "
            "Es ist keine Zahlung erforderlich."
        )
        if (
            compact("Belegart · Stornorechnung (381)") not in visible[:start]
            or not visible.startswith(notice, offset)
            or not visible.startswith(tax_labels, offset + len(notice))
        ):
            raise ValueError("Inconsistent visible invoice data")
        return None
    settlement = document.find(
        "./{*}SupplyChainTradeTransaction/{*}ApplicableHeaderTradeSettlement"
    )
    if settlement is None:
        raise ValueError("Missing payment details")
    iban = settlement.findtext(
        "./{*}SpecifiedTradeSettlementPaymentMeans/{*}PayeePartyCreditorFinancialAccount/{*}IBANID"
    )
    bic = settlement.findtext(
        "./{*}SpecifiedTradeSettlementPaymentMeans/{*}PayeeSpecifiedCreditorFinancialInstitution/{*}BICID"
    )
    due = settlement.findtext(
        "./{*}SpecifiedTradePaymentTerms/{*}DueDateDateTime/{*}DateTimeString"
    )
    if not due or len(due) != 8 or ((bic or bank_name) and not iban):
        raise ValueError("Missing payment details")
    date = f"{due[6:8]}.{due[4:6]}.{due[:4]}"
    terms = compact(f"Zahlbar bis {date}.")
    if not iban:
        # The standalone reference document ends with the full XML terms.
        description = settlement.findtext("./{*}SpecifiedTradePaymentTerms/{*}Description")
        if description and visible[offset:] == compact(f"{description.rstrip('.')} bis {date}."):
            return None
    prefix = terms + (compact(f"IBAN · {iban}") if iban else "")
    bank = compact(f"Bank · {bank_name}") if bank_name else ""
    payment = prefix + bank + (compact(f"BIC · {bic}") if bic else "")
    # Check the transition to the tax line too. An 8-character BIC can be
    # a prefix of a different 11-character BIC.
    if not visible.startswith(payment, offset) or not visible.startswith(
        tax_labels, offset + len(payment)
    ):
        raise ValueError("Inconsistent visible invoice data")
    left = offset + len(prefix)
    return (left, left + len(bank)) if bank else None


def check_hybrid(pdf: bytes, xml: bytes, *, bank_name: str | None = None) -> None:
    reader = PdfReader(BytesIO(pdf))
    if dict(reader.attachments) != {"factur-x.xml": [xml]}:
        raise ValueError("Unexpected embedded file")
    metadata = reader.root_object["/Metadata"].get_object()
    if not isinstance(metadata, StreamObject):
        raise ValueError("Missing XMP stream")
    xmp = metadata.get_data()
    if b"factur-x.xml" not in xmp or b"EN 16931" not in xmp:
        raise ValueError("Invalid Factur-X metadata")
    if check_xml(xml):
        raise ValueError("Invalid EN 16931 document")
    document = ET.fromstring(xml)
    pages = []
    for index, page in enumerate(reader.pages, start=1):
        text = page.extract_text().replace("\u200b", "").replace("\xad", "").rstrip()
        footer = f"\nSeite {index} von {len(reader.pages)}"
        if not text.endswith(footer):
            raise ValueError("Inconsistent page numbering")
        pages.append(text[: -len(footer)])
    if not pages:
        raise ValueError("Missing pages")
    header = "LeistungMengeEinzelpreisNetto"
    table = header + _visible_lines(document)
    expected = compact(table)
    texts = [compact(page) for page in pages]
    continuations = [
        text[len(header) :]
        if next((compact(line) for line in page.splitlines() if compact(line)), "") == header
        else text
        for page, text in zip(pages, texts, strict=True)
    ]
    visible = ""
    lines = []
    table_start = None
    for index, page in enumerate(pages):
        text = texts[index]
        # A table can start on a later page when the first row is tall.
        page_lines = page.splitlines()
        skip = len(text) - len(continuations[index]) if table_start is not None else 0
        offset = 0
        for line in page_lines:
            length = len(compact(line))
            if offset + length > skip:
                # A wrapped reference can occupy a whole line with a table heading.
                # Require the XML rows, including continuations on later pages.
                if (
                    table_start is None
                    and compact(line) == header
                    and (text[offset:] + "".join(continuations[index + 1 :])).startswith(expected)
                ):
                    try:
                        _check_contacts(visible + text[:offset], document, lines)
                    except ValueError:
                        pass
                    else:
                        table_start = len(visible) + offset
                lines.append(
                    (
                        line,
                        len(visible) + max(0, offset - skip),
                        len(visible) + offset + length - skip,
                    )
                )
            offset += length
        visible += text[skip:]
    required = ["ExchangedDocument/{*}ID", "SellerTradeParty/{*}Name", "BuyerTradeParty/{*}Name"]
    labels = [document.findtext(".//{*}" + field) for field in required]
    labels.append(table)
    if table_start is None:
        raise ValueError("Inconsistent visible invoice data")
    _check_contacts(visible[:table_start], document, lines)
    bank_block = _check_payment(visible, document, table_start + len(expected), bank_name)
    _check_tax_lines(lines, visible, table, document, table_start, bank_block)
    groups = document.findall(".//{*}ApplicableHeaderTradeSettlement/{*}ApplicableTradeTax")
    if not groups:
        raise ValueError("Missing tax groups")
    for group in groups:
        rate = group.findtext("{*}RateApplicablePercent")
        basis = group.findtext("{*}BasisAmount")
        tax = group.findtext("{*}CalculatedAmount")
        if rate is None or basis is None or tax is None:
            raise ValueError("Missing tax group values")
        if len(groups) > 1:
            labels.append(f"Bemessungsgrundlage {_rate(rate)} % · {_amount(basis)} €")
        else:
            labels.append(f"Zwischensumme netto · {_amount(basis)} €")
        labels.append(f"Umsatzsteuer {_rate(rate)} % · {_amount(tax)} €")
    for tag in ("TaxBasisTotalAmount", "TaxTotalAmount", "GrandTotalAmount"):
        amount = document.findtext(
            ".//{*}SpecifiedTradeSettlementHeaderMonetarySummation/{*}" + tag
        )
        if not amount:
            raise ValueError("Missing total")
        labels.append(_amount(amount) + "€")
    if any(not text or compact(text) not in visible for text in labels):
        raise ValueError("Inconsistent visible invoice data")


def check_pdfa(pdf: bytes) -> None:
    with _pdf_slots, TemporaryDirectory() as work:
        path = Path(work) / "document.pdf"
        path.write_bytes(pdf)
        report = subprocess.run(
            ["verapdf", "--format", "text", "-f", "3b", str(path)],
            check=False,
            capture_output=True,
            timeout=90,
        )
        if report.stdout.strip().startswith(b"FAIL "):
            raise ValueError("Not PDF/A-3b")
        if report.returncode or not report.stdout.strip().startswith(b"PASS "):
            raise OSError("PDF/A validator unavailable")


def assemble(source: bytes, xml: bytes, *, bank_name: str | None = None) -> bytes:
    result = generate(source, xml)
    check_hybrid(result, xml, bank_name=bank_name)
    return result
