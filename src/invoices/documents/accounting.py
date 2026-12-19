"""Write the original documents and accounting data to a ZIP archive."""

import csv
import re
from hashlib import sha256
from io import TextIOWrapper
from tempfile import TemporaryFile
from typing import BinaryIO
from uuid import UUID
from zipfile import ZIP_DEFLATED, ZipFile

from invoices.export_contracts import NUMBER_PATTERN, ExportEntry, ExportManifest, ExportSummary

_NUMBER = re.compile(NUMBER_PATTERN)
_FORMULA = re.compile(r"^[\s\ufeff]*[=+@-]")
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
                    _euros(info.net_cents),
                    entry.tax_rate,
                    _euros(info.tax_cents),
                    _euros(info.gross_cents),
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
