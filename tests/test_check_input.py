import hashlib
import json
import os
import sys
from pathlib import Path

import pytest

from invoices.cli import main
from invoices.contracts import MAX_BODY_BYTES


@pytest.fixture
def root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    directory = tmp_path.resolve() / "freigabe"
    directory.mkdir()
    monkeypatch.setenv("INVOICE_FILE_ROOT", str(directory))
    monkeypatch.delenv("INVOICE_KEY", raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)

    def forbidden(*args: object, **kwargs: object) -> None:
        pytest.fail("Die lokale Prüfung darf keine Dienste verwenden")

    monkeypatch.setattr("invoices.cli.engine_for", forbidden)
    monkeypatch.setattr("invoices.cli.database_url", forbidden)
    monkeypatch.setattr("invoices.cli.client.execute", forbidden)
    return directory


def run_check(monkeypatch: pytest.MonkeyPatch, path: Path, *, checksum_only: bool = False) -> None:
    flags = ["--checksum-only"] if checksum_only else []
    monkeypatch.setattr(sys, "argv", ["invoices", "check-input", *flags, "--", str(path)])
    main()


def assert_rejected(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    path: Path,
    *,
    checksum_only: bool = False,
) -> None:
    with pytest.raises(SystemExit) as exc:
        run_check(monkeypatch, path, checksum_only=checksum_only)
    assert exc.value.code == 2
    output = capsys.readouterr()
    assert output.out == ""
    assert output.err == "Dateiprüfung fehlgeschlagen. Bitte prüfen Sie Pfad und Eingabe.\n"


def test_json_relativ_und_absolut_aus_rohbytes_gehasht(
    root: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    data = '{ "name": "Müller", "details": {"email_to": "Beispiel"} }\n'.encode()
    source = root / "-beleg.json"
    source.write_bytes(data)
    for path in (Path(source.name), source):
        run_check(monkeypatch, path)
        output = capsys.readouterr()
        assert output.err == ""
        assert json.loads(output.out) == {"sha256": hashlib.sha256(data).hexdigest()}


def test_pruefsumme_erlaubt_binaerdateien_auch_oberhalb_der_json_grenze(
    root: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    data = b"\x00\xff\xfe" * (MAX_BODY_BYTES // 3 + 1)
    source = root / "anlage.bin"
    source.write_bytes(data)
    run_check(monkeypatch, source, checksum_only=True)
    output = capsys.readouterr()
    assert output.err == ""
    assert json.loads(output.out) == {"sha256": hashlib.sha256(data).hexdigest()}


@pytest.mark.parametrize(
    "data",
    [
        b'{"privat":"\xff"}',
        b'{"privat":',
        b"null",
        b"[]",
        b'"privater-inhalt"',
        b'{"email_to":null}',
        b'{"email_to":"privat@example.org"}',
        b'{"replaces_invoice_id":null}',
        b'{"replaces_invoice_id":"privat"}',
        b" " * MAX_BODY_BYTES + b"{}",
    ],
    ids=(
        "utf8",
        "syntax",
        "null",
        "liste",
        "text",
        "mail-null",
        "mail",
        "ersatz-null",
        "ersatz",
        "groesse",
    ),
)
def test_ungueltiges_json_ohne_vertrauliche_fehlerausgabe(
    root: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    data: bytes,
) -> None:
    source = root / "geheim-pfad.json"
    source.write_bytes(data)
    assert_rejected(monkeypatch, capsys, source)


def test_json_an_der_groessengrenze(
    root: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    data = b" " * (MAX_BODY_BYTES - 2) + b"{}"
    (root / "beleg.json").write_bytes(data)
    run_check(monkeypatch, Path("beleg.json"))
    output = capsys.readouterr()
    assert output.err == ""
    assert json.loads(output.out) == {"sha256": hashlib.sha256(data).hexdigest()}


@pytest.mark.parametrize("checksum_only", [False, True])
def test_pfade_und_links_verlassen_die_freigabe_nicht(
    root: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    checksum_only: bool,
) -> None:
    outside = root.parent / "geheim-pfad.json"
    outside.write_bytes(b'{"privat":"vertraulich"}')
    inner = root / "intern"
    inner.mkdir()
    (inner / "beleg.json").write_bytes(b"{}")
    (root / "dateilink").symlink_to(inner / "beleg.json")
    (root / "ordnerlink").symlink_to(inner, target_is_directory=True)
    os.link(outside, root / "hartlink")
    for path in (
        outside,
        Path("../geheim-pfad.json"),
        root / ".." / outside.name,
        Path("dateilink"),
        Path("ordnerlink/beleg.json"),
        Path("hartlink"),
        Path("fehlt.json"),
    ):
        assert_rejected(monkeypatch, capsys, path, checksum_only=checksum_only)


@pytest.mark.parametrize("checksum_only", [False, True])
@pytest.mark.parametrize("ancestor_link", [False, True], ids=("root", "vorfahr"))
def test_konfigurierte_verzeichnisse_duerfen_keine_links_sein(
    root: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    checksum_only: bool,
    ancestor_link: bool,
) -> None:
    (root / "beleg.json").write_bytes(b"{}")
    link = root.parent / "geheim-link"
    if ancestor_link:
        link.symlink_to(root.parent, target_is_directory=True)
        configured = link / root.name
    else:
        link.symlink_to(root, target_is_directory=True)
        configured = link
    monkeypatch.setenv("INVOICE_FILE_ROOT", str(configured))
    assert_rejected(monkeypatch, capsys, Path("beleg.json"), checksum_only=checksum_only)
