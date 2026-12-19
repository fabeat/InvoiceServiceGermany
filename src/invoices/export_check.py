"""Verify an accounting download in place without extracting any ZIP member."""

import re
from hashlib import sha256
from typing import IO
from zipfile import BadZipFile, ZipFile
from zlib import error as ZlibError

from invoices.export_contracts import NUMBER_PATTERN, ExportManifest


def check_export(stream: IO[bytes], period: str, include_xml: bool) -> None:
    try:
        with ZipFile(stream) as archive:
            manifest = ExportManifest.model_validate_json(archive.read("manifest.json"))
            summary = manifest.summary
            if summary.period != period or manifest.include_xml != include_xml:
                raise ValueError("Unexpected accounting export options")
            paths = archive.namelist()
            if len(set(paths)) != len(paths) or set(paths) != {*manifest.files, "manifest.json"}:
                raise ValueError("Unexpected accounting export members")
            numbers = {
                match[1]
                for path in paths
                if (match := re.fullmatch(rf"Rechnungen/({NUMBER_PATTERN})\.pdf", path))
            }
            expected = {"Rechnungsuebersicht.csv", *(f"Rechnungen/{n}.pdf" for n in numbers)}
            if include_xml:
                expected.update(f"XML/{n}.xml" for n in numbers)
            if (
                set(manifest.files) != expected
                or len(numbers) != summary.invoice_count + summary.cancellation_count
            ):
                raise ValueError("Incomplete accounting export")
            for path, digest in manifest.files.items():
                with archive.open(path) as member:
                    actual = sha256()
                    while chunk := member.read(256 * 1024):
                        actual.update(chunk)
                    if actual.hexdigest() != digest:
                        raise ValueError("Invalid accounting file digest")
    except (BadZipFile, KeyError, RuntimeError, ZlibError, EOFError) as error:
        raise ValueError("Invalid accounting archive") from error
