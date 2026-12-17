"""Tests for private, create-only local invoice storage."""

import hashlib
import os
import stat
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier
from uuid import UUID, uuid4

import pytest

from invoices.archive import ArchiveError, LocalArchive, local

PDF = b"%PDF-1.7\nSynthetic invoice\n%%EOF"


def checksum(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


@pytest.fixture
def archive(tmp_path: Path) -> LocalArchive:
    return LocalArchive(tmp_path.resolve() / "archive")


def original_path(archive: LocalArchive, issuer: UUID, invoice: UUID) -> Path:
    return archive.root / issuer.hex / f"{invoice.hex}.pdf"


def test_original_wird_geprueft_und_ist_privat(archive: LocalArchive) -> None:
    issuer, invoice = uuid4(), uuid4()
    receipt = archive.store(issuer, invoice, PDF)
    original = original_path(archive, issuer, invoice)

    assert receipt == checksum(PDF)
    assert archive.read(issuer, invoice, receipt) == PDF
    assert stat.S_IMODE(archive.root.stat().st_mode) == 0o700
    assert stat.S_IMODE(original.parent.stat().st_mode) == 0o700
    assert stat.S_IMODE(original.stat().st_mode) == 0o400
    assert list(original.parent.iterdir()) == [original]


def test_wiederholung_ersetzt_keine_datei(archive: LocalArchive) -> None:
    issuer, invoice = uuid4(), uuid4()
    receipt = archive.store(issuer, invoice, PDF)
    original = original_path(archive, issuer, invoice)
    inode = original.stat().st_ino

    assert archive.store(issuer, invoice, PDF) == receipt
    with pytest.raises(ArchiveError):
        archive.store(issuer, invoice, b"different")
    assert original.stat().st_ino == inode
    assert archive.read(issuer, invoice, receipt) == PDF
    assert list(original.parent.iterdir()) == [original]


def test_parallele_gleiche_auftraege_sind_idempotent(archive: LocalArchive) -> None:
    issuer, invoice = uuid4(), uuid4()
    barrier = Barrier(12)

    def store() -> str:
        barrier.wait()
        return archive.store(issuer, invoice, PDF)

    with ThreadPoolExecutor(max_workers=12) as executor:
        receipts = list(executor.map(lambda _: store(), range(12)))
    assert receipts == [checksum(PDF)] * 12
    original = original_path(archive, issuer, invoice)
    assert list(original.parent.iterdir()) == [original]
    assert archive.read(issuer, invoice, receipts[0]) == PDF


def test_parallele_abweichende_auftraege_ersetzen_sich_nicht(archive: LocalArchive) -> None:
    issuer, invoice = uuid4(), uuid4()
    barrier = Barrier(2)

    def store(content: bytes) -> str | None:
        barrier.wait()
        try:
            return archive.store(issuer, invoice, content)
        except ArchiveError:
            return None

    contents = [PDF, b"other synthetic invoice"]
    with ThreadPoolExecutor(max_workers=2) as executor:
        receipts = list(executor.map(store, contents))
    assert receipts.count(None) == 1
    winner = next(index for index, receipt in enumerate(receipts) if receipt is not None)
    assert archive.read(issuer, invoice, checksum(contents[winner])) == contents[winner]
    original = original_path(archive, issuer, invoice)
    assert list(original.parent.iterdir()) == [original]


def test_aussteller_sind_getrennt(archive: LocalArchive) -> None:
    first, second, invoice = uuid4(), uuid4(), uuid4()
    receipt = archive.store(first, invoice, PDF)
    with pytest.raises(ArchiveError):
        archive.read(second, invoice, receipt)
    assert not (archive.root / second.hex).exists()
    other = b"other issuer"
    assert archive.store(second, invoice, other) == checksum(other)
    assert archive.read(first, invoice, receipt) == PDF
    with pytest.raises(ArchiveError):
        archive.read(second, invoice, receipt)


def test_manipulation_und_falsche_quittung_werden_erkannt(archive: LocalArchive) -> None:
    issuer, invoice = uuid4(), uuid4()
    receipt = archive.store(issuer, invoice, PDF)
    original = original_path(archive, issuer, invoice)
    original.chmod(0o600)
    original.write_bytes(b"tampered")
    original.chmod(0o400)

    with pytest.raises(ArchiveError, match="checksum"):
        archive.read(issuer, invoice, receipt)
    with pytest.raises(ArchiveError):
        archive.store(issuer, invoice, PDF)
    assert original.read_bytes() == b"tampered"
    for invalid in ("", "A" * 64, "0" * 63, "../" + "0" * 64):
        with pytest.raises(ArchiveError):
            archive.read(issuer, invoice, invalid)


@pytest.mark.parametrize("level", ["root", "issuer", "file"])
def test_symlinks_werden_abgewiesen(archive: LocalArchive, tmp_path: Path, level: str) -> None:
    issuer, invoice = uuid4(), uuid4()
    receipt = archive.store(issuer, invoice, PDF)
    original = original_path(archive, issuer, invoice)
    victim = {"root": archive.root, "issuer": original.parent, "file": original}[level]
    moved = tmp_path.resolve() / "moved"
    victim.rename(moved)
    victim.symlink_to(moved, target_is_directory=level != "file")

    with pytest.raises(ArchiveError):
        archive.read(issuer, invoice, receipt)
    with pytest.raises(ArchiveError):
        archive.store(issuer, invoice, PDF)
    assert victim.is_symlink()


@pytest.mark.parametrize("level", ["root", "issuer", "file"])
def test_oeffentliche_rechte_werden_abgewiesen(archive: LocalArchive, level: str) -> None:
    issuer, invoice = uuid4(), uuid4()
    receipt = archive.store(issuer, invoice, PDF)
    original = original_path(archive, issuer, invoice)
    target = {"root": archive.root, "issuer": original.parent, "file": original}[level]
    target.chmod(0o755 if level != "file" else 0o644)

    with pytest.raises(ArchiveError):
        archive.read(issuer, invoice, receipt)
    with pytest.raises(ArchiveError):
        archive.store(issuer, invoice, PDF)


def test_fifo_wird_ohne_blockieren_abgewiesen(archive: LocalArchive) -> None:
    issuer, invoice = uuid4(), uuid4()
    receipt = archive.store(issuer, invoice, PDF)
    original = original_path(archive, issuer, invoice)
    original.unlink()
    os.mkfifo(original, mode=0o600)
    with pytest.raises(ArchiveError):
        archive.read(issuer, invoice, receipt)


def test_aufraeumen_bei_fehlgeschlagener_veroeffentlichung(
    archive: LocalArchive, monkeypatch: pytest.MonkeyPatch
) -> None:
    issuer, invoice = uuid4(), uuid4()

    def fail_link(*args: object, **kwargs: object) -> None:
        raise OSError("Simulated storage failure")

    monkeypatch.setattr(local.os, "link", fail_link)
    with pytest.raises(ArchiveError):
        archive.store(issuer, invoice, PDF)
    assert list((archive.root / issuer.hex).iterdir()) == []


def test_aufraeumen_bei_fehlgeschlagenem_synchronisieren(
    archive: LocalArchive, monkeypatch: pytest.MonkeyPatch
) -> None:
    issuer, invoice = uuid4(), uuid4()
    archive.store(issuer, uuid4(), PDF)

    def fail_fsync(fd: int) -> None:
        raise OSError("Simulated sync failure")

    monkeypatch.setattr(local.os, "fsync", fail_fsync)
    with pytest.raises(ArchiveError):
        archive.store(issuer, invoice, PDF)
    assert not original_path(archive, issuer, invoice).exists()
    assert not list((archive.root / issuer.hex).glob("*.tmp"))


def test_ungueltige_pfade_und_eingaben(archive: LocalArchive) -> None:
    issuer, invoice = uuid4(), uuid4()
    with pytest.raises(ArchiveError):
        LocalArchive(archive.root / ".." / "other").store(issuer, invoice, PDF)
    with pytest.raises(ArchiveError):
        archive.store("../issuer", invoice, PDF)  # type: ignore[arg-type]
    with pytest.raises(ArchiveError):
        archive.store(issuer, "../invoice", PDF)  # type: ignore[arg-type]
    with pytest.raises(ArchiveError):
        archive.store(issuer, invoice, "bad")  # type: ignore[arg-type]
    with pytest.raises(ArchiveError):
        archive.read(issuer, invoice, checksum(PDF))
