"""Write the original documents and accounting data to a ZIP archive."""

import csv
import re
from decimal import Decimal
from hashlib import sha256
from io import TextIOWrapper
from tempfile import TemporaryFile
from typing import BinaryIO
from uuid import UUID
from xml.etree import ElementTree as ET
from zipfile import ZIP_DEFLATED, ZipFile

from invoices.export_contracts import NUMBER_PATTERN, ExportEntry, ExportManifest, ExportSummary

_NUMBER = re.compile(NUMBER_PATTERN)
_FORMULA = re.compile(r"^[\s\ufeff]*[=+@-]")
_DECIMAL = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)")
_NS = {
    "rsm": "urn:un:unece:uncefact:data:standard:CrossIndustryInvoice:100",
    "ram": "urn:un:unece:uncefact:data:standard:ReusableAggregateBusinessInformationEntity:100",
    "udt": "urn:un:unece:uncefact:data:standard:UnqualifiedDataType:100",
}
_TRANSACTION = "rsm:SupplyChainTradeTransaction"
_AGREEMENT = f"{_TRANSACTION}/ram:ApplicableHeaderTradeAgreement"
_SETTLEMENT = f"{_TRANSACTION}/ram:ApplicableHeaderTradeSettlement"
_HEADERS = (
    "Belegnummer",
    "Belegart",
    "Ausstellungsdatum",
    "Leistungsbeginn",
    "Leistungsende",
    "Empfänger",
    "Externe Referenz",
    "Bezugsbeleg",
    "Netto",
    "Steuersatz (%)",
    "Steuer",
    "Brutto",
    "PDF-Pfad",
)


def _text_cell(value: str | None) -> str:
    if value is None:
        return ""
    # Spreadsheet applications may interpret text after leading whitespace as a formula.
    if value.startswith(("\t", "\r", "\n")) or _FORMULA.match(value):
        return "'" + value
    return value


def _euros(cents: int) -> str:
    amount = abs(cents)
    sign = "-" if cents < 0 else ""
    return f"{sign}{amount // 100},{amount % 100:02d}"


def check_export_values(document: ET.Element, entry: ExportEntry) -> None:
    """Compare a safely parsed original with the values used in the accounting export."""
    mismatch = "Export values do not match the original document"

    def value(path: str, root: ET.Element = document) -> str | None:
        nodes = root.findall(path, _NS)
        if len(nodes) > 1:
            raise ValueError(mismatch)
        return (nodes[0].text or "") if nodes else None

    def decimal_value(path: str, expected: Decimal, root: ET.Element = document) -> None:
        text = value(path, root)
        if text is None or _DECIMAL.fullmatch(text) is None or Decimal(text) != expected:
            raise ValueError(mismatch)

    def amount_value(path: str, cents: int, root: ET.Element = document) -> None:
        decimal_value(path, Decimal(f"{cents // 100}.{cents % 100:02d}"), root)

    def check_rate(node: ET.Element, rate: str) -> None:
        if value("ram:TypeCode", node) != "VAT" or value("ram:CategoryCode", node) != (
            "E" if rate == "0" else "S"
        ):
            raise ValueError(mismatch)
        decimal_value("ram:RateApplicablePercent", Decimal(rate), node)

    info = entry.info
    totals = entry.totals
    sign = -1 if info.original_id is not None else 1
    net, tax, gross = (
        sign * amount for amount in (info.net_cents, info.tax_cents, info.gross_cents)
    )
    if (
        document.tag != f"{{{_NS['rsm']}}}CrossIndustryInvoice"
        or net <= 0
        or tax < 0
        or gross != net + tax
        or (totals.tax_rate_percent == 0 and tax != 0)
        or (net, tax, gross) != (totals.net_cents, totals.tax_cents, totals.gross_cents)
    ):
        raise ValueError(mismatch)

    amounts = f"{_SETTLEMENT}/ram:SpecifiedTradeSettlementHeaderMonetarySummation"
    for path, cents in (
        (f"{amounts}/ram:LineTotalAmount", net),
        (f"{amounts}/ram:TaxBasisTotalAmount", net),
        (f"{amounts}/ram:TaxTotalAmount", tax),
        (f"{amounts}/ram:GrandTotalAmount", gross),
        (f"{amounts}/ram:DuePayableAmount", gross),
    ):
        amount_value(path, cents)

    groups = document.findall(f"{_SETTLEMENT}/ram:ApplicableTradeTax", _NS)
    if len(groups) != len(totals.groups):
        raise ValueError(mismatch)
    for node, group in zip(groups, totals.groups, strict=True):
        check_rate(node, group.rate_percent)
        amount_value("ram:BasisAmount", group.net_cents, node)
        amount_value("ram:CalculatedAmount", group.tax_cents, node)

    # Equal header totals can hide a swap of rates between equally priced lines.
    lines = document.findall(f"{_TRANSACTION}/ram:IncludedSupplyChainTradeLineItem", _NS)
    if len(lines) != len(totals.line_net_cents):
        raise ValueError(mismatch)
    discounts = entry.discount_rates or (None,) * len(lines)
    for line, rate, cents, percent, discount in zip(
        lines, totals.rates, totals.line_net_cents, discounts, totals.discounts, strict=True
    ):
        settlement = "ram:SpecifiedLineTradeSettlement"
        taxes = line.findall(f"{settlement}/ram:ApplicableTradeTax", _NS)
        if len(taxes) != 1:
            raise ValueError(mismatch)
        check_rate(taxes[0], rate)
        allowances = line.findall(f"{settlement}/ram:SpecifiedTradeAllowanceCharge", _NS)
        if len(allowances) != int(discount > 0) or (percent is None) != (discount == 0):
            raise ValueError(mismatch)
        if percent is not None:
            allowance = allowances[0]
            if value("ram:ChargeIndicator/udt:Indicator", allowance) != "false":
                raise ValueError(mismatch)
            decimal_value("ram:CalculationPercent", Decimal(percent), allowance)
            amount_value("ram:BasisAmount", cents + discount, allowance)
            amount_value("ram:ActualAmount", discount, allowance)
        amount_value(
            f"{settlement}/ram:SpecifiedTradeSettlementLineMonetarySummation/ram:LineTotalAmount",
            cents,
            line,
        )
    if (
        value(f"{_SETTLEMENT}/ram:InvoiceCurrencyCode") != "EUR"
        or value(f"{_AGREEMENT}/ram:BuyerTradeParty/ram:Name") != entry.customer
        or value(f"{_AGREEMENT}/ram:BuyerReference") != info.reference
        or value(f"{_SETTLEMENT}/ram:BillingSpecifiedPeriod/ram:StartDateTime/udt:DateTimeString")
        != entry.service_start.isoformat().replace("-", "")
        or value(f"{_SETTLEMENT}/ram:BillingSpecifiedPeriod/ram:EndDateTime/udt:DateTimeString")
        != entry.service_end.isoformat().replace("-", "")
    ):
        raise ValueError(mismatch)

    references = document.findall(f"{_SETTLEMENT}/ram:InvoiceReferencedDocument", _NS)
    if info.original_id is not None:
        if (
            not entry.related_number
            or len(references) != 1
            or (
                value(f"{_SETTLEMENT}/ram:InvoiceReferencedDocument/ram:IssuerAssignedID")
                != entry.related_number
            )
        ):
            raise ValueError(mismatch)
    elif references:
        # Replacement links exist in the export record but are absent from the CII document.
        raise ValueError(mismatch)


class AccountingZip:
    """Stream originals into a ZIP while keeping the CSV in a temporary file."""

    def __init__(self, output: BinaryIO) -> None:
        self._closed = False
        self._files: dict[str, str] = {}
        self._xml_count = 0
        self._count = 0
        self._zip = ZipFile(output, mode="w", compression=ZIP_DEFLATED)
        try:
            self._csv_file = TemporaryFile(mode="w+b")
            self._csv_text = TextIOWrapper(self._csv_file, encoding="utf-8-sig", newline="")
            self._csv = csv.writer(self._csv_text, delimiter=";", lineterminator="\r\n")
            self._csv.writerow(_HEADERS)
        except Exception:
            self._zip.close()
            if hasattr(self, "_csv_file"):
                self._csv_file.close()
            raise

    def _ensure_open(self) -> None:
        if self._closed:
            raise ValueError("The accounting archive is closed")

    def _write(self, path: str, content: bytes) -> None:
        if path in self._files:
            raise ValueError("Duplicate accounting archive member")
        self._zip.writestr(path, content)
        self._files[path] = sha256(content).hexdigest()

    def add(self, entry: ExportEntry, pdf: bytes, xml: bytes | None) -> None:
        self._ensure_open()
        try:
            info = entry.info
            if _NUMBER.fullmatch(info.number) is None:
                raise ValueError("Invalid invoice number for accounting archive")
            if info.original_id is not None:
                document_type = "Storno"
            elif info.replaces_invoice_id is not None:
                document_type = "Neuausstellung"
            else:
                document_type = "Rechnung"
            if document_type != "Rechnung" and not entry.related_number:
                raise ValueError("Missing related invoice number")

            pdf_path = f"Rechnungen/{info.number}.pdf"
            self._write(pdf_path, pdf)
            if xml is not None:
                self._write(f"XML/{info.number}.xml", xml)
                self._xml_count += 1
            sign = -1 if info.original_id is not None else 1
            for group in entry.totals.groups:
                self._csv.writerow(
                    (
                        info.number,
                        document_type,
                        info.issue_date.strftime("%d.%m.%Y"),
                        entry.service_start.strftime("%d.%m.%Y"),
                        entry.service_end.strftime("%d.%m.%Y"),
                        _text_cell(entry.customer),
                        _text_cell(info.reference),
                        _text_cell(entry.related_number),
                        _euros(sign * group.net_cents),
                        group.rate_percent.replace(".", ","),
                        _euros(sign * group.tax_cents),
                        _euros(sign * (group.net_cents + group.tax_cents)),
                        pdf_path,
                    )
                )
            self._count += 1
        except Exception:
            self.close()
            raise

    def finish(self, issuer_id: UUID, summary: ExportSummary, include_xml: bool) -> None:
        self._ensure_open()
        try:
            if self._xml_count != (self._count if include_xml else 0):
                raise ValueError("Accounting archive XML option does not match its members")
            self._csv_text.flush()
            self._csv_file.seek(0)
            digest = sha256()
            path = "Rechnungsuebersicht.csv"
            with self._zip.open(path, mode="w", force_zip64=True) as member:
                while chunk := self._csv_file.read(64 * 1024):
                    member.write(chunk)
                    digest.update(chunk)
            self._files[path] = digest.hexdigest()
            manifest = ExportManifest(
                schema_version="1",
                issuer_id=issuer_id,
                summary=summary,
                include_xml=include_xml,
                files=self._files,
            )
            self._zip.writestr("manifest.json", manifest.model_dump_json(indent=2).encode("utf-8"))
        finally:
            self.close()

    def close(self) -> None:
        """Release temporary resources without closing the caller's output."""
        if self._closed:
            return
        self._closed = True
        try:
            self._zip.close()
        finally:
            self._csv_text.close()
