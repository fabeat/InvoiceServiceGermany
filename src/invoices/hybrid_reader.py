"""Private, bounded parser process for a batch of archived hybrid originals."""

import socket
import subprocess
import sys
from contextlib import ExitStack
from dataclasses import dataclass
from datetime import date
from xml.etree import ElementTree as ET

from invoices.document_check import _check_pdf, _safe_xml, parser_warnings


def _parse(pdf: bytes) -> bytes:
    warnings = parser_warnings()
    xml = _check_pdf(pdf, preview=False, schema_only=True)
    if not xml or warnings.seen:
        raise ValueError("Invalid hybrid document")
    return xml


def _receive(stream: socket.socket, size: int) -> bytes:
    body = bytearray()
    while len(body) < size:
        chunk = stream.recv(min(size - len(body), 256 * 1024))
        if not chunk:
            raise ConnectionError("Parser disconnected")
        body.extend(chunk)
    return bytes(body)


def _serve(stream: socket.socket) -> None:
    while True:
        try:
            size = int.from_bytes(_receive(stream, 4))
            pdf = _receive(stream, size)
        except ConnectionError:
            return
        try:
            xml = _parse(pdf)
        except Exception:
            xml = b""
        stream.sendall(len(xml).to_bytes(4))
        stream.sendall(xml)


@dataclass(frozen=True, repr=False)
class HybridDocument:
    pdf: bytes
    xml: bytes
    root: ET.Element


class HybridReader(ExitStack):
    """Reuse an isolated parser within one run. Never log document diagnostics."""

    _stream: socket.socket | None = None

    def _start(self) -> socket.socket:
        parent, child = socket.socketpair()
        self.enter_context(parent)
        parent.settimeout(30)
        with child:
            process = self.enter_context(
                subprocess.Popen(
                    [sys.executable, "-I", "-m", "invoices.hybrid_reader"],
                    stdin=child.fileno(),
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    env={},
                )
            )
            self.callback(process.kill)
        return parent

    def read(
        self, pdf: bytes, number: str, issued: date, credit: bool, seller_id: str
    ) -> HybridDocument:
        try:
            if self._stream is None:
                self._stream = self._start()
            self._stream.sendall(len(pdf).to_bytes(4))
            self._stream.sendall(pdf)
            size = int.from_bytes(_receive(self._stream, 4))
            xml = _receive(self._stream, size)
        except OSError:
            self.close()
            self._stream = None
            raise
        if not xml:
            raise ValueError("Invalid archived PDF")
        root = _safe_xml(xml)
        header = root.find("{*}ExchangedDocument")
        # Invoice numbers are unique only within one issuer.
        sellers = root.findall(
            "{*}SupplyChainTradeTransaction/{*}ApplicableHeaderTradeAgreement/{*}SellerTradeParty/{*}ID"
        )
        if (
            len(sellers) != 1
            or sellers[0].text != seller_id
            or header is None
            or header.findtext("{*}ID") != number
            or header.findtext("{*}IssueDateTime/{*}DateTimeString") != issued.strftime("%Y%m%d")
            or header.findtext("{*}TypeCode") != ("381" if credit else "380")
        ):
            raise ValueError("Document does not match stored identity")
        return HybridDocument(pdf, xml, root)


if __name__ == "__main__":
    with socket.socket(fileno=0) as channel:
        _serve(channel)
