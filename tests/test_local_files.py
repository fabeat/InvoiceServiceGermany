import os
import stat
from pathlib import Path

import pytest

from invoices.local_files import new_output, open_input, read_input


@pytest.fixture
def file_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path.resolve() / "erlaubt"
    root.mkdir()
    monkeypatch.setenv("INVOICE_FILE_ROOT", str(root))
    return root


def test_relativ_und_absolut_werden_im_verzeichnis_gelesen(file_root: Path) -> None:
    subdir = file_root / "unterordner"
    subdir.mkdir()
    source = subdir / "beleg.json"
    source.write_bytes(b"synthetisch")
    assert read_input(Path("unterordner/beleg.json")) == b"synthetisch"
    assert read_input(source) == b"synthetisch"


def test_arbeitsverzeichnis_ist_standard(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("INVOICE_FILE_ROOT", raising=False)
    monkeypatch.chdir(tmp_path)
    (tmp_path / "eingabe.json").write_bytes(b"{}")
    assert read_input(Path("eingabe.json")) == b"{}"
    assert read_input(tmp_path.resolve() / "eingabe.json") == b"{}"


@pytest.mark.parametrize("verlinkung", ["root", "vorfahr"])
def test_verlinkte_konfiguration_ist_gesperrt(
    file_root: Path, monkeypatch: pytest.MonkeyPatch, verlinkung: str
) -> None:
    actual = file_root / "real" / "wurzel"
    actual.mkdir(parents=True)
    (actual / "eingabe.json").write_bytes(b"synthetisch")
    link = file_root / "verweis"
    if verlinkung == "root":
        link.symlink_to(actual, target_is_directory=True)
        configured = link
    else:
        link.symlink_to(actual.parent, target_is_directory=True)
        configured = link / "wurzel"
    monkeypatch.setenv("INVOICE_FILE_ROOT", str(configured))
    for path in (Path("eingabe.json"), configured / "eingabe.json"):
        with pytest.raises(OSError):
            read_input(path)
    for path in (Path("ausgabe.pdf"), configured / "ausgabe.pdf"):
        with pytest.raises(OSError):
            with new_output(path) as stream:
                stream.write(b"synthetisch")
    assert sorted(p.name for p in actual.iterdir()) == ["eingabe.json"]


def test_konfigurationswechsel_und_elternpfad(
    file_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    other = file_root.parent / "anderes"
    other.mkdir()
    (file_root / "eingabe.json").write_bytes(b"erstes")
    (other / "eingabe.json").write_bytes(b"zweites")
    assert read_input(Path("eingabe.json")) == b"erstes"
    monkeypatch.setenv("INVOICE_FILE_ROOT", str(other))
    assert read_input(Path("eingabe.json")) == b"zweites"
    with pytest.raises(OSError):
        read_input(file_root / "eingabe.json")
    with new_output(other / "ausgabe.pdf") as stream:
        stream.write(b"synthetisch")
    assert (other / "ausgabe.pdf").read_bytes() == b"synthetisch"
    monkeypatch.setenv("INVOICE_FILE_ROOT", str(other / ".." / "erlaubt"))
    with pytest.raises(OSError):
        read_input(Path("eingabe.json"))
    with pytest.raises(OSError):
        with new_output(Path("gesperrt.pdf")):
            pytest.fail("Elternpfad geöffnet")
    assert not (file_root / "gesperrt.pdf").exists()


def test_relative_konfiguration_und_fehlendes_verzeichnis_sind_verboten(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("INVOICE_FILE_ROOT", "relativ")
    with pytest.raises(OSError):
        read_input(Path("eingabe.json"))
    monkeypatch.setenv("INVOICE_FILE_ROOT", str(tmp_path / "fehlt"))
    with pytest.raises(OSError):
        read_input(Path("eingabe.json"))


def test_ausbruch_und_links_sind_verboten(file_root: Path) -> None:
    outside = file_root.parent / "privat.json"
    outside.write_bytes(b"vertraulich")
    (file_root / "datei.json").symlink_to(outside)
    (file_root / "ordner").symlink_to(file_root.parent, target_is_directory=True)
    os.link(outside, file_root / "hartlink.json")
    paths = (
        outside,
        Path("../privat.json"),
        file_root / ".." / "privat.json",
        Path("datei.json"),
        Path("ordner/privat.json"),
        Path("hartlink.json"),
        Path("."),
    )
    for path in paths:
        with pytest.raises(OSError):
            read_input(path)
    assert outside.read_bytes() == b"vertraulich"


def test_nur_regulaere_dateien_werden_geoeffnet(file_root: Path) -> None:
    os.mkfifo(file_root / "fifo")
    for path in (Path("fifo"), Path(".")):
        with pytest.raises(OSError):
            with open_input(path):
                pytest.fail("Nicht reguläre Datei geöffnet")


def test_ausgabe_ist_privat_vollstaendig_und_ohne_ueberschreiben(file_root: Path) -> None:
    with new_output(Path("beleg.pdf")) as stream:
        stream.write(b"synthetisch")
        assert not (file_root / "beleg.pdf").exists()
    target = file_root / "beleg.pdf"
    assert target.read_bytes() == b"synthetisch"
    assert stat.S_IMODE(target.stat().st_mode) == 0o600
    with pytest.raises(FileExistsError):
        with new_output(target) as stream:
            stream.write(b"ersatz")
    assert target.read_bytes() == b"synthetisch"
    assert list(file_root.iterdir()) == [target]


def test_fehlgeschlagene_ausgabe_hinterlaesst_keine_datei(file_root: Path) -> None:
    with pytest.raises(ValueError, match="Abbruch"):
        with new_output(Path("beleg.pdf")) as stream:
            stream.write(b"unvollstaendig")
            raise ValueError("Abbruch")
    assert list(file_root.iterdir()) == []


def test_ausgabe_verfolgt_keine_links_und_verlaesst_den_root_nicht(file_root: Path) -> None:
    outside = file_root.parent / "privat.pdf"
    outside.write_bytes(b"vertraulich")
    (file_root / "datei.pdf").symlink_to(outside)
    (file_root / "ordner").symlink_to(file_root.parent, target_is_directory=True)
    for path in (outside, Path("../neu.pdf"), Path("ordner/neu.pdf"), Path("datei.pdf")):
        with pytest.raises(OSError):
            with new_output(path) as stream:
                stream.write(b"ersatz")
    assert outside.read_bytes() == b"vertraulich"
    assert not (file_root.parent / "neu.pdf").exists()
    assert sorted(p.name for p in file_root.iterdir()) == ["datei.pdf", "ordner"]


def test_gemeinsames_ausgabeverzeichnis_verwendet_private_zwischendatei(file_root: Path) -> None:
    directory = file_root / "gemeinsam"
    directory.mkdir()
    directory.chmod(0o770)
    with new_output(Path("gemeinsam/beleg.pdf")) as stream:
        staging = list(directory.iterdir())
        assert len(staging) == 1
        assert stat.S_IMODE(staging[0].stat().st_mode) == 0o700
        stream.write(b"synthetisch")
    assert (directory / "beleg.pdf").read_bytes() == b"synthetisch"
    assert list(directory.iterdir()) == [directory / "beleg.pdf"]
