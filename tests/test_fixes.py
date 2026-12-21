"""Regression tests for the offline proof and installer cleanup."""

import os
import runpy
import shutil
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import cast

import pytest
import typst

from invoices.documents.validation import assemble, check_hybrid, embedded_xml

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def proof_build(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Callable[[], bytes]:
    examples = tmp_path / "examples"
    examples.mkdir()
    for name in ("reference.typ", "reference.xml"):
        shutil.copyfile(ROOT / "examples" / name, examples / name)
    namespace = runpy.run_path(str(ROOT / "tools/proof.py"))
    build = namespace["build"]
    monkeypatch.setitem(build.__globals__, "ROOT", tmp_path)
    return cast(Callable[[], bytes], build)


def test_installer_raeumt_nach_curl_fehler_auf(tmp_path: Path) -> None:
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    binaries = tmp_path / "bin"
    binaries.mkdir()
    marker = tmp_path / "curl-called"
    curl = binaries / "curl"
    curl.write_text('#!/bin/sh\nprintf invoked > "$CURL_MARKER"\nexit 22\n')
    curl.chmod(0o700)
    env = os.environ | {
        "PATH": f"{binaries}{os.pathsep}{os.defpath}",
        "TMPDIR": str(scratch),
        "CURL_MARKER": str(marker),
    }

    result = subprocess.run(
        ["bash", str(ROOT / "tools/install-verapdf.sh"), str(tmp_path / "install")],
        env=env,
        capture_output=True,
        timeout=15,
        check=False,
    )

    assert result.returncode == 22
    assert marker.read_text() == "invoked"
    assert list(scratch.iterdir()) == []
    assert not (tmp_path / "install").exists()


def test_referenzbeleg_laesst_sich_lokal_pruefen(proof_build: Callable[[], bytes]) -> None:
    xml = (ROOT / "examples/reference.xml").read_bytes()
    source = (ROOT / "examples/reference.typ").read_bytes()
    pdf = typst.compile(source, pdf_standards=["a-3b"], ignore_system_fonts=True)
    hybrid = assemble(pdf, xml)
    check_hybrid(hybrid, xml)
    assert embedded_xml(hybrid) == xml
    assert embedded_xml(proof_build()) == xml


@pytest.mark.parametrize("description", [b"Beratung", b"Software", b"entwicklung"])
def test_proof_erkennt_abweichenden_sichtbaren_positionstext(
    proof_build: Callable[[], bytes], tmp_path: Path, description: bytes
) -> None:
    path = tmp_path / "examples/reference.xml"
    xml = path.read_bytes()
    changed = xml.replace(
        b"<ram:Name>Softwareentwicklung</ram:Name>", b"<ram:Name>" + description + b"</ram:Name>"
    )
    assert changed != xml
    path.write_bytes(changed)

    with pytest.raises(ValueError, match="Inconsistent visible invoice data"):
        proof_build()


def _tax_reference(visible: tuple[str, ...], registrations: tuple[tuple[str, str], ...]) -> bytes:
    source = (ROOT / "examples/reference.typ").read_text()
    xml = (ROOT / "examples/reference.xml").read_bytes()
    line_break = " \\" + "\n"
    source = source.replace("Steuernummer · 22/123/45678", line_break.join(visible))
    old = b'<ram:SpecifiedTaxRegistration><ram:ID schemeID="FC">22/123/45678</ram:ID></ram:SpecifiedTaxRegistration>'
    new = "".join(
        f'<ram:SpecifiedTaxRegistration><ram:ID schemeID="{scheme}">{value}</ram:ID></ram:SpecifiedTaxRegistration>'
        for scheme, value in registrations
    ).encode()
    assert old in xml
    xml = xml.replace(old, new)
    pdf = typst.compile(source.encode(), pdf_standards=["a-3b"], ignore_system_fonts=True)
    return assemble(pdf, xml)


@pytest.mark.parametrize(
    ("visible", "registrations"),
    [
        ((), (("FC", "1234567890"),)),
        (("Steuernummer · 123456789012",), (("FC", "1234567890"),)),
        (("Steuernummer · 1234567890",), (("FC", "123456789012"),)),
        (("Steuernummer · 1234567890", "USt-IdNr. · DE123456788"), (("FC", "1234567890"),)),
        (("Steuernummer · 1234567890",), (("FC", "1234567890"), ("VA", "DE123456788"))),
        (("USt-IdNr. · DE123456788",), (("FC", "1234567890"),)),
        (("Steuernummer · 1234567890", "Steuernummer · 1234567890"), (("FC", "1234567890"),)),
        (("USt-IdNr. · DE987654321",), (("VA", "DE123456788"),)),
    ],
)
def test_steuerkennungen_muessen_vollstaendig_und_beidseitig_uebereinstimmen(
    visible: tuple[str, ...], registrations: tuple[tuple[str, str], ...]
) -> None:
    with pytest.raises(ValueError, match="Inconsistent visible invoice data"):
        _tax_reference(visible, registrations)


def test_lange_steuerkennung_mit_leerzeichen_und_zweite_kennung() -> None:
    pdf = _tax_reference(
        ("Steuernummer · 12 / 345 / 6789012", "USt-IdNr. · DE123456788"),
        (("FC", "12 / 345 / 6789012"), ("VA", "DE123456788")),
    )
    assert embedded_xml(pdf)


@pytest.mark.parametrize("name", ["Beispielstudio GmbH", "Musterfirma GmbH"])
@pytest.mark.parametrize("anzahl", [0, 1, 2])
def test_gleichlautender_name_ersetzt_keine_steuerzeile(name: str, anzahl: int) -> None:
    source = (ROOT / "examples/reference.typ").read_text()
    xml = (ROOT / "examples/reference.xml").read_bytes()
    label = "Steuernummer · 22/123/45678"
    source = source.replace(label, (" \\" + "\n").join([label] * anzahl))
    source = source.replace(name, label)
    xml = xml.replace(name.encode(), label.encode())
    pdf = typst.compile(source.encode(), pdf_standards=["a-3b"], ignore_system_fonts=True)
    if anzahl == 1:
        assert embedded_xml(assemble(pdf, xml)) == xml
    else:
        with pytest.raises(ValueError, match="Inconsistent visible invoice data"):
            assemble(pdf, xml)


@pytest.mark.parametrize("ausstellerkennung", [False, True])
def test_steuerangaben_im_positionstext_sind_keine_ausstellerkennungen(
    ausstellerkennung: bool,
) -> None:
    source = (ROOT / "examples/reference.typ").read_text()
    xml = (ROOT / "examples/reference.xml").read_bytes()
    details = "Steuernummer · 22/123/45678\nUSt-IdNr. · DE987654321\nGesamtbetrag 1 €"
    line_break = " \\" + "\n"
    if not ausstellerkennung:
        source = source.replace("Steuernummer · 22/123/45678", "Steuerangaben fehlen")
    source = source.replace(
        "[Softwareentwicklung]",
        "[Softwareentwicklung" + line_break + line_break.join(details.splitlines()) + "]",
    )
    xml = xml.replace(
        b"<ram:Name>Softwareentwicklung</ram:Name>",
        b"<ram:Name>Softwareentwicklung</ram:Name><ram:Description>"
        + details.encode()
        + b"</ram:Description>",
    )
    pdf = typst.compile(source.encode(), pdf_standards=["a-3b"], ignore_system_fonts=True)
    if not ausstellerkennung:
        with pytest.raises(ValueError, match="Inconsistent visible invoice data"):
            assemble(pdf, xml)
        return
    assert embedded_xml(assemble(pdf, xml)) == xml


@pytest.mark.parametrize(
    "output,code,error",
    [
        (b"PASS document", 0, None),
        (b"FAIL document", 1, ValueError),
        (b"", 1, OSError),
        (b"unknown", 0, OSError),
    ],
)
def test_validator_erkennt_ausfall_und_ungueltigen_beleg(monkeypatch, output, code, error):
    from unittest.mock import Mock

    from invoices.documents.validation import check_pdfa

    runner = Mock(return_value=subprocess.CompletedProcess(["verapdf"], code, stdout=output))
    monkeypatch.setattr(subprocess, "run", runner)
    if error:
        with pytest.raises(error):
            check_pdfa(b"sample")
    else:
        check_pdfa(b"sample")
    assert not Path(runner.call_args.args[0][-1]).exists()
